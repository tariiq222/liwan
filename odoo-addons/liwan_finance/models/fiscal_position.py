# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Fiscal position management service and Saudi localization tax guards.

Odoo CE 19 models fiscal position tax mappings as two Many2many links:
``account.fiscal.position.tax_ids`` (inverse ``account.tax.fiscal_position_ids``) and
``account.tax.original_tax_ids`` (shared across every position that links to that destination tax).
This module exposes an atomic, lock-serialized edge API over those stock fields without adding
parallel mapping tables or weakening stock automatic fiscal position detection.
"""
import hashlib
import json
import math
from collections import defaultdict

from odoo import Command, api, models
from odoo.exceptions import LockError

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.serializers.common import UNSET

SA_COUNTRY_CODE = 'SA'
SA_FPOS_KSA = 'l10n_sa_account_fiscal_position_ksa'
SA_FPOS_GCC = 'l10n_sa_account_fiscal_position_gcc'
SA_TAX_SALES_15 = 'sa_sales_tax_15'
SA_TAX_EXPORT_GOODS_0 = 'sa_export_sales_tax_0'
SA_TAX_EXPORT_SERVICES_0 = 'sa_export_services_tax_0'
SA_TAX_PURCHASE_15 = 'sa_purchase_tax_15'
SA_TAX_RCP_15 = 'sa_rcp_tax_15'
SA_TAX_IMPORT_BASE = 'sa_import_tax_paid_15_paid_to_customs'
SA_TAX_IMPORT_VAT = 'sa_import_tax_paid_15_paid_to_customs_vat'
SA_TAX_PURCHASE_0 = 'sa_purchases_tax_0'
SA_TAX_PURCHASE_EXEMPT = 'sa_exempt_purchases_tax'

PROTECTED_SA_TAX_KEYS = (
    SA_TAX_EXPORT_GOODS_0,
    SA_TAX_EXPORT_SERVICES_0,
    SA_TAX_RCP_15,
    SA_TAX_IMPORT_BASE,
    SA_TAX_IMPORT_VAT,
)
PROTECTED_SA_SOURCE_KEYS = (
    SA_TAX_SALES_15,
    SA_TAX_PURCHASE_15,
)
REQUIRED_SA_IMPORT_KEYS = (
    SA_TAX_RCP_15,
    SA_TAX_IMPORT_BASE,
    SA_TAX_IMPORT_VAT,
)


def _lock_rows(records):
    if not records:
        return
    try:
        records.sorted('id').lock_for_update(allow_referencing=True)
    except LockError as exc:
        code = 'conflict'
        raise LiwanAccessRule(code, records.env._('This record is busy. Refresh and retry.'), status=409) from exc


def _fail(reason, message, field=None, extra=None):
    details = {'reason': reason, **(extra or {})}
    raise ApiError(422, 'invalid', message, field=field, details=details)


def ancestor_company_ids(company):
    """Ordered ancestor company ids from root to ``company`` via its readable ``parent_path``."""
    if not company:
        return ()
    return tuple(int(part) for part in (company.parent_path or '').split('/') if part) or (company.id,)


def resolve_template_record(env, company, key):
    """Resolve an ``account.chart.template`` record for ``company`` (company-prefixed then root) under caller ACL."""
    if not company:
        return None
    ancestors = ancestor_company_ids(company)
    candidates = (company.id, ancestors[0]) if ancestors and ancestors[0] != company.id else (company.id,)
    record = None
    for cid in candidates:
        xmlid = key if '.' in key else f'account.{cid}_{key}'
        record = env.ref(xmlid, raise_if_not_found=False)
        if record:
            break
    if not record:
        return None
    record = record.with_env(env)
    if not record.exists() or not record.has_access('read'):
        return None
    return record


def is_saudi_company(company):
    country = company.account_fiscal_country_id or company.country_id
    return bool(company and country.code == SA_COUNTRY_CODE)


def _repartition_tag_names(tax, document_type, repartition_type):
    lines = (
        tax.invoice_repartition_line_ids if document_type == 'invoice' else tax.refund_repartition_line_ids
    ).filtered(lambda line: line.repartition_type == repartition_type)
    tags = lines.tag_ids.with_context(lang='en_US')
    return {name for name in tags.mapped('name') if name}


def _tax_repartition_lines(tax, document_type):
    lines = tax.invoice_repartition_line_ids if document_type == 'invoice' else tax.refund_repartition_line_ids
    return lines.filtered(lambda line: line.repartition_type == 'tax')


def is_wht_tax(tax):
    """True for Saudi withholding taxes (preserved orthogonal to VAT and never generically remapped)."""
    if getattr(tax, 'is_withholding_tax_on_payment', False):
        return True
    tags = (tax.invoice_repartition_line_ids | tax.refund_repartition_line_ids).tag_ids.with_context(lang='en_US')
    if any('_W_' in (name or '') for name in tags.mapped('name')):
        return True
    group_name = (tax.tax_group_id.with_context(lang='en_US').name or '').lower()
    return 'withholding' in group_name


def is_multi_leg_tax(tax):
    """True when a tax splits across multiple tax repartition lines (e.g. reverse charge +100/-100)."""
    return len(_tax_repartition_lines(tax, 'invoice')) > 1 or len(_tax_repartition_lines(tax, 'refund')) > 1


def sa_template_taxes(env, company):
    """Resolve key ``l10n_sa`` tax records for ``company`` (only when company uses Saudi fiscal country)."""
    if not is_saudi_company(company):
        return {}
    keys = (
        SA_TAX_SALES_15, SA_TAX_EXPORT_GOODS_0, SA_TAX_EXPORT_SERVICES_0,
        SA_TAX_PURCHASE_15, SA_TAX_RCP_15, SA_TAX_IMPORT_BASE, SA_TAX_IMPORT_VAT,
        SA_TAX_PURCHASE_0, SA_TAX_PURCHASE_EXEMPT,
    )
    resolved = {}
    for key in keys:
        tax = resolve_template_record(env, company, key)
        if tax and tax._name == 'account.tax':
            resolved[key] = tax
    return resolved


def sa_template_positions(env, company):
    """Resolve the two stock ``l10n_sa`` automatic fiscal positions for ``company``."""
    if not is_saudi_company(company):
        return {}
    resolved = {}
    for key in (SA_FPOS_KSA, SA_FPOS_GCC):
        pos = resolve_template_record(env, company, key)
        if pos and pos._name == 'account.fiscal.position':
            resolved[key] = pos
    return resolved


def verify_sa_import_goods_tax(env, company):
    """Return validated ``sa_import_tax_paid_15_paid_to_customs`` or ``None`` if missing/corrupted."""
    tax = sa_template_taxes(env, company).get(SA_TAX_IMPORT_BASE)
    if (
        not tax or not tax.active or tax.type_tax_use != 'purchase'
        or tax.tax_scope not in (False, 'consu')
        or tax.amount_type != 'percent' or not math.isclose(tax.amount, 0.0, abs_tol=1e-6)
        or tax.company_id.id not in ancestor_company_ids(company)
    ):
        return None
    for doc_type in ('invoice', 'refund'):
        if '8(B)' not in _repartition_tag_names(tax, doc_type, 'base'):
            return None
        if _repartition_tag_names(tax, doc_type, 'tax'):
            return None
    return tax


def verify_sa_customs_vat_tax(env, company):
    """Return validated ``sa_import_tax_paid_15_paid_to_customs_vat`` or ``None`` if missing/corrupted."""
    tax = sa_template_taxes(env, company).get(SA_TAX_IMPORT_VAT)
    if (
        not tax or not tax.active or tax.type_tax_use != 'purchase'
        or tax.tax_scope not in (False, 'consu')
        or tax.amount_type != 'division' or not math.isclose(tax.amount, 100.0, abs_tol=1e-6)
        or not tax.price_include
        or tax.company_id.id not in ancestor_company_ids(company)
    ):
        return None
    for doc_type in ('invoice', 'refund'):
        if _repartition_tag_names(tax, doc_type, 'base'):
            return None
        tax_lines = _tax_repartition_lines(tax, doc_type)
        if len(tax_lines) != 1 or not tax_lines.account_id:
            return None
        if '8(T)' not in _repartition_tag_names(tax, doc_type, 'tax'):
            return None
    return tax


def verify_sa_rcp_service_tax(env, company):
    """Return validated ``sa_rcp_tax_15`` (both +100 and -100 legs with accounts and 9(B)/9(T) tags) or ``None``."""
    tax = sa_template_taxes(env, company).get(SA_TAX_RCP_15)
    if (
        not tax or not tax.active or tax.type_tax_use != 'purchase'
        or tax.tax_scope not in (False, 'service')
        or tax.amount_type != 'percent' or not math.isclose(tax.amount, 15.0, abs_tol=1e-6)
        or tax.company_id.id not in ancestor_company_ids(company)
    ):
        return None
    for doc_type in ('invoice', 'refund'):
        if '9(B)' not in _repartition_tag_names(tax, doc_type, 'base'):
            return None
        tax_lines = _tax_repartition_lines(tax, doc_type)
        if len(tax_lines) != 2 or any(not line.account_id for line in tax_lines):
            return None
        factors = sorted(round(line.factor_percent, 2) for line in tax_lines)
        if factors != [-100.0, 100.0]:
            return None
        if any('9(T)' not in set(line.tag_ids.with_context(lang='en_US').mapped('name')) for line in tax_lines):
            return None
    return tax


def verify_sa_exempt_or_zero_purchase_taxes(env, company):
    """Validated stock Saudi exempt/zero-rated purchase taxes (explicit lawful categories)."""
    resolved = sa_template_taxes(env, company)
    valid = env['account.tax']
    specs = (
        (SA_TAX_PURCHASE_EXEMPT, '11(B)'),
        (SA_TAX_PURCHASE_0, '10(B)'),
    )
    for key, tag in specs:
        tax = resolved.get(key)
        if (
            tax and tax.active and tax.type_tax_use == 'purchase'
            and tax.amount_type == 'percent' and math.isclose(tax.amount, 0.0, abs_tol=1e-6)
            and tax.company_id.id in ancestor_company_ids(company)
            and tag in _repartition_tag_names(tax, 'invoice', 'base')
            and tag in _repartition_tag_names(tax, 'refund', 'base')
        ):
            valid |= tax
    return valid


def is_protected_localization_tax(env, company, tax):
    """True when ``tax`` is a required Saudi import/export/reverse-charge or withholding tax."""
    if is_wht_tax(tax):
        return True
    resolved = sa_template_taxes(env, company)
    return any(resolved.get(key) == tax for key in PROTECTED_SA_TAX_KEYS)


def _scoped_record_company(record):
    """Company used for localization template lookup under caller scope without reading an unscoped ancestor."""
    env = record.env
    company = record.company_id
    if company and (env.su or company in env.companies):
        return company
    return env.company


def is_protected_position(position):
    """True for automatic positions and the two stock ``l10n_sa`` automatic positions."""
    if position.auto_apply:
        return True
    env = position.env
    company = _scoped_record_company(position)
    positions = sa_template_positions(env, company)
    return position in (positions.get(SA_FPOS_KSA), positions.get(SA_FPOS_GCC))


def protected_edges_for_position(position):
    """Set of ``(source_tax_id, dest_tax_id)`` localization edges that cannot be removed or replaced."""
    env = position.env
    company = _scoped_record_company(position)
    positions = sa_template_positions(env, company)
    taxes = sa_template_taxes(env, company)
    protected = set()
    if position == positions.get(SA_FPOS_GCC):
        sale_15 = taxes.get(SA_TAX_SALES_15)
        export_0 = taxes.get(SA_TAX_EXPORT_GOODS_0)
        if sale_15 and export_0:
            protected.add((sale_15.id, export_0.id))
    for dst in position.with_context(active_test=False).tax_ids.with_context(active_test=False):
        for src in dst.original_tax_ids.with_context(active_test=False):
            if is_protected_localization_tax(env, company, src) or is_protected_localization_tax(env, company, dst):
                protected.add((src.id, dst.id))
    return protected


def position_mappings_and_members(position):
    """Return ``(mappings, member_taxes)`` for ``position``.

    ``mappings`` is a sorted list of ``(source_tax, dest_tax, is_protected)``.
    ``member_taxes`` is a sorted recordset of taxes linked to ``position`` with no ``original_tax_ids``.
    """
    protected = protected_edges_for_position(position)
    mappings = []
    members = position.env['account.tax']
    for dst in position.tax_ids.sorted('id'):
        originals = dst.original_tax_ids.sorted('id')
        if originals:
            for src in originals:
                mappings.append((src, dst, (src.id, dst.id) in protected))
        else:
            members |= dst
    mappings.sort(key=lambda edge: (edge[0].id, edge[1].id))
    return mappings, members.sorted('id')


def compute_revision(position):
    """Deterministic safe positive integer derived from ``position`` and its full active/inactive tax graph.

    The name is read in one fixed language: approvals store this value, and the actor who approves or posts may work in
    another language than the one who submitted."""
    pos = position.with_context(active_test=False)
    taxes = pos.tax_ids.with_context(active_test=False).sorted('id')
    payload = {
        'id': pos.id,
        'name': pos.with_context(lang='en_US').name or '',
        'active': bool(pos.active),
        'auto_apply': bool(pos.auto_apply),
        'company_id': pos.company_id.id,
        'country_id': pos.country_id.id or 0,
        'country_group_id': pos.country_group_id.id or 0,
        'sequence': pos.sequence,
        'taxes': [
            (
                tax.id,
                bool(tax.active),
                tax.type_tax_use,
                sorted(tax.original_tax_ids.with_context(active_test=False).ids),
                sorted(tax.fiscal_position_ids.with_context(active_test=False).ids),
            )
            for tax in taxes
        ],
    }
    digest = hashlib.sha256(json.dumps(payload, separators=(',', ':'), sort_keys=True).encode()).digest()
    return 1 + (int.from_bytes(digest[:6], 'big') % ((1 << 48) - 1))


def tax_edit_guard_reason(tax, changed_fields):
    """Return ``(reason, message, field)`` if editing ``changed_fields`` on ``tax`` would break protected legs/maps."""
    if not changed_fields:
        return None
    env = tax.env
    company = _scoped_record_company(tax)
    if is_protected_localization_tax(env, company, tax) or is_multi_leg_tax(tax):
        return (
            'protected_position',
            env._('This localization or multi-leg tax cannot have its calculation or accounts edited here.'),
            changed_fields[0],
        )
    if {'type_tax_use', 'amount_type'} & set(changed_fields):
        positions = tax.fiscal_position_ids.with_context(active_test=False)
        used_as_source = env['account.tax'].with_context(active_test=False).search_count([
            ('original_tax_ids', 'in', [tax.id]),
            ('fiscal_position_ids', '!=', False),
        ], limit=1)
        if positions or used_as_source:
            return (
                'position_in_use',
                env._('This tax is referenced by a fiscal position mapping and cannot change its use or computation type.'),
                changed_fields[0],
            )
    return None


def withholding_tax_in_use(tax):
    """Whether an open document uses the withholding ``tax``: a draft vendor bill, or a posted one not yet settled.

    Searched in the tax's company and every branch under it the caller belongs to, active or not: a branch bill may
    carry its root's tax while the caller works in the root alone."""
    if not is_wht_tax(tax):
        return False
    env = tax.env
    owner = tax.company_id
    companies = env.user.company_ids.filtered(lambda company: company == owner or owner in company.parent_ids)
    allowed = [*(env.company & companies).ids, *(companies - env.company).ids]
    lines = env['account.move.line'].with_context(allowed_company_ids=allowed) if allowed else env['account.move.line']
    return bool(lines.search_count([
        ('tax_ids', 'in', tax.ids), ('move_id.move_type', 'in', ('in_invoice', 'in_refund')),
        '|', ('parent_state', '=', 'draft'),
        '&', ('parent_state', '=', 'posted'), ('move_id.payment_state', 'not in', ('paid', 'reversed', 'in_payment')),
    ], limit=1))


