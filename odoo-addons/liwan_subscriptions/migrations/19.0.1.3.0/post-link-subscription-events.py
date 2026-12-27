# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json

from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_customers.models.privacy_hooks import is_erased
from odoo.addons.liwan_subscriptions.models.integration_registry import EVENT_TYPES


def migrate(cr, version):
    """Link every stored subscription event to the customer its snapshot names, so an erase finds it.

    An event whose customer is gone can no longer be linked, and one whose customer is already erased still holds the
    values from before the erase: both are redacted here. An event that is linked or redacted is not taken again, so the
    script is idempotent.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    events = env['liwan.integration.event'].search([
        ('event_type', 'in', EVENT_TYPES), ('partner_ids', '=', False), ('redacted_at', '=', False),
    ])
    for event in events:
        partner = env['res.partner'].browse(json.loads(event.body)['data']['customer']['id']).exists()
        event.partner_ids = partner
        if not partner or is_erased(partner):
            event._liwan_redact()
