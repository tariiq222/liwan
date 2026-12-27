# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from .errors import invalid
from .gated import GatedMixin
from .subscription import refuse_machine_write

# The only line fields the usage report of the machine identity writes.
MACHINE_LINE_FIELDS = frozenset({'usage_used', 'usage_limit'})
# The most characters of an option key and the most options of a line: ``optionKey`` and ``options`` of ``SUBSCRIPTION_LIMITS``
# in ``packages/contracts/src/subscriptions``, keep them equal.
OPTION_KEY_MAX = 64
OPTIONS_MAX = 50


def sorted_options(keys):
    """``keys`` as a line stores them: in order, and ``[]`` for none. What is not a list of text is left for ``check_options``."""
    if isinstance(keys, list) and all(isinstance(key, str) for key in keys):
        return sorted(keys)
    return keys or []


def check_options(keys):
    """422 on ``lines`` unless ``keys`` is a list of at most ``OPTIONS_MAX`` different feature keys."""
    if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
        invalid('lines', 'options must be a list of feature keys')
    if any(not key or key != key.strip() or len(key) > OPTION_KEY_MAX for key in keys):
        invalid('lines', f'an option is 1 to {OPTION_KEY_MAX} characters with no space around it')
    if len(keys) > OPTIONS_MAX:
        invalid('lines', f'a line has at most {OPTIONS_MAX} options')
    if len(set(keys)) != len(keys):
        invalid('lines', 'an option appears once in a line')


class OptionKeys(fields.Json):
    """A sorted list of feature keys. ``fields.Json`` stores an empty list as null; this one keeps it as ``[]``."""

    def convert_to_cache(self, value, record, validate=True):
        return sorted_options(super().convert_to_cache(value, record, validate))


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
    # The modules chosen for the application of the product, as feature keys such as ``hr.payroll``; ``[]`` is the base alone.
    options = OptionKeys(required=True, default=list)
    usage_used = fields.Float()
    usage_limit = fields.Float()

    _product_once = models.Constraint('UNIQUE(subscription_id, product_id)', 'a product appears once in a subscription')
    _usage_not_negative = models.Constraint('CHECK(usage_used >= 0 AND usage_limit >= 0)', 'a usage is not negative')
    _quantity_positive = models.Constraint('CHECK(quantity >= 1)', 'the quantity is at least 1')
    _unit_price_not_negative = models.Constraint('CHECK(unit_price >= 0)', 'the price is not negative')

    @api.constrains('options')
    def _check_options(self):
        for line in self:
            check_options(line.options)

    def write(self, vals):
        """A change of ``options`` raises the revision of the subscription here, once per write; a change of another field the
        snapshot carries is raised by the action that makes it."""
        refuse_machine_write(self, vals, MACHINE_LINE_FIELDS)
        before = {line.id: line.options for line in self} if 'options' in vals else {}
        result = super().write(vals)
        if before:
            self.filtered(lambda line: line.options != before[line.id]).subscription_id._liwan_bump_revision()
        return result
