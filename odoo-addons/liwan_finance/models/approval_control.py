# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Posting controls shared by moves, payments and source adapters. All records are from the caller's cursor."""
import hashlib
import json
import math
from contextlib import contextmanager

from odoo import SUPERUSER_ID, fields, models
from odoo.exceptions import AccessError, LockError

from . import posting_source
from .fiscal_position import compute_revision
from .payment_transaction import generated_credit, generated_invoice
from .posting_gate import PostingRefused, is_period_locked
from .purchase_tax import expected_fiscal_position
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.protected_write import marked

_POSTING = 'liwan.finance.posting'
_CONTROL = 'liwan.finance.control'
_FIELDS = {'liwan_approval_request_id', 'liwan_control_revision'}


class ControlledMove(models.Model):
    _inherit = 'account.move'

    liwan_approval_request_id = fields.Many2one('liwan.operation.request', check_company=True, ondelete='restrict',
                                              copy=False, readonly=True, index='btree_not_null')
    liwan_control_revision = fields.Integer(default=1, readonly=True, copy=False)


class ControlledPayment(models.Model):
    _inherit = 'account.payment'

    liwan_approval_request_id = fields.Many2one('liwan.operation.request', check_company=True, ondelete='restrict',
                                              copy=False, readonly=True, index='btree_not_null')
    liwan_control_revision = fields.Integer(default=1, readonly=True, copy=False)


def lock(records):
    records = records.filtered('id')
    if not records:
        return
    try:
        records.sorted('id').lock_for_update(allow_referencing=True)
    except LockError as exc:
        code = 'conflict'
        raise LiwanAccessRule(code, records.env._('This record is busy. Refresh and retry.'), status=409) from exc
    records.invalidate_recordset()


def lock_policies(company):
    chain = company.env['liwan.finance.settings']._liwan_policy_chain(company)
    lock(chain)
    lock(chain.policy_ids)
    lock(chain.policy_ids.process_id)


def canonical(doc):
    if doc._name == 'account.move' and doc.origin_payment_id:
        return canonical(doc.origin_payment_id)
    if doc._name == 'account.payment' and doc.payment_type == 'inbound' and doc.paired_internal_transfer_payment_id:
        return doc.paired_internal_transfer_payment_id
    return doc


def legs(doc):
    return doc | doc.paired_internal_transfer_payment_id if doc._name == 'account.payment' else doc


def lock_documents(docs):
    if not docs:
        return
    payments = docs._name == 'account.payment'
    docs = legs(docs)
    chains = docs.env['liwan.finance.settings'].browse()
    for company in docs.company_id.sorted('id'):
        chain = docs.env['liwan.finance.settings']._liwan_policy_chain(company)
        chains = chain | chains
    lock(chains)
    lock(chains.policy_ids)
    lock(chains.policy_ids.process_id)
    for doc in docs:
        kind = posting_source.source_kind(doc)
        if kind:
            lock(doc[kind.adapter.relation])
    if payments:
        lock(docs)
        intents = docs.liwan_intent_ids
        moves = docs.move_id | intents.move_line_id.move_id
    else:
        moves = docs
    lock(moves)
    lock(moves.fiscal_position_id)
    lock(moves.line_ids)
    if payments:
        lock(intents)
    lock(docs.liwan_approval_request_id)


def policy(doc):
    key = doc._liwan_posting_kind().policy
    effective = doc.env['liwan.finance.settings']._liwan_effective(doc.company_id)
    row = effective.policy_ids.filtered(lambda item: item.kind == key)
    if not row or row.currency_id != doc.company_id.currency_id:
        raise PostingRefused(doc.env._('The posting policy is unavailable.'), 'invalid')
    return row


def enabled(doc):
    return doc.env['liwan.finance.settings']._liwan_module_enabled('approvals', doc.company_id)


def segregation(doc):
    return policy(doc).segregation if enabled(doc) else 'off'


def _is_root(uid):
    return uid == SUPERUSER_ID


def creators(doc):
    if doc._name == 'account.move':
        if doc.auto_post_origin_id and doc.auto_post_origin_id != doc:
            return set((doc.auto_post_origin_id.create_uid | doc.liwan_recurring_author_id).ids)
        return set((doc.create_uid | doc.liwan_recurring_author_id).ids)
    return set(legs(doc).create_uid.ids)


