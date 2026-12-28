# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What the billing bridge calls, and the one place a payment moves the coverage.

A charge row exists only once an invoice is reported for a period or the period is settled without one; the charge that is
due is a computed value (``_liwan_due_charge``). The bridge reports what happened to its invoices: created, paid, voided,
refunded. Every report is idempotent, a payment is judged by the payment itself (no timer runs before it), and no report
raises for a business state: a payment that cannot move anything is stamped, announced to the seller and answered.

The caller of these methods holds the technical group ``group_subscriptions_billing`` (the bridge's own roles imply it);
they check nothing about who the caller is.
"""
from datetime import timedelta

from psycopg2 import IntegrityError

from odoo import api, models

from . import gate
from .errors import conflict, invalid
from .periods import CYCLE_MONTHS, next_period, period_end
from .subscription_charge import DUE
from .subscription_log import SERVED_PERIOD_PAID
from .subscription_timers import FEATURE

# What ``_liwan_report_invoice_paid`` answers.
APPLIED, ALREADY, UNKNOWN, ENDED_PAYMENT, MISMATCH, SETTLED = 'applied', 'already', 'unknown', 'ended_payment', 'mismatch', 'settled'
# Context key: the payment that settles the invoice is being handed over, and the team, the seller included, is told of it.
PAYMENT_HANDED_OVER = 'liwan_subscriptions_payment_handed_over'


def _is_invoice_id(invoice_id):
    return isinstance(invoice_id, int) and not isinstance(invoice_id, bool) and invoice_id >= 1


def _valid_invoice_id(invoice_id):
    if not _is_invoice_id(invoice_id):
        invalid('invoice_id', 'invoice_id must be a positive integer')


def _lines_key(lines):
    return sorted((item['product'].id, item['quantity'], item['unit_price']) for item in lines)


class LiwanSubscriptionBilling(models.Model):
    _inherit = 'liwan.subscription'

    # ---- hooks of the bridge ----

    def _liwan_invoicing_linked(self):
        """Whether a billing bridge invoices this subscription. False here: the grace clock then starts on the renewal
        date; the bridge answers True, and the clock then waits for the invoice, so a customer who was never invoiced is
        never suspended."""
        return False

    def _liwan_bills_past_period(self, charge):
        """Hook: whether a late settlement of ``charge`` pays for its own period instead of one that starts today: the period
        was served although it is unpaid. False here: a late payment re-anchors."""
        return False

    # ---- what is due ----

    def _liwan_next_period_start(self):
        """The first day of the period after the coverage: the day after it, or the later day the series restarts on."""
        start = self._liwan_coverage_end() + timedelta(days=1)
        return max(start, self.anchor_date) if self.anchor_date else start

    def _liwan_expected_period(self, strict=True):
        """``(start, end)`` of the period after the coverage; None (or 409 when ``strict``) when the paid-until day does
        not end a period of the series, and None while nothing is paid and the first period passes the calendar's end. A
        series that restarts after the paid-until day begins with its first period."""
        self.ensure_one()
        anchor = self.anchor_date or self.founding_ends_on
        covered = self.paid_until if self.paid_until and self.paid_until >= anchor else None
        period = next_period(anchor, CYCLE_MONTHS[self.cycle], covered)
        if period is None and strict and self.paid_until:
            conflict('period_mismatch', 'the paid-until day does not end a billing period')
        return period

    def _liwan_unsettled_charge(self):
        return self.charge_ids.filtered(lambda charge: not charge.settlement)[:1]

    def _liwan_billed_lines(self, end):
        """The lines billed in a period that ends on ``end``: a line is free only while its free day reaches the end."""
        return self.line_ids.filtered(lambda line: not (line.free_until and line.free_until >= end))

    def _liwan_due_charge(self, today=None, ahead=False):
        """The charge due now as a plain description, or None: ``{subscription, charge, sequence, period_start,
        period_end, due_on, lines: [{line, product, quantity, unit_price}], amount, currency}``. ``charge`` is the
        unsettled row whose invoice was voided, when there is one. Nothing is due while the renewal is stopped, the
        subscription ended, its invoice exists or no period is to come, nor before the period begins unless ``ahead`` asks
        for the next charge in advance (an invoice sent early so the customer can pay before the first billing day). 409
        ``period_mismatch`` when the paid-until day does not end a period. A pure read."""
        self.ensure_one()
        today = today or self._liwan_today(self.company_id)
        if self.status == 'ended' or self.renewal_stopped or self._liwan_founding_service_held():
            return None
        if self.charge_ids.filtered('coverage_pending'):
            return None
        open_charge = self._liwan_unsettled_charge()
        if open_charge.invoice_id:
            return None
        period = self._liwan_expected_period()
        if not period or (today < period[0] and not ahead):
            return None
        start, end = period
        lines = [
            {'line': line, 'product': line.product_id, 'quantity': line.quantity, 'unit_price': line.unit_price}
            for line in self._liwan_billed_lines(end)
        ]
        return {
            'subscription': self,
            'charge': open_charge,
            'sequence': open_charge.sequence if open_charge else max(self.charge_ids.mapped('sequence'), default=-1) + 1,
            'period_start': start, 'period_end': end, 'due_on': start,
            'lines': lines,
            'amount': self.currency_id.round(sum(item['quantity'] * item['unit_price'] for item in lines)),
            'currency': self.currency_id,
        }

    @api.model
    def _liwan_billing_subscriptions(self):
        """Every subscription of the company that can be invoiced: founding, active or suspended, renewal not stopped."""
        return self.search([('status', 'in', ('founding', 'active', 'suspended')), ('renewal_stopped', '=', False)])

    def _liwan_due_charges(self, today=None, ahead=False):
        """The charges to invoice now (or the next ones in advance, with ``ahead``), each with an amount above zero, for
        these subscriptions (none on an empty recordset: ``_liwan_billing_subscriptions`` lists them all). Under each lock,
        reconcile confirmed held coverage before quoting another invoice. A paid-until day ending no period is skipped and its seller is told
        once a day, so one broken record never stops the invoicing of the others. A due charge with nothing to bill is
        settled by the timers, not invoiced."""
        due = []
        for subscription in self:
            subscription._liwan_lock()
            subscription._liwan_reconcile_founding_coverage()
            day = today or subscription._liwan_today(subscription.company_id)
            if subscription.paid_until and subscription._liwan_expected_period(strict=False) is None:
                subscription._liwan_alert('period_mismatch', day, detail='the paid-until day ends no billing period')
                continue
            item = subscription._liwan_due_charge(day, ahead)
            if item and item['amount'] > 0:
                due.append(item)
        return due

    def _liwan_next_invoice_on(self):
        """The first day the next invoice of this subscription may be created, or None when none is to come."""
        self.ensure_one()
        if self.status == 'ended' or self.renewal_stopped or self._liwan_unsettled_charge().invoice_id:
            return None
        period = self._liwan_expected_period()
        return period and period[0]

    def _liwan_refund_allowed(self):
        """``{allowed, reason}``: a payment may be refunded before the first billing day (``within_founding``), when it
        arrived on an ended subscription (``payment_on_ended``: an invoice paid then, or prepaid money that is still held) and when a
        failed delivery marked it due while something paid is not refunded (``delivery_failed``); otherwise, after the first
        billing day, it may not."""
        self.ensure_one()
        permission = self._liwan_founding_financial_permission()
        if not permission['allowed']:
            return permission
        paid_on_ended = self.charge_ids.filtered(lambda charge: charge.paid_on_ended and not charge.refunded_on)
        if self.status == 'ended' and (paid_on_ended or (self._liwan_late_payment() and self._liwan_holds_unearned_money())):
            return {'allowed': True, 'reason': 'payment_on_ended'}
        if self._liwan_today(self.company_id) < self.founding_ends_on:
            return {'allowed': True, 'reason': 'within_founding'}
        if self.refund_due_at and self._liwan_refund_left():
            return {'allowed': True, 'reason': 'delivery_failed'}
        return {'allowed': False, 'reason': 'after_founding'}

    # ---- the charge rows ----

    def _liwan_new_charge(self, due, invoice_id=None, invoiced_on=None):
        """The charge row of ``due`` (the unsettled row of a voided invoice is reused) with its lines frozen as they are now."""
        self.ensure_one()
        values = {
            'period_start': due['period_start'], 'period_end': due['period_end'], 'due_on': due['due_on'],
            'invoice_id': invoice_id or False, 'invoiced_on': invoiced_on or False,
        }
        with gate.opened('liwan.subscription.charge'), gate.opened('liwan.subscription.charge.line'):
            charge = due['charge']
            if charge:
                charge.line_ids.unlink()
                charge.write(values)
            else:
                charge = self.env['liwan.subscription.charge'].create({
                    **values, 'subscription_id': self.id, 'sequence': due['sequence'], 'coverage_pending': False,
                })
            self.env['liwan.subscription.charge.line'].create([
                {
                    'charge_id': charge.id, 'line_id': item['line'].id, 'product_id': item['product'].id,
                    'quantity': item['quantity'], 'unit_price': item['unit_price'],
                }
                for item in due['lines']
            ])
        self.invalidate_recordset(['charge_ids'])
        return charge

    def _liwan_stamp_charge(self, charge, settlement, **values):
        with gate.opened('liwan.subscription.charge'):
            charge.write({'settlement': settlement, 'settled_on': self._liwan_today(self.company_id), **values})

    def _liwan_reconcile_founding_coverage(self):
        """Trusted billing/timer catch-up under the subscription lock; confirmation never reads financial data.

        Pending is consumed with coverage in the same transaction. Keep the original settlement fact/time and do not
        repeat the invoice payment or its log. A terminal or unconfirmed execution can never release coverage.
        """
        self.ensure_one()
        if self.status == 'ended' or self.refund_due_at:
            return
        execution = self._liwan_founding_execution_record()
        if not execution or execution.state != 'confirmed':
            return
        for charge in self.charge_ids.filtered('coverage_pending').sorted('sequence'):
            if charge.settlement and not (charge.refunded_on or charge.paid_on_ended):
                self._liwan_settle_charge(charge, charge.settlement, 'system')

    def _liwan_covered_period(self, charge, start, end, today, suspended):
        """``(start, end, anchor)`` the settlement on ``today`` of the due period ``start`` to ``end`` really covers: that
        period, with no new anchor, or the one that starts ``today`` and anchors the series there when the subscription
        is ``suspended`` or the due period is already over. When ``_liwan_bills_past_period`` keeps the period of ``charge``
        (its row, empty when there is none), the period stands however late, and only a subscription suspended past its end
        anchors the next one ``today``."""
        self.ensure_one()
        over = end < today
        if self._liwan_bills_past_period(charge):
            return start, end, today if suspended and over else None
        if suspended or over:
            return today, period_end(today, CYCLE_MONTHS[self.cycle], 0), today
        return start, end, None

    def _liwan_settle_charge(self, charge, settlement, trigger, reason=None, today=None):
        """Settle ``charge`` and move the coverage to its period end: founding or suspended becomes active, an active
        subscription's paid-until day moves, the grace and suspension dates clear. A reactivation after a suspension, or
        a payment whose period is already over, re-anchors: the paid period starts today, so the subscription is never
        active and overdue at once. When ``_liwan_bills_past_period`` keeps the period, the next one follows it, or starts
        today when the subscription was suspended after that period's end. A charge that is not the period after the coverage
        is stamped and announced, and nothing moves. Answers ``applied`` or ``mismatch``."""
        self.ensure_one()
        today = today or self._liwan_today(self.company_id)
        if self._liwan_founding_service_held():
            # Financial facts are never rejected because service is fenced. No activation or coverage is awarded.
            self._liwan_stamp_charge(charge, settlement, coverage_pending=True)
            self._liwan_log('payment' if settlement == 'paid' else 'manual_cover', trigger, reason, charge=charge)
            self._liwan_log('alert', 'system', detail='payment recorded while founding service is held', charge=charge)
            self._liwan_settle_delivery_clock()
            return APPLIED
        expected = self._liwan_expected_period(strict=False)
        if expected != (charge.period_start, charge.period_end):
            if not charge.coverage_pending:
                self._liwan_stamp_charge(charge, settlement)
            self._liwan_log('alert', trigger, detail=f'charge period {charge.period_start} is not the next period', charge=charge)
            self._liwan_notify('period_mismatch', today, step=charge.id, customer=False)
            return MISMATCH
        start, end, anchor = self._liwan_covered_period(
            charge, charge.period_start, charge.period_end, today, self.status == 'suspended',
        )
        values = {'paid_until': end, 'grace_ends_on': False, 'suspension_ends_on': False}
        if anchor:
            values['anchor_date'] = anchor
        before = self.paid_until
        pending = charge.coverage_pending
        if pending:
            with gate.opened('liwan.subscription.charge'):
                charge.write({'period_start': start, 'period_end': end, 'coverage_pending': False})
        else:
            self._liwan_stamp_charge(charge, settlement, period_start=start, period_end=end)
        if self.status == 'active':
            self._liwan_write(values)
            if not pending:
                self._liwan_log(
                    'manual_cover' if settlement == 'manual' else 'payment', trigger, reason, old_date=before, new_date=end,
                    charge=charge,
                )
        else:
            self._liwan_transition('active', trigger, reason, values, charge)
            self._liwan_notify('activated', today, step=charge.id)
        return APPLIED

    # ---- reports of the bridge ----

    def _liwan_report_invoice_created(self, due, invoice_id):
        """An invoice was created for ``due`` (a description from ``_liwan_due_charge``): the charge row takes the invoice
        and its lines freeze; a renewal is queued for its automatic charge. The same invoice again changes nothing. 409
        ``conflict`` when the invoice belongs to another charge, the charge already has another invoice, the description is
        stale, or the subscription ended."""
        self.ensure_one()
        _valid_invoice_id(invoice_id)
        Charge = self.env['liwan.subscription.charge']
        taken = Charge.search([('invoice_id', '=', invoice_id)], limit=1)
        if taken:
            return self._liwan_same_invoice(taken, due)
        self._liwan_lock()
        if self.status == 'ended':
            conflict('ended', 'an ended subscription is not invoiced')
        self._liwan_reconcile_founding_coverage()
        today = self._liwan_today(self.company_id)
        fresh = self._liwan_due_charge(today, ahead=True)
        if fresh is None and self._liwan_unsettled_charge().invoice_id:
            conflict('charge_invoiced', 'this charge already has another invoice')
        if fresh is None or (fresh['sequence'], fresh['period_start'], fresh['period_end'], _lines_key(fresh['lines'])) != (
            due['sequence'], due['period_start'], due['period_end'], _lines_key(due.get('lines', [])),
        ):
            conflict('stale_charge', 'the charge changed since it was read')
        try:
            with self.env.cr.savepoint():
                charge = self._liwan_new_charge(fresh, invoice_id, today)
        except IntegrityError:
            return self._liwan_same_invoice(Charge.search([('invoice_id', '=', invoice_id)], limit=1), due)
        self._liwan_log('invoice', 'system', detail=f'invoice {invoice_id}', charge=charge, invoice_id=invoice_id)
        charge._liwan_autocharge_queue()
        return charge

    def _liwan_same_invoice(self, charge, due):
        """The charge that already carries the invoice when it is this very charge, else 409."""
        if charge and charge.subscription_id == self and charge.sequence == due['sequence']:
            return charge
        return conflict('invoice_taken', 'this invoice belongs to another charge')

    @api.model
    def _liwan_report_invoice_paid(self, invoice_id):
        """An invoice was paid. ``applied``: the coverage moved (or an earlier manual cover took the payment);
        ``already``: reported before; ``ended_payment``: the subscription ended first, so the payment is stamped, marked
        as due for refund and told to the team, or only to the seller when the team knows already that such money is held; a payment of a period that was
        settled by hand and delivered, or served unpaid (``_liwan_served_unpaid``), is settled money, ``applied`` as on a live subscription; ``unknown``: no charge carries this invoice (a
        voided one tells the seller); ``mismatch``: the charge is not the next period, stamped and announced. Never raises for business state."""
        if not _is_invoice_id(invoice_id):
            return UNKNOWN
        charge = self.env['liwan.subscription.charge'].search([('invoice_id', '=', invoice_id)], limit=1)
        if not charge:
            self._liwan_alert_voided_payment(invoice_id)
            return UNKNOWN
        subscription = charge.subscription_id
        subscription._liwan_lock()
        charge.invalidate_recordset()
        if charge.settlement == 'paid' or charge.refunded_on:
            subscription._liwan_payment_given_back()
            return ALREADY
        today = subscription._liwan_today(subscription.company_id)
        ended = subscription.status == 'ended'
        served_unpaid = subscription._liwan_served_unpaid(charge)
        if ended and not served_unpaid and (charge.settlement != 'manual' or subscription._liwan_delivery_had_failed()):
            # Behind a mark the team knows of the money held so far, on this invoice too; one that is only left over told nobody of this payment.
            known = subscription.ended_refund_due and (
                subscription._liwan_holds_unearned_money() or charge in subscription.prepaid_charge_ids
            )
            subscription._liwan_stamp_charge(charge, 'paid', paid_on_ended=True)
            subscription._liwan_log('payment', 'invoice_paid', 'payment on an ended subscription', charge=charge)
            if not known:
                subscription._liwan_mark_payment_on_ended()
            elif not self.env.context.get(PAYMENT_HANDED_OVER):
                subscription._liwan_notify('payment_on_ended', today, step=charge.id)
            return ENDED_PAYMENT
        if charge.settlement == 'manual':
            subscription._liwan_stamp_charge(charge, 'paid', settled_on=charge.settled_on)
            subscription._liwan_log('payment', 'invoice_paid', 'invoice settled after a manual cover', charge=charge)
            subscription._liwan_notify('double_payment', today, step=charge.id)
            return APPLIED
        if ended:
            # Judged before the stamp: money held beside this period is known already, what came on top of its invoice is not.
            known = subscription.ended_refund_due and subscription._liwan_holds_unearned_money()
            subscription._liwan_stamp_charge(charge, 'paid')
            subscription._liwan_log('payment', 'invoice_paid', detail=SERVED_PERIOD_PAID, charge=charge)
            subscription._liwan_notify('owed_invoice_paid', today, step=charge.id)
            if not self.env.context.get(PAYMENT_HANDED_OVER):
                if not known:
                    subscription._liwan_mark_payment_on_ended()
                elif subscription._liwan_refund_owed_now():
                    subscription._liwan_notify('payment_on_ended', today, step=charge.id)
            subscription._liwan_payment_given_back()
            return APPLIED
        return subscription._liwan_settle_charge(charge, 'paid', 'invoice_paid')

    @api.model
    def _liwan_alert_voided_payment(self, invoice_id):
        """A payment of an invoice no charge carries: when it is one that was voided, the seller is told."""
        voided = self.env['liwan.subscription.log'].search([('kind', '=', 'void'), ('invoice_id', '=', invoice_id)], limit=1)
        if voided:
            subscription = voided.subscription_id
            subscription._liwan_alert(
                'unknown_payment', subscription._liwan_today(subscription.company_id), invoice_id, f'payment of the voided invoice {invoice_id}',
            )

    @api.model
    def _liwan_report_invoice_voided(self, invoice_id):
        """An invoice was voided. An unsettled charge loses the invoice and the grace clock that ran on it (the voided
        number stays in the log); ``settled``: the charge was settled already, nothing changes and the seller is told;
        ``already``: reported before; ``unknown``."""
        if not _is_invoice_id(invoice_id):
            return UNKNOWN
        charge = self.env['liwan.subscription.charge'].search([('invoice_id', '=', invoice_id)], limit=1)
        if not charge:
            seen = self.env['liwan.subscription.log'].search_count([('kind', '=', 'void'), ('invoice_id', '=', invoice_id)])
            return ALREADY if seen else UNKNOWN
        subscription = charge.subscription_id
        subscription._liwan_lock()
        charge.invalidate_recordset()
        if charge.settlement:
            subscription._liwan_alert(
                'void_after_settlement', subscription._liwan_today(subscription.company_id), charge.id,
                f'invoice {invoice_id} was voided after its charge was settled',
            )
            return SETTLED
        values = {'invoice_id': False, 'invoiced_on': False}
        if charge.autocharge_state == DUE:
            values['autocharge_state'] = False  # Nothing was asked yet; one already requested is judged by its own run.
        with gate.opened('liwan.subscription.charge'):
            charge.write(values)
        if subscription.grace_ends_on:
            subscription._liwan_write({'grace_ends_on': False})
        subscription._liwan_log('void', 'system', detail=f'invoice {invoice_id}', charge=charge, invoice_id=invoice_id)
        return APPLIED

    @api.model
    def _liwan_report_invoice_refunded(self, invoice_id):
        """A paid invoice was refunded: the charge is marked, and when it is the latest settled period of a live
        subscription the subscription ends (a refunded period is not delivered). A refund of an older period only tells
        the seller. A charge that was never paid by this invoice is not a refund: it is ignored and announced
        (``unknown``). ``already`` when reported before, ``unknown`` when no charge carries the invoice."""
        if not _is_invoice_id(invoice_id):
            return UNKNOWN
        charge = self.env['liwan.subscription.charge'].search([('invoice_id', '=', invoice_id)], limit=1)
        if not charge:
            return UNKNOWN
        subscription = charge.subscription_id
        subscription._liwan_lock()
        charge.invalidate_recordset()
        today = subscription._liwan_today(subscription.company_id)
        if charge.refunded_on:
            return ALREADY
        if charge.settlement != 'paid':
            subscription._liwan_alert('refund_ignored', today, charge.id, f'refund of the unpaid invoice {invoice_id}')
            return UNKNOWN
        with gate.opened('liwan.subscription.charge'):
            charge.write({'refunded_on': today, 'coverage_pending': False})
        subscription._liwan_log('refund', 'system', detail=f'invoice {invoice_id}', charge=charge, invoice_id=invoice_id)
        latest = max(subscription.charge_ids.filtered('settlement').mapped('sequence'))
        if subscription.status != 'ended':
            if charge.sequence != latest:
                subscription._liwan_notify('refund_old_period', today, step=charge.id)
            elif subscription._liwan_founding_financial_fact():
                subscription._liwan_transition('ended', 'system', 'refund', charge=charge)
        subscription._liwan_clear_refund_mark()
        return APPLIED

    def _liwan_clear_refund_mark(self):
        """After a refund, under the lock of the caller: drop the refund mark when nothing is left to refund. While the mark is that
        of late money, the clock of the failed delivery stops once no settled period is left for it to announce."""
        self.ensure_one()
        if not self._liwan_refund_left():
            # Nothing is left to refund, so the mark goes; a live subscription that is still failed keeps its clock.
            values = {'refund_due_at': False}
            if self.status == 'ended':
                values['delivery_failed_at'] = False
            self._liwan_write(values)
        elif self._liwan_late_payment() and not self._liwan_holds_settled_money():
            self._liwan_write({'delivery_failed_at': False})

    def _liwan_payment_given_back(self, *, refunded=False):
        """Money no charge counts was refunded or settled a served period, under the lock of the caller: a refund mark with nothing left goes. Without a
        mark nothing changes: clearing would also stop the clock of an ended subscription, and its 72 hours would never end
        with the notice that nothing is left to refund. ``refunded`` is a trusted report of actual returned money and seals
        unresolved founding authority even when only part was returned and no refund mark exists yet."""
        self.ensure_one()
        if refunded:
            self._liwan_founding_financial_fact()
        if self.refund_due_at:
            self._liwan_clear_refund_mark()

    # ---- money that arrives after the end ----

    def _liwan_refund_left(self):
        """Whether something is still to be given back: the money no period stands for and, unless the subscription ended without
        a failed delivery, the money of the settled periods. One paid and delivered before the end is not owed back."""
        self.ensure_one()
        if self.status == 'ended' and not self._liwan_delivery_had_failed():
            return self._liwan_holds_unearned_money()
        return self._liwan_has_refundable_payment()

    def _liwan_refund_owed_now(self):
        """Whether something is owed back that waits for no clock: what is left, but only the money no period stands for while the
        clock of a failed delivery runs, which announces the settled periods itself."""
        self.ensure_one()
        return self._liwan_holds_unearned_money() if self.delivery_failed_at else self._liwan_refund_left()

    def _liwan_apply_prepayment(self):
        """Hook: settle the invoice of the unsettled charge with the prepaid money. Nothing here; the bridge that hands payments
        over does it."""

    def _liwan_delivery_had_failed(self):
        """Whether a failed delivery stands behind the settled periods: its clock runs, or stopped after the end and left the
        state."""
        self.ensure_one()
        return bool(self.delivery_failed_at) or self.delivery_state == 'failed'

    def _liwan_served_unpaid(self, charge):
        """Whether ``charge`` is an unpaid period that was served all the same (``_liwan_bills_past_period``) and whose delivery
        had not failed: money on its invoice settles it, also after the end, and is not owed back."""
        self.ensure_one()
        return bool(charge) and not charge.settlement and self._liwan_bills_past_period(charge) and not self._liwan_delivery_had_failed()

    def _liwan_receive_payment(self):
        """A payment was just handed to this subscription, under the lock of the caller: the invoice that waits takes what it
        needs, and after the end all that goes to no served period is late money. An arrival is told once: when it pays the invoice and no mark stood, the
        report of that invoice marks and tells it already. One that a served period took whole is only logged."""
        self.ensure_one()
        before, waiting = self._liwan_late_payment(), self._liwan_unsettled_charge()
        served = self.status == 'ended' and self._liwan_served_unpaid(waiting)
        self.with_context(**{PAYMENT_HANDED_OVER: True})._liwan_apply_prepayment()
        if served and not self._liwan_refund_owed_now():
            if not waiting.settlement and waiting in self._liwan_held_payments()[1]:
                self._liwan_log('payment', 'system', detail=SERVED_PERIOD_PAID, charge=waiting)
            self._liwan_payment_given_back()
        elif self._liwan_late_payment() == before:
            self._liwan_mark_payment_on_ended()

    def _liwan_mark_payment_on_ended(self):
        """Money just arrived, under the lock of the caller: when the subscription has ended, it is due for refund at once, with
        no 72 hours to wait, and the team is told. The clock of a failed delivery goes on only when money is held for a settled
        period, which it owes as well. Nothing is announced while the feature is closed: the hourly run does it when it opens."""
        self.ensure_one()
        if self.status != 'ended' or not self._liwan_refund_owed_now():
            return
        values = {'refund_due_at': self.refund_due_at or self._liwan_now()}
        if not self._liwan_holds_settled_money():
            values['delivery_failed_at'] = False
        self._liwan_write(values)
        self._liwan_log('refund_due', 'system', detail='payment on an ended subscription')
        if self.env['liwan.entitlement.service']._liwan_feature_write(FEATURE):
            self._liwan_tell_payment_on_ended()

    def _liwan_late_payment(self):
        """The log row of the money that arrived last after the end, while it is what the refund mark stands for: nothing once
        the mark is gone, or once the clock of a failed delivery made or confirmed it (a ``timer`` row)."""
        self.ensure_one()
        Log = self.env['liwan.subscription.log']
        if not self.ended_refund_due:
            return Log
        last = Log.search([('subscription_id', '=', self.id), ('kind', '=', 'refund_due')], order='id desc', limit=1)
        return last.filtered(lambda row: row.trigger == 'system')

    def _liwan_tell_payment_on_ended(self):
        """Tell the team, once per arrival, of the money that arrived after the end, while it is still to be given back. The mark
        is never dropped here: what an accountant does may be undone, and only a refund that was recorded or reported clears it."""
        self.ensure_one()
        arrival = self._liwan_late_payment()
        if arrival and self._liwan_refund_owed_now():
            self.with_company(self.company_id)._liwan_notify_team('payment_on_ended', arrival.at.date(), arrival.id)
