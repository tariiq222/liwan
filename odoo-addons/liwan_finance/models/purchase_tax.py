# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Unified fiscal position, Saudi import VAT and withholding selection resolver for preview, drafts, and posting.

One resolver decides expected line taxes for:
- ``POST /api/v1/finance/invoices/tax-preview`` (non-persisting)
- ``POST`` / ``PATCH`` ``/api/v1/finance/invoices`` (draft validation and partner-only PATCH check)
- ``account.move._post`` and approval submission (stale-draft / ORM / scheduled / late-bill guard)
- ``liwan.finance.actions._liwan_invoice_actions`` (mirrored posting blockers)
"""
from .fiscal_position import (
    SA_FPOS_GCC,
    SA_TAX_IMPORT_BASE,
    SA_TAX_IMPORT_VAT,
    SA_TAX_RCP_15,
    is_saudi_company,
    is_wht_tax,
    sa_template_positions,
    sa_template_taxes,
    verify_sa_customs_vat_tax,
    verify_sa_exempt_or_zero_purchase_taxes,
    verify_sa_import_goods_tax,
    verify_sa_rcp_service_tax,
)
from .posting_gate import PostingRefused
from .vendor_withholding import move_issue
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.serializers.withholding import dump_line_taxes, tax_kinds

PURCHASE_NATURES = ('goods', 'service', 'customs_vat')
WRITABLE_INVOICE_TYPES = ('out_invoice', 'out_refund', 'in_invoice', 'in_refund')


class TaxResolutionError(Exception):
    """Structured tax/fiscal-position validation failure convertible to HTTP 422 or ``PostingRefused``."""

    def __init__(self, reason, message, field=None):
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.field = field

    def to_api_error(self):
        return ApiError(422, 'invalid', self.message, field=self.field, details={'reason': self.reason})

    def to_posting_refused(self):
        return PostingRefused(self.message, 'invalid', field=self.field, details={'reason': self.reason})


def _fail(reason, message, field=None):
    raise TaxResolutionError(reason, message, field)


def expected_fiscal_position(env, company, partner, *, delivery=None, move_type=None):
    """Compute the live fiscal position using stock CE ``_get_fiscal_position`` without replacing it."""
    if not company:
        return env['account.fiscal.position']
    if move_type == 'in_receipt' and company.account_purchase_receipt_fiscal_position_id:
        return company.account_purchase_receipt_fiscal_position_id
    if not partner:
        return env['account.fiscal.position']
    partner.check_access('read')
    if delivery is None:
        addr = partner.address_get(['delivery'])
        delivery = env['res.partner'].browse(addr['delivery']) if addr and addr.get('delivery') else partner
    else:
        delivery.check_access('read')
    if company == env.company or (
        (not partner.company_id or partner.company_id == company)
        and (not delivery.company_id or delivery.company_id == company)
    ):
        return env['account.fiscal.position'].with_company(company)._get_fiscal_position(partner, delivery=delivery)
    # A parent-company actor editing a descendant branch document with an ancestor-owned partner already proved
    # read access to the partner above; switching env.company to the branch hides the ancestor partner under the
    # branch fence. Use stock account.move's in-memory computation and verify read access on the resolved position.
    probe = env['account.move'].with_company(company).new({
        'move_type': move_type or 'in_invoice',
        'company_id': company.id,
        'partner_id': partner.id,
        'partner_shipping_id': delivery.id,
    })
    fpos = probe.fiscal_position_id._origin
    if fpos:
        fpos = env['account.fiscal.position'].with_company(company).browse(fpos.id)
        fpos.check_access('read')
    return fpos


def is_genuine_source_credit(move):
    """True when ``move`` is a refund reversing a posted document of the same direction.

    Genuine source credit notes preserve historical treatment from the reversed document rather than
    re-applying today's fiscal position mapping.
    """
    origin = move.reversed_entry_id
    if not origin or origin.state != 'posted':
        return False
    return (
        (move.move_type == 'in_refund' and origin.move_type == 'in_invoice')
        or (move.move_type == 'out_refund' and origin.move_type == 'out_invoice')
    )


def _tax_use_for(move_type):
    return 'sale' if move_type.startswith('out_') else 'purchase'


def _default_line_taxes(env, company, move_type, product, account):
    tax_use = _tax_use_for(move_type)
    if tax_use == 'sale' and not company._liwan_vat_registered():
        return env['account.tax']
    if product:
        product_taxes = product.taxes_id if tax_use == 'sale' else product.supplier_taxes_id
        taxes = product_taxes.filtered('active')._filter_taxes_by_company(company)
        if taxes:
            return taxes
    if account:
        account_taxes = account.tax_ids.filtered(lambda tax: tax.active and tax.type_tax_use == tax_use)
        return account_taxes._filter_taxes_by_company(company)
    return env['account.tax']


def _apply_fpos_once(env, fiscal_position, taxes, field):
    """Apply CE ``map_tax`` once, accepting round-tripped effective destinations and rejecting unexplained drops."""
    if not fiscal_position or not taxes:
        return taxes
    if not fiscal_position.tax_ids:
        mapped = fiscal_position.map_tax(taxes)
        if taxes and not mapped:
            _fail(
                'invalid_tax_mapping',
                env._('This fiscal position has no replacement mapping for the selected tax and would strip it.'),
                field,
            )
        return mapped
    tax_map = fiscal_position.tax_map or {}
    pos_taxes = fiscal_position.tax_ids
    result = env['account.tax']
    for tax in taxes:
        if is_wht_tax(tax) or (tax in pos_taxes and tax.id not in tax_map):
            result |= tax
        elif tax.id in tax_map:
            dests = fiscal_position.map_tax(tax)
            if not dests or any(not dest.active for dest in dests):
                _fail(
                    'invalid_tax_mapping',
                    env._('The fiscal position maps to an inactive or missing tax.'),
                    field,
                )
            result |= dests
        else:
            result |= tax
    if taxes and not result:
        _fail(
            'invalid_tax_mapping',
            env._('The fiscal position unexpectedly dropped all taxes from the line.'),
            field,
        )
    return result


def resolve_line_taxes(
    env,
    company,
    move_type,
    partner,
    fiscal_position,
    *,
    index=0,
    product=None,
    account=None,
    explicit_taxes=None,
    purchase_nature=None,
):
    """Resolve effective ``(taxes, effective_nature)`` for a single invoice/bill line.

    ``explicit_taxes=None`` means the caller omitted ``tax_ids``; an empty recordset means explicit ``[]``.
    """
    tax_field = f'lines[{index}].tax_ids'
    nature_field = f'lines[{index}].purchase_nature'
    tax_use = _tax_use_for(move_type)

    if tax_use == 'sale' and purchase_nature is not None:
        _fail(
            'import_tax_mismatch',
            env._('purchase_nature is only allowed on vendor bills and vendor refunds.'),
            nature_field,
        )

    effective_nature = purchase_nature
    if tax_use == 'purchase' and product:
        product_nature = 'service' if product.type == 'service' else 'goods'
        if purchase_nature is not None and purchase_nature not in (product_nature, 'customs_vat'):
            _fail(
                'import_tax_mismatch',
                env._('purchase_nature conflicts with the product type.'),
                nature_field,
            )
        if effective_nature is None:
            effective_nature = product_nature

    if explicit_taxes is not None and any(not tax.active for tax in explicit_taxes):
        _fail(
            'tax_setup_missing',
            env._('An archived tax cannot be used on this document.'),
            tax_field,
        )

    if tax_use == 'purchase' and is_saudi_company(company):
        sa_taxes = sa_template_taxes(env, company)
        sa_positions = sa_template_positions(env, company)
        fiscal_country = company.account_fiscal_country_id or company.country_id
        vendor_country = (partner.commercial_partner_id.country_id or partner.country_id) if partner else env['res.country']
        wht_taxes = explicit_taxes.filtered(is_wht_tax) if explicit_taxes is not None else env['account.tax']
        vat_taxes = (explicit_taxes - wht_taxes) if explicit_taxes is not None else None

        import_tax_records = env['account.tax'].browse([
            tax.id for key in (SA_TAX_IMPORT_BASE, SA_TAX_IMPORT_VAT, SA_TAX_RCP_15)
            if (tax := sa_taxes.get(key))
        ])

        # 1. Missing vendor country on an import candidate requires correction.
        is_import_candidate = bool(
            effective_nature in ('goods', 'service', 'customs_vat')
            or (fiscal_position and fiscal_position == sa_positions.get(SA_FPOS_GCC))
            or (explicit_taxes is not None and bool(explicit_taxes & import_tax_records)),
        )
        if not vendor_country and is_import_candidate:
            _fail(
                'import_tax_mismatch',
                env._('Set the vendor country before applying Saudi import VAT treatment.'),
                'partner_id',
            )

        # 2. Customs VAT evidence is a distinct document fact even when the collector is domestic (e.g. ZATCA).
        if effective_nature == 'customs_vat':
            customs_tax = verify_sa_customs_vat_tax(env, company)
            if not customs_tax:
                _fail(
                    'tax_setup_missing',
                    env._('The required Saudi customs VAT tax is missing, archived, or misconfigured.'),
                    tax_field,
                )
            if vat_taxes is None:
                return customs_tax, 'customs_vat'
            if vat_taxes != customs_tax:
                _fail(
                    'import_tax_mismatch',
                    env._('A customs_vat line must carry only the Saudi customs VAT tax.'),
                    tax_field,
                )
            return customs_tax | wht_taxes, 'customs_vat'

        # 3. Cross-border vendor (foreign country != Saudi fiscal country): statutory treatment regardless of manual fpos.
        if vendor_country and fiscal_country and vendor_country != fiscal_country:
            lawful_exempt_zero = verify_sa_exempt_or_zero_purchase_taxes(env, company)
            if vat_taxes is not None and len(vat_taxes) == 1 and vat_taxes in lawful_exempt_zero:
                return vat_taxes | wht_taxes, effective_nature
            if effective_nature is None:
                _fail(
                    'purchase_nature_required',
                    env._('Cross-border vendor lines require purchase_nature (goods, service, or customs_vat).'),
                    nature_field,
                )
            if effective_nature == 'goods':
                required_tax = verify_sa_import_goods_tax(env, company)
                if not required_tax:
                    _fail(
                        'tax_setup_missing',
                        env._('The required Saudi import goods base tax (8(B)) is missing, archived, or misconfigured.'),
                        tax_field,
                    )
            else:
                required_tax = verify_sa_rcp_service_tax(env, company)
                if not required_tax:
                    _fail(
                        'tax_setup_missing',
                        env._('The required Saudi reverse-charge service tax (9(B)/9(T)) is missing, archived, or misconfigured.'),
                        tax_field,
                    )
            if vat_taxes is None:
                return required_tax, effective_nature
            if vat_taxes != required_tax:
                _fail(
                    'import_tax_mismatch',
                    env._('Cross-border %(nature)s lines must use the required Saudi import VAT tax.', nature=effective_nature),
                    tax_field,
                )
            return required_tax | wht_taxes, effective_nature

        # 4. Domestic vendor (or non-import unspecified partner): refuse Saudi import VAT taxes.
        if explicit_taxes is not None and (explicit_taxes & import_tax_records):
            _fail(
                'import_tax_mismatch',
                env._('Saudi import VAT taxes apply only to cross-border purchases or customs_vat lines.'),
                tax_field,
            )

    # Ordinary sale and domestic/non-Saudi purchase path.
    if tax_use == 'sale' and not company._liwan_vat_registered():
        return (env['account.tax'] if explicit_taxes is None else explicit_taxes), None

    base_taxes = explicit_taxes if explicit_taxes is not None else _default_line_taxes(env, company, move_type, product, account)
    resolved = _apply_fpos_once(env, fiscal_position, base_taxes, tax_field)
    return resolved, effective_nature


def validate_move_taxes(move):
    """Return ``None`` if ``move`` matches live fiscal position & Saudi import VAT rules, else ``(reason, message, field)``."""
    move.ensure_one()
    if move.move_type not in WRITABLE_INVOICE_TYPES or not move.partner_id:
        return None
    withholding_issue = move_issue(move)
    if withholding_issue:
        return withholding_issue
    if is_genuine_source_credit(move):
        return None
    env = move.env
    company = move.company_id
    delivery = move.partner_shipping_id or None
    live_fpos = expected_fiscal_position(env, company, move.partner_id, delivery=delivery, move_type=move.move_type)
    if move.fiscal_position_id != live_fpos:
        return (
            'fiscal_position_changed',
            env._('The partner fiscal position changed since this draft was saved. Review and update the draft lines.'),
            'fiscal_position_id',
        )
    for index, line in enumerate(move.invoice_line_ids):
        if line.display_type != 'product':
            continue
        if any(not tax.active for tax in line.tax_ids.with_context(active_test=False)):
            return (
                'tax_setup_missing',
                env._('A tax on this draft has been archived. Review and update the draft lines.'),
                f'lines[{index}].tax_ids',
            )
        product_tmpl = line.product_id.product_tmpl_id if line.product_id else None
        try:
            resolved_taxes, _nature = resolve_line_taxes(
                env,
                company,
                move.move_type,
                move.partner_id,
                live_fpos,
                index=index,
                product=product_tmpl,
                account=line.account_id,
                explicit_taxes=line.tax_ids,
                purchase_nature=line.liwan_purchase_nature or None,
            )
        except TaxResolutionError as error:
            return (error.reason, error.message, error.field)
        if resolved_taxes != line.tax_ids:
            return (
                'fiscal_position_changed',
                env._('The fiscal position tax mapping changed since this draft was saved. Review and update the draft lines.'),
                f'lines[{index}].tax_ids',
            )
    return None


def invoice_tax_post_block(move):
    """Action-service posting blocker code for ``move`` (``None`` when valid)."""
    issue = validate_move_taxes(move)
    return issue[0] if issue else None


def require_valid_move_taxes(move):
    """Raise ``PostingRefused`` (422 ``invalid`` with ``details.reason``) when ``move`` fails live tax validation."""
    issue = validate_move_taxes(move)
    if issue:
        reason, message, field = issue
        raise PostingRefused(message, 'invalid', field=field, details={'reason': reason})


def preview_invoice_taxes(env, company, move_type, partner, resolved_lines, currency):
    """Compute non-persisting per-line taxes and totals using CE's tax computation engine.

    ``resolved_lines`` is a list of dicts ``{quantity, price_unit, discount, taxes, product}``.
    """
    Tax = env['account.tax']
    base_lines = []
    for index, line in enumerate(resolved_lines):
        product_variant = line['product'].with_context(active_test=False).product_variant_ids[:1] if line.get('product') else env['product.product']
        base_lines.append(Tax._prepare_base_line_for_taxes_computation(
            {},
            id=index,
            product_id=product_variant,
            tax_ids=line['taxes'],
            price_unit=line['price_unit'],
            quantity=line['quantity'],
            discount=line['discount'],
            currency_id=currency,
            company_id=company,
        ))
    Tax._add_tax_details_in_base_lines(base_lines, company)
    Tax._round_base_lines_tax_details(base_lines, company)

    kinds = tax_kinds(Tax.union(*(line['taxes'] for line in resolved_lines)))
    preview_lines = []
    for line, base_line in zip(resolved_lines, base_lines):
        details = base_line['tax_details']
        untaxed = currency.round(details['total_excluded_currency']) + 0.0
        total = currency.round(details['total_included_currency']) + 0.0
        tax_amount = currency.round(total - untaxed) + 0.0
        preview_lines.append({
            'taxes': dump_line_taxes(line['taxes'], kinds),
            'untaxed': untaxed,
            'tax': tax_amount,
            'total': total,
        })
    return preview_lines