def tax_archive_guard_reason(tax):
    """Return ``(reason, message)`` if archiving ``tax`` would break a protected localization tax or live mapping."""
    env = tax.env
    company = _scoped_record_company(tax)
    if withholding_tax_in_use(tax):
        return (
            'withholding_in_use',
            env._('Open vendor bills use this withholding tax: settle or correct them before archiving it.'),
        )
    if is_protected_localization_tax(env, company, tax):
        return (
            'protected_position',
            env._('This required localization tax cannot be archived.'),
        )
    # Check active fiscal positions referencing this tax as destination or source.
    if tax.fiscal_position_ids.filtered('active'):
        return (
            'position_in_use',
            env._('Remove this tax from active fiscal position mappings before archiving it.'),
        )
    active_dests = env['account.tax'].search([
        ('original_tax_ids', 'in', [tax.id]),
        ('fiscal_position_ids.active', '=', True),
    ], limit=1)
    if active_dests:
        return (
            'position_in_use',
            env._('This tax is mapped by an active fiscal position and cannot be archived.'),
        )
    return None


class AccountFiscalPosition(models.Model):
    _inherit = 'account.fiscal.position'

    def _liwan_lock_for_mutation(self, extra_tax_ids=()):
        """Acquire sorted row locks on positions and involved taxes, then re-read including inactive."""
        self.ensure_one()
        tax_ids = set(extra_tax_ids)
        pos_raw = self.with_context(active_test=False)
        existing_taxes = pos_raw.tax_ids.with_context(active_test=False)
        tax_ids |= set(existing_taxes.ids)
        tax_ids |= set(existing_taxes.original_tax_ids.with_context(active_test=False).ids)
        taxes = self.env['account.tax'].with_context(active_test=False).browse(sorted(tax_ids)).exists()
        readable = taxes.filtered(lambda tax: tax.has_access('read'))
        all_positions = (pos_raw | readable.fiscal_position_ids.with_context(active_test=False)).sorted('id')
        _lock_rows(all_positions)
        _lock_rows(readable.sorted('id'))
        all_positions.invalidate_recordset()
        readable.invalidate_recordset()
        return self.with_context(active_test=False).browse(self.id)

    def _liwan_check_revision(self, expected_revision):
        self.ensure_one()
        if compute_revision(self) != expected_revision:
            raise ApiError(409, 'conflict', self.env._('This fiscal position changed. Refresh and retry.'), field='revision')

    def _liwan_validate_and_apply_mappings(self, position, proposed_edges):
        """Validate ``proposed_edges`` ``[(src_id, dst_id)]`` under locks and apply them atomically."""
        env = self.env
        company = position.company_id
        pos_raw = position.with_context(active_test=False)
        protected_edges = protected_edges_for_position(pos_raw)
        is_auto = is_protected_position(pos_raw)

        # 1. Duplicate pairs, self-maps, cycles.
        seen_pairs = set()
        src_to_dsts = defaultdict(set)
        dst_to_srcs = defaultdict(set)
        for src_id, dst_id in proposed_edges:
            if (src_id, dst_id) in seen_pairs:
                _fail('invalid_tax_mapping', env._('Duplicate tax mapping pair.'), field='mappings')
            if src_id == dst_id:
                _fail('invalid_tax_mapping', env._('A tax cannot map to itself.'), field='mappings')
            seen_pairs.add((src_id, dst_id))
            src_to_dsts[src_id].add(dst_id)
            dst_to_srcs[dst_id].add(src_id)

        # Cycle check: no destination can appear as a source (prevents 2-cycles and chains/cycles).
        if set(src_to_dsts) & set(dst_to_srcs):
            _fail('invalid_tax_mapping', env._('Tax mappings cannot chain or form cycles.'), field='mappings')

        # 2. Protected edges on this position must stay intact.
        missing_protected = protected_edges - seen_pairs
        if missing_protected:
            _fail(
                'protected_position',
                env._('Protected localization tax mappings cannot be removed.'),
                field='mappings',
            )
        if is_auto:
            protected_sources = {src_id for src_id, _dst_id in protected_edges}
            sa_taxes = sa_template_taxes(env, company)
            for key in PROTECTED_SA_SOURCE_KEYS:
                src_tax = sa_taxes.get(key)
                if src_tax and pos_raw == sa_template_positions(env, company).get(SA_FPOS_KSA):
                    protected_sources.add(src_tax.id)
            for src_id, dst_id in seen_pairs:
                if src_id in protected_sources and (src_id, dst_id) not in protected_edges:
                    _fail(
                        'protected_position',
                        env._('Cannot override stock localization treatment on an automatic fiscal position.'),
                        field='mappings',
                    )

        # 3. Resolve and validate all referenced taxes (re-read including inactive under lock).
        all_ids = sorted(set(src_to_dsts) | set(dst_to_srcs))
        taxes_by_id = {
            tax.id: tax
            for tax in env['account.tax'].with_context(active_test=False).browse(all_ids).exists()
            if tax.has_access('read')
        }
        sa_required_ids = {
            tax.id for key, tax in sa_template_taxes(env, company).items()
            if key in REQUIRED_SA_IMPORT_KEYS
        }

        for src_id, dst_id in proposed_edges:
            src = taxes_by_id.get(src_id)
            dst = taxes_by_id.get(dst_id)
            if not src or not dst:
                _fail('invalid_tax_mapping', env._('Referenced tax was not found.'), field='mappings')
            if not src.active or not dst.active:
                _fail('invalid_tax_mapping', env._('Archived taxes cannot be used in fiscal position mappings.'), field='mappings')
            if src.type_tax_use not in ('sale', 'purchase') or src.type_tax_use != dst.type_tax_use:
                _fail('invalid_tax_mapping', env._('Source and destination taxes must share the same tax use.'), field='mappings')
            if src.company_id.id not in ancestor_company_ids(company):
                _fail('invalid_tax_mapping', env._('Source tax does not belong to this company chart.'), field='mappings')
            if dst.company_id != company and (src_id, dst_id) not in protected_edges:
                _fail('invalid_tax_mapping', env._('Destination tax must belong to the fiscal position company.'), field='mappings')
            if src.country_id != dst.country_id:
                _fail('invalid_tax_mapping', env._('Source and destination taxes must belong to the same country.'), field='mappings')
            if src.tax_scope and dst.tax_scope and src.tax_scope != dst.tax_scope:
                _fail('invalid_tax_mapping', env._('Source and destination taxes have conflicting tax scopes.'), field='mappings')
            if not src.is_domestic:
                _fail('invalid_tax_mapping', env._('Source tax must be a domestic tax.'), field='mappings')
            if (src_id, dst_id) not in protected_edges:
                if src_id in sa_required_ids or dst_id in sa_required_ids or is_wht_tax(src) or is_wht_tax(dst):
                    _fail(
                        'invalid_tax_mapping',
                        env._('Required import VAT and withholding taxes cannot be generically remapped.'),
                        field='mappings',
                    )
                if is_protected_localization_tax(env, company, src) or is_protected_localization_tax(env, company, dst):
                    _fail(
                        'protected_position',
                        env._('Protected localization taxes cannot be generically remapped.'),
                        field='mappings',
                    )

        # 4. Separate preserved membership-only taxes from current mapped destinations.
        existing_taxes = pos_raw.tax_ids.with_context(active_test=False)
        preserved_members = existing_taxes.filtered(lambda t: not t.original_tax_ids.with_context(active_test=False))
        existing_mapped_dests = existing_taxes - preserved_members

        # 5. Validate destination sharing and original_tax_ids mutations before writing anything.
        dest_updates = []  # [(dst, new_src_ids_or_None)]
        for dst_id, desired_srcs in sorted(dst_to_srcs.items()):
            dst = taxes_by_id[dst_id]
            current_positions = dst.fiscal_position_ids.with_context(active_test=False)
            other_positions = current_positions - pos_raw
            current_originals = set(dst.original_tax_ids.with_context(active_test=False).ids)
            if other_positions:
                if current_originals != desired_srcs:
                    _fail(
                        'shared_tax_mapping',
                        env._('This destination tax is shared by another fiscal position with different source taxes. Create a dedicated destination tax in Taxes.'),
                        field='mappings',
                    )
                # Identical originals: link this position without rewriting the shared tax.
                dest_updates.append((dst, None))
            elif not current_positions:
                if dst.is_used:
                    _fail(
                        'shared_tax_mapping',
                        env._('Cannot repurpose an already used unrestricted tax as a fiscal position destination. Create a dedicated unused destination tax in Taxes.'),
                        field='mappings',
                    )
                dest_updates.append((dst, sorted(desired_srcs)))
            else:
                # Linked only to this position.
                if not current_originals and dst.is_used:
                    _fail(
                        'shared_tax_mapping',
                        env._('Cannot convert a used membership-only tax into a replacement mapping destination.'),
                        field='mappings',
                    )
                if current_originals != desired_srcs:
                    dest_updates.append((dst, sorted(desired_srcs)))
                else:
                    dest_updates.append((dst, None))

        # 6. Apply atomically: unlink removed mapped destinations, link desired destinations, update dedicated originals.
        desired_dest_ids = set(dst_to_srcs)
        removed_dests = existing_mapped_dests.filtered(lambda t: t.id not in desired_dest_ids)
        final_tax_ids = sorted(set(preserved_members.ids) | desired_dest_ids)
        pos_raw.write({'tax_ids': [Command.set(final_tax_ids)]})
        for dst, new_srcs in dest_updates:
            if new_srcs is not None:
                dst.write({'original_tax_ids': [Command.set(new_srcs)]})
        for old_dst in removed_dests:
            if not old_dst.fiscal_position_ids.with_context(active_test=False) and not old_dst.is_used:
                old_dst.write({'original_tax_ids': [Command.clear()]})

        # 7. Invalidate affected tax_map cache and verify stock map_tax in the same transaction.
        affected_positions = pos_raw | removed_dests.fiscal_position_ids.with_context(active_test=False)
        affected_positions.invalidate_recordset(['tax_map', 'tax_ids'])
        pos_active = env['account.fiscal.position'].browse(pos_raw.id)
        for src_id, expected_dst_ids in src_to_dsts.items():
            mapped = pos_active.map_tax(taxes_by_id[src_id])
            if set(mapped.ids) != expected_dst_ids:
                _fail(
                    'invalid_tax_mapping',
                    env._('Fiscal position mapping verification failed against Odoo tax mapping.'),
                    field='mappings',
                )

    @api.model
    def _liwan_create_fiscal_position(self, name, mappings):
        """Create a manual fiscal position in ``self.env.company`` with validated mappings."""
        company = self.env.company
        tax_ids = sorted({tax_id for edge in mappings for tax_id in (edge['source_tax_id'], edge['destination_tax_id'])})
        if tax_ids:
            taxes = self.env['account.tax'].with_context(active_test=False).browse(tax_ids).exists()
            readable = taxes.filtered(lambda tax: tax.has_access('read'))
            _lock_rows(readable.fiscal_position_ids.with_context(active_test=False).sorted('id'))
            _lock_rows(readable.sorted('id'))
            readable.invalidate_recordset()
        position = self.with_company(company).create({
            'name': name,
            'company_id': company.id,
            'auto_apply': False,
        })
        edges = [(edge['source_tax_id'], edge['destination_tax_id']) for edge in mappings]
        if edges:
            self._liwan_validate_and_apply_mappings(position, edges)
        fields_written = {'name', *(['mappings'] if edges else ())}
        outcome = ','.join(str(tid) for tid in sorted(position.tax_ids.ids)) or False
        self.env['liwan.finance.audit.event']._liwan_log(
            'fiscal_position_created', position, fields_written=fields_written, outcome=outcome, company=company,
        )
        return position

    def _liwan_update_fiscal_position(self, revision, *, name=UNSET, mappings=UNSET):
        """Update name and/or full mapping edge set on ``self`` under locks with revision CAS."""
        self.ensure_one()
        extra_tax_ids = []
        if mappings is not UNSET:
            extra_tax_ids = [tax_id for edge in mappings for tax_id in (edge['source_tax_id'], edge['destination_tax_id'])]
        pos = self._liwan_lock_for_mutation(extra_tax_ids=extra_tax_ids)
        pos._liwan_check_revision(revision)

        fields_written = set()
        if name is not UNSET and name != pos.name:
            if is_protected_position(pos):
                _fail(
                    'protected_position',
                    self.env._('Automatic localization fiscal positions cannot be renamed.'),
                    field='name',
                )
            pos.write({'name': name})
            fields_written.add('name')
        if mappings is not UNSET:
            edges = [(edge['source_tax_id'], edge['destination_tax_id']) for edge in mappings]
            self._liwan_validate_and_apply_mappings(pos, edges)
            fields_written.add('mappings')
        if fields_written:
            outcome = ','.join(str(tid) for tid in sorted(pos.tax_ids.ids)) or False
            self.env['liwan.finance.audit.event']._liwan_log(
                'fiscal_position_changed', pos, fields_written=fields_written, outcome=outcome, company=pos.company_id,
            )
        return self.env['account.fiscal.position'].with_context(active_test=False).browse(pos.id)

    def _liwan_require_unused_for_archive(self, pos):
        """Refuse archiving if ``pos`` is referenced by any partner (incl. archived/branches) or open draft.

        If the caller cannot verify every descendant branch of ``pos.company_id``, refuse rather than infer unused.
        """
        env = self.env
        owner = pos.company_id
        visible_companies = env['res.company'].with_context(active_test=False).search([
            ('id', 'child_of', owner.id),
        ])
        expected_count = 1 + owner.liwan_descendant_company_count
        if len(visible_companies) < expected_count:
            _fail(
                'position_in_use',
                env._('Cannot verify fiscal position usage across all branches; archival refused.'),
            )
        access = env['liwan.access.service']
        memberships = None if env.su else set(access._liwan_membership_company_ids())
        readable_moves = None if env.su else set(access._liwan_model_company_ids('account.move', 'read'))
        for comp in visible_companies:
            if memberships is not None and comp.id not in memberships:
                _fail(
                    'position_in_use',
                    env._('Cannot verify fiscal position usage across all branches; archival refused.'),
                )
            if not access._liwan_has_capability(env.user, 'finance.taxes.read', company=comp):
                _fail(
                    'position_in_use',
                    env._('Cannot verify fiscal position usage across all branches; archival refused.'),
                )
            if readable_moves is not None and comp.id not in readable_moves:
                _fail(
                    'position_in_use',
                    env._('Cannot verify fiscal position usage across all branches; archival refused.'),
                )
            if comp.account_purchase_receipt_fiscal_position_id == pos:
                _fail(
                    'position_in_use',
                    env._('This fiscal position is the company purchase receipt default and cannot be archived.'),
                )
            # Keep comp first in allowed_company_ids so Odoo's company-dependent search targets comp.id,
            # and clear liwan_capability_scope on the read so inherited branch checks see comp-owned partners too.
            partner_cids = [comp.id, *(cid for cid in visible_companies.ids if cid != comp.id)]
            partner_env = env['res.partner'].with_context(
                active_test=False,
                allowed_company_ids=partner_cids,
                liwan_capability_scope=None,
            )
            if partner_env.search_count([('property_account_position_id', '=', pos.id)], limit=1):
                _fail(
                    'position_in_use',
                    env._('This fiscal position is assigned to one or more partners and cannot be archived.'),
                )
            if env['account.move'].search_count([
                ('company_id', '=', comp.id),
                ('state', '=', 'draft'),
                ('fiscal_position_id', '=', pos.id),
            ], limit=1):
                _fail(
                    'position_in_use',
                    env._('This fiscal position is referenced by open draft documents and cannot be archived.'),
                )

    def _liwan_archive_fiscal_position(self, revision):
        """Archive a manual unused fiscal position while preserving its tax links."""
        self.ensure_one()
        pos = self._liwan_lock_for_mutation()
        pos._liwan_check_revision(revision)
        if is_protected_position(pos):
            _fail(
                'protected_position',
                self.env._('Automatic localization fiscal positions cannot be archived.'),
            )
        self._liwan_require_unused_for_archive(pos)
        if pos.active:
            pos.write({'active': False})
            self.env['liwan.finance.audit.event']._liwan_log(
                'fiscal_position_archived', pos, fields_written={'active'}, outcome='archived', company=pos.company_id,
            )
        return self.env['account.fiscal.position'].with_context(active_test=False).browse(pos.id)

    def _liwan_unarchive_fiscal_position(self, revision):
        """Restore an archived fiscal position after revision CAS and active-tax verification."""
        self.ensure_one()
        pos = self._liwan_lock_for_mutation()
        pos._liwan_check_revision(revision)
        if not pos.active:
            preserved_dests = pos.tax_ids.with_context(active_test=False)
            preserved_sources = preserved_dests.original_tax_ids.with_context(active_test=False)
            if any(not tax.active for tax in (preserved_dests | preserved_sources)):
                _fail(
                    'tax_setup_missing',
                    self.env._('Cannot restore this fiscal position while one of its mapped taxes is archived. Restore the archived tax first.'),
                )
            pos.write({'active': True})
            self.env['liwan.finance.audit.event']._liwan_log(
                'fiscal_position_unarchived', pos, fields_written={'active'}, outcome='active', company=pos.company_id,
            )
        return self.env['account.fiscal.position'].with_context(active_test=False).browse(pos.id)
