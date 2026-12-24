# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The pause of a subscription's grace or suspension clock while a received cheque for its invoice is not past its date.

What is waited for is always read from Finance's cheques (``account.move._liwan_cheques_awaited_until``). Two facts are
stored on the charge because nothing keeps them: the day up to which the deadline already counts the pause (Finance keeps no
trace of a settlement that was undone, so the days a bounced or cancelled cheque paused could not be read back from it) and
the last day served before a suspension. They also tell which periods were served because of a cheque and are billed as
themselves however late the money comes.
"""
from datetime import timedelta

from odoo import fields, models

from odoo.addons.liwan_subscriptions.models import gate
from odoo.addons.liwan_subscriptions.models.gated import GatedMixin
from odoo.addons.liwan_subscriptions.models.subscription_timers import (
    START_GRACE,
    SUSPEND,
)

DAY = timedelta(days=1)


class LiwanSubscriptionCharge(GatedMixin, models.Model):
    # The mixin is repeated because Python refuses to extend a class that carries it with one that does not (its instances
    # have a ``__dict__``); it adds no second check, the class order holds it once.
    _inherit = 'liwan.subscription.charge'

    # The first day the clock of this unpaid period runs again; the stored deadline of the subscription counts it already.
    liwan_clock_resumes_on = fields.Date(readonly=True, copy=False)
    # The last day of grace before the subscription was suspended for this unpaid period.
    liwan_served_until = fields.Date(readonly=True, copy=False)

    def _liwan_write_clock(self, **values):
        with gate.opened(self._name, self.ids):
            self.write(values)


class LiwanSubscription(models.Model):
    _inherit = 'liwan.subscription'

    def _liwan_clock_resumes_on(self):
        return self._liwan_unsettled_charge().liwan_clock_resumes_on or super()._liwan_clock_resumes_on()

    def _liwan_refresh_clock(self):
        """Move the deadline by the days the pause gained or lost since the last look: a new cheque adds the days up to the
        one after its date, and a cheque that is gone takes back the days that have not passed yet. A second call changes
        nothing. The caller holds the lock of the subscription."""
        super()._liwan_refresh_clock()
        charge = self._liwan_unsettled_charge()
        if not charge or self.status == 'ended':
            return
        today = self._liwan_today(self.company_id)
        awaited_until = self.env['account.move'].browse(charge.invoice_id).exists()._liwan_cheques_awaited_until()
        resumes_on = max(awaited_until + DAY, today) if awaited_until else today
        counted_until = max(charge.liwan_clock_resumes_on or today, today)
        if resumes_on != counted_until:
            charge._liwan_write_clock(liwan_clock_resumes_on=resumes_on)
            self._liwan_shift_deadline(resumes_on - counted_until, today)
        if self._liwan_clock_held(today) and self._liwan_timer_decision(today) == START_GRACE:
            # Started now, not when the pause ends: the days that ran before the cheque stay counted.
            self._liwan_perform_decision(START_GRACE, today)

    def _liwan_shift_deadline(self, shift, today):
        """Move the stored end of the grace or of the suspension, when one runs, by ``shift``. One that ended without its step
        (no job ran) has no day left, never fewer."""
        field = 'grace_ends_on' if self.grace_ends_on else 'suspension_ends_on'
        before = self[field]
        if before:
            self._liwan_write({field: max(before, today - DAY) + shift})
            self._liwan_log(
                'grace', 'system', old_date=before, new_date=self[field],
                detail=f'{field}: the clock runs again on {self._liwan_clock_resumes_on()}',
            )

    def _liwan_perform_decision(self, decision, today):
        """A suspension clears the grace date: the charge keeps it as the last day served."""
        if decision == SUSPEND:
            self._liwan_unsettled_charge()._liwan_write_clock(liwan_served_until=self.grace_ends_on)
        super()._liwan_perform_decision(decision, today)

    def _liwan_bills_past_period(self, charge):
        """A period is billed as itself when it fell due while the cheque of an earlier period was waited for, or when it was
        served to its end because of such a wait: its own cheque's, or that of the period before, settled after its end."""
        earlier = self.charge_ids.filtered('settlement') - charge
        start = charge.period_start
        if any(row.liwan_clock_resumes_on and start < min(row.liwan_clock_resumes_on, row.settled_on) for row in earlier):
            return True
        waited = charge.liwan_clock_resumes_on or any(row.period_end + DAY == start <= row.settled_on for row in earlier)
        return bool(waited and self._liwan_served_to_its_end(charge)) or super()._liwan_bills_past_period(charge)

    def _liwan_served_to_its_end(self, charge):
        """Whether the grace that runs, if any, reaches the end of the period of ``charge`` and no suspension fell in it."""
        end = charge.period_end
        return (not self.grace_ends_on or end <= self.grace_ends_on) and all(
            end <= row.liwan_served_until or (row.settled_on and row.settled_on <= charge.period_start)
            for row in self.charge_ids.filtered('liwan_served_until')
        )
