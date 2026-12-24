# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .crm_lead_intake import TURNSTILE_PROVIDER, TURNSTILE_USE

OWNER = 'liwan_crm'
LEADS_CREATE_SCOPE = 'crm.leads.create'
LEADS_REFERENCE_SCOPE = 'crm.leads.reference.write'
INTAKE_MODEL = 'crm.lead.intake'


class LiwanCrmIntegrationRegistry(models.AbstractModel):
    """What CRM registers in the integrations service: the Turnstile connection and the lead key scopes."""
    _inherit = 'liwan.integration.registry'

    @api.model
    def _liwan_provider_definitions(self):
        # The site key is the account id (it is public and names the widget); the secret key is the only secret.
        return super()._liwan_provider_definitions() + ({
            'code': TURNSTILE_PROVIDER, 'owner': OWNER, 'auth': 'keys',
            'secrets': ('secret_key',), 'generated_secrets': (), 'attributes': (), 'webhook_secrets': (),
            'settings_path': None, 'exclusive': False, 'external_id_pattern': r'[0-9A-Za-z_-]{8,64}',
        },)

    @api.model
    def _liwan_use_definitions(self):
        return super()._liwan_use_definitions() + ({
            'key': TURNSTILE_USE, 'provider': TURNSTILE_PROVIDER, 'owner': OWNER, 'feature_key': 'crm.enabled',
            'scopes': (), 'webhook_path': None,
        },)

    @api.model
    def _liwan_key_scope_definitions(self):
        return super()._liwan_key_scope_definitions() + ({
            'key': LEADS_CREATE_SCOPE, 'owner': OWNER, 'feature': 'crm.enabled',
            'browser_safe': True, 'binding_model': INTAKE_MODEL, 'needs_customer': False,
        }, {
            'key': LEADS_REFERENCE_SCOPE, 'owner': OWNER, 'feature': 'crm.enabled',
            'browser_safe': False, 'binding_model': INTAKE_MODEL, 'needs_customer': False,
        })

    @api.model
    def _liwan_key_binding_options(self, scope_key):
        if scope_key not in (LEADS_CREATE_SCOPE, LEADS_REFERENCE_SCOPE):
            return super()._liwan_key_binding_options(scope_key)
        intakes = self.env[INTAKE_MODEL].search([('company_id', '=', self.env.company.id)])
        return [{'id': intake.id, 'name': intake.name} for intake in intakes]
