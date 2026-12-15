# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, http
from odoo.http import request

from .finance_invoices import _find_invoice, _lock_context, moves_late_bill
from .idempotency import (
    created_response,
    delivery_id,
    find_invoice_write_source,
    idempotent,
    require_delivery_capability,
)
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_finance.models.posting_gate import (
    accounting_date,
    attempt,
    require_open_period,
)
from odoo.addons.liwan_finance.serializers.credit_note import parse_credit_note
from odoo.addons.liwan_finance.serializers.invoice import dump_invoice_detail
from odoo.addons.liwan_finance.serializers.zatca import is_other_environment_invoice

CREDITABLE_MOVE_TYPES = ('out_invoice', 'in_invoice')


def find_note_source(invoice_id):
    return find_invoice_write_source(lambda: _find_invoice(invoice_id, writable=True), 'finance.invoices.manage')


def guard_note_delivery(body, invoice_id, **_):
    source = _find_invoice(invoice_id, writable=True)
    note = _find_invoice(delivery_id(body), writable=True)
    require_delivery_capability(source.company_id | note.company_id, 'finance.invoices.manage')


def _require_creditable(invoice):
    """Only a posted customer invoice or vendor bill; a draft or cancelled one is not posted."""
    if invoice.move_type not in CREDITABLE_MOVE_TYPES:
        raise ApiError(422, 'invalid_state', 'only a customer invoice or a vendor bill can be credited')
    if invoice.state != 'posted':
        raise ApiError(422, 'not_posted', 'the invoice must be posted')


def require_note_of_current_environment(invoice):
    """422 ``zatca_test_document`` for the invoice of another ZATCA environment: a note of it would be reported to this one."""
    if is_other_environment_invoice(invoice):
        raise ApiError(
            422, 'zatca_test_document',
            'the invoice belongs to another ZATCA environment and was never reported to this one; it has no credit or debit note',
        )


def require_note_currency(invoice):
    """A note repeats its invoice's currency: a foreign one needs the multi-currency section of the invoice's company."""
    request.env['liwan.finance.settings']._liwan_require_currency(invoice.currency_id.name, invoice.company_id)


class FinanceCreditNoteController(http.Controller):

    @http.route(
        '/api/v1/finance/invoices/<int:invoice_id>/credit-note', type='json2', auth='user', methods=['POST'],
        readonly=False,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.invoices.manage')
    @idempotent(guard=guard_note_delivery)
    def create_credit_note(self, invoice_id, **payload):
        """The draft credit note reversing a posted invoice, made by Odoo's public ``account.move.reversal`` wizard.

        Posting the credit note reconciles it with the invoice and lowers its residual. A repeated ``Idempotency-Key``
        answers with the first note instead of creating a second one.
        """
        invoice = find_note_source(invoice_id)
        parsed = parse_credit_note(payload)
        _require_creditable(invoice)
        require_note_of_current_environment(invoice)
        require_note_currency(invoice)

        def create():
            wizard = request.env['account.move.reversal'].create({
                'move_ids': [Command.set(invoice.ids)], 'company_id': invoice.company_id.id,
                'journal_id': invoice.journal_id.id, **parsed,
            })
            credit_note = request.env['account.move'].browse(wizard.refund_moves()['res_id'])
            # The wizard schedules a future-dated reversal to post itself; posting needs its own capability.
            if credit_note.auto_post != 'no':
                credit_note.auto_post = 'no'
            if moves_late:
                credit_note.date = accounting_date(credit_note)
            return credit_note

        lock = {**_lock_context(invoice), 'day': parsed.get('date') or invoice.date}
        moves_late = moves_late_bill(invoice.move_type, invoice.company_id)
        if 'date' in parsed and not moves_late:
            require_open_period(**lock, field='date')
        credit_note = attempt(create, **({} if moves_late else lock))
        # The wizard sets the type, origin, date and ref, and reverses the lines.
        request.env['liwan.finance.audit.event']._liwan_log(
            'invoice_credit_note_created', credit_note,
            fields_written=('move_type', 'reversed_entry_id', 'date', 'ref', 'invoice_line_ids'),
            outcome=credit_note.state,
        )
        return created_response(dump_invoice_detail, credit_note)
