# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The clocks of a subscription: the grace after a missed payment, the suspension after it, the end after that, and the
72-hour refund clock of a failed delivery (``subscription_integration.py``, run by the same hourly cron, which also follows up
the money that arrived after an end, ``subscription_billing.py``).

``_liwan_timer_decision`` is a pure read of the stored facts and answers at most one due step; ``_liwan_settle_timers``
performs it (one hop per call, so a state's own clock starts on the real day it is reached). The hourly cron runs both
for every live subscription, each in its own savepoint and skipping a row another transaction holds; the seller actions
run the settle at their start, under the row lock. Reads never write.

``_liwan_visit_in_turn`` is the walk of the hourly runs, the billing bridge's too: the subscription that waited longest comes
first, so one pass reaches every subscription however many calls of the cron it takes.
"""
import logging
from datetime import timedelta

from psycopg2.errors import SerializationFailure

from odoo import api, models
from odoo.fields import Domain
from odoo.tools import SQL

from .subscription_log import SERVED_PERIOD_PAID

_logger = logging.getLogger(__name__)

END_SUSPENSION, END_UNRENEWED, SETTLE_FREE, START_GRACE, AWAIT_INVOICE, SUSPEND, PERIOD_MISMATCH = (
    'end_suspension', 'end_unrenewed', 'settle_free', 'start_grace', 'await_invoice', 'suspend', 'period_mismatch',
)
ENDED_NOTICE_DAYS = 3
BATCH = 50
FEATURE = 'subscriptions.enabled'


def _reached(today, ends_on, steps):
    """The last of ``steps`` (``[(step, days_before)]``, the earlier notice first) whose day has come while ``ends_on`` has not passed."""
    reached = [step for step, days in steps if ends_on - timedelta(days=days) <= today <= ends_on]
    return reached[-1] if reached else None


class LiwanSubscriptionTimers(models.Model):
    _inherit = 'liwan.subscription'

    def _liwan_settings(self):
        return self.env['liwan.subscriptions.settings']._liwan_current()

    def _liwan_grace_start(self):
        """The day the grace clock starts, or None while it waits for an invoice. Without an invoicing link the clock
        starts on the renewal date; with one it starts on the later of the renewal date and the day the invoice was
        reported, and never starts for a customer who was not invoiced (the seller is alerted daily instead)."""
        self.ensure_one()
        renewal = self._liwan_next_period_start()
        if not self._liwan_invoicing_linked():
            return renewal
        invoiced_on = self._liwan_unsettled_charge().invoiced_on
        return max(renewal, invoiced_on) if invoiced_on else None

    def _liwan_clock_resumes_on(self):
        """Hook: the day the grace or suspension clock runs again after a pause; None here, where no clock ever pauses. A
        stored deadline already counts the pause, so this only holds the steps and the notices until that day."""

    def _liwan_refresh_clock(self):
        """Hook: bring the pause of the clock and its stored deadline up to date, under the row lock, in the hourly run and
        when a suspension starts. Nothing here."""

    def _liwan_clock_held(self, today):
        """Whether the clock is paused on ``today``."""
        resumes_on = self._liwan_clock_resumes_on()
        return bool(resumes_on) and today < resumes_on

    def _liwan_timer_decision(self, today):
        """The one step due on ``today``, or None: ``end_suspension``, ``end_unrenewed``, ``settle_free`` (the due period
        has nothing to bill), ``start_grace``, ``await_invoice`` (the clock waits for the invoice), ``suspend`` or
        ``period_mismatch`` (the paid-until day ends no period: nothing can be billed, the seller is told)."""
        self.ensure_one()
        if self.status == 'ended' or self._liwan_founding_service_held():
            return None
        if self.status == 'suspended':
            over = self.suspension_ends_on and today > self.suspension_ends_on
            return END_SUSPENSION if over and not self._liwan_clock_held(today) and self._liwan_founding_financial_permission()['allowed'] else None
        if self.renewal_stopped:
            return END_UNRENEWED if today > self._liwan_coverage_end() and self._liwan_founding_financial_permission()['allowed'] else None
        if not self._liwan_is_overdue(today):
            return None
        if self._liwan_expected_period(strict=False) is None:
            return PERIOD_MISMATCH
        due = self._liwan_due_charge(today)
        if due and due['amount'] <= 0:
            return SETTLE_FREE
        if not self.grace_ends_on:
            return START_GRACE if self._liwan_grace_start() else AWAIT_INVOICE
        return SUSPEND if today > self.grace_ends_on and not self._liwan_clock_held(today) else None

    def _liwan_perform_decision(self, decision, today):
        """Do the step ``_liwan_timer_decision`` named."""
        self.ensure_one()
        settings = self._liwan_settings()
        if decision == END_SUSPENSION:
            self._liwan_transition('ended', 'timer', 'suspension_over')
        elif decision == END_UNRENEWED:
            self._liwan_transition('ended', 'timer', 'renewal_stopped')
        elif decision == SETTLE_FREE:
            self._liwan_settle_charge(self._liwan_new_charge(self._liwan_due_charge(today)), 'free', 'system')
        elif decision == START_GRACE:
            held = self._liwan_clock_held(today)
            ends_on = self._liwan_grace_start() + timedelta(days=settings.grace_days - 1)
            if held:
                ends_on = max(ends_on, today - timedelta(days=1)) + (self._liwan_clock_resumes_on() - today)
            self._liwan_write({'grace_ends_on': ends_on})
            self._liwan_log('grace', 'timer', new_date=ends_on)
            if not held:
                self._liwan_notify('payment_overdue', ends_on)
        elif decision == SUSPEND:
            ends_on = today + timedelta(days=settings.suspension_days - 1)
            self._liwan_transition(
                'suspended', 'timer', 'grace_over', {'suspension_ends_on': ends_on, 'grace_ends_on': False},
            )
            self._liwan_refresh_clock()
            self._liwan_notify('suspended', self.suspension_ends_on)
        elif decision == PERIOD_MISMATCH:
            self._liwan_alert('period_mismatch', today, detail='the paid-until day ends no billing period')
        else:
            self._liwan_alert('await_invoice', today, detail='the customer has no invoice for the period that is due')

    def _liwan_state_after(self, step, today):
        """``(status, overdue)`` as ``_liwan_perform_decision`` leaves them after ``step`` (as they are now without one, or
        when the step moves neither). A free settlement covers ``today``, so nothing is overdue after it, unless
        ``_liwan_bills_past_period`` keeps the dates of a period that is over. A pure read."""
        self.ensure_one()
        if step in (END_SUSPENSION, END_UNRENEWED):
            return 'ended', False
        if step == SUSPEND:
            return 'suspended', False
        if step == SETTLE_FREE:
            _start, end, _anchor = self._liwan_covered_period(
                self._liwan_unsettled_charge(), *self._liwan_expected_period(), today, False,
            )
            return 'active', end < today
        return self.status, self._liwan_is_overdue(today)

    def _liwan_settle_timers(self, today=None):
        """Perform the due step of each subscription (one hop each) and answer ``[(subscription, decision)]``."""
        done = []
        for subscription in self:
            day = today or subscription._liwan_today(subscription.company_id)
            decision = subscription._liwan_timer_decision(day)
            if decision:
                subscription._liwan_perform_decision(decision, day)
                done.append((subscription, decision))
        return done

    def _liwan_send_reminders(self, today=None):
        """The notices that follow from the state: the founding and suspension countdowns, and the overdue and suspension
        notices a closed outward door held back. Each goes once (the sent log). A paused clock sends no payment notice."""
        settings = self._liwan_settings()
        for subscription in self:
            day = today or subscription._liwan_today(subscription.company_id)
            if subscription.status == 'founding' and not subscription.renewal_stopped:
                step = _reached(day, subscription.founding_ends_on - timedelta(days=1), (
                    (1, settings.founding_notice_days_first), (2, settings.founding_notice_days_second),
                ))
                if step:
                    subscription._liwan_notify('founding_ending', subscription.founding_ends_on, step)
            if subscription._liwan_clock_held(day):
                continue
            if subscription.status in ('founding', 'active') and subscription.grace_ends_on:
                subscription._liwan_notify('payment_overdue', subscription.grace_ends_on)
            if subscription.status == 'suspended':
                subscription._liwan_notify('suspended', subscription.suspension_ends_on)
                step = _reached(day, subscription.suspension_ends_on, (
                    (1, settings.suspension_notice_days_first), (2, settings.suspension_notice_days_second),
                ))
                if step:
                    subscription._liwan_notify('suspension_ending', subscription.suspension_ends_on, step)

    @api.model
    def _liwan_ended_notices_domain(self):
        """The subscriptions that ended in the last days."""
        since = self._liwan_today() - timedelta(days=ENDED_NOTICE_DAYS)
        return [('status', '=', 'ended'), ('ended_on', '>=', since)]

    def _liwan_send_ended_notices(self):
        """The customer's ``ended`` mail of the last days that a closed outward door held back: sent now, once (the sent
        log decides)."""
        for subscription in self.search([('id', 'in', self.ids), *self._liwan_ended_notices_domain()]):
            try:
                with self.env.cr.savepoint():
                    subscription._liwan_notify('ended', subscription.ended_on, seller=False)
            except Exception:
                _logger.exception('subscription %s ended notice failed', subscription.id)

    @api.model
    def _liwan_late_marks_domain(self):
        """The ended subscriptions without a refund mark that a payment reached after their end."""
        arrived = [
            '|', '&', ('kind', '=', 'refund_due'), ('trigger', '=', 'system'),
            '&', ('kind', '=', 'payment'), ('detail', '=', SERVED_PERIOD_PAID),
        ]
        return [('status', '=', 'ended'), ('refund_due_at', '=', False), ('log_ids', 'any', arrived)]

    def _liwan_restore_late_marks(self):
        """The refund mark is made, and the team hears of it, when money is held again (a payout the bank rejected, a payment taken
        off the served period it had paid) on an ended subscription that a payment reached after its end: all it owes is
        due, older money too. Only one that holds money is locked, and it is judged again under the lock."""
        for subscription in self.search([('id', 'in', self.ids), *self._liwan_late_marks_domain()]):
            try:
                with self.env.cr.savepoint():
                    if subscription._liwan_refund_owed_now() and subscription._liwan_try_lock() and not subscription.refund_due_at:
                        subscription._liwan_mark_payment_on_ended()
            except Exception:
                _logger.exception('subscription %s refund mark not restored', subscription.id)

    def _liwan_try_lock(self):
        """Lock this subscription like ``_liwan_lock``, or answer False when another transaction holds it."""
        self.ensure_one()
        self.flush_recordset()
        cr = self.env.cr
        cr.execute(f'SELECT id FROM {self._table} WHERE id = %s FOR NO KEY UPDATE OF {self._table} SKIP LOCKED', (self.id,))
        if not cr.fetchone():
            return False
        cr.execute(f'UPDATE {self._table} SET write_date = write_date WHERE id = %s', (self.id,))
        self.invalidate_recordset()
        return True

    # ---- the turns of the hourly runs ----

    @api.model
    def _liwan_pass_start(self):
        """The moment the current pass over the subscriptions began. Odoo calls a cron again while it reports rows ``remaining``
        and keeps one ``ir.cron.progress`` row per call: a pass begins with the first call after one that left none. Outside a
        cron every call is a pass of its own."""
        call = self.env['ir.cron.progress'].browse(self.env.context.get('ir_cron_progress_id'))
        if not call:
            self.env.cr.execute("SELECT clock_timestamp() AT TIME ZONE 'UTC'")
            return self.env.cr.fetchone()[0]
        earlier = [('cron_id', '=', call.cron_id.id), ('id', '<', call.id)]
        finished = call.search([*earlier, ('remaining', '=', 0)], order='id desc', limit=1)
        first = call.search([*earlier, ('id', '>', finished.id or 0)], order='id', limit=1)
        return (first or call).create_date

    @api.model
    def _liwan_due_turns(self, stamp, domain, since, held=()):
        """The query of the subscriptions of ``domain`` not visited since ``since``, without the ``held`` ones. ``stamp`` is
        compared in SQL because a search rounds a moment down to the second."""
        visited = SQL.identifier(self._table, stamp)
        query = self._search(domain)
        query.add_where(SQL('(%s IS NULL OR %s < %s)', visited, visited, since))
        if held:
            query.add_where(SQL('%s != ALL(%s)', SQL.identifier(self._table, 'id'), list(held)))
        return query

    def _liwan_stamp_turn(self, stamp, since):
        """Record in ``stamp`` that this subscription was visited, or answer False when another transaction holds the row or just
        changed it. Plain SQL on that column alone: no revision, no log, and ``write_date`` stays."""
        self.ensure_one()
        table, column = SQL.identifier(self._table), SQL.identifier(stamp)
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute(SQL(
                    "UPDATE %s SET %s = GREATEST(clock_timestamp() AT TIME ZONE 'UTC', %s)"
                    " WHERE id IN (SELECT id FROM %s WHERE id = %s FOR NO KEY UPDATE OF %s SKIP LOCKED)",
                    table, column, since, table, self.id, table,
                ), log_exceptions=False)
                return bool(self.env.cr.rowcount)
        except SerializationFailure:
            return False

    def _liwan_visit_first(self, stamp):
        """Give these subscriptions the first turns of the run that keeps ``stamp``, one they had in the pass that goes on
        now included."""
        if self:
            self.env.cr.execute(SQL(
                'UPDATE %s SET %s = NULL WHERE id IN %s', SQL.identifier(self._table), SQL.identifier(stamp), tuple(self.ids),
            ))

    @api.model
    def _liwan_visit_in_turn(self, stamp, queues):
        """Visit every subscription of ``queues`` once per pass, however many calls of the cron the pass takes. ``queues`` is
        ``[(domain, visit)]``, walked in order; no subscription is in two of them. Each queue starts with the subscriptions
        that waited longest by ``stamp``, the never visited first.

        ``visit(subscription)`` works in a savepoint and answers False when another transaction holds the row. Such a row
        is passed over, costs the others no time and keeps its place at the front. Any other row is stamped, a failing one
        too, and committed before the next. The pass ends when only held rows are left; they are the first of the next one."""
        cron = self.env['ir.cron']
        since = self._liwan_pass_start()
        longest_unvisited = SQL('%s NULLS FIRST, %s', SQL.identifier(self._table, stamp), SQL.identifier(self._table, 'id'))
        held = []

        def remaining():
            return sum(len(self._liwan_due_turns(stamp, domain, since)) for domain, _visit in queues)

        cron._commit_progress(remaining=remaining())
        for domain, visit in queues:
            while True:
                query = self._liwan_due_turns(stamp, domain, since, held)
                query.order, query.limit = longest_unvisited, BATCH
                ids = query.get_result_ids()
                if not ids:
                    break
                # One record at a time: the commit after each empties the cache, so a shared prefetch would be read again for every row.
                for subscription in map(self.browse, ids):
                    try:
                        with self.env.cr.savepoint():
                            taken = visit(subscription)
                    except Exception:
                        _logger.exception('subscription %s hourly run failed', subscription.id)
                        taken = True
                    if not taken or not subscription._liwan_stamp_turn(stamp, since):
                        held.append(subscription.id)
                    elif cron._commit_progress(1) <= 0:
                        cron._commit_progress(remaining=remaining())
                        return
        cron._commit_progress(remaining=0)

    @api.model
    def _liwan_tail_has_time(self, pending):
        """Whether the next step of this pass has time to run; ``pending()`` reads whether that step needs evaluation.

        Without time, keep one tail turn after the walk made progress. An existing backlog already keeps the pass open.
        Odoo may call again with the same exhausted budget: let that no-work call hand off once to a fresh job, but never
        keep scheduling consecutive calls that did no work. Manual calls have no progress row. The caller evaluates its
        candidates with a fresh budget and must finish without asking again when it makes no progress. The pending read has
        its own savepoint after the last progress commit, so a failed read cannot poison the caller's transaction.
        """
        cron = self.env['ir.cron']
        if cron._commit_progress() > 0:
            return True
        progress = self.env['ir.cron.progress'].browse(self.env.context.get('ir_cron_progress_id'))
        if not progress or progress.remaining:
            return False
        if not progress.done:
            previous = progress.search([
                ('cron_id', '=', progress.cron_id.id), ('id', '<', progress.id),
            ], order='id desc', limit=1)
            if not previous.done or not previous.remaining:
                return False
        with self.env.cr.savepoint():
            needed = pending()
        if needed:
            cron._commit_progress(remaining=1)
        return False

    # ---- the hourly run of the timers ----

    def _liwan_run_row_timers(self):
        """Lock this subscription and do what is due on it; False when another transaction holds it."""
        if not self._liwan_try_lock():
            return False
        self._liwan_reconcile_founding_coverage()
        self._liwan_refresh_clock()
        self._liwan_settle_timers()
        if self.status != 'ended':
            self._liwan_send_reminders()
        self._liwan_tell_payment_on_ended()
        self._liwan_settle_delivery_clock()
        return True

    def _liwan_run_ended_row(self):
        """What the run still does on an ended subscription. One with no running clock and no refund mark is not locked."""
        self._liwan_send_ended_notices()
        self._liwan_restore_late_marks()
        return not (self.delivery_failed_at or self.refund_due_at) or self._liwan_run_row_timers()

    @api.model
    def _liwan_run_timers(self):
        """The hourly run: every live subscription settles its due step and sends its due notices. On an ended one the held-back
        mail goes out, a lost refund mark comes back, a running delivery clock is judged and money that arrived after the end is
        announced if nobody was told yet. ``_liwan_visit_in_turn`` gives each its turn. While the feature is closed it writes
        nothing; the original delivery deadline continues to run and is settled when the feature opens."""
        if not self.env['liwan.entitlement.service']._liwan_feature_write(FEATURE):
            return
        ended = Domain('status', '=', 'ended') & (
            Domain('delivery_failed_at', '!=', False) | Domain('refund_due_at', '!=', False)
            | Domain(self._liwan_ended_notices_domain()) | Domain(self._liwan_late_marks_domain())
        )
        self._liwan_visit_in_turn('timers_visited_at', [
            (ended, lambda subscription: subscription._liwan_run_ended_row()),
            ([('status', '!=', 'ended')], lambda subscription: subscription._liwan_run_row_timers()),
        ])
