# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from .common import filter_domain, list_page, parse_choice, require_capability
from .finance_invoices import company_invoices_domain
from .finance_partners import company_partners_domain
from .idempotency import (
    created_response,
    delivery_forbidden,
    delivery_id,
    find_invoice_write_source,
    idempotent,
    require_delivery_capability,
)
from .write_support import company_records
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_finance.models.approval_control import lock, lock_policies
from odoo.addons.liwan_finance.models.payment_intent import pin_withholding_outstanding
from odoo.addons.liwan_finance.models.posting_gate import (
    PostingRefused,
    attempt,
    is_period_locked,
    period_locked,
    refusal,
)
from odoo.addons.liwan_finance.models.posting_source import source_managed
from odoo.addons.liwan_finance.models.vendor_withholding import (
    check_advance_payment,
    check_register,
    reallocation_refusal,
)
from odoo.addons.liwan_finance.serializers.parsing import parse_id_list, reject_unknown
from odoo.addons.liwan_finance.serializers.payment import (
    allocated_invoices,
    counterpart_lines,
    dump_payment,
    dump_payments,
    parse_payment_allocation,
    parse_payment_patch,
    parse_payment_register,
    parse_payment_standalone,
    parse_payment_transfer,
)
from odoo.addons.liwan_finance.serializers.withholding import (
    deducted_rows,
    gross_estimate_rows,
)

PAYMENT_JOURNAL_TYPES = ('bank', 'cash', 'credit')
TRANSFER_JOURNAL_TYPES = ('bank', 'cash')
# Cancelled and rejected payments are final; only they can be reset to draft.
REVIVABLE_STATES = ('canceled', 'rejected')


def _company_payments_domain():
    """Companies already pinned by this operation's capability gate."""
    return [('company_id', 'in', request.env.companies.ids)]


def _find_payment(payment_id):
    payment = request.env['account.payment'].search(
        [('id', '=', payment_id), *_company_payments_domain()], limit=1,
    )
    if not payment:
        raise MissingError(request.env._('account.payment %(id)s does not exist', id=payment_id))
    return payment


def _transfer_legs(payment):
    """The legs a transfer operation must cover together, in id order: a transfer's two payments, or the payment alone.

    Half a transfer would leave the other leg posted against the transfer account and that account off zero.
    Odoo acts on the payments it is given only, so the paired leg must be a visible payment of the same
    company that points back; any other pair is refused rather than acted on across companies. Every
    mutation walks the legs in the same order, so two requests on the two legs never lock them crosswise.
    """
    paired = payment.paired_internal_transfer_payment_id
    if not paired:
        return payment
    visible = request.env['account.payment'].search([
        ('id', '=', paired.id), ('company_id', '=', payment.company_id.id), *_company_payments_domain(),
    ])
    if visible.paired_internal_transfer_payment_id != payment:
        raise ApiError(422, 'invalid', 'the paired transfer payment is not available in the same company')
    return (payment | visible).sorted('id')


def _immediate(company):
    company.ensure_one()
    lock_policies(company)
    if request.env['liwan.finance.settings']._liwan_choice('payment_posting_mode', company) == 'draft_then_post':
        return False
    require_delivery_capability(company, 'finance.payments.post')
    return True


def _guard_payment(body, **_):
    payment = _find_payment(delivery_id(body))
    require_delivery_capability(payment.company_id, 'finance.payments.manage')
    if body.get('state') != 'draft':
        require_delivery_capability(payment.company_id, 'finance.payments.post')
    return payment


def _guard_transfer(body, **_):
    outbound = _guard_payment(body.get('outbound'))
    inbound = _guard_payment(body.get('inbound'))
    if inbound not in _transfer_legs(outbound):
        raise delivery_forbidden()


def _find_payment_invoices(invoice_ids):
    return company_records('account.move', invoice_ids, 'invoice_ids', company_invoices_domain())


def _guard_registered_payment(body, **payload):
    payment = _guard_payment(body)
    invoice_ids = parse_id_list(payload.get('invoice_ids'), 'invoice_ids')
    references = body.get('invoices')
    if not invoice_ids or not isinstance(references, list):
        raise delivery_forbidden()
    invoices = _find_payment_invoices([*invoice_ids, *(delivery_id(reference) for reference in references)])
    require_delivery_capability(payment.company_id | invoices.company_id, 'finance.payments.manage')


