# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_customers.models.privacy_hooks import (
    ACTION_ERASE,
    refuse_incomplete,
)

OWNER = 'liwan_integrations_customers'
EVENT_KEY = 'integration_events'
# The copies the receivers of the events already hold: an erase here does not reach them.
RECEIVERS_KEY = 'integration_receivers'


def event_domain(partners):
    return [('partner_ids', 'in', partners.ids)]


class LiwanIntegrationsCustomersPrivacyHooks(models.AbstractModel):
    """What the outbox of the integrations service holds about a customer: the stored bodies of the events about it.

    An erase redacts them in place, whatever their delivery state, with the replacement values their type registered. The
    events stay in the sequence and a pending one is still sent. The export lists them without their bodies, which repeat
    what the applications export themselves.
    """
    _inherit = 'liwan.customers.privacy.hooks'

    @api.model
    def _liwan_subject_coverage(self):
        # The redacted events too: they keep their link to the customer.
        return {**super()._liwan_subject_coverage(), EVENT_KEY: ('liwan.integration.event', event_domain)}

    @api.model
    def _liwan_subject_not_covered(self):
        return [*super()._liwan_subject_not_covered(), RECEIVERS_KEY]

    @api.model
    def _liwan_integration_events(self, partners):
        """The stored events about the parties, as the caller sees them; none without an ACL."""
        events = self.env['liwan.integration.event']
        return events.search(event_domain(partners)) if events.has_access('read') else events

    @api.model
    def _liwan_unredacted_events(self, partners):
        return self._liwan_integration_events(partners).filtered(lambda event: not event.redacted_at)

    @api.model
    def _liwan_subject_export(self, partners):
        return [
            *super()._liwan_subject_export(partners),
            {
                'key': EVENT_KEY, 'title': 'Integration events',
                'header': ['id', 'type', 'date', 'customer_id', 'redacted'],
                'rows': [
                    [event.event_uuid, event.event_type, event.occurred_at, party.id, event.redacted_at or None]
                    for event in self._liwan_integration_events(partners) for party in event.partner_ids & partners
                ],
            },
        ]

    @api.model
    def _liwan_subject_erase_preview(self, partners):
        return [
            *super()._liwan_subject_erase_preview(partners),
            {
                'key': EVENT_KEY, 'owner': OWNER, 'action': ACTION_ERASE,
                'count': len(self._liwan_unredacted_events(partners)),
            },
        ]

    @api.model
    def _liwan_subject_erase(self, partners):
        events = self._liwan_unredacted_events(partners)
        if events and not events.has_access('write'):
            # Before the writes of any other hook: a refusal leaves nothing changed.
            refuse_incomplete([{'key': EVENT_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'}])
        self.env['liwan.integration.event']._liwan_serialize_emitters()
        self.env['liwan.integration.dispatch']._liwan_serialize_deliveries(events)
        counts = super()._liwan_subject_erase(partners)
        # Read again: an event another hook emitted while it erased is redacted as well.
        return {**counts, EVENT_KEY: len(self._liwan_unredacted_events(partners)._liwan_redact())}
