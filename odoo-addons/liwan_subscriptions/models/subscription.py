# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The subscription: one customer's plan of products and the state machine that follows its payments.

The record, its guards and its revision live here; the seller actions (``subscription_actions.py``), the billing
methods the bridges call (``subscription_billing.py``) and the timers (``subscription_timers.py``) extend the same model.

Dates are days of the company's timezone through ``_liwan_today`` only, and every ``*_until`` or ``*_ends_on`` is the
last day included. The first billing day, ``founding_ends_on``, anchors the periods: the founding period is the free days
before it. Every write goes through the guards below: the protected fields and every row of the child models are
written only inside ``gate.opened`` by this addon's own methods.
"""
from datetime import timedelta

from odoo import api, fields, models
from odoo.tools import email_normalize

from . import gate
from .errors import conflict, forbidden, invalid
from .periods import CYCLE_MONTHS
from odoo.addons.liwan_platform.models.usage_window import BILLING_TIMEZONE

CYCLES = tuple(CYCLE_MONTHS)
STATUSES = ('founding', 'active', 'suspended', 'ended')
# The seven legal moves of ``status``; every other pair raises (``_liwan_transition``).
LEGAL_EDGES = frozenset({
    ('founding', 'active'), ('founding', 'suspended'), ('founding', 'ended'),
    ('active', 'suspended'), ('active', 'ended'),
    ('suspended', 'active'), ('suspended', 'ended'),
})
DELIVERY_STATES = ('pending', 'delivered', 'failed')
# A change of one of these bumps ``revision``: they are what the outbound snapshot of a subscription carries.
SNAPSHOT_FIELDS = (
    'external_ref', 'admin_name', 'admin_login', 'cycle', 'status', 'founding_ends_on', 'paid_until',
    'renewal_stopped', 'delivery_state',
)
# Written only inside ``gate.opened`` by the transition and billing methods.
PROTECTED_FIELDS = frozenset({
    'reference', 'status', 'revision', 'paid_until', 'founding_ends_on', 'renewal_stopped', 'anchor_date', 'grace_ends_on',
    'suspension_ends_on', 'ended_on', 'company_id', 'partner_id', 'currency_id',
})
LOGIN_MAX = 254
NAME_MAX = 200
REF_MAX = 100


def clean_text(value, field, maximum, required=False):
    """``value`` as stripped text of at most ``maximum`` characters, or 422 on ``field``; blank is None unless required."""
    if value is None or value is False:
        text = ''
    elif isinstance(value, str):
        text = value.strip()
    else:
        invalid(field, f'{field} must be text')
    if required and not text:
        invalid(field, f'{field} is required')
    if len(text) > maximum:
        invalid(field, f'{field} is at most {maximum} characters')
    return text or None


def clean_login(value):
    """The workspace administrator's login: one token, an address when it has an ``@``."""
    login = clean_text(value, 'admin_login', LOGIN_MAX, required=True)
    if any(char.isspace() for char in login) or ('@' in login and email_normalize(login) != login.lower()):
        invalid('admin_login', 'admin_login must be one login without spaces, an email address when it has an @')
    return login.lower() if '@' in login else login


