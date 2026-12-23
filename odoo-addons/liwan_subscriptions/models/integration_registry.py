# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What Subscriptions registers with the integrations service: the three outbound event types and the three key scopes
of the machine routes (the owner of a route registers its scope; the service knows none)."""
from odoo import api, models

FEATURE = 'subscriptions.enabled'
EVENT_CREATED, EVENT_UPDATED, EVENT_ENDED = 'subscription.created', 'subscription.updated', 'subscription.ended'
SCOPE_READ, SCOPE_DELIVERY_WRITE, SCOPE_USAGE_WRITE = (
    'subscriptions.read', 'subscriptions.delivery.write', 'subscriptions.usage.write',
)


class LiwanSubscriptionsIntegrationRegistry(models.AbstractModel):
    _inherit = 'liwan.integration.registry'

    @api.model
    def _liwan_event_type_definitions(self):
        return (
            *super()._liwan_event_type_definitions(),
            *({'type': event, 'owner': 'liwan_subscriptions', 'feature': FEATURE} for event in (
                EVENT_CREATED, EVENT_UPDATED, EVENT_ENDED,
            )),
        )

    @api.model
    def _liwan_key_scope_definitions(self):
        return (
            *super()._liwan_key_scope_definitions(),
            *(
                {
                    'key': scope, 'owner': 'liwan_subscriptions', 'feature': FEATURE, 'browser_safe': False,
                    'binding_model': None, 'needs_customer': False,
                }
                for scope in (SCOPE_READ, SCOPE_DELIVERY_WRITE, SCOPE_USAGE_WRITE)
            ),
        )
