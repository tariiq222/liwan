# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The integration key scope of the Support Desk: a product opens tickets of one customer through one intake."""
from odoo import api, models
from odoo.fields import Domain

SCOPE = 'helpdesk.tickets.create'
CUSTOMER_OPTIONS_LIMIT = 50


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
    def _liwan_key_customer_domain(self, company):
        """The customers a key of ``company`` may be bound to: its active registered customers and the shared ones.

        ``rule_res_partner_helpdesk_key_binding`` states the same set for the machine identity.
        """
        return Domain([
            ('liwan_party', '=', True), ('active', '=', True), ('company_id', 'in', [False, company.id]),
        ])

    @api.model
    def _liwan_key_customer_allowed(self, key):
        if SCOPE not in key.scopes:
            return super()._liwan_key_customer_allowed(key)
        domain = Domain('id', '=', key.customer_id.id) & self._liwan_key_customer_domain(key.company_id)
        return bool(self.env['res.partner'].search_count(domain, limit=1))

    @api.model
    def _liwan_key_customer_options(self, scope_key, query):
        if scope_key != SCOPE:
            return super()._liwan_key_customer_options(scope_key, query)
        domain = self._liwan_key_customer_domain(self.env.company)
        if query:
            domain &= Domain('name', 'ilike', query)
        Partner = self.env['res.partner']
        customers = Partner.search(domain, limit=CUSTOMER_OPTIONS_LIMIT, order='name, id')
        return [{'id': customer.id, 'name': customer.name} for customer in customers], Partner.search_count(domain)

    @api.model
    def _liwan_key_customer_selected(self, scopes, customer_id):
        if SCOPE not in scopes or not customer_id:
            return super()._liwan_key_customer_selected(scopes, customer_id)
        domain = Domain('id', '=', customer_id) & self._liwan_key_customer_domain(self.env.company)
        return bool(self.env['res.partner'].search_count(domain, limit=1))
