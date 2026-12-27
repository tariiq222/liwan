# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json

from odoo import SUPERUSER_ID, api, fields

from odoo.addons.liwan_finance.models.invoice_paid_event import EVENT_TYPE
from odoo.addons.liwan_integrations_sa.models.constants import DELIVERY_RETENTION


def migrate(cr, version):
    """Unmark the customer invoices whose payment is still to come, so they are announced when they are really paid.

    ``19.0.1.26.0`` marked every paid invoice as announced, those with a cheque still in hand or in a deposit included,
    and its code did the same when a cheque was recorded. A paid invoice that still waits for the bank to collect a
    cheque therefore carries its mark too early. An invoice that is not paid, or only in part, keeps its mark: the gap
    accepted is that one marked early whose cheque bounced before this upgrade does not have its later payment announced.

    A mark is removed only when it is certain that nothing was sent: no event of the invoice is in the outbox, and the
    mark is younger than ``DELIVERY_RETENTION``. The outbox forgets older events, so an older mark stays: a missed event
    is preferred to a second one. Only marked rows are changed, so the script is idempotent.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    cheques = env['account.payment'].search([('liwan_is_cheque', '=', True), ('payment_type', '=', 'inbound')])
    uncollected = cheques.move_id._get_reconciled_invoices()._liwan_uncollected_cheques()
    waiting = uncollected.move_id._get_reconciled_invoices()
    sent = [
        json.loads(event.body)['data']['invoice_id']
        for event in env['liwan.integration.event'].search([('event_type', '=', EVENT_TYPE)])
    ]
    early = env['account.move'].search([
        ('move_type', '=', 'out_invoice'), ('state', '=', 'posted'),
        ('liwan_paid_announced_at', '>', fields.Datetime.now() - DELIVERY_RETENTION), ('id', 'not in', sent),
        ('payment_state', 'in', ('paid', 'in_payment')), ('id', 'in', waiting.ids),
    ])
    early.with_context(skip_invoice_sync=True, skip_is_manually_modified=True).write({'liwan_paid_announced_at': False})
