# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

OWNER = 'liwan_crm'
LEADS_CREATE_SCOPE = 'crm.leads.create'
LEADS_REFERENCE_SCOPE = 'crm.leads.reference.write'
INTAKE_MODEL = 'crm.lead.intake'
LEAD_FORM_COMPONENT = 'crm.lead_form'


class LiwanCrmIntegrationRegistry(models.AbstractModel):
    """What CRM registers in the integrations service: the lead key scopes and the lead form of a website."""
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
        return self._liwan_intake_options('server')

    @api.model
    def _liwan_site_component_definitions(self):
        return super()._liwan_site_component_definitions() + ({
            'key': LEAD_FORM_COMPONENT, 'owner': OWNER, 'scopes': (LEADS_CREATE_SCOPE,),
            'manage_capability': 'crm.settings.manage', 'label': 'integrations.sites.component.crm.lead_form.label',
            'fields': ({
                'name': 'crm_form_ids', 'type': 'rows', 'label': 'integrations.sites.component.crm.lead_form.forms', 'required': True,
                'columns': (
                    {'name': 'name', 'type': 'text', 'label': 'integrations.sites.component.crm.lead_form.formName', 'required': True},
                    {'name': 'intake_id', 'type': 'relation', 'label': 'integrations.sites.component.crm.lead_form.intake', 'required': True},
                ),
            },),
        },)

    @api.model
    def _liwan_site_component_options(self, component_key, path):
        if (component_key, path) != (LEAD_FORM_COMPONENT, 'crm_form_ids.intake_id'):
            return super()._liwan_site_component_options(component_key, path)
        return self._liwan_intake_options('web_form')

    @api.model
    def _liwan_intake_options(self, mode):
        """The active intakes of ``mode`` of the current company: a secret key is bound to a server intake, and the form of
        a website leads to a web form."""
        intakes = self.env[INTAKE_MODEL].search([('company_id', '=', self.env.company.id), ('mode', '=', mode)])
        return [{'id': intake.id, 'name': intake.name} for intake in intakes]