def _require_payable_invoices(invoices):
    """The posted invoices of one partner, currency and kind: the registration pays them as a single batch.

    A single move type keeps the direction of the money and the sign of every residual the same:
    invoices are never paid together with credit notes or with the other side's documents.
    """
    attempt(invoices._liwan_require_open_journal)
    if invoices.filtered(lambda invoice: invoice.state != 'posted'):
        raise ApiError(422, 'not_posted', 'only posted invoices can be paid', field='invoice_ids')
    if len(invoices.commercial_partner_id) != 1 or len(invoices.currency_id) != 1:
        raise ApiError(422, 'invalid', 'invoices paid together must share one partner and one currency', field='invoice_ids')
    if len(set(invoices.mapped('move_type'))) != 1:
        raise ApiError(422, 'invalid', 'invoices paid together must all have the same document type', field='invoice_ids')


def _created_payments(action):
    """The payments the registration wizard opened: one ``res_id`` or a ``domain`` of ids."""
    payments = request.env['account.payment']
    if 'res_id' in action:
        return payments.browse(action['res_id'])
    return payments.search(action['domain'])


def _wizard_values(parsed, invoices):
    # Registration mutates existing invoices. The chosen journal must be
    # natively compatible with every owner; a sibling's journal cannot serve
    # another branch merely because both are visible in the request.
    journal_domain = [('type', 'in', PAYMENT_JOURNAL_TYPES)]
    for company in invoices.company_id:
        journal_domain += request.env['account.journal']._check_company_domain(company)
    journal = company_records('account.journal', [parsed['journal_id']], 'journal_id', journal_domain)
    if journal.currency_id and journal.currency_id != invoices.currency_id:
        raise ApiError(
            422, 'journal_currency_mismatch', 'the journal currency differs from the invoices currency', field='journal_id',
        )
    values = {
        'journal_id': journal.id,
        'payment_date': parsed['payment_date'],
        'amount': parsed['amount'],
        'group_payment': True,
    }
    if 'payment_method_line_id' in parsed:
        values['payment_method_line_id'] = company_records(
            'account.payment.method.line', [parsed['payment_method_line_id']], 'payment_method_line_id',
            [('journal_id', '=', journal.id)],
        ).id
    if 'memo' in parsed:
        values['communication'] = parsed['memo']
    # Odoo does not refuse a payment in a closed period: it silently moves the payment date.
    for company in invoices.company_id:
        if is_period_locked(parsed['payment_date'], journal, company=company):
            raise period_locked(field='payment_date')
    residual = sum(invoices.mapped('amount_residual'))
    if invoices.currency_id.compare_amounts(parsed['amount'], residual) > 0:
        raise ApiError(422, 'amount_exceeds_residual', 'amount is greater than the open balance', field='amount')
    return values, journal


def _register_wizard(invoices, values):
    wizard = request.env['account.payment.register'].with_company(invoices.company_id).with_context(
        active_model='account.move', active_ids=invoices.ids,
    ).create(values)
    pin_withholding_outstanding(wizard)
    return wizard


def _checked_register_wizard(invoices, values):
    """The register wizard of ``invoices`` once withholding allows the registration (``check_register``), for a payment
    or a cheque registered against them. Two registrations of one bill do not interleave: the second answers 409
    conflict instead of computing its withholding from a residual the first is about to change."""
    lock(invoices)
    wizard = _register_wizard(invoices, values)
    check_register(wizard, invoices)
    return wizard


def _create_unbilled_payment(values):
    """A payment or cheque that names no bill, kept only once ``check_advance_payment`` lets it through (an advance to a
    non-resident vendor under ``enforce`` is refused); posting checks it again. A refusal undoes the draft with its
    savepoint, so nothing stays created."""
    with request.env.cr.savepoint():
        payment = request.env['account.payment'].create(values)
        check_advance_payment(payment)
    return payment


def _refuse_withholding_reallocation(payment):
    """422 ``withholding_payment_reallocation`` for a payment carrying withholding: it is cancelled and registered
    again, never set against or taken off other documents."""
    if payment.withholding_line_ids:
        raise refusal(reallocation_refusal(request.env))


class _PreviewRollback(Exception):
    """Undo everything the withholding preview's register wizard wrote."""


def _withholding_blockers(wizard, invoices):
    """The withholding refusal a registration of ``invoices`` through ``wizard`` would meet, without raising: its code
    and its details (``vendor_withholding.refusal_details``), so the screen names the bills, lines or setup concerned."""
    try:
        check_register(wizard, invoices)
    except PostingRefused as error:
        return [{'code': error.code, 'details': error.details}]
    return []


