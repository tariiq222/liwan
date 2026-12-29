# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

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
# The shape of a limit key, its most characters, the largest number of a limit and the most limits of a line:
# ``SubscriptionLineLimitsSchema`` there, keep them equal.
LIMIT_KEY = re.compile(r'(?:[a-z][a-z0-9_]*\.)+[a-z][a-z0-9_]*')
LIMIT_KEY_MAX = 64
LIMIT_VALUE_MAX = 1_000_000_000
LIMITS_MAX = 50


def sorted_options(keys):
    """``keys`` in the order a line stores them. What is not a list of text is left as it is for ``check_options``."""
    if isinstance(keys, list) and all(isinstance(key, str) for key in keys):
        return sorted(keys)
    return keys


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


def check_limits(limits):
    """422 on ``lines`` unless ``limits`` is a map of at most ``LIMITS_MAX`` limit keys to whole numbers; 0 is none allowed."""
    if not isinstance(limits, dict):
        invalid('lines', 'limits must be a map of limit keys to numbers')
    if len(limits) > LIMITS_MAX:
        invalid('lines', f'a line has at most {LIMITS_MAX} limits')
    for key, value in limits.items():
        if len(key) > LIMIT_KEY_MAX or not LIMIT_KEY.fullmatch(key):
            invalid('lines', f'a limit key is lower-case segments joined by dots, at most {LIMIT_KEY_MAX} characters')
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= LIMIT_VALUE_MAX:
            invalid('lines', f'a limit must be an integer from 0 to {LIMIT_VALUE_MAX}')


class OptionKeys(fields.Json):
    """A sorted list of feature keys, or null (read as ``False``) when none was chosen. ``fields.Json`` stores every empty value
    as null; this one keeps ``[]``, and leaves any other empty value for ``check_options``."""

    def convert_to_cache(self, value, record, validate=True):
        if value is None or value is False:
            return None
        return sorted_options(super().convert_to_cache(value, record, validate) or value)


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
    # The modules chosen for the application of the product, as feature keys such as ``hr.payroll``. Null: no choice was made, and
    # the line is the whole application with every module added later. ``[]``: the base alone.
    options = OptionKeys()
    # The numbers set for limits of the application of the product, as limit key such as ``inbox.channels`` to whole number. Null:
    # none was set, and every limit is the application's own.
    limits = fields.Json()
    usage_used = fields.Float()
    usage_limit = fields.Float()

    _product_once = models.Constraint('UNIQUE(subscription_id, product_id)', 'a product appears once in a subscription')
    _usage_not_negative = models.Constraint('CHECK(usage_used >= 0 AND usage_limit >= 0)', 'a usage is not negative')
    _quantity_positive = models.Constraint('CHECK(quantity >= 1)', 'the quantity is at least 1')
    _unit_price_not_negative = models.Constraint('CHECK(unit_price >= 0)', 'the price is not negative')

    @api.constrains('options')
    def _check_options(self):
        for line in self:
            if line.options is not False:
                check_options(line.options)

    @api.constrains('limits')
    def _check_limits(self):
        for line in self:
            if line.limits is not False:
                check_limits(line.limits)

    def write(self, vals):
        refuse_machine_write(self, vals, MACHINE_LINE_FIELDS)
        return super().write(vals)
