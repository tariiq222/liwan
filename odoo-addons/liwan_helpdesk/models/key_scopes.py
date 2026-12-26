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

    @api.model
    def _liwan_key_customer_allowed(self, key):
        if SCOPE not in key.scopes:
            return super()._liwan_key_customer_allowed(key)
        return bool(self.env['res.partner'].search_count([
            ('id', '=', key.customer_id.id), ('active', '=', True),
            '|', ('company_id', '=', key.company_id.id),
            '&', ('company_id', '=', False), ('liwan_party', '=', True),
        ], limit=1))

    @api.model
    def _liwan_key_customer_options(self, scope_key, query):
        if scope_key != SCOPE:
            return super()._liwan_key_customer_options(scope_key, query)
        domain = [
            ('liwan_party', '=', True), ('active', '=', True),
            ('company_id', 'in', [False, self.env.company.id]),
        ]
        if query:
            domain.append(('name', 'ilike', query))
        customers = self.env['res.partner'].search(domain, limit=50, order='name, id')
        return [{'id': customer.id, 'name': customer.name} for customer in customers]

    @api.model
    def _liwan_key_customer_selected(self, scopes, customer_id):
        if SCOPE not in scopes or not customer_id:
            return super()._liwan_key_customer_selected(scopes, customer_id)
        return bool(self.env['res.partner'].search_count([
            ('id', '=', customer_id), ('active', '=', True),
            '|', ('company_id', '=', self.env.company.id),
            '&', ('company_id', '=', False), ('liwan_party', '=', True),
        ], limit=1))
