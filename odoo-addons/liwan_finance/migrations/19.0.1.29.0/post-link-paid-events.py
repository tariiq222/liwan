# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json

from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_customers.models.privacy_hooks import is_erased
from odoo.addons.liwan_finance.models.invoice_paid_event import EVENT_TYPE


def migrate(cr, version):
    """Link every stored ``finance.invoice.paid`` event to the customer it is about, so an erase finds it.

    The customer is the party stored on the announcement of the invoice the event names, exactly as the emitter passes it:
    the invoice may name another one by now. An invoice without an announcement (made before they were stored, or deleted
    with the erase of its customer) gives its own commercial party.

    Redacted here is an event whose invoice is gone, one whose customer is already erased, and one without an announcement
    whose reference is not the one its customer has now: it cannot be shown to be about that customer, so it is treated as
    somebody else's. That also redacts the event of a customer whose reference merely changed, which is accepted. An event
    that is linked or redacted is not taken again, so the script is idempotent.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    events = env['liwan.integration.event'].search([
        ('event_type', '=', EVENT_TYPE), ('partner_ids', '=', False), ('redacted_at', '=', False),
    ])
    for event in events:
        data = json.loads(event.body)['data']
        invoice = env['account.move'].browse(data['invoice_id']).exists()
        announcement = env['liwan.finance.paid.announcement'].search([('move_id', 'in', invoice.ids)])
        partner = announcement.commercial_partner_id or invoice.commercial_partner_id
        event.partner_ids = partner
        unproven = not announcement and data['customer_external_ref'] != (partner.ref or None)
        if not partner or is_erased(partner) or unproven:
            event._liwan_redact()
