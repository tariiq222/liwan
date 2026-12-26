# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What a received cheque does to the grace, the suspension and the billed period of a subscription (the table in the README).

What is waited for is always read from Finance's cheques (``account.move._liwan_covering_cheques``). Two days are stored on
the charge because nothing keeps them: the day up to which the stored deadline of each clock already counts the pause
(Finance keeps no trace of a settlement that was undone, so the days a bounced or cancelled cheque paused could not be read
back from it). The one of the grace also marks the charge as touched: that period is billed as itself however late.
"""
from datetime import timedelta

from odoo import fields, models

from .account_move import awaited_until
from .subscription import FINANCE_FEATURE
from odoo.addons.liwan_subscriptions.models import gate
from odoo.addons.liwan_subscriptions.models.gated import GatedMixin
from odoo.addons.liwan_subscriptions.models.subscription_charge import DUE, SKIPPED
from odoo.addons.liwan_subscriptions.models.subscription_timers import (
    AWAIT_INVOICE,
    END_SUSPENSION,
    START_GRACE,
)

TIMERS_CRON = 'liwan_subscriptions.ir_cron_liwan_subscriptions_timers'
DAY = timedelta(days=1)


class LiwanSubscriptionCharge(GatedMixin, models.Model):
    # The mixin is repeated because Python refuses to extend a class that carries it with one that does not (its instances
    # have a ``__dict__``); it adds no second check, the class order holds it once.
    _inherit = 'liwan.subscription.charge'

    # The first day the grace of this unpaid period runs again; the stored deadline of the subscription counts it already.
    # Set once a cheque paused the grace, and never cleared: it alone says that the period was touched.
    liwan_clock_resumes_on = fields.Date(readonly=True, copy=False)
    # The same for the suspension, which touches nothing.
    liwan_suspension_resumes_on = fields.Date(readonly=True, copy=False)

    def _liwan_write_clock(self, **values):
        with gate.opened(self._name, self.ids):
            self.write(values)


class LiwanSubscription(models.Model):
    _inherit = 'liwan.subscription'

    # Whether what paid a period a cheque had paused after the end brought more than its invoice asked, and the rest is still
    # open. The rest of a payment made while the subscription was live is the customer's credit in Finance, as ever. Computed
    # elevated: a seller who reads no accounting is told that something is owed, nothing more.
    liwan_paid_beyond = fields.Boolean(compute='_compute_liwan_paid_beyond', compute_sudo=True)

    def _compute_liwan_paid_beyond(self):
        for subscription in self:
            ended_on = subscription.ended_on
            touched = subscription.charge_ids.filtered(
                lambda charge: charge.liwan_clock_resumes_on and charge.settlement == 'paid' and not charge.paid_on_ended
                and ended_on and charge.settled_on >= ended_on,
            )
            invoices = self.env['account.move'].browse(touched.mapped('invoice_id')).exists()
            subscription.liwan_paid_beyond = any(invoice._liwan_paid_beyond() for invoice in invoices)

    def _liwan_held_payments(self):
        """After the end the rest of what paid a touched period is open money too: no charge says that it arrived late, as
        ``paid_on_ended`` says of any other period."""
        open_payment, prepaid = super()._liwan_held_payments()
        if self.status != 'ended' or open_payment:
            return open_payment, prepaid
        self.invalidate_recordset(['liwan_paid_beyond'])
        return self.liwan_paid_beyond, prepaid

    def _liwan_clock_fields(self):
        """The fields of the clock that runs in this state: its last day here, and the day it runs again on the charge."""
        if self.status == 'suspended':
            return 'suspension_ends_on', 'liwan_suspension_resumes_on'
        return 'grace_ends_on', 'liwan_clock_resumes_on'

    def _liwan_clock_resumes_on(self):
        return self._liwan_unsettled_charge()[self._liwan_clock_fields()[1]] or super()._liwan_clock_resumes_on()

    def _liwan_grace_waits_until(self, charge, cheque_day):
        """The last day the grace of ``charge`` waits for a cheque dated ``cheque_day``: never after the period it pays, so the
        next period does not fall due during a wait."""
        return min(cheque_day, charge.period_end)

    def _liwan_ask_timers(self):
        """Ask the timers to run now, this subscription first, also when it had its turn in the pass that goes on. The caller
        holds its lock; the user needs no right on it, only the bookkeeping of the run is touched."""
        self._liwan_visit_first('timers_visited_at')
        self.env.ref(TIMERS_CRON)._trigger()

    def _liwan_refresh_clock(self):
        """Move the deadline by the days the pause gained or lost since the last look: a new cheque adds the days up to the
        one after its date (or the cap of the grace), and a cheque that is gone takes back the days that have not passed yet. A
        second call changes nothing. The caller holds the lock of the subscription; when the user may not read what settled the
        invoice, the timers are asked to run now instead."""
        super()._liwan_refresh_clock()
        charge = self._liwan_unsettled_charge()
        if not charge or self.status == 'ended':
            return
        cheques = self._liwan_charge_invoice(charge)._liwan_covering_cheques()
        if cheques is None:
            self._liwan_ask_timers()
            return
        today = self._liwan_today(self.company_id)
        if cheques and charge.autocharge_state == DUE:
            # As the payments service answers for a settled invoice, but kept when the cheque goes before the card was tried.
            charge._liwan_autocharge_write(SKIPPED, 'already_paid')
        waits_until = min(map(awaited_until, cheques), default=None)
        if waits_until and self.status != 'suspended':
            waits_until = self._liwan_grace_waits_until(charge, waits_until)
        resumes_on = max(waits_until + DAY, today) if waits_until else today
        deadline, resumes = self._liwan_clock_fields()
        counted_until = max(charge[resumes] or today, today)
        if resumes_on != counted_until:
            charge._liwan_write_clock(**{resumes: resumes_on})
            self._liwan_shift_deadline(deadline, resumes_on - counted_until, today)
        if self._liwan_clock_held(today) and self._liwan_timer_decision(today) == START_GRACE:
            # Started now, not when the pause ends: the days that ran before the cheque stay counted.
            self._liwan_perform_decision(START_GRACE, today)

    def _liwan_shift_deadline(self, field, shift, today):
        """Move the stored last day ``field``, when its clock runs, by ``shift``. One that ended without its step (no job ran)
        has no day left, never fewer."""
        before = self[field]
        if before:
            self._liwan_write({field: max(before, today - DAY) + shift})
            self._liwan_log(
                'grace', 'system', old_date=before, new_date=self[field],
                detail=f'{field}: the clock runs again on {self._liwan_clock_resumes_on()}',
            )

    def _liwan_charge_invoice(self, charge):
        return self.env['account.move'].browse(charge.invoice_id).exists()

    def _liwan_timer_decision(self, today):
        """A suspension whose days are over does not end yet while an uncollected cheque covers the invoice, past its date or
        not, nor while the invoice of a touched period is still to come (the seller is alerted: an ended subscription is never
        invoiced). A user who may not read the settlement leaves the end to the hourly run."""
        decision = super()._liwan_timer_decision(today)
        if decision != END_SUSPENSION:
            return decision
        charge = self._liwan_unsettled_charge()
        invoice = self._liwan_charge_invoice(charge)
        if not invoice:
            return AWAIT_INVOICE if charge.liwan_clock_resumes_on and self._liwan_invoice_to_come(today) else decision
        cheques = invoice._liwan_covering_cheques()
        return None if cheques is None or cheques else decision

    def _liwan_invoice_to_come(self, today):
        """Whether the hourly run can still invoice the due period: Finance is writable (a retained one is only read) and there
        is something to bill."""
        due = self._liwan_expected_period(strict=False) and self._liwan_due_charge(today)
        return bool(due) and due['amount'] > 0 and self.env['liwan.entitlement.service']._liwan_feature_write(FINANCE_FEATURE)

    def _liwan_bills_past_period(self, charge):
        """A touched period is billed as itself however late it is settled."""
        return bool(charge.liwan_clock_resumes_on) or super()._liwan_bills_past_period(charge)
