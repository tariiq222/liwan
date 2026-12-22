# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models

from .errors import invalid


class LiwanSubscriptionsProductProduct(models.Model):
    _inherit = 'product.product'

    def write(self, vals):
        """The code of a product is what a snapshot names it by: clearing the code of a product a subscription uses is
        422, and changing it raises the revision of the subscriptions that have a line on it. The template's code is
        written through its variants, so this covers both."""
        if 'default_code' not in vals:
            return super().write(vals)
        Subscription = self.env['liwan.subscription']
        used = set(Subscription._liwan_products_in_use(self.ids))
        if used and not (vals['default_code'] or '').strip():
            invalid('default_code', 'a product used by a subscription keeps its code', 'product_code_in_use')
        before = {product.id: product.default_code for product in self}
        result = super().write(vals)
        Subscription._liwan_bump_products([
            product.id for product in self if product.id in used and product.default_code != before[product.id]
        ])
        return result
