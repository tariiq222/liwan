# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The integration key scope of the Support Desk: a product opens tickets of one customer through one intake."""
from odoo import api, models

SCOPE = 'helpdesk.tickets.create'


class LiwanHelpdeskKeyScopes(models.AbstractModel):
    _inherit = 'liwan.integration.registry'

    @api.model
    def _liwan_key_scope_definitions(self):
        return super()._liwan_key_scope_definitions() + ({
            'key': SCOPE, 'owner': 'liwan_helpdesk', 'feature': 'helpdesk.enabled',
            'browser_safe': False, 'binding_model': 'liwan.helpdesk.intake', 'needs_customer': True,
        },)

    @api.model
    def _liwan_key_binding_options(self, scope_key):
        if scope_key != SCOPE:
            return super()._liwan_key_binding_options(scope_key)
        intakes = self.env['liwan.helpdesk.intake'].search([('company_id', '=', self.env.company.id)])
        return [{'id': intake.id, 'name': intake.name} for intake in intakes]
