# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import api, models
from odoo.exceptions import ValidationError

from .constants import SITE_MODEL

# The scope key format of the zod v1 list (`IntegrationKeyScopeSchema`): two to four dotted lowercase parts.
SCOPE_KEY = re.compile(r'^[a-z][a-z_]*(\.[a-z][a-z_]*){1,3}$')


def _is_text(value):
    return isinstance(value, str) and bool(value)


class LiwanIntegrationKeyRegistry(models.AbstractModel):
    """The scopes an integration key may hold, registered by the applications that own their routes.

    The service defines no scope and names no application. A scope that no installed addon registers cannot be
    granted to a key and never authenticates a request.
    """
    _inherit = 'liwan.integration.registry'

    @api.model
    def _liwan_key_scope_definitions(self):
        """Pure descriptors, added by the owning application through ``super()``::

            {'key': 'crm.leads.create', 'owner': 'liwan_crm', 'feature': 'crm.enabled',
             'browser_safe': True, 'binding_model': 'crm.lead.intake', 'needs_customer': False}

        ``feature`` is the owning application's feature key; ``browser_safe`` lets a website component list the scope, which
        is how a publishable key comes to hold it; ``binding_model`` names the model of the one record a secret key holding
        the scope is bound to (None: unbound), and the website model there means that no secret key may hold it;
        ``needs_customer`` makes a secret key holding the scope name the ``res.partner`` its records belong to.
        """
        return ()

    @api.model
    def _liwan_key_binding_options(self, scope_key):
        """``[{'id', 'name'}]`` of the current company's records a key with ``scope_key`` may be bound to.

        The owning application answers for its own scope through ``super()``; the service knows none. A key is created only
        on a record listed here, so a bound scope whose owner offers nothing cannot be granted.
        """
        return []

    @api.model
    def _liwan_key_customer_options(self, scope_key, query):
        """``([{'id', 'name'}], total)`` of the customers a new key with ``scope_key`` may name, matching ``query``.

        The scope owner answers in the ordinary caller environment; it may cap the list, and ``total`` counts every match.
        """
        return [], 0

    @api.model
    def _liwan_key_customer_selected(self, scopes, customer_id):
        """Scope owners check a selected customer in the ordinary caller environment before create constraints."""
        return True

    @api.model
    def _liwan_key_customer_allowed(self, key):
        """Whether the scope owner permits this customer; the default remains company-local."""
        return key.customer_id.company_id == key.company_id

    @api.model
    def _liwan_key_scope_map(self):
        """``{key: definition}`` of the registered scopes, each one checked."""
        features = self.env['liwan.feature.registry']._liwan_feature_map()
        scopes = {}
        for item in self._liwan_key_scope_definitions():
            key = item.get('key')
            if not _is_text(key) or not SCOPE_KEY.match(key) or key in scopes:
                raise ValidationError(self.env._('liwan_integrations: a key scope is invalid or duplicated: %(key)s', key=key))
            if not _is_text(item.get('owner')):
                raise ValidationError(self.env._('liwan_integrations: key scope %(key)s has no owner', key=key))
            if item.get('feature') not in features:
                raise ValidationError(self.env._('liwan_integrations: key scope %(key)s names an unregistered feature', key=key))
            if not all(isinstance(item.get(name), bool) for name in ('browser_safe', 'needs_customer')):
                raise ValidationError(self.env._('liwan_integrations: key scope %(key)s needs boolean flags', key=key))
            binding_model = item.get('binding_model')
            if binding_model is not None and binding_model not in self.env:
                raise ValidationError(self.env._('liwan_integrations: key scope %(key)s names an unknown binding model', key=key))
            # A publishable key is bound to its website and names no customer.
            if item['browser_safe'] and item['needs_customer']:
                raise ValidationError(self.env._('liwan_integrations: browser-safe key scope %(key)s cannot need a customer', key=key))
            if binding_model == SITE_MODEL and not item['browser_safe']:
                raise ValidationError(self.env._(
                    'liwan_integrations: key scope %(key)s is bound to a website but is not browser-safe', key=key,
                ))
            scopes[key] = {**item, 'binding_model': binding_model}
        return scopes

    @api.model
    def _liwan_key_scope_open(self, scope, *, write):
        """The owning feature of the registered ``scope`` (a definition) is open for a read, or a ``write``."""
        service = self.env['liwan.entitlement.service']
        check = service._liwan_feature_write if write else service._liwan_feature_read
        return check(scope['feature'])
