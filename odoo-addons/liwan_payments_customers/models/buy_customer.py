# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError
from odoo.tools import email_normalize

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


class LiwanOSPaymentsBuyCustomer(models.AbstractModel):
    """Customer-owned selection policy; payments itself never guesses from a stock partner ID or sales rank."""
    _inherit = 'liwan.payments.service'

    @api.model
    def _liwan_buy_customer_domain(self, company):
        # Stock's _compute_commercial_partner makes a company or a parentless person its own commercial root.
        # Apply this before pagination and search_count, so contacts never occupy or inflate merchant choices.
        return [
            ('liwan_party', '=', True), ('active', '=', True), ('company_id', 'in', [False, company.id]),
            '|', ('is_company', '=', True), ('parent_id', '=', False),
        ]

    @api.model
    def _liwan_buy_require_customer_pick(self):
        self.env['liwan.entitlement.service'].require('payments.enabled')
        self.env['liwan.entitlement.service'].require('payments.buy_links')
        if self.env['liwan.access.service']._liwan_is_vendor_support(self.env.user):
            raise AccessError(self.env._('forbidden'))
        self.env['liwan.customers.service']._liwan_require_pick()

    @api.model
    def _liwan_buy_customer_options(self, query=None, limit=50, offset=0):
        self._liwan_buy_require_customer_pick()
        domain = self._liwan_buy_customer_domain(self.env.company)
        if query:
            domain.append(('name', 'ilike', query))
        partners = self.env['res.partner']
        return partners.search(domain, order='name, id', limit=limit, offset=offset), partners.search_count(domain)

    @api.model
    def _liwan_buy_customer(self, partner_id):
        self._liwan_buy_require_customer_pick()
        customer = self.env['res.partner'].search([
            *self._liwan_buy_customer_domain(self.env.company), ('id', '=', partner_id),
        ], limit=1) if isinstance(partner_id, int) and not isinstance(partner_id, bool) and partner_id > 0 else self.env['res.partner']
        if not customer:
            code = 'not_found'
            raise LiwanAccessRule(code, 'the customer does not exist', status=404)
        return customer

    @api.model
    def _liwan_buy_buyer_scope(self, company):
        company.ensure_one()
        if not self.env.su:
            raise AccessError(self.env._('Purchase buyer lookup requires an authorized link.'))
        return (
            company == self.env.company and company.active
            and self.env['liwan.entitlement.service']._liwan_feature_write('payments.enabled')
            and self.env['liwan.entitlement.service']._liwan_feature_write('payments.buy_links')
            and self.env['liwan.entitlement.service']._liwan_may_act_outward()
        )

    @api.model
    def _liwan_buy_buyer_candidates(self, company, email_normalized):
        partners = self.env['res.partner']
        if not self._liwan_buy_buyer_scope(company) or not isinstance(email_normalized, str) or not email_normalized:
            return partners.browse()
        if email_normalize(email_normalized) != email_normalized:
            return partners.browse()
        # mail's indexed normalized column finds candidates; the strict primary-email check also rejects a field
        # carrying multiple recipients. Return every match: the verifier must refuse ambiguous addresses.
        return partners.search([
            *self._liwan_buy_customer_domain(company), ('email_normalized', '=', email_normalized),
        ]).filtered(lambda partner: email_normalize(partner.email or '') == email_normalized)

    @api.model
    def _liwan_buy_buyer_eligible(self, company, partner):
        if not self._liwan_buy_buyer_scope(company) or len(partner) != 1:
            return False
        return bool(self.env['res.partner'].search([
            *self._liwan_buy_customer_domain(company), ('id', '=', partner.id),
        ], limit=1))
