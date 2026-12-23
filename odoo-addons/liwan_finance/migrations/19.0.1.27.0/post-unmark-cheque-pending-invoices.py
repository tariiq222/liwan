# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json

from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_finance.models.invoice_paid_event import EVENT_TYPE


def migrate(cr, version):
    """Unmark the paid customer invoices that still wait for a cheque, so they are announced when the bank collects it.

    ``19.0.1.26.0`` marked every paid invoice as announced, those with a cheque still in hand or in a deposit included.
    An invoice whose event is already in the outbox keeps its mark, so it is not sent twice. Only marked rows are
    changed, so the script is idempotent.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    cheques = env['account.payment'].search([('liwan_is_cheque', '=', True), ('payment_type', '=', 'inbound')])
    uncollected = cheques.move_id._get_reconciled_invoices()._liwan_uncollected_cheques()
    sent = {
        json.loads(event.body)['data']['invoice_id']
        for event in env['liwan.integration.event'].search([('event_type', '=', EVENT_TYPE)])
    }
    waiting = uncollected.move_id._get_reconciled_invoices().filtered(
        lambda move: move.move_type == 'out_invoice' and move.state == 'posted'
        and move.payment_state in ('paid', 'in_payment') and move.liwan_paid_announced_at and move.id not in sent,
    )
    waiting.with_context(skip_invoice_sync=True, skip_is_manually_modified=True).write(
        {'liwan_paid_announced_at': False})