class LiwanSubscription(models.Model):
    _name = 'liwan.subscription'
    _description = 'LiwanOS subscription'
    _liwan_scope = 'company'
    _order = 'id desc'
    _rec_name = 'reference'

    reference = fields.Char(compute='_compute_reference', store=True, index=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    partner_id = fields.Many2one('res.partner', string='Customer', required=True, ondelete='restrict', index=True)
    # The salesperson who owns the subscription and receives its bell.
    user_id = fields.Many2one('res.users', string='Salesperson', default=lambda self: self.env.user, ondelete='restrict')
    external_ref = fields.Char()
    admin_name = fields.Char(required=True)
    admin_login = fields.Char(required=True)
    currency_id = fields.Many2one('res.currency', required=True)
    cycle = fields.Selection([(cycle, cycle) for cycle in CYCLES], required=True, default='monthly')
    status = fields.Selection([(status, status) for status in STATUSES], required=True, default='founding', index=True)
    # The first billing day: the founding period is the free days before it.
    founding_ends_on = fields.Date(required=True)
    paid_until = fields.Date()
    renewal_stopped = fields.Boolean(default=False)
    # The first day of the current series of periods when it is not ``founding_ends_on``: set by a payment that re-anchored.
    anchor_date = fields.Date()
    grace_ends_on = fields.Date()
    suspension_ends_on = fields.Date()
    ended_on = fields.Date()
    delivery_state = fields.Selection([(state, state) for state in DELIVERY_STATES], required=True, default='pending')
    delivery_reason = fields.Char()
    delivery_reported_at = fields.Datetime()
    workspace_url = fields.Char()
    usage_reported_at = fields.Datetime()
    revision = fields.Integer(required=True, default=1, readonly=True, copy=False)
    line_ids = fields.One2many('liwan.subscription.line', 'subscription_id')
    charge_ids = fields.One2many('liwan.subscription.charge', 'subscription_id')
    log_ids = fields.One2many('liwan.subscription.log', 'subscription_id')
    covered_until = fields.Date(compute='_compute_dates')
    renewal_date = fields.Date(compute='_compute_dates')

    _revision_positive = models.Constraint('CHECK(revision >= 1)', 'the revision is a positive number')
    _suspension_date_matches_status = models.Constraint(
        "CHECK((status = 'suspended') = (suspension_ends_on IS NOT NULL))", 'a suspension date belongs to a suspended subscription',
    )
    _ended_date_matches_status = models.Constraint(
        "CHECK((status = 'ended') = (ended_on IS NOT NULL))", 'an end date belongs to an ended subscription',
    )
    _grace_only_while_billing = models.Constraint(
        "CHECK(grace_ends_on IS NULL OR status IN ('founding', 'active'))", 'a grace date belongs to a founding or active subscription',
    )
    _active_is_paid = models.Constraint(
        "CHECK(status <> 'active' OR paid_until IS NOT NULL)", 'an active subscription has a payment',
    )
    _founding_is_unpaid = models.Constraint(
        "CHECK(status <> 'founding' OR paid_until IS NULL)", 'a founding subscription has no payment',
    )
    _reference_unique = models.UniqueIndex('(company_id, reference)', 'the reference is unique per company')
    _external_ref_live_unique = models.UniqueIndex(
        "(company_id, external_ref) WHERE external_ref IS NOT NULL AND status <> 'ended'",
        'the external reference is used by another live subscription',
    )
    _status_founding_ends_on = models.Index('(status, founding_ends_on)')
    _status_paid_until = models.Index('(status, paid_until)')
    _write_date_id = models.Index('(write_date, id)')

    @api.constrains('partner_id', 'company_id')
    def _check_partner_company(self):
        for subscription in self:
            company = subscription.partner_id.company_id
            if company and company not in subscription.company_id.parent_ids:
                invalid('customer_id', 'the customer belongs to another company')

    @api.depends('company_id')
    def _compute_reference(self):
        for subscription in self:
            subscription.reference = f'SUB-{subscription.id:05d}' if isinstance(subscription.id, int) else False

    @api.depends('status', 'paid_until', 'founding_ends_on', 'renewal_stopped')
    def _compute_dates(self):
        for subscription in self:
            subscription.covered_until = subscription.paid_until
            if subscription.status == 'ended' or subscription.renewal_stopped or not subscription.founding_ends_on:
                subscription.renewal_date = False
            else:
                subscription.renewal_date = subscription._liwan_coverage_end() + timedelta(days=1)

    # ---- time ----

    @api.model
    def _liwan_today(self, company=None):
        """Today in the company's timezone (Asia/Riyadh unless the company's contact sets another)."""
        company = company or self.env.company
        return fields.Date.context_today(self.with_context(tz=company.partner_id.tz or BILLING_TIMEZONE))

    def _liwan_coverage_end(self):
        """The last day the customer needs nothing more: the day before the first billing day, or the paid-until day."""
        self.ensure_one()
        return self.paid_until or self.founding_ends_on - timedelta(days=1)

    def _liwan_is_overdue(self, today):
        """Whether the subscription is billing, not stopped, and its coverage has run out."""
        self.ensure_one()
        return self.status in ('founding', 'active') and not self.renewal_stopped and today > self._liwan_coverage_end()

    # ---- the guards ----

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.update(
                status='founding', revision=1, paid_until=False, anchor_date=False, grace_ends_on=False,
                suspension_ends_on=False, ended_on=False, renewal_stopped=False, delivery_state='pending',
            )
        return super().create(vals_list)

    def write(self, vals):
        if 'revision' in vals:
            forbidden('the revision is bumped by the system, never written')
        if not gate.is_open(self):
            protected = sorted(PROTECTED_FIELDS & set(vals))
            if protected:
                forbidden(f'{protected[0]} changes only through the subscription actions')
            if self.filtered(lambda subscription: subscription.status == 'ended'):
                conflict('ended', 'an ended subscription cannot change')
            if 'cycle' in vals:
                self._liwan_check_cycle_change()
            if {'external_ref', 'admin_login'} & set(vals) and self.filtered(lambda s: s.delivery_state == 'delivered'):
                conflict('frozen', 'the external reference and the administrator login are fixed once the workspace is delivered')
        watched = [name for name in SNAPSHOT_FIELDS if name in vals]
        before = {subscription.id: tuple(subscription[name] for name in watched) for subscription in self} if watched else {}
        result = super().write(vals)
        if watched:
            self.filtered(
                lambda subscription: tuple(subscription[name] for name in watched) != before[subscription.id],
            )._liwan_bump_revision()
        return result

    def unlink(self):
        forbidden('a subscription is never deleted')

    def copy_data(self, default=None):
        forbidden('a subscription is never copied')

    def _liwan_check_cycle_change(self):
        """The cycle changes only while the subscription is founding and its first charge has no invoice."""
        for subscription in self:
            if subscription.status != 'founding':
                conflict('not_founding', 'the cycle changes only while the subscription is founding')
            if subscription._liwan_has_invoice():
                conflict('charge_invoiced', 'the first charge already has an invoice')

    def _liwan_has_invoice(self):
        """Whether a charge of this subscription carries a live invoice (a voided invoice leaves none)."""
        self.ensure_one()
        return any(charge.invoice_id for charge in self.charge_ids)

    def _liwan_write(self, vals):
        """Write ``vals`` the way the transition methods do: protected fields included."""
        with gate.opened(self._name, self.ids):
            return self.write(vals)

    # ---- the row lock and the revision ----

    def _liwan_lock(self):
        """Take the rows of these subscriptions in id order and serialise on them with a real update (the write date
        stays), so two requests that change one subscription never both pass their checks. The records are reloaded."""
        ids = tuple(sorted(self.ids))
        if ids:
            self.flush_recordset()
            cr = self.env.cr
            cr.execute(f'SELECT id FROM {self._table} WHERE id IN %s ORDER BY id FOR NO KEY UPDATE', (ids,))
            cr.execute(f'UPDATE {self._table} SET write_date = write_date WHERE id IN %s', (ids,))
            self.invalidate_recordset()
        return self

    def _liwan_bump_revision(self):
        """Raise the revision of every record by one: a locked update, never backwards. One bump per change."""
        if self:
            self._liwan_bump_where('id IN %s', (tuple(sorted(self.ids)),), live_only=False)

    @api.model
    def _liwan_bump_where(self, where, params, live_only=True):
        """Raise by one the revision of the subscriptions matching ``where`` (a fragment over this table). A change that
        comes from outside a subscription (its customer, a product code) leaves an ended subscription alone: its
        snapshot is final."""
        self.flush_model()
        cr = self.env.cr
        live = " AND status <> 'ended'" if live_only else ''
        cr.execute(f"SELECT id FROM {self._table} WHERE ({where}){live} ORDER BY id FOR NO KEY UPDATE", params)
        ids = tuple(row[0] for row in cr.fetchall())
        if ids:
            cr.execute(
                f"UPDATE {self._table} SET revision = revision + 1, write_date = (now() AT TIME ZONE 'UTC') WHERE id IN %s", (ids,),
            )
            self.browse(ids).invalidate_recordset(['revision', 'write_date'])

    @api.model
    def _liwan_bump_partners(self, partner_ids):
        """A snapshot field of these customers changed."""
        if partner_ids:
            self._liwan_bump_where('partner_id IN %s', (tuple(partner_ids),))

    @api.model
    def _liwan_bump_products(self, product_ids):
        """The code of these products changed."""
        if product_ids:
            self._liwan_bump_where(
                'id IN (SELECT subscription_id FROM liwan_subscription_line WHERE product_id IN %s)', (tuple(product_ids),),
            )

    @api.model
    def _liwan_products_in_use(self, product_ids):
        """The ids among ``product_ids`` that a line of any subscription names."""
        if not product_ids:
            return []
        self.env['liwan.subscription.line'].flush_model(['product_id'])
        self.env.cr.execute(
            'SELECT DISTINCT product_id FROM liwan_subscription_line WHERE product_id IN %s', (tuple(product_ids),),
        )
        return [row[0] for row in self.env.cr.fetchall()]

    # ---- the log and the one gate of the status ----

    def _liwan_log(
        self, kind, trigger, reason=None, from_status=None, to_status=None, old_date=None, new_date=None,
        detail=None, charge=None, invoice_id=None,
    ):
        """Append one row to the log of this subscription (after the write it describes, so it holds the new revision)."""
        self.ensure_one()
        if trigger == 'seller' and kind != 'created' and not reason:
            invalid('reason', 'a reason is required')
        with gate.opened('liwan.subscription.log'):
            return self.env['liwan.subscription.log'].create({
                'subscription_id': self.id, 'kind': kind, 'trigger': trigger, 'reason': reason,
                'from_status': from_status, 'to_status': to_status, 'old_date': old_date, 'new_date': new_date,
                'detail': detail, 'charge_id': charge.id if charge else False, 'invoice_id': invoice_id or False,
                'user_id': self.env.uid if trigger == 'seller' else False, 'revision_after': self.revision,
            })

    def _liwan_transition(self, to, trigger, reason=None, values=None, charge=None):
        """Move ``status`` to ``to`` along one of the seven legal edges, with the other ``values`` of the same write,
        and log it; any other pair is 409 ``illegal_transition``. Reaching ``ended`` stamps the day and calls the hook."""
        self.ensure_one()
        before = self.status
        if (before, to) not in LEGAL_EDGES:
            conflict('illegal_transition', f'a {before} subscription cannot become {to}', **{'from': before, 'to': to})
        vals = {'status': to, **(values or {})}
        if to == 'ended':
            vals.update(ended_on=self._liwan_today(self.company_id), grace_ends_on=False, suspension_ends_on=False)
        self._liwan_write(vals)
        self._liwan_log('status', trigger, reason, from_status=before, to_status=to, charge=charge)
        if to == 'ended':
            self._liwan_on_ended()
            self._liwan_notify('ended', self.ended_on)

    def _liwan_on_ended(self):
        """Hook: the subscription just ended. Nothing here; the billing bridge voids the open invoices."""

    # ---- the snapshot ----

    def _liwan_snapshot_values(self):
        """The plain values of the outbound snapshot (spec section 7) this addon can state: ``logo_url`` and
        ``customer_portal_url`` have no source here and the wire builder lands with the events."""
        self.ensure_one()
        partner = self.partner_id
        address = {
            'street': partner.street or None, 'city': partner.city or None, 'postal_code': partner.zip or None,
            'country_code': partner.country_id.code or None,
        }
        legal_name = partner['liwan_legal_name'] if 'liwan_legal_name' in partner._fields else False
        return {
            'id': self.id,
            'revision': self.revision,
            'external_ref': self.external_ref or None,
            'customer': {'id': partner.id, 'external_ref': partner.ref or None},
            'company_profile': {
                'name': partner.name, 'legal_name': legal_name or None, 'tax_number': partner.vat or None,
                'commercial_registration': partner.company_registry or None,
                'address': address if any(address.values()) else None,
                'phone': partner.phone or None, 'email': partner.email or None,
            },
            'admin': {'name': self.admin_name, 'login': self.admin_login},
            'lines': [
                {
                    'product_code': line.product_id.default_code, 'quantity': line.quantity,
                    'free_until': fields.Date.to_string(line.free_until) if line.free_until else None,
                }
                for line in self.line_ids.sorted('id')
            ],
            'cycle': self.cycle,
            'status': self.status,
            'founding_ends_on': fields.Date.to_string(self.founding_ends_on),
            'renewal_date': fields.Date.to_string(self.renewal_date) if self.renewal_date else None,
            'covered_until': fields.Date.to_string(self.covered_until) if self.covered_until else None,
            'delivery_state': self.delivery_state,
            'updated_at': fields.Datetime.to_datetime(self.write_date).isoformat(timespec='seconds') + 'Z',
        }