def _payment_journal(journal_id, company=None):
    # Standalone creation stays current-company-only. Existing payments use
    # their owner and stock ancestor compatibility, within native visibility.
    domain = (request.env['account.journal']._check_company_domain(company)
              if company is not None else [('company_id', '=', request.env.company.id)])
    return company_records(
        'account.journal', [journal_id], 'journal_id',
        [*domain, ('type', 'in', PAYMENT_JOURNAL_TYPES)],
    )


def _method_line(method_line_id, journal):
    return company_records(
        'account.payment.method.line', [method_line_id], 'payment_method_line_id', [('journal_id', '=', journal.id)],
    ).id


def _payment_values(parsed, journal, company):
    """The ``account.payment`` values of the keys present in ``parsed``; the journal is already resolved."""
    values = {}
    for key, field in (('amount', 'amount'), ('payment_date', 'date'), ('memo', 'memo'), ('payment_type', 'payment_type')):
        if key in parsed:
            values[field] = parsed[key]
    if 'journal_id' in parsed:
        values['journal_id'] = journal.id
    if 'payment_method_line_id' in parsed:
        values['payment_method_line_id'] = _method_line(parsed['payment_method_line_id'], journal)
    if 'payment_date' in parsed and is_period_locked(parsed['payment_date'], journal, company=company):
        # Odoo does not refuse a payment in a closed period: it silently moves the payment date.
        raise period_locked(field='payment_date')
    return values


def _transfer_journal(journal_id, field, company):
    return company_records(
        'account.journal', [journal_id], field,
        [*request.env['account.journal']._check_company_domain(company), ('type', 'in', TRANSFER_JOURNAL_TYPES)],
    )


def _transfer_leg(payment_type, journal, transfer_account, parsed):
    """One draft against the company's transfer account; the pair posts as a unit."""
    return request.env['account.payment'].create({
        'payment_type': payment_type,
        'journal_id': journal.id,
        'amount': parsed['amount'],
        'date': parsed['payment_date'],
        'memo': parsed.get('memo') or False,
        'destination_account_id': transfer_account.id,
    })


def _open_counterpart(payment):
    """The unreconciled receivable or payable items of a posted payment: what can be set against documents."""
    attempt(lambda: payment._liwan_guard_cheque_action('allocate'))
    if payment.state not in ('in_process', 'paid'):
        raise ApiError(422, 'invalid_state', 'only a posted payment can be allocated')
    lines = counterpart_lines(payment).filtered(lambda line: not line.reconciled)
    if not lines:
        raise ApiError(422, 'nothing_to_allocate', 'the payment has no unallocated balance')
    return lines


def _lines_to_settle(payment_lines, documents, field):
    """The open items of ``documents`` on the account of ``payment_lines`` (same partner and currency), or 422 on ``field``."""
    account = payment_lines.account_id
    if len(account) != 1 or len(documents.commercial_partner_id) != 1 or documents.commercial_partner_id != payment_lines.partner_id.commercial_partner_id:
        raise ApiError(422, 'invalid', 'the payment and the documents must belong to the same partner', field=field)
    if documents.currency_id != payment_lines.currency_id:
        raise ApiError(422, 'invalid', 'the payment and the documents must share one currency', field=field)
    lines = documents.line_ids.filtered(lambda line: line.account_id == account and not line.reconciled)
    if not lines:
        raise ApiError(422, 'invalid', 'the documents have nothing open on the payment account', field=field)
    return lines


