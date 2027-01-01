# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

OWNER = 'liwan_crm'
LEADS_CREATE_SCOPE = 'crm.leads.create'
LEADS_REFERENCE_SCOPE = 'crm.leads.reference.write'
INTAKE_MODEL = 'crm.lead.intake'


class LiwanCrmIntegrationRegistry(models.AbstractModel):
    """What CRM registers in the integrations service: the lead key scopes."""
    _inherit = 'liwan.integration.registry'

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