def unknown_creator(doc):
    if not all(leg.create_uid for leg in legs(doc)):
        return True
    if doc._name != 'account.move':
        return False
    if doc.auto_post_origin_id and doc.auto_post_origin_id != doc:
        return (
            not doc.auto_post_origin_id.create_uid
            or _is_root(doc.auto_post_origin_id.create_uid.id)
            or not doc.liwan_recurring_author_id
            or _is_root(doc.liwan_recurring_author_id.id)
        )
    if not (doc.liwan_recurring_author_id or doc.auto_post_origin_id):
        return False  # not part of a schedule: A1's create_uid rule alone
    return _is_root(doc.create_uid.id) or (bool(doc.liwan_recurring_author_id) and _is_root(doc.liwan_recurring_author_id.id))


def exposure(doc):
    currency = doc.company_id.currency_id
    if doc._name == 'account.payment':
        amount = max(abs(p.amount_company_currency_signed) for p in legs(doc))
    else:
        amount = abs(doc.amount_total_signed)
        if rewrite_date(doc):
            amount = max(amount, _projected_amount(doc))
    if not math.isfinite(amount):
        raise PostingRefused(doc.env._('Confirm the new invoice amount.'), 'approval_stale')
    return currency.round(amount) + 0.0


def check_conversion(doc):
    """CE falls back to 1:1 without a rate. Do not let that silently lower exposure."""
    if (doc.currency_id == doc.company_id.currency_id or not enabled(doc) or policy(doc).approval == 'off'):
        return
    if not doc.env['res.currency.rate'].search([
        ('currency_id', '=', doc.currency_id.id), ('company_id', 'in', (False, doc.company_id.root_id.id)),
        ('rate', '>', 0),
    ], limit=1):
        raise PostingRefused(doc.env._('No exchange rate is available.'), 'missing_exchange_rate', 'currency')


def required(doc):
    if not enabled(doc):
        return False
    row = policy(doc)
    return row.approval == 'always' or (row.approval == 'above_threshold'
                                        and row.currency_id.compare_amounts(exposure(doc), row.threshold) > 0)


def _facts(doc):
    common = [doc.id, doc.company_id.id, doc.date, doc.journal_id.id, doc.currency_id.id, doc.partner_id.id,
              doc._liwan_posting_kind().name, getattr(doc, 'liwan_source_digest', False)]
    if doc._name == 'account.payment':
        cheque = [doc.liwan_is_cheque, None if doc.check_manual_sequencing else doc.check_number,
                  doc.liwan_cheque_number, doc.liwan_cheque_bank_name, doc.liwan_cheque_maturity_date] if doc.liwan_is_cheque else []
        return [*common, doc.amount, doc.payment_type, doc.partner_type, doc.memo, doc.partner_bank_id.id,
                doc.payment_method_line_id.id, doc.destination_account_id.id, doc.outstanding_account_id.id, *cheque,
                doc.paired_internal_transfer_payment_id.id, doc.payment_token_id.id,
                [(i.move_line_id.id, i.amount, i.residual, i.residual_currency, i.currency_id.id, i.fingerprint)
                 for i in doc.liwan_intent_ids],
                doc.should_withhold_tax,
                sorted((w.tax_id.id, w.account_id.id, w.base_amount, w.amount) for w in doc.withholding_line_ids),
                _facts(doc.move_id) if doc.move_id else None]
    lines = [(line.id, line.display_type, line.sequence, line.account_id.id, line.partner_id.id, line.name,
              line.product_id.id, line.product_uom_id.id, line.quantity, line.price_unit, line.discount,
              line.debit, line.credit, line.amount_currency, line.currency_id.id, line.date_maturity,
              sorted(line.tax_ids.ids), line.tax_line_id.id, line.analytic_distribution, line.asset_profile_id.id,
              line.liwan_purchase_nature or False)
             for line in doc.line_ids.sorted('id')]
    live_fpos = expected_fiscal_position(
        doc.env, doc.company_id, doc.partner_id,
        delivery=doc.partner_shipping_id or None, move_type=doc.move_type,
    ) if doc.is_invoice(include_receipts=True) else doc.env['account.fiscal.position']
    fpos_rev = compute_revision(doc.fiscal_position_id) if doc.fiscal_position_id else 0
    live_fpos_rev = compute_revision(live_fpos) if live_fpos else 0
    return [*common, doc.move_type, doc.ref, doc.invoice_date, doc.invoice_date_due, doc.invoice_payment_term_id.id,
            doc.invoice_currency_rate, doc.fiscal_position_id.id, fpos_rev, live_fpos.id, live_fpos_rev,
            doc.partner_bank_id.id, doc.reversed_entry_id.id,
            doc.debit_origin_id.id, doc.narration, doc.amount_total, lines]


