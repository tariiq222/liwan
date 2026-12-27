# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from .gated import GatedMixin
from .subscription import refuse_machine_write

# The only line fields the usage report of the machine identity writes.
MACHINE_LINE_FIELDS = frozenset({'usage_used', 'usage_limit'})


class LiwanSubscriptionLine(GatedMixin, models.Model):
    """One product of a subscription with its quantity and the price of one unit for one cycle (tax exclusive)."""
    _name = 'liwan.subscription.line'
    _description = 'LiwanOS subscription line'
    _liwan_scope = 'company'
    _order = 'id'

    subscription_id = fields.Many2one('liwan.subscription', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='subscription_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='subscription_id.currency_id', store=True)
    product_id = fields.Many2one('product.product', required=True, ondelete='restrict', index=True)
    quantity = fields.Integer(required=True, default=1)
    unit_price = fields.Monetary(required=True, default=0.0)
    # The last free day of the line; a line is billed in a charge unless this day is on or after the charge's period end.
    free_until = fields.Date()
    usage_used = fields.Float()
    usage_limit = fields.Float()

    _product_once = models.Constraint('UNIQUE(subscription_id, product_id)', 'a product appears once in a subscription')
    _usage_not_negative = models.Constraint('CHECK(usage_used >= 0 AND usage_limit >= 0)', 'a usage is not negative')
    _quantity_positive = models.Constraint('CHECK(quantity >= 1)', 'the quantity is at least 1')
    _unit_price_not_negative = models.Constraint('CHECK(unit_price >= 0)', 'the price is not negative')

    def write(self, vals):
        refuse_machine_write(self, vals, MACHINE_LINE_FIELDS)
        return super().write(vals)
