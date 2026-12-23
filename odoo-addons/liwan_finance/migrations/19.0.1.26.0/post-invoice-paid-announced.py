# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_finance.models.account_payment_cheque import (
    LIVE_PAYMENT_STATES,
    OPEN_INCOMING_CHEQUES,
)


def migrate(cr, version):
    """Mark every customer invoice that is already paid as announced, so the history is never sent as events.

    ``finance.invoice.paid`` is emitted when an invoice becomes paid from now on. An invoice settled by a cheque that is
    still in hand or in a deposit becomes paid when the bank collects it, so it is left unmarked and is announced then.
    Only rows without a mark are set, so the script is idempotent.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    cheques = env['account.payment'].search([
        ('liwan_is_cheque', '=', True), ('payment_type', '=', 'inbound'), ('state', 'in', LIVE_PAYMENT_STATES),
        ('liwan_cheque_bounced_move_id', '=', False),
    ]).filtered(lambda cheque: cheque._liwan_cheque_status() in OPEN_INCOMING_CHEQUES)
    awaiting = cheques.move_id._get_reconciled_invoices()
    cr.execute(
        "UPDATE account_move SET liwan_paid_announced_at = (now() AT TIME ZONE 'UTC') "
        "WHERE move_type = 'out_invoice' AND state = 'posted' AND payment_state IN ('paid', 'in_payment') "
        "AND liwan_paid_announced_at IS NULL AND NOT (id = ANY(%s))",
        (awaiting.ids,),
    )