def _projected_amount(doc):
    return abs(doc.currency_id._convert(doc.amount_total, doc.company_id.currency_id, doc.company_id, posting_day(doc)))


def validate_rewrite(doc, day):
    if doc.invoice_date != day or doc.date != day:
        raise PostingRefused(doc.env._('The posting day has changed.'), 'approval_stale')
    if not doc.liwan_approval_request_id and required(doc):
        raise PostingRefused(doc.env._('The new amount requires approval.'), 'approval_required')
    if doc.liwan_approval_request_id and doc.company_id.currency_id.compare_amounts(abs(doc.amount_total_signed), _projected_amount(doc)):
        raise PostingRefused(doc.env._('Confirm the new invoice amount.'), 'approval_stale')


def digest(doc):
    data = [_facts(item) for item in legs(doc).sorted('id')]
    if doc._name == 'account.move' and rewrite_date(doc):
        data.append(_projected_amount(doc))
    return hashlib.sha256(json.dumps(data, default=str, sort_keys=True).encode()).hexdigest()


def _mark(doc):
    return doc._name, doc.id, doc.env.uid


def is_posting(doc):
    return bool(doc and _mark(doc) in doc.env.cr.precommit.data.get(_POSTING, ()))


@contextmanager
def posting(docs):
    previous = docs.env.cr.precommit.data.get(_POSTING, set())
    with marked(docs.env, {_POSTING: previous | {_mark(doc) for doc in docs}}):
        yield


def _stamp(doc, **vals):
    with marked(doc.env, {_CONTROL: [_mark(doc)]}):
        doc.write({'liwan_control_revision': doc.liwan_control_revision + 1, **vals})


def _stamp_binding(doc, request):
    """No financial content can travel through a reviewer's metadata-only transition."""
    _stamp(doc.sudo(), liwan_approval_request_id=request.id if request else False)


def bind(doc, request):
    _stamp_binding(doc, request)
    doc.env['liwan.finance.settings']._liwan_policy_chain(doc.company_id)[0]._liwan_touch_approval_fence()


def consume(doc):
    # Keep the approved evidence attached to the posted record. A reset invalidates it.
    doc.env['liwan.finance.audit.event']._liwan_log('approval_consumed', doc, outcome=str(doc.liwan_approval_request_id.id))


def guard_create(model, vals_list):
    # CE delegates statement creation to account.move and forwards inherited defaults.
    if (any(model.env.context.get(f'default_{key}') for key in _FIELDS)
            or any(vals.get('liwan_approval_request_id') or vals.get('liwan_control_revision', 1) != 1 for vals in vals_list)):
        raise AccessError(model.env._('The approval binding cannot be supplied.'))
    posting_source.guard_source_create(model, vals_list)


def guard_edit(docs, vals=None):
    if not docs:
        return
    if vals and docs._name == 'account.move' and docs._liwan_schedule_metadata_write(vals):
        return
    if vals and _FIELDS.intersection(vals):
        if set(vals) <= _FIELDS and all(_mark(doc) in docs.env.cr.precommit.data.get(_CONTROL, ()) for doc in docs):
            return
        raise AccessError(docs.env._('Approval bindings cannot be edited.'))
    drafts = docs.browse()
    for doc in docs:
        if _mark(doc) in docs.env.cr.precommit.data.get(_CONTROL, ()):
            continue
        if is_posting(doc) or (doc._name == 'account.move' and is_posting(doc.origin_payment_id)):
            continue
        posting_source.guard_source_edit(doc, vals)
        if doc.state == 'draft':
            drafts |= doc
        elif vals and vals.get('state') == 'draft' and doc.liwan_approval_request_id:
            # Posted evidence is historical. Reset must not acquire the settings fence after the document.
            _stamp_binding(doc, False)
    if not drafts:
        return
    # Both payment legs precede all backing moves, including during a batch of line edits.
    if drafts._name == 'account.move':
        lock(legs(drafts.origin_payment_id))
    lock(legs(drafts))
    for doc in drafts:
        target = canonical(doc)
        if target.liwan_approval_request_id:
            raise PostingRefused(doc.env._('Withdraw the approval before changing this draft.'), 'approval_frozen')
        # Fence even a child-only edit against a stale submission on the canonical document.
        if target != doc:
            _stamp(target)
        _stamp(doc)


