# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .sale_order import ADMIN_FIELDS, TERMS_FIELDS
from odoo.addons.liwan_customers.models.privacy_hooks import refuse_incomplete

KEY = 'sales_subscription_terms'


class LiwanSalesSubscriptionsPrivacyHooks(models.AbstractModel):
    """The administrator named on a quotation that has not opened its subscription. ``liwan_payments_customers`` covers the
    orders themselves and refuses the erase of a caller who cannot reach them all."""
    _inherit = 'liwan.customers.privacy.hooks'

    @api.model
    def _liwan_open_terms(self, partners):
        orders = self.env['sale.order']
        named = ['|', *((name, '!=', False) for name in ADMIN_FIELDS)]
        return orders.search([('partner_id', 'in', partners.ids), *named]) if orders.has_access('read') else orders

    @api.model
    def _liwan_subject_export(self, partners):
        return [*super()._liwan_subject_export(partners), {
            'key': KEY, 'title': 'Subscription terms',
            'header': ['id', 'number', 'cycle', 'founding_ends_on', 'admin_name', 'admin_login', 'workspace_slug'],
            'rows': [[order[name] or None for name in ('id', 'name', *TERMS_FIELDS)] for order in self._liwan_open_terms(partners)],
        }]

    @api.model
    def _liwan_subject_erase(self, partners):
        """Refused before any hook writes: the terms are removed, or the quotation cancelled, first."""
        if self._liwan_open_terms(partners):
            refuse_incomplete([{'key': KEY, 'owner': 'liwan_sales_subscriptions', 'reason': 'open_subscription_terms'}])
        return super()._liwan_subject_erase(partners)
