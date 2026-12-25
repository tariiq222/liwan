# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import api, models
from odoo.exceptions import ValidationError

from .constants import EVENT_TYPE

EVENT_TYPE_PATTERN = re.compile(EVENT_TYPE)


def _is_text(value):
    return isinstance(value, str) and bool(value)


def _is_template(personal):
    """``personal`` is a nested dict whose leaves are the replacement values: a text or None. A nested dict is never empty."""
    return isinstance(personal, dict) and all(
        _is_text(key) and (value is None or isinstance(value, str) or (bool(value) and _is_template(value)))
        for key, value in personal.items()
    )


class LiwanIntegrationEventRegistry(models.AbstractModel):
    """The event types an application may emit and an endpoint may subscribe to, registered by the owning application.

    The service defines no event type and names no application. A type that no installed addon registers cannot be
    emitted or subscribed to.
    """
    _inherit = 'liwan.integration.registry'

    @api.model
    def _liwan_event_type_definitions(self):
        """Pure descriptors, added by the owning application through ``super()``::

            {
                'type': 'finance.invoice.paid', 'owner': 'liwan_finance', 'feature': 'finance.enabled',
                'personal': {'customer_external_ref': None},
            }

        ``feature`` is the owning application's feature key: while it is closed for the tenant, the application's
        events are not emitted and the type is not offered to an endpoint.

        ``personal`` is required: a nested dict that names every personal value of the event's ``data`` and gives what
        replaces it (a text or None) when the customer it is about is erased. The replaced body must still be valid
        for the type's contract. ``{}`` states that the data carries nothing personal.
        """
        return ()

    @api.model
    def _liwan_event_type_map(self):
        """``{type: definition}`` of the registered event types, each one checked."""
        features = self.env['liwan.feature.registry']._liwan_feature_map()
        types = {}
        for item in self._liwan_event_type_definitions():
            name = item.get('type')
            if not _is_text(name) or not EVENT_TYPE_PATTERN.fullmatch(name) or name in types:
                raise ValidationError(self.env._(
                    'liwan_integrations: an event type is invalid or duplicated: %(type)s', type=name,
                ))
            if not _is_text(item.get('owner')):
                raise ValidationError(self.env._('liwan_integrations: event type %(type)s has no owner', type=name))
            if item.get('feature') not in features:
                raise ValidationError(self.env._(
                    'liwan_integrations: event type %(type)s names an unregistered feature', type=name,
                ))
            if not _is_template(item.get('personal')):
                raise ValidationError(self.env._(
                    'liwan_integrations: event type %(type)s does not declare its personal data', type=name,
                ))
            types[name] = item
        return types

    @api.model
    def _liwan_event_type_open(self, definition):
        """The owning feature of the registered event type ``definition`` is open for the tenant."""
        return self.env['liwan.entitlement.service']._liwan_feature_included(definition['feature'])

    @api.model
    def _liwan_open_event_types(self):
        """The registered event types an endpoint of this tenant may subscribe to, in registration order."""
        return [item for item in self._liwan_event_type_map().values() if self._liwan_event_type_open(item)]
