# Part of Odoo. See LICENSE file for full copyright and licensing details.
import math

from odoo import api, models
from odoo.exceptions import MissingError


class LiwanOSPaymentsProducts(models.AbstractModel):
    _inherit = 'liwan.payments.service'

    @api.model
    def _liwan_buy_products_feature(self):
        entitlement = self.env['liwan.entitlement.service']
        entitlement.require('payments.enabled')
        entitlement.require('payments.buy_links')

    @api.model
    def _liwan_buy_product_eligible(self, company, product):
        self._liwan_buy_products_feature()
        template = product.product_tmpl_id
        return bool(
            product.exists() and product.active and template.active and template.liwan_product
            and product.sale_ok and product.type == 'service' and math.isfinite(product.list_price) and product.list_price > 0
            and (not product.company_id or product.company_id in company.parent_ids)
            and len(template.with_context(active_test=False).product_variant_ids) == 1,
        )

    @api.model
    def _liwan_buy_product(self, product_template_id):
        self._liwan_buy_products_feature()
        template = self.env['liwan.products.service']._liwan_usable_product(
            product_template_id, self.env.company, 'product_id',
        )
        product = template.product_variant_id
        if not self._liwan_buy_product_eligible(self.env.company, product):
            raise MissingError(self.env._('Record does not exist'))
        return product

    @api.model
    def _liwan_buy_product_options(self, query, limit, offset):
        self._liwan_buy_products_feature()
        service = self.env['liwan.products.service']
        service._liwan_require_pick()
        domain = service._liwan_search_domain(query, type='service') + [
            ('sale_ok', '=', True), ('list_price', '>', 0),
            ('company_id', 'in', [False, *self.env.company.parent_ids.ids]),
        ]
        # Filtering before pagination keeps total and page membership equally guarded.
        rows = self.env['product.template'].search(domain, order='name, id').filtered(
            lambda template: len(template.with_context(active_test=False).product_variant_ids) == 1,
        )
        return rows[offset:offset + limit], len(rows)


class LiwanOSPaymentsProductConsumer(models.AbstractModel):
    _inherit = 'liwan.products.service'

    @api.model
    def _liwan_products_feature_keys(self):
        return (*super()._liwan_products_feature_keys(), 'payments.buy_links')
