# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What the machine routes of the control plane call on a subscription: the delivery and usage reports, the pull, and the
refund clock that follows a failed delivery.

The reports are idempotent and the last one wins by ``reported_at`` (second resolution): one older than or equal to the
stored one changes nothing and is answered ``{'applied': False}``. No method here checks the caller; the route has passed
its key scope, and none uses ``sudo()``.

An ended subscription is not reopened: a delivery report on it writes nothing and is answered ``applied`` True with the current
revision (a False would make the caller restamp and send it again for ever); a usage report is still recorded, because usage
is not part of the snapshot and describes real consumption up to the teardown.

The refund clock (owner rule: a paid deal whose setup breaks is kept 72 hours with the team alerted, then refunded):
``delivery_failed_at`` is set by a ``failed`` report or source-owned founding abort when no clock runs, and ``delivered``
stops it only before its 72-hour deadline and before a refund mark exists: a ``pending`` retry keeps the original start, and so does ending the
subscription (an ended one with nothing to refund stops after the team heard so). Once 72 hours have passed the hourly timer
marks ``refund_due_at`` (once) when a charge settled ``paid`` is not refunded or prepaid money is held; a refund that leaves
nothing clears the mark, and the clock of an ended subscription. Money that arrives after the end is due at once; it stops the
clock, unless money is held for a settled period, which the failed delivery owes too (``_liwan_mark_payment_on_ended`` in
``subscription_billing.py``). Closing the feature never moves the original clock: its timer resumes settlement and notices
when the feature opens again. Proven money held by the deadline is due from that deadline; late or unproved money is not
backdated. This addon owns the clock and the mark, not the refund: the billing
bridge reads ``refund_due``.
"""
from datetime import timedelta, timezone

from odoo import api, models

from . import gate
from .errors import invalid
from .subscription import DELIVERY_STATES, clean_text

# A delivery that stays failed this long, with a payment not refunded, makes the subscription owe a refund.
DELIVERY_REFUND_HOURS = 72
TIMERS_CRON = 'liwan_subscriptions.ir_cron_liwan_subscriptions_timers'
REASON_MAX = 500
WORKSPACE_URL_MAX = 500


def stamp(moment):
    """``moment`` (timezone-aware, or naive and then UTC) as the naive UTC datetime the database keeps, to the second."""
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc)
    return moment.replace(tzinfo=None, microsecond=0)


class LiwanSubscriptionIntegration(models.Model):
    _inherit = 'liwan.subscription'

    def _liwan_founding_retry_eligibility(self):
        """A current read of the source's deadline, not authority to replay a workspace effect.

        The control plane has neither this clock nor the refund mark in its snapshot. A pending retry retains the
        first failure's deadline. Refuse at the deadline even when the hourly refund timer has not marked it yet;
        reading this decision never starts, moves or clears the clock, marks a refund, or changes a revision.
        """
        self.ensure_one()
        self.check_access('read')
        now = self._liwan_now()
        started = self.delivery_failed_at
        deadline = started + timedelta(hours=DELIVERY_REFUND_HOURS) if started else None
        reason = None
        if self.status not in ('founding', 'active'):
            reason = 'subscription_not_founding'
        elif self.delivery_state == 'delivered':
            reason = 'already_delivered'
        elif self.refund_due_at:
            reason = 'refund_due'
        elif self.delivery_state not in ('pending', 'failed') or (not started and self.delivery_state == 'failed') or (started and started > now):
            reason = 'delivery_failure_clock_invalid'
        elif not started:
            reason = 'delivery_failure_not_recorded'
        elif now >= deadline:
            reason = 'delivery_failure_expired'
        return {'allowed': reason is None, 'reason': reason, 'checked_at': now, 'retry_before': deadline}

    # ---- the delivery report ----

    def _liwan_apply_delivery(self, state, reported_at, reason=None, workspace_url=None):
        """Record the delivery of the workspace: ``{'applied': True, 'revision': n}``, or ``{'applied': False}`` when
        ``reported_at`` is not newer than the stored report. A newer delivery at or after the source's failure deadline,
        or while a refund mark exists, writes nothing and answers False with ``reason='delivery_deadline_reached'``.
        The trusted timer decides whether money is due; the machine neither reads financial records nor sends alerts.
        On an ended subscription nothing is written and the answer is ``applied`` True with the current revision.
        A report replaces the state and the
        reason (a report without a reason clears it) and the workspace address only when it brings one. Only a change of
        ``state`` raises the revision, so only it emits ``subscription.updated``."""
        self.ensure_one()
        if state not in DELIVERY_STATES:
            invalid('state', f'state must be one of {DELIVERY_STATES}')
        reason = clean_text(reason, 'reason', REASON_MAX)
        workspace_url = clean_text(workspace_url, 'workspace_url', WORKSPACE_URL_MAX)
        if workspace_url and not workspace_url.startswith('https://'):
            invalid('workspace_url', 'workspace_url must be an https address')
        reported = stamp(reported_at)
        self._liwan_lock()
        if self.status == 'ended':
            execution = self._liwan_founding_execution_record()
            if execution and execution.state != 'confirmed':
                return {'applied': False, 'reason': 'founding_execution_required'}
            return {'applied': True, 'revision': self.revision}
        if self.delivery_reported_at and reported <= self.delivery_reported_at:
            return {'applied': False}
        refusal = self._liwan_delivery_refusal(state)
        if refusal:
            self._liwan_wake_timers()
            return {'applied': False, 'reason': refusal}
        values = {'delivery_state': state, 'delivery_reason': reason or False, 'delivery_reported_at': reported}
        if workspace_url:
            values['workspace_url'] = workspace_url
        before = self.delivery_state
        self._liwan_write(values)
        self._liwan_log_delivery(before, reason)
        return {'applied': True, 'revision': self.revision}

    def _liwan_accept_founding_delivery(self, workspace_url):
        """A source-authorized completion under its lock. Caller timestamps cannot make this completion stale."""
        self.ensure_one()
        before = self.delivery_state
        now = self._liwan_now()
        self._liwan_write({
            'delivery_state': 'delivered', 'delivery_reason': False,
            'delivery_reported_at': max(self.delivery_reported_at or now, now), 'workspace_url': workspace_url,
        })
        self._liwan_log_delivery(before)
        self._liwan_wake_timers()

    def _liwan_abort_founding_delivery(self):
        """Before closing authority, record the source-owned failure while preserving an earlier episode's clock.

        Closing authority excludes generic reports, including a delayed first failure. Abort must therefore start the
        failure clock itself, in the same savepoint as the transition, rather than waiting for that report.
        """
        self.ensure_one()
        if self.delivery_state == 'failed' and self.delivery_failed_at:
            return
        before = self.delivery_state
        now = self._liwan_now()
        reason = 'founding_execution_aborted'
        self._liwan_write({
            'delivery_state': 'failed', 'delivery_reason': reason,
            'delivery_reported_at': max(self.delivery_reported_at or now, now),
        })
        self._liwan_log_delivery(before, reason)

    def _liwan_follow_delivery_clock(self):
        """After a write of ``delivery_state``: start the clock of a subscription that is ``failed`` with none running, and
        stop it and clear the refund mark for one that was ``delivered``. A ``pending`` retry keeps the clock."""
        for subscription in self:
            if subscription.delivery_state == 'delivered':
                values = {'delivery_failed_at': False, 'refund_due_at': False}
            elif subscription.delivery_state == 'failed' and not subscription.delivery_failed_at:
                values = {'delivery_failed_at': self._liwan_now()}
                self._liwan_wake_timers()
            else:
                continue
            with gate.opened(self._name, subscription.ids):
                subscription.write(values)

    @api.model
    def _liwan_wake_timers(self):
        """Run the hourly timers now: the team is told of a failure by them (the caller of the report, a machine identity,
        has no right to the notices and the team's addresses), a moment after the report instead of within the hour."""
        cron_id = self.env['ir.model.data']._xmlid_to_res_id(TIMERS_CRON, raise_if_not_found=False)
        if cron_id:
            self.env['ir.cron'].browse(cron_id)._trigger()

    # ---- the usage report ----

    def _liwan_apply_usage(self, lines, reported_at):
        """Record what the workspace consumed: ``lines`` is ``[{'product_code', 'used', 'limit' (optional)}]``. A line
        whose code is not a line of the subscription is ignored and the others apply; a line left out keeps its numbers,
        and a ``limit`` left out keeps the limit. No revision, no event."""
        self.ensure_one()
        reported = stamp(reported_at)
        self._liwan_lock()
        if self.usage_reported_at and reported <= self.usage_reported_at:
            return {'applied': False}
        by_code = {line.product_id.default_code: line for line in self.line_ids}
        with gate.opened('liwan.subscription.line'):
            for item in lines:
                line = by_code.get(item['product_code'])
                if line is None:
                    continue
                values = {'usage_used': item['used']}
                if item.get('limit') is not None:
                    values['usage_limit'] = item['limit']
                line.write(values)
        self._liwan_write({'usage_reported_at': reported})
        return {'applied': True, 'revision': self.revision}

    # ---- the pull ----

    @api.model
    def _liwan_pull_snapshots(self, updated_since, after_id, limit):
        """``(subscriptions, total)``: the page of the keyset pull, ended ones included. The rows are those after the cursor
        ``(updated_since, after_id)`` in the order ``(revised_at, id)``, at most ``limit``; ``total`` counts every row after
        the cursor, not only the page. ``updated_since`` is a UTC moment, aware or naive. Which rows are visible is the
        caller's record rule."""
        since = stamp(updated_since) if updated_since.tzinfo else updated_since.replace(microsecond=0)
        domain = ['|', ('revised_at', '>', since), '&', ('revised_at', '=', since), ('id', '>', after_id)]
        page = self.search(domain, order='revised_at, id', limit=limit)
        return page, self.search_count(domain)

    # ---- the refund clock ----

    def _liwan_has_refundable_payment(self):
        """Whether any payment may still go back while a delivery is failed."""
        self.ensure_one()
        return self._liwan_holds_unearned_money() or self._liwan_holds_settled_money()

    def _liwan_held_payments(self):
        """``(open_payment, prepaid_charge_ids)`` read again: neither a payment nor a reconciliation invalidates them."""
        self.invalidate_recordset(['open_payment', 'prepaid_charge_ids'])
        return self.open_payment, self.prepaid_charge_ids

    def _liwan_holds_unearned_money(self):
        """Whether money is held that no period of the subscription stands for: prepaid money that is open or on the invoice of
        an unsettled charge that was not served (``_liwan_served_unpaid``), or an invoice paid after the end. After an end it is
        always owed back."""
        self.ensure_one()
        open_payment, prepaid = self._liwan_held_payments()
        paid_late = self.charge_ids.filtered(lambda charge: charge.paid_on_ended and not charge.refunded_on)
        unserved = prepaid.filtered(lambda charge: not charge.settlement and not self._liwan_served_unpaid(charge))
        return bool(open_payment or paid_late or unserved)

    def _liwan_holds_settled_money(self):
        """Whether money is held for a settled period: a paid charge that is not refunded, or prepaid money on the invoice of
        one settled by hand or served unpaid. After an end it is owed back only when the delivery had failed."""
        self.ensure_one()
        _open_payment, prepaid = self._liwan_held_payments()
        paid = self.charge_ids.filtered(lambda charge: charge.settlement == 'paid' and not (charge.paid_on_ended or charge.refunded_on))
        return bool(paid or prepaid.filtered(lambda charge: charge.settlement == 'manual' or self._liwan_served_unpaid(charge)))

    @staticmethod
    def _liwan_episode_key(started):
        """The notice key ``(reference day, step)`` of the failure episode whose clock started at ``started``."""
        return started.date(), started.hour * 3600 + started.minute * 60 + started.second

    def _liwan_alert_delivery_failed(self):
        """Tell the team that the workspace could not be delivered, once per failure episode (the notice key is the moment
        the episode started, so a failure after a success alerts again)."""
        self.ensure_one()
        if self._liwan_notify_team('delivery_failed', *self._liwan_episode_key(self.delivery_failed_at)):
            self._liwan_log('alert', 'system', detail=self.delivery_reason or 'delivery_failed')

    def _liwan_prepaid_held_by(self, deadline):
        """Trusted settlement hook: whether currently refundable prepaid money is proved held by ``deadline`` (naive UTC).

        The owning billing bridge may supply authoritative receipt/ledger evidence. An unknown receipt time, a date alone
        or an old payment no longer held is not proof. Never called by the machine reports or retry-eligibility reader.
        """
        self.ensure_one()
        return False

    def _liwan_settle_delivery_clock(self, now=None):
        """The clock of a failed delivery, ended subscriptions included. It tells the team of the failure (once per
        episode), and when the 72 hours are over marks ``refund_due_at`` once if a payment may be refunded and tells the
        team, or, when no payment is held, tells the team once that there is nothing to refund (and stops the clock of an
        ended subscription, which has nothing left to wait for). A mark that money made after the end does not stop it: the team
        still hears that the failed delivery is due. Nothing without a running clock. True when the mark was made."""
        self.ensure_one()
        now = now or self._liwan_now()
        started = self.delivery_failed_at
        if not started or self.delivery_state == 'delivered':
            return False
        self._liwan_alert_delivery_failed()
        deadline = started + timedelta(hours=DELIVERY_REFUND_HOURS)
        if now < deadline or (self.refund_due_at and not self._liwan_late_payment()):
            return False
        if not self._liwan_has_refundable_payment():
            if self._liwan_notify_team('delivery_unpaid', *self._liwan_episode_key(started)):
                self._liwan_log('alert', 'system', detail='delivery failed for 72 hours and no payment is left to refund')
            if self.status == 'ended':
                self._liwan_write({'delivery_failed_at': False})
            return False
        made = not self.refund_due_at
        if made:
            paid = self.charge_ids.filtered(lambda charge: charge.settlement == 'paid' and not (charge.paid_on_ended or charge.refunded_on))
            held_by_deadline = bool(self.env['liwan.subscription.log'].search_count([
                ('subscription_id', '=', self.id), ('charge_id', 'in', paid.ids),
                ('trigger', '=', 'invoice_paid'), ('at', '<=', deadline),
            ], limit=1)) or self._liwan_prepaid_held_by(deadline)
            self._liwan_write({'refund_due_at': deadline if held_by_deadline else now})
        if self._liwan_notify_team('refund_due', *self._liwan_episode_key(started)) or made:
            self._liwan_log('refund_due', 'timer', detail=f'delivery failed since {started}')
        return made
