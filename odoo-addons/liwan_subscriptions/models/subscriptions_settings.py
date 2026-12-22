# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from .access_service import SETTINGS_MANAGE
from .errors import invalid
from .periods import CYCLES
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# Ranges of the integer settings, as ``{key: (low, high)}``; the database checks below and the route parser read them.
INTEGER_RANGES = {
    'grace_days': (1, 90),
    'suspension_days': (1, 365),
    'default_founding_days': (0, 365),
    'founding_notice_days_first': (1, 90),
    'founding_notice_days_second': (0, 89),
    'suspension_notice_days_first': (1, 90),
    'suspension_notice_days_second': (0, 89),
}
BOOLEAN_KEYS = ('one_live_per_customer', 'customer_notices_enabled')
WRITABLE_KEYS = (*INTEGER_RANGES, *BOOLEAN_KEYS, 'default_cycle')


def _check(name):
    low, high = INTEGER_RANGES[name]
    return models.Constraint(f'CHECK({name} >= {low} AND {name} <= {high})', f'{name} is between {low} and {high}')


class LiwanSubscriptionsSettings(models.Model):
    """The tenant's Subscriptions policy: how long a payment may wait, how long a suspension lasts, the defaults of a new
    subscription and the notices sent to the customer.

    One record per tenant database, changed only by a holder of ``subscriptions.settings.manage`` in the working
    company and in the root company. ``revision`` refuses a write based on a stale read. A change never moves a date
    already stored on a subscription or mailed to a customer.
    """
    _name = 'liwan.subscriptions.settings'
    _description = 'LiwanOS Subscriptions settings'
    _liwan_scope = 'tenant'

    # Days after the renewal date (or after the invoice) that a payment may wait before the subscription is suspended.
    grace_days = fields.Integer(required=True, default=7)
    # Days a suspension lasts before the subscription ends.
    suspension_days = fields.Integer(required=True, default=30)
    default_cycle = fields.Selection([(cycle, cycle) for cycle in CYCLES], required=True, default='monthly')
    # Length of the founding period a new subscription starts with; 0 bills from the creation day.
    default_founding_days = fields.Integer(required=True, default=14)
    one_live_per_customer = fields.Boolean(required=True, default=True)
    customer_notices_enabled = fields.Boolean(required=True, default=True)
    # Days before the founding period ends that the customer is told (two notices, the first earlier than the second).
    founding_notice_days_first = fields.Integer(required=True, default=7)
    founding_notice_days_second = fields.Integer(required=True, default=1)
    # The same before a suspension ends the subscription.
    suspension_notice_days_first = fields.Integer(required=True, default=3)
    suspension_notice_days_second = fields.Integer(required=True, default=1)
    revision = fields.Integer(required=True, default=1)

    _revision_positive = models.Constraint('CHECK(revision > 0)', 'the revision is a positive number')
    _grace_days_range = _check('grace_days')
    _suspension_days_range = _check('suspension_days')
    _default_founding_days_range = _check('default_founding_days')
    _founding_first_range = _check('founding_notice_days_first')
    _founding_second_range = _check('founding_notice_days_second')
    _suspension_first_range = _check('suspension_notice_days_first')
    _suspension_second_range = _check('suspension_notice_days_second')
    _founding_notices_ordered = models.Constraint(
        'CHECK(founding_notice_days_first > founding_notice_days_second)',
        'the first founding notice comes before the second',
    )
    _suspension_notices_ordered = models.Constraint(
        'CHECK(suspension_notice_days_first > suspension_notice_days_second)',
        'the first suspension notice comes before the second',
    )

    @api.model
    def _liwan_current(self):
        """The tenant's settings record, installed with the defaults by ``data/subscriptions_settings.xml``."""
        return self.env.ref('liwan_subscriptions.subscriptions_settings')

    @api.model
    def _liwan_can_manage(self):
        """Whether the caller holds ``subscriptions.settings.manage`` in the working company and in the root company: the
        settings bind every branch, so the manager of one branch only reads them."""
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        access = self.env['liwan.access.service']
        return all(
            access._liwan_has_capability(self.env.user, SETTINGS_MANAGE, company=company)
            for company in (self.env.company, root)
        )

    def _liwan_apply(self, values, revision):
        """Write ``values`` read at ``revision``: 403 ``forbidden`` unless ``_liwan_can_manage``, 409 ``conflict`` on a
        stale read. A refusal changes nothing."""
        self.ensure_one()
        if not self._liwan_can_manage():
            code = 'forbidden'
            raise LiwanAccessRule(code, 'the Subscriptions settings belong to the managers of the root company', status=403)
        if self.revision != revision:
            code = 'conflict'
            raise LiwanAccessRule(code, 'the Subscriptions settings changed since they were read', status=409)
        for first, second in (
            ('founding_notice_days_first', 'founding_notice_days_second'),
            ('suspension_notice_days_first', 'suspension_notice_days_second'),
        ):
            if values.get(first, self[first]) <= values.get(second, self[second]):
                invalid(first, f'{first} must be more than {second}')
        self.write({**values, 'revision': revision + 1})

    def _liwan_fence(self):
        """Serialise the transactions that create a subscription while a customer may have only one live. A transaction
        runs on one snapshot from its first read (REPEATABLE READ), so a lock taken after that read would let it count
        the subscriptions as they were before a concurrent create committed. A real update of this row waits for the
        concurrent one and then fails with a serialization error when the row changed after our snapshot; Odoo retries
        the request on a fresh snapshot, which sees the committed subscription. The write date stays."""
        self.ensure_one()
        self.env.cr.execute(f'UPDATE {self._table} SET write_date = write_date WHERE id = %s', (self.id,))