def posting_day(doc):
    zone = 'Asia/Riyadh' if doc.country_code == 'SA' else doc.company_id.partner_id.tz or 'UTC'
    return fields.Date.context_today(doc.with_context(tz=zone))


def rewrite_date(doc):
    return doc.move_type == 'out_invoice' and doc.state == 'draft' and policy(doc).invoice_date_on_post == 'set_at_post'


def post_block(doc):
    """Used before CE and by action projection; never mutate from a GET."""
    doc = canonical(doc)
    if doc._name == 'account.move' and rewrite_date(doc) and is_period_locked(
        posting_day(doc), doc.journal_id, doc._affect_tax_report(), company=doc.company_id,
    ):
        return 'period_locked'
    if not doc._liwan_posting_kind().policy or not enabled(doc):
        return None
    rule = segregation(doc)
    if rule != 'off' and (unknown_creator(doc) or doc.env.uid in creators(doc)):
        return 'segregation_violation'
    request = doc.liwan_approval_request_id
    if not request:
        return 'approval_required' if required(doc) else None
    request = request.with_company(doc.company_id)._liwan_finance_scope(doc)
    if request.state == 'pending':
        return 'approval_required'
    if (request.state != 'done' or request.execution_count != 1 or request.company_id != doc.company_id
            or request.execution_kind != 'finance_' + doc._liwan_posting_kind().policy
            or (request.finance_move_id or request.finance_payment_id) != doc or request.finance_digest != digest(doc)):
        return 'approval_stale'
    approvers = request._liwan_finance_approvers()
    if not approvers:
        return 'approval_stale'
    if rule == 'create_approve_post' and approvers & (creators(doc) | {doc.env.uid}):
        return 'segregation_violation'
    if doc._name == 'account.move' and doc.move_type == 'out_invoice' and doc.company_id._liwan_vat_registered():
        limit = policy(doc).settings_id.approved_invoice_max_age_days
        if not doc.invoice_date or (limit >= 0 and (posting_day(doc) - doc.invoice_date).days > limit):
            return 'approved_invoice_too_old'
    return None


def check_post_right(doc, family):
    """Apply the same live posting grant to booking and undoing a booking.

    A document the gateway settlement generated needs neither the Finance feature nor a grant: a tenant with online payments
    and no Finance still owes its customer the invoice, whoever brings the payment. The entry of a gateway payment is a system
    posting kind and never comes here.
    """
    env = doc.env
    if _is_root(env.uid):
        return
    access = env['liwan.access.service']
    if not (generated_invoice(doc) or generated_credit(doc)):
        env['liwan.entitlement.service'].require('finance.enabled')
        if not access._liwan_has_capability(env.user, f'finance.{family}.post', company=doc.company_id):
            raise AccessError(env._('Posting this document requires its posting permission.'))
    if family == 'invoices' and any(line.asset_profile_id and not line.asset_id for line in doc.invoice_line_ids):
        if not access._liwan_has_capability(env.user, 'finance.assets.manage', company=doc.company_id):
            raise AccessError(env._('Creating an asset requires asset management rights.'))


def check_schedule(move, frequency):
    """Check scheduling authority now; review and segregation apply afresh to every occurrence."""
    kind = move._liwan_posting_kind()
    if not kind.policy and frequency == 'at_date':
        return
    if move.liwan_approval_request_id:
        raise PostingRefused(move.env._('Withdraw the approval before changing this draft.'), 'approval_frozen')
    move._liwan_require_schedulable()
    if frequency != 'at_date':
        move.env['liwan.finance.settings']._liwan_require_module('recurring', move.company_id)
    if not move._liwan_recurring_copy():
        check_post_right(move, kind.family)


def check_post(doc):
    posting_source.guard_source_post(doc)
    kind = doc._liwan_posting_kind()
    if not kind.policy:
        return
    env = doc.env
    check_post_right(doc, kind.family)
    if generated_credit(doc):
        # Payment refund authorization replaces human review only for this new credit.
        # The enclosing move gate still locks it and enforces the period, VAT and EDI checks.
        return
    # A registered kind without a provisioned row is a configuration error, never an exemption.
    policy(doc)
    check_conversion(doc)
    reason = post_block(doc)
    if reason == 'segregation_violation':
        raise LiwanAccessRule(reason, env._('Another authorized user must post this document.'), status=403)
    if reason:
        raise PostingRefused(env._('Check the document approval before posting.'), reason,
                             'invoice_date' if reason == 'approved_invoice_too_old' else 'approval')
