# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What Subscriptions registers with the integrations service: the three outbound event types and the four key scopes
of the machine routes (the owner of a route registers its scope; the service knows none)."""
from odoo import api, models

FEATURE = 'subscriptions.enabled'
EVENT_CREATED, EVENT_UPDATED, EVENT_ENDED = 'subscription.created', 'subscription.updated', 'subscription.ended'
EVENT_TYPES = (EVENT_CREATED, EVENT_UPDATED, EVENT_ENDED)
# What replaces the personal values of a stored snapshot when its customer is erased: the snapshot contract requires a text
# for the names and the login and allows null elsewhere. The portal address goes too: it carries the customer's token.
SNAPSHOT_PERSONAL = {
    'customer': {'external_ref': None},
    'company_profile': {
        'name': 'Erased', 'legal_name': None, 'tax_number': None, 'commercial_registration': None, 'address': None,
        'phone': None, 'email': None, 'logo_url': None,
    },
    'admin': {'name': 'Erased', 'login': 'erased'},
    'workspace_slug': None,
    'customer_portal_url': None,
}
SCOPE_FOUNDING_EXECUTE = 'subscriptions.founding.execute'
SCOPE_READ, SCOPE_DELIVERY_WRITE, SCOPE_USAGE_WRITE = (
    'subscriptions.read', 'subscriptions.delivery.write', 'subscriptions.usage.write',
)


class LiwanSubscriptionsIntegrationEvent(models.Model):
    _inherit = 'liwan.integration.event'

    @api.model
    def _liwan_check_personal(self, definition, data, partners):
        """A snapshot leaves ``workspace_slug`` out when no address was chosen: then there is nothing of it to declare."""
        if definition['type'] in EVENT_TYPES and 'workspace_slug' not in data:
            personal = {key: value for key, value in definition['personal'].items() if key != 'workspace_slug'}
            definition = {**definition, 'personal': personal}
        return super()._liwan_check_personal(definition, data, partners)


class LiwanSubscriptionsIntegrationRegistry(models.AbstractModel):
    _inherit = 'liwan.integration.registry'

    @api.model
    def _liwan_event_type_definitions(self):
        return (
            *super()._liwan_event_type_definitions(),
            *(
                {'type': event, 'owner': 'liwan_subscriptions', 'feature': FEATURE, 'personal': SNAPSHOT_PERSONAL}
                for event in EVENT_TYPES
            ),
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
                for scope in (SCOPE_READ, SCOPE_DELIVERY_WRITE, SCOPE_USAGE_WRITE, SCOPE_FOUNDING_EXECUTE)
            ),
        )
