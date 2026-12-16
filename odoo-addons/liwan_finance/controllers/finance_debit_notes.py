# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, http
from odoo.http import request

from .finance_credit_notes import (
    find_note_source,
    guard_note_delivery,
    require_note_currency,
    require_note_of_current_environment,
)
from .finance_invoices import _lock_context, moves_late_bill
from .idempotency import created_response, idempotent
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
from odoo.addons.liwan_finance.serializers.debit_note import parse_debit_note
from odoo.addons.liwan_finance.serializers.invoice import dump_invoice_detail

DEBITABLE_MOVE_TYPES = ('out_invoice', 'in_invoice')


def _require_debitable(invoice):
    """Only a posted customer invoice or vendor bill that is not itself a debit note."""
    if invoice.move_type not in DEBITABLE_MOVE_TYPES:
        raise ApiError(422, 'invalid_state', 'only a customer invoice or a vendor bill can be debited')
    if invoice.state != 'posted':
        raise ApiError(422, 'not_posted', 'the invoice must be posted')
    if invoice.debit_origin_id:
        raise ApiError(422, 'invalid_state', 'a debit note cannot be debited again')


class FinanceDebitNoteController(http.Controller):

    @http.route(
        '/api/v1/finance/invoices/<int:invoice_id>/debit-note', type='json2', auth='user', methods=['POST'],
        readonly=False,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.invoices.manage')
    @idempotent(guard=guard_note_delivery)
    def create_debit_note(self, invoice_id, **payload):
        """The draft debit note of a posted invoice, made by Odoo's public ``account.debit.note`` wizard.

        A repeated ``Idempotency-Key`` answers with the first note instead of creating a second one.
        """
        invoice = find_note_source(invoice_id)
        parsed = parse_debit_note(payload)
        _require_debitable(invoice)
        require_note_of_current_environment(invoice)
        require_note_currency(invoice)

        def create():
            wizard = request.env['account.debit.note'].create({
                'move_ids': [Command.set(invoice.ids)], 'copy_lines': parsed['copy_lines'],
                **{key: parsed[key] for key in ('date', 'reason') if key in parsed},
            })
            debit_note = request.env['account.move'].browse(wizard.create_debit()['res_id'])
            if moves_late:
                debit_note.date = accounting_date(debit_note)
            return debit_note

        lock = {
            **_lock_context(invoice), 'day': parsed.get('date') or invoice.date,
            'has_tax': parsed['copy_lines'] and bool(invoice.invoice_line_ids.tax_ids),
        }
        moves_late = moves_late_bill(invoice.move_type, invoice.company_id)
        if 'date' in parsed and not moves_late:
            require_open_period(**lock, field='date')
        debit_note = attempt(create, **({} if moves_late else lock))
        # The wizard always sets the type, origin, date and ref; it copies the lines only when asked.
        written = ('move_type', 'debit_origin_id', 'date', 'ref')
        if parsed['copy_lines']:
            written += ('invoice_line_ids',)
        request.env['liwan.finance.audit.event']._liwan_log(
            'invoice_debit_note_created', debit_note, fields_written=written, outcome=debit_note.state,
        )
        return created_response(dump_invoice_detail, debit_note)
