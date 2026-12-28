# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The subscription: one customer's plan of products and the state machine that follows its payments.

The record, its guards and its revision live here; the seller actions (``subscription_actions.py``), the billing
methods the bridges call (``subscription_billing.py``) and the timers (``subscription_timers.py``) extend the same model.

Dates are days of the company's timezone through ``_liwan_today`` only, and every ``*_until`` or ``*_ends_on`` is the
last day included. The first billing day, ``founding_ends_on``, anchors the periods: the founding period is the free days
before it. Every write goes through the guards below: the protected fields and every row of the child models are
written only inside ``gate.opened`` by this addon's own methods.
"""
import re
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError

from . import gate
from .errors import conflict, forbidden, invalid
from .integration_registry import EVENT_ENDED, EVENT_UPDATED
from .periods import CYCLES
from odoo.addons.liwan_platform.models.usage_window import BILLING_TIMEZONE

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
    'renewal_stopped', 'delivery_state', 'workspace_slug',
)
# Written only inside ``gate.opened`` by the transition and billing methods.
PROTECTED_FIELDS = frozenset({
    'reference', 'status', 'revision', 'revised_at', 'delivery_failed_at', 'refund_due_at', 'paid_until', 'founding_ends_on', 'renewal_stopped', 'anchor_date', 'grace_ends_on',
    'suspension_ends_on', 'ended_on', 'company_id', 'partner_id', 'currency_id',
})
# The group of the machine identity an integration key runs as, and the only subscription fields its two reports write.
MACHINE_GROUP = 'liwan_integrations_sa.group_integration_key'
MACHINE_FIELDS = frozenset({
    'delivery_state', 'delivery_reason', 'delivery_reported_at', 'delivery_failed_at', 'refund_due_at', 'workspace_url',
    'usage_reported_at',
})
# The email the control plane accepts as an administrator's login (``z.email().max(100)``): keep them equal.
LOGIN_MAX = 100
LOGIN_SHAPE = re.compile(
    r"(?:[A-Za-z0-9_'+\-]+\.)*[A-Za-z0-9_'+\-]*[A-Za-z0-9_+\-]@(?:[A-Za-z0-9][A-Za-z0-9\-]*\.)+[A-Za-z]{2,}",
)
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


def refuse_machine_write(records, vals, allowed):
    """AccessError when the machine identity writes a field outside ``allowed``: its ACL rows let it write the row, and
    the gate does not know who calls, so this keeps a key to what its reports report."""
    if not records.env.su and records.env.user.has_group(MACHINE_GROUP):
        extra = sorted(set(vals) - allowed)
        if extra:
            raise AccessError(f'an integration key cannot write {extra[0]}')


def clean_login(value):
    """The workspace administrator's login: an email address, in lower case."""
    login = clean_text(value, 'admin_login', LOGIN_MAX, required=True)
    if not LOGIN_SHAPE.fullmatch(login):
        invalid('admin_login', 'admin_login must be an email address')
    return login.lower()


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
    # The moment of the last revision bump (UTC, to the second): the ``updated_at`` of the snapshot, its event and the pull.
    # Only a bump moves it; a usage report or any other write leaves it.
    revised_at = fields.Datetime(required=True, default=fields.Datetime.now, readonly=True, copy=False)
    # The moment ``delivery_state`` became ``failed`` from another state, null otherwise: the 72-hour refund clock starts here.
    delivery_failed_at = fields.Datetime(readonly=True, copy=False)
    # The refund's due time: original 72-hour deadline when held money is proved, otherwise its recognition time, or
    # money that arrived after the end.
    refund_due_at = fields.Datetime(readonly=True, copy=False)
    refund_due = fields.Boolean(compute='_compute_refund_due')
    # Whether a refund is due and no invoice is to come: money still open may go back wherever it was received.
    ended_refund_due = fields.Boolean(compute='_compute_ended_refund_due')
    # Prepaid money, which only a bridge that hands payments over holds and computes: whether some is open, and the charges whose
    # invoice took some and has not given it back. Elevated: a reader of subscriptions may not read payments. Read through
    # ``_liwan_held_payments``, which never trusts the cache.
    open_payment = fields.Boolean(compute='_compute_held_payments', compute_sudo=True)
    prepaid_charge_ids = fields.Many2many('liwan.subscription.charge', compute='_compute_held_payments', compute_sudo=True)
    # The last turn in the hourly run of the timers: bookkeeping of ``_liwan_visit_in_turn`` alone, which writes it in SQL.
    timers_visited_at = fields.Datetime(readonly=True, copy=False, groups=fields.NO_ACCESS)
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
    _revised_at_id = models.Index('(revised_at, id)')
    _live_timers_visited_at = models.Index("(timers_visited_at NULLS FIRST, id) WHERE status <> 'ended'")

    @api.constrains('partner_id', 'company_id')
    def _check_partner_company(self):
        for subscription in self:
            company = subscription.partner_id.company_id
            if company and company not in subscription.company_id.parent_ids:
                invalid('customer_id', 'the customer belongs to another company')

    @api.depends('refund_due_at')
    def _compute_refund_due(self):
        for subscription in self:
            subscription.refund_due = bool(subscription.refund_due_at)

    @api.depends('status', 'refund_due_at')
    def _compute_ended_refund_due(self):
        for subscription in self:
            subscription.ended_refund_due = subscription.status == 'ended' and bool(subscription.refund_due_at)

    def _compute_held_payments(self):
        self.open_payment = False
        self.prepaid_charge_ids = False

    @api.depends('company_id')
    def _compute_reference(self):
        for subscription in self:
            subscription.reference = f'SUB-{subscription.id:05d}' if isinstance(subscription.id, int) else False

    @api.depends('status', 'paid_until', 'founding_ends_on', 'anchor_date', 'renewal_stopped')
    def _compute_dates(self):
        for subscription in self:
            subscription.covered_until = subscription.paid_until
            if subscription.status == 'ended' or subscription.renewal_stopped or not subscription.founding_ends_on:
                subscription.renewal_date = False
            else:
                subscription.renewal_date = subscription._liwan_next_period_start()

    # ---- time ----

    @api.model
    def _liwan_today(self, company=None):
        """Today in the company's timezone (Asia/Riyadh unless the company's contact sets another)."""
        company = company or self.env.company
        return fields.Date.context_today(self.with_context(tz=company.partner_id.tz or BILLING_TIMEZONE))

    @api.model
    def _liwan_now(self):
        """The moment, naive UTC to the second: the one clock of the revision and the delivery clock."""
        return fields.Datetime.now()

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
                status='founding', revision=1, revised_at=self._liwan_now(), delivery_failed_at=False, refund_due_at=False,
                paid_until=False, anchor_date=False, grace_ends_on=False,
                suspension_ends_on=False, ended_on=False, renewal_stopped=False, delivery_state='pending',
            )
        return super().create(vals_list)

    def write(self, vals):
        refuse_machine_write(self, vals, MACHINE_FIELDS)
        # The action gate protects fields, not business authority: direct staff writes and internal transitions must
        # share the source interlock and cutoff with the integration report.
        if 'delivery_state' in vals or vals.get('status') == 'ended':
            self.check_access('write')
            self._liwan_lock()
            for subscription in self:
                if vals.get('status') == 'ended':
                    subscription._liwan_require_founding_financial_permission()
                if 'delivery_state' in vals and not (vals.get('status') == 'ended' and vals['delivery_state'] == 'failed'):
                    refusal = subscription._liwan_delivery_refusal(vals['delivery_state'])
                    if refusal:
                        conflict(refusal, 'delivery requires current founding authority before its deadline')
        if 'revision' in vals or 'revised_at' in vals:
            forbidden('the revision is bumped by the system, never written')
        if not gate.is_open(self):
            protected = sorted(PROTECTED_FIELDS & set(vals))
            if protected:
                forbidden(f'{protected[0]} changes only through the subscription actions')
            if self.filtered(lambda subscription: subscription.status == 'ended'):
                conflict('ended', 'an ended subscription cannot change')
            if 'cycle' in vals:
                self._liwan_check_cycle_change()
            if {'external_ref', 'admin_login', 'workspace_slug'} & set(vals) and self.filtered(lambda s: s.delivery_state == 'delivered'):
                conflict('frozen', 'the external reference, the administrator login and the address are fixed once the workspace is delivered')
        watched = [name for name in SNAPSHOT_FIELDS if name in vals]
        before = {subscription.id: tuple(subscription[name] for name in watched) for subscription in self} if watched else {}
        result = super().write(vals)
        if 'delivery_state' in vals:
            self._liwan_follow_delivery_clock()
        if vals.get('delivery_failed_at'):
            # The failure that wakes the timers is told by the pass that goes on now, also after this row had its turn.
            self._liwan_visit_first('timers_visited_at')
        if watched:
            changed = self.filtered(lambda subscription: tuple(subscription[name] for name in watched) != before[subscription.id])
            # Only the revision in which the status became ``ended`` says so; a later one of an ended row is an update.
            ending = changed.filtered(
                lambda subscription: 'status' in watched and subscription.status == 'ended'
                and before[subscription.id][watched.index('status')] != 'ended',
            )
            ending._liwan_bump_revision(EVENT_ENDED)
            (changed - ending)._liwan_bump_revision()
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

    def _liwan_bump_revision(self, event=EVENT_UPDATED):
        """Raise the revision of every record by one: a locked update, never backwards. One bump per change."""
        if self:
            self._liwan_bump_where('id IN %s', (tuple(sorted(self.ids)),), event)

    @api.model
    def _liwan_bump_where(self, where, params, event=EVENT_UPDATED):
        """Raise by one the revision of the subscriptions matching ``where`` (a fragment over this table), stamp the moment
        and emit the ``event`` of each new revision. Ended ones included: their snapshot still changes with the customer, a
        product code or an erase, and a receiver must see it as a newer revision. This is the one place a revision rises
        after the creation, so every path emits exactly once per revision."""
        self.flush_model()
        cr = self.env.cr
        cr.execute(f"SELECT id FROM {self._table} WHERE ({where}) ORDER BY id FOR NO KEY UPDATE", params)
        ids = tuple(row[0] for row in cr.fetchall())
        if ids:
            now = self._liwan_now()
            cr.execute(
                f'UPDATE {self._table} SET revision = revision + 1, revised_at = %s, write_date = %s WHERE id IN %s',
                (now, now, ids),
            )
            bumped = self.browse(ids)
            bumped.invalidate_recordset(['revision', 'revised_at', 'write_date'])
            bumped._liwan_emit_revision(event)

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
                'user_id': self.env.uid if trigger == 'seller' else False, 'revision_after': self.revision, 'at': self._liwan_now(),
            })

    def _liwan_log_delivery(self, before, reason=None):
        """One ``delivery`` row when ``delivery_state`` is no longer ``before``, with the reason the report carried."""
        self.ensure_one()
        if self.delivery_state != before:
            self._liwan_log('delivery', 'system', detail=reason, from_status=before, to_status=self.delivery_state)

    def _liwan_transition(self, to, trigger, reason=None, values=None, charge=None):
        """Move ``status`` to ``to`` along one of the seven legal edges, with the other ``values`` of the same write,
        and log it; any other pair is 409 ``illegal_transition``. Reaching ``ended`` stamps the day and calls the hook. No
        delivery report counts after it, so a retry that is pending then is a failed delivery."""
        self.ensure_one()
        before, delivery_before = self.status, self.delivery_state
        if (before, to) not in LEGAL_EDGES:
            conflict('illegal_transition', f'a {before} subscription cannot become {to}', **{'from': before, 'to': to})
        vals = {'status': to, **(values or {})}
        if to == 'ended':
            vals.update(ended_on=self._liwan_today(self.company_id), grace_ends_on=False, suspension_ends_on=False)
            if self.delivery_failed_at:
                vals['delivery_state'] = 'failed'
        self._liwan_write(vals)
        self._liwan_log('status', trigger, reason, from_status=before, to_status=to, charge=charge)
        self._liwan_log_delivery(delivery_before)
        if to == 'ended':
            self._liwan_on_ended()
            self._liwan_notify('ended', self.ended_on)

    def _liwan_on_ended(self):
        """Hook: the subscription ended. Nothing here; the bridge voids the unpaid invoices it does not keep."""
