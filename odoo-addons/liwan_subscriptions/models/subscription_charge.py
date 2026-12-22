# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from .gated import GatedMixin

SETTLEMENTS = ('paid', 'manual', 'free')


class LiwanSubscriptionCharge(GatedMixin, models.Model):
    """One billed period of a subscription. A row exists only once an invoice was reported for the period or the period
    was settled without one; its lines are copied from the subscription when the invoice is reported and never change."""
    _name = 'liwan.subscription.charge'
    _description = 'LiwanOS subscription charge'
    _liwan_scope = 'company'
    _order = 'sequence, id'

    subscription_id = fields.Many2one('liwan.subscription', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='subscription_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='subscription_id.currency_id', store=True)
    kind = fields.Selection([('cycle', 'cycle')], required=True, default='cycle')
    sequence = fields.Integer(required=True)
    period_start = fields.Date(required=True)
    period_end = fields.Date(required=True)
    due_on = fields.Date(required=True)
    # The invoice of the billing bridge: an opaque number here.
    invoice_id = fields.Integer()
    invoiced_on = fields.Date()
    # How the period was settled: paid by its invoice, covered by hand, or free (nothing to bill).
    settlement = fields.Selection([(how, how) for how in SETTLEMENTS], index=True)
    settled_on = fields.Date()
    refunded_on = fields.Date()
    # The payment arrived after the subscription had ended, so it paid for nothing delivered and may be refunded.
    paid_on_ended = fields.Boolean()
    line_ids = fields.One2many('liwan.subscription.charge.line', 'charge_id')

    _sequence_once = models.Constraint('UNIQUE(subscription_id, sequence)', 'a charge number appears once in a subscription')
    _invoice_unique = models.UniqueIndex('(invoice_id) WHERE invoice_id > 0', 'an invoice settles one charge')
    _one_unsettled = models.UniqueIndex(
        '(subscription_id) WHERE settlement IS NULL', 'a subscription has one unsettled charge at a time',
    )
    _period_ordered = models.Constraint('CHECK(period_end >= period_start)', 'a period ends after it starts')
    _settled_has_day = models.Constraint(
        'CHECK((settlement IS NULL) = (settled_on IS NULL))', 'a settled charge has its settlement day',
    )


class LiwanSubscriptionChargeLine(GatedMixin, models.Model):
    """A line of a charge as it was when the invoice was reported."""
    _name = 'liwan.subscription.charge.line'
    _description = 'LiwanOS subscription charge line'
    _liwan_scope = 'company'
    _order = 'id'

    charge_id = fields.Many2one('liwan.subscription.charge', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='charge_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='charge_id.currency_id', store=True)
    line_id = fields.Many2one('liwan.subscription.line', ondelete='set null')
    product_id = fields.Many2one('product.product', required=True, ondelete='restrict')
    quantity = fields.Integer(required=True)
    unit_price = fields.Monetary(required=True)
