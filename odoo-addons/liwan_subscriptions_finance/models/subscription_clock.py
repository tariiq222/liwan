# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The pause of a subscription's grace or suspension clock while a received cheque for its invoice is not past its date.

What is waited for is always read from Finance's cheques (``account.move._liwan_cheques_awaited_until``). The one stored
fact is ``liwan_clock_resumes_on``, the day up to which the deadline already counts the pause: Finance keeps no trace of a
settlement that was undone, so the days a bounced or cancelled cheque paused could not be read back from it.
"""
from datetime import timedelta

from odoo import fields, models

from odoo.addons.liwan_subscriptions.models import gate
from odoo.addons.liwan_subscriptions.models.gated import GatedMixin
from odoo.addons.liwan_subscriptions.models.subscription_timers import START_GRACE


class LiwanSubscriptionCharge(GatedMixin, models.Model):
    # The mixin is repeated because Python refuses to extend a class that carries it with one that does not (its instances
    # have a ``__dict__``); it adds no second check, the class order holds it once.
    _inherit = 'liwan.subscription.charge'

    # The first day the clock of this unpaid period runs again; the stored deadline of the subscription counts it already.
    liwan_clock_resumes_on = fields.Date(readonly=True, copy=False)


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
        resumes_on = max(awaited_until + timedelta(days=1), today) if awaited_until else today
        counted_until = max(charge.liwan_clock_resumes_on or today, today)
        if resumes_on != counted_until:
            with gate.opened(charge._name, charge.ids):
                charge.liwan_clock_resumes_on = resumes_on
            self._liwan_shift_deadline(resumes_on - counted_until, resumes_on)
        if self._liwan_clock_held(today) and self._liwan_timer_decision(today) == START_GRACE:
            # Started now, not when the pause ends: the days that ran before the cheque stay counted.
            self._liwan_perform_decision(START_GRACE, today)

    def _liwan_shift_deadline(self, shift, resumes_on):
        """Move the stored end of the grace or of the suspension, when one runs, by ``shift``."""
        field = 'grace_ends_on' if self.grace_ends_on else 'suspension_ends_on'
        before = self[field]
        if before:
            self._liwan_write({field: before + shift})
            self._liwan_log(
                'grace', 'system', old_date=before, new_date=self[field], detail=f'{field}: the clock runs again on {resumes_on}',
            )