class FinancePaymentController(http.Controller):

    @http.route('/api/v1/finance/payments', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def list_payments(self, **_):
        require_capability('finance.payments.read')
        args = request.httprequest.args
        fields = request.env['account.payment']._fields
        domain = [*_company_payments_domain(), *filter_domain(args, 'date')]
        for field in ('payment_type', 'state'):
            value = parse_choice(args.get(field), fields[field].get_values(request.env), field)
            if value:
                domain.append((field, '=', value))
        query = (args.get('q') or '').strip()
        if query:
            domain += ['|', '|', ('name', 'ilike', query), ('memo', 'ilike', query), ('partner_id.name', 'ilike', query)]
        return list_page('account.payment', domain, dump_payments)

    @http.route('/api/v1/finance/payments/<int:payment_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def payment_detail(self, payment_id, **_):
        require_capability('finance.payments.read')
        return dump_payment(_find_payment(payment_id))

    @http.route('/api/v1/finance/payments', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.payments.manage')
    @idempotent(guard=_guard_registered_payment)
    def register_payment(self, **payload):
        parsed = parse_payment_register(payload)
        invoices = find_invoice_write_source(
            lambda: _find_payment_invoices(parsed['invoice_ids']), 'finance.payments.manage',
        )
        _require_payable_invoices(invoices)
        if len(invoices.company_id) != 1:
            raise ApiError(422, 'invalid', 'use a single company per payment', field='invoice_ids')
        immediate = _immediate(invoices.company_id)
        values, journal = _wizard_values(parsed, invoices)

        def register():
            wizard = _checked_register_wizard(invoices, values)
            if immediate:
                return _created_payments(wizard.action_create_payments())
            payment = wizard.env['liwan.finance.payment.intent']._liwan_prepare(wizard, invoices)
            return payment.with_env(request.env)  # the wizard's company would close a parent journal to who reads it

        payments = attempt(
            register, day=parsed['payment_date'], journal=journal,
            company=invoices.company_id,
        )
        if len(payments) != 1:
            raise ApiError(422, 'invalid', 'these invoices cannot be paid with a single payment', field='invoice_ids')
        request.env['liwan.finance.audit.event']._liwan_log('payment_created', payments, outcome=payments.state)
        return created_response(dump_payment, payments)

    @http.route('/api/v1/finance/payments/<int:payment_id>/cancel', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def cancel_payment(self, payment_id, **_):
        require_capability('finance.payments.manage')
        payment = _find_payment(payment_id)
        return self._cancel_payment(payment)

    def _cancel_payment(self, payment, dump=dump_payment):
        attempt(lambda: payment._liwan_guard_cheque_action('cancel'))
        legs = _transfer_legs(payment)
        for leg in legs:
            if leg.state in ('paid', 'in_process'):
                require_delivery_capability(leg.company_id, 'finance.payments.post')
            if leg.state in REVIVABLE_STATES:
                raise ApiError(422, 'invalid_state', f'the payment is already {leg.state}')
        attempt(allocated_invoices(payment)._liwan_require_open_journal)
        attempt(lambda: legs._liwan_change_legs('action_cancel'), day=payment.date, journal=payment.journal_id, company=payment.company_id)
        for leg in legs:
            request.env['liwan.finance.audit.event']._liwan_log(
                'payment_cancelled', leg, fields_written=('state',), outcome=leg.state,
            )
        return dump(payment)

    @http.route('/api/v1/finance/payments/<int:payment_id>/reset-to-draft', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def reset_payment_to_draft(self, payment_id, **_):
        require_capability('finance.payments.manage')
        payment = _find_payment(payment_id)
        return self._reset_payment(payment)

    def _reset_payment(self, payment, dump=dump_payment):
        attempt(lambda: payment._liwan_guard_cheque_action('reset_to_draft'))
        legs = _transfer_legs(payment)
        for leg in legs:
            if leg.move_id:
                require_delivery_capability(leg.company_id, 'finance.payments.post')
            if leg.state not in REVIVABLE_STATES:
                raise ApiError(422, 'invalid_state', 'only a cancelled or rejected payment can be reset to draft')
            if is_period_locked(leg.date, leg.journal_id, company=leg.company_id):
                raise period_locked(field='date')
        attempt(lambda: legs._liwan_change_legs('action_draft'), day=payment.date, journal=payment.journal_id, company=payment.company_id)
        for leg in legs:
            request.env['liwan.finance.audit.event']._liwan_log(
                'payment_reset_to_draft', leg, fields_written=('state',), outcome=leg.state,
            )
        return dump(payment)

    @http.route('/api/v1/finance/payments/standalone', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.payments.manage')
    @idempotent(guard=_guard_payment)
    def create_standalone_payment(self, **payload):
        """A receipt or payment voucher that names no invoice: an advance, or money kept to be allocated later."""
        parsed = parse_payment_standalone(payload)
        immediate = _immediate(request.env.company)
        partner = company_records('res.partner', [parsed['partner_id']], 'partner_id', company_partners_domain(request.env.company))
        journal = _payment_journal(parsed['journal_id'])
        values = _payment_values(parsed, journal, request.env.company)
        # The partner is a customer for a receipt and a vendor for a payment unless the body says otherwise (a refund of a
        # customer advance is an outbound payment to a customer).
        values['partner_type'] = parsed.get('partner_type') or ('customer' if parsed['payment_type'] == 'inbound' else 'supplier')
        values['partner_id'] = partner.id

        def create():
            payment = _create_unbilled_payment(values)
            if immediate:
                payment.action_post()
            return payment

        payment = attempt(create, day=parsed['payment_date'], journal=journal, company=request.env.company)
        request.env['liwan.finance.audit.event']._liwan_log('payment_created', payment, outcome=payment.state)
        return request.make_json_response(dump_payment(payment), status=201)

    @http.route('/api/v1/finance/payments/transfer', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.payments.manage')
    @idempotent(guard=_guard_transfer)
    def create_transfer(self, **payload):
        """Moves money between two bank or cash journals through the company's transfer account.

        Both legs are paired before posting; their transfer-account items reconcile only at post.
        """
        parsed = parse_payment_transfer(payload)
        company = request.env.company
        immediate = _immediate(company)
        source = _transfer_journal(parsed['from_journal_id'], 'from_journal_id', company)
        target = _transfer_journal(parsed['to_journal_id'], 'to_journal_id', company)
        for journal in (source, target):
            # Odoo does not refuse a posting in a closed period: it silently moves the date.
            if is_period_locked(parsed['payment_date'], journal, company=company):
                raise period_locked(field='payment_date')
        if (source.currency_id or company.currency_id) != (target.currency_id or company.currency_id):
            raise ApiError(422, 'journal_currency_mismatch', 'both journals must use the same currency', field='to_journal_id')
        transfer_account = company.transfer_account_id
        if not transfer_account:
            raise ApiError(422, 'transfer_account_missing', 'the company has no transfer account: choose one in the finance setup')

        def create():
            outbound = _transfer_leg('outbound', source, transfer_account, parsed)
            inbound = _transfer_leg('inbound', target, transfer_account, parsed)
            outbound._liwan_pair(inbound)
            if immediate:
                (outbound | inbound).action_post()
            return outbound, inbound

        outbound, inbound = attempt(create, day=parsed['payment_date'], journal=source, company=company)
        for payment in (outbound, inbound):
            request.env['liwan.finance.audit.event']._liwan_log('transfer_created', payment, outcome=payment.state)
        return request.make_json_response({'outbound': dump_payment(outbound), 'inbound': dump_payment(inbound)}, status=201)

    @http.route('/api/v1/finance/payments/<int:payment_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def patch_payment(self, payment_id, **payload):
        """Correct a draft payment (for example one reset to draft) before it is posted again."""
        require_capability('finance.payments.manage')
        payment = _find_payment(payment_id)
        if payment.liwan_is_cheque:
            payment._liwan_require_cheques()
        if payment.state != 'draft':
            raise ApiError(422, 'not_draft', 'only a draft payment can be edited')
        if payment.paired_internal_transfer_payment_id:
            raise ApiError(
                422, 'transfer_leg',
                request.env._('A transfer leg cannot be edited: cancel the transfer and create it again.'),
            )
        parsed = parse_payment_patch(payload)
        journal = _payment_journal(parsed['journal_id'], payment.company_id) if 'journal_id' in parsed else payment.journal_id
        values = _payment_values(parsed, journal, payment.company_id)
        attempt(lambda: payment.write(values), day=values.get('date', payment.date), journal=journal, company=payment.company_id)
        request.env['liwan.finance.audit.event']._liwan_log('payment_changed', payment, fields_written=values)
        return dump_payment(payment)

    @http.route('/api/v1/finance/payments/<int:payment_id>/post', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def post_payment(self, payment_id, **payload):
        require_capability('finance.payments.post')
        payment = _find_payment(payment_id)
        reject_unknown(payload, set())
        return self._post_payment(payment)

    def _post_payment(self, payment, dump=dump_payment):
        if payment.liwan_is_cheque:
            payment._liwan_require_cheques()
        legs = _transfer_legs(payment)
        for leg in legs:
            if leg.state != 'draft':
                raise ApiError(422, 'not_draft', 'only a draft payment can be posted')
            if is_period_locked(leg.date, leg.journal_id, company=leg.company_id):
                raise period_locked(field='date')

        attempt(payment.liwan_intent_ids.move_line_id.move_id._liwan_require_open_journal)
        attempt(legs.with_company(payment.company_id).action_post, day=payment.date, journal=payment.journal_id, company=payment.company_id)
        for leg in legs:
            request.env['liwan.finance.audit.event']._liwan_log('payment_posted', leg, outcome=leg.state)
        return dump(payment)

    @http.route('/api/v1/finance/payments/<int:payment_id>/allocate', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def allocate_payment(self, payment_id, **payload):
        """Set a posted payment's unallocated balance against posted invoices or against other payments (a refund)."""
        require_capability('finance.payments.manage')
        payment = _find_payment(payment_id)
        parsed = parse_payment_allocation(payload)
        if payment.liwan_is_cheque:
            lock_policies(payment.company_id)
        if source_managed(payment):
            raise ApiError(422, 'invalid_state', 'a source owns this payment')
        # Its withholding was computed from the bills it was registered against; another settlement needs its own.
        _refuse_withholding_reallocation(payment)
        own = _open_counterpart(payment)
        if 'invoice_ids' in parsed:
            invoices = _find_payment_invoices(parsed['invoice_ids'])
            _require_payable_invoices(invoices)
            targets = _lines_to_settle(own, invoices, 'invoice_ids')
        else:
            others = company_records('account.payment', parsed['payment_ids'], 'payment_ids', _company_payments_domain())
            if payment in others:
                raise ApiError(422, 'invalid', 'a payment cannot be allocated to itself', field='payment_ids')
            open_lines = request.env['account.move.line']
            for other in others:
                if source_managed(other):
                    raise ApiError(422, 'invalid_state', 'a source owns this payment')
                open_lines |= _open_counterpart(other)
            targets = _lines_to_settle(own, open_lines.move_id, 'payment_ids') & open_lines
        attempt((own | targets).reconcile, day=payment.date, journal=payment.journal_id, company=(own | targets).company_id)
        request.env['liwan.finance.audit.event']._liwan_log('payment_allocated', payment)
        return dump_payment(payment)

    @http.route('/api/v1/finance/payments/<int:payment_id>/unallocate', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def unallocate_payment(self, payment_id, **_):
        """Undo what the payment was set against, so its whole amount is open again."""
        require_capability('finance.payments.manage')
        payment = _find_payment(payment_id)
        if payment.liwan_is_cheque:
            lock_policies(payment.company_id)
        attempt(lambda: payment._liwan_guard_cheque_action('unallocate'))
        if source_managed(payment):
            raise ApiError(422, 'invalid', 'a source owns this payment')
        if payment.state not in ('in_process', 'paid'):
            raise ApiError(422, 'invalid_state', 'only a posted payment can be unallocated')
        # Undone, its withholding would stand against nothing until someone cancels it: it is cancelled instead.
        _refuse_withholding_reallocation(payment)
        reconciled = counterpart_lines(payment).filtered('matched_debit_ids') | counterpart_lines(payment).filtered('matched_credit_ids')
        if not reconciled:
            raise ApiError(422, 'invalid_state', 'the payment is not allocated')
        attempt(allocated_invoices(payment)._liwan_require_open_journal)
        attempt(reconciled.remove_move_reconcile, day=payment.date, journal=payment.journal_id, company=payment.company_id)
        request.env['liwan.finance.audit.event']._liwan_log('payment_unallocated', payment)
        return dump_payment(payment)

    @http.route('/api/v1/finance/payments/withholding-preview', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability('finance.payments.manage')
    def preview_payment_withholding(self, **payload):
        """What registering ``payload`` (the registration body) would withhold, persisting nothing.

        The stock register wizard computes the deducted lines from the bills inside a savepoint that is rolled back, so no
        payment, sequence or account change remains; ``blockers`` are the refusal codes the registration would meet."""
        parsed = parse_payment_register(payload)
        invoices = _find_payment_invoices(parsed['invoice_ids'])
        _require_payable_invoices(invoices)
        if len(invoices.company_id) != 1:
            raise ApiError(422, 'invalid', 'use a single company per payment', field='invoice_ids')
        values, _journal = _wizard_values(parsed, invoices)
        currency = invoices.currency_id
        preview = {}

        def compute():
            wizard = _register_wizard(invoices, values)
            rows = deducted_rows(wizard.withholding_line_ids, currency, 'estimated')
            residual = sum(invoices.mapped('amount_residual')) or 1.0
            allocations = [(invoice, parsed['amount'] * invoice.amount_residual / residual) for invoice in invoices]
            rows += gross_estimate_rows(allocations, currency)
            deducted = sum(row['amount'] for row in rows if row['kind'] == 'D')
            preview.update({
                'amount': parsed['amount'],
                'net_amount': currency.round(parsed['amount'] - deducted) + 0.0,
                'currency': currency.name,
                'withholding_lines': rows,
                'blockers': _withholding_blockers(wizard, invoices),
            })
            raise _PreviewRollback

        try:
            with request.env.cr.savepoint():
                compute()
        except _PreviewRollback:
            pass
        return preview
