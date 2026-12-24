# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json

from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_customers.models.privacy_hooks import is_erased
from odoo.addons.liwan_finance.models.invoice_paid_event import EVENT_TYPE


def migrate(cr, version):
    """Link every stored ``finance.invoice.paid`` event to the customer it is about, so an erase finds it.

    The customer is the commercial party of the invoice the event names, exactly as the emitter passes it. An event whose
    invoice is gone can no longer be linked, and one whose customer is already erased should not hold its reference any
    more: both are redacted here. An event that is linked or redacted is not taken again, so the script is idempotent.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    events = env['liwan.integration.event'].search([
        ('event_type', '=', EVENT_TYPE), ('partner_ids', '=', False), ('redacted_at', '=', False),
    ])
    for event in events:
        partner = env['account.move'].browse(json.loads(event.body)['data']['invoice_id']).exists().commercial_partner_id
        event.partner_ids = partner
        if not partner or is_erased(partner):
            event._liwan_redact()
