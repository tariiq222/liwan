# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, timedelta

from odoo.tests import tagged

from .common import LiwanSubscriptionsCase
from odoo.addons.liwan_subscriptions.models.periods import (
    CYCLE_MONTHS,
    next_period,
    period_end,
    period_index,
    period_start,
)


@tagged('post_install', '-at_install', 'liwan')
class TestPeriodArithmetic(LiwanSubscriptionsCase):

    def test_a_period_starts_from_the_anchor_never_from_the_previous_start(self):
        anchor = date(2027, 1, 31)
        starts = [period_start(anchor, 1, index) for index in range(4)]
        self.assertEqual(starts, [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)])
        self.assertEqual(period_end(anchor, 1, 0), date(2027, 2, 27))
        self.assertEqual(period_end(anchor, 1, 1), date(2027, 3, 30))

    def test_leap_years(self):
        anchor = date(2028, 2, 29)
        self.assertEqual(period_start(anchor, 12, 1), date(2029, 2, 28))
        self.assertEqual(period_start(anchor, 12, 4), date(2032, 2, 29))
        self.assertEqual(period_end(anchor, 12, 0), date(2029, 2, 27))
        self.assertEqual(period_end(date(2027, 2, 28), 12, 0), date(2028, 2, 27))

    def test_quarters(self):
        anchor = date(2027, 11, 30)
        self.assertEqual(
            [period_start(anchor, CYCLE_MONTHS['quarterly'], index) for index in range(3)],
            [date(2027, 11, 30), date(2028, 2, 29), date(2028, 5, 30)],
        )

    def test_the_period_after_the_coverage(self):
        anchor = date(2027, 1, 31)
        self.assertEqual(next_period(anchor, 1, None), (date(2027, 1, 31), date(2027, 2, 27)))
        self.assertEqual(next_period(anchor, 1, date(2027, 2, 27)), (date(2027, 2, 28), date(2027, 3, 30)))
        self.assertIsNone(next_period(anchor, 1, date(2027, 2, 20)))
        self.assertEqual(period_index(anchor, 1, date(2027, 3, 31)), 2)
        self.assertIsNone(period_index(anchor, 1, date(2027, 3, 30)))

    def test_a_period_past_the_end_of_the_calendar_is_no_period(self):
        for months in CYCLE_MONTHS.values():
            self.assertIsNone(next_period(date.max, months, None), months)
        self.assertEqual(next_period(date(9999, 11, 30), 1, None), (date(9999, 11, 30), date(9999, 12, 29)))
        self.assertIsNone(next_period(date(9999, 11, 30), 1, date(9999, 12, 29)))
        self.assertIsNone(next_period(date(9999, 10, 31), 1, date(9999, 12, 20)))
        self.assertEqual(next_period(date(9998, 12, 31), 12, None), (date(9998, 12, 31), date(9999, 12, 30)))
        self.assertIsNone(next_period(date(9999, 1, 1), 12, None))

    def test_a_subscription_bills_from_its_anchor_through_the_payments(self):
        subscription = self.make(cycle='monthly', founding_in=21)
        self.assertEqual(subscription.founding_ends_on, date(2027, 1, 31))
        ends = []
        for _ in range(3):
            self.today = subscription.renewal_date
            self.assertEqual(self.pay(subscription), 'applied')
            ends.append(subscription.paid_until)
        self.assertEqual(ends, [date(2027, 2, 27), date(2027, 3, 30), date(2027, 4, 29)])
        self.assertEqual(subscription.charge_ids.sorted('sequence').mapped('sequence'), [0, 1, 2])


@tagged('post_install', '-at_install', 'liwan')
class TestDueCharges(LiwanSubscriptionsCase):

    def test_the_first_charge_is_due_on_the_first_billing_day(self):
        subscription = self.make()
        self.assertIsNone(subscription._liwan_due_charge(self.today))
        self.assertEqual(subscription._liwan_next_invoice_on(), subscription.founding_ends_on)
        due = subscription._liwan_due_charge(subscription.founding_ends_on)
        self.assertEqual(
            (due['sequence'], due['period_start'], due['period_end'], due['due_on'], due['amount']),
            (0, subscription.founding_ends_on, period_end(subscription.founding_ends_on, 1, 0), subscription.founding_ends_on, 700.0),
        )
        self.assertEqual(len(due['lines']), 2)
        self.assertEqual([item['sequence'] for item in subscription._liwan_due_charges(subscription.founding_ends_on)], [0])

    def test_the_next_charge_can_be_read_in_advance(self):
        subscription = self.make()
        self.assertIsNone(subscription._liwan_due_charge(self.today))
        self.assertEqual(subscription._liwan_due_charge(self.today, ahead=True)['sequence'], 0)
        self.assertEqual(subscription._liwan_due_charges(self.today, ahead=True)[0]['subscription'], subscription)

    def test_the_due_charges_of_the_company_are_listed_with_an_amount_only(self):
        due_one = self.make(founding_in=0)
        later = self.make(founding_in=20)
        free = self.make(founding_in=0, lines=[{'product_id': self.crm.id, 'quantity': 1, 'unit_price': 0.0}])
        listed = {item['subscription'].id for item in due_one._liwan_due_charges(self.today)}
        self.assertEqual(listed & {due_one.id, later.id, free.id}, {due_one.id})
        everyone = {
            item['subscription'].id for item in self.env['liwan.subscription']._liwan_billing_subscriptions()._liwan_due_charges(self.today)
        }
        self.assertIn(due_one.id, everyone)
        self.assertNotIn(later.id, everyone)
        self.assertNotIn(free.id, everyone)

    def test_a_line_is_free_until_its_free_day_reaches_the_end_of_the_period(self):
        subscription = self.make(founding_in=0)
        end = period_end(self.today, 1, 0)
        specs = self.default_lines()
        specs[1]['free_until'] = end
        subscription._liwan_set_lines(specs, 'trial', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        due = subscription._liwan_due_charge(self.today)
        self.assertEqual((len(due['lines']), due['amount']), (1, 500.0))
        specs[1]['free_until'] = end - timedelta(days=1)
        subscription._liwan_set_lines(specs, 'trial shorter', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        due = subscription._liwan_due_charge(self.today)
        self.assertEqual((len(due['lines']), due['amount']), (2, 700.0))

    def test_nothing_is_due_while_stopped_ended_or_invoiced(self):
        subscription = self.make(founding_in=0)
        self.bill(subscription)
        self.assertIsNone(subscription._liwan_due_charge(self.today))
        self.assertIsNone(subscription._liwan_next_invoice_on())
        stopped = self.make(founding_in=5)
        stopped._liwan_stop_renewal('x')
        self.assertIsNone(stopped._liwan_due_charge(stopped.founding_ends_on))
        ended = self.make(founding_in=0)
        ended._liwan_end('x')
        self.assertIsNone(ended._liwan_due_charge(self.today))
        self.assertIsNone(ended._liwan_next_invoice_on())


@tagged('post_install', '-at_install', 'liwan')
class TestInvoiceReports(LiwanSubscriptionsCase):

    def test_an_invoice_created_freezes_the_lines_of_the_charge(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription, 7001)
        self.assertEqual((charge.invoice_id, charge.invoiced_on, charge.settlement), (7001, self.today, False))
        self.assertEqual(sorted(charge.line_ids.mapped('quantity')), [5, 5])
        self.assertEqual(self.log_kinds(subscription)[-1], 'invoice')
        subscription._liwan_report_invoice_paid(7001)
        revision = subscription.revision
        specs = self.default_lines()
        specs[0].update(quantity=9, unit_price=1.0)
        subscription._liwan_set_lines(specs, 'later', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.assertEqual(sorted(charge.line_ids.mapped('unit_price')), [40.0, 100.0])
        self.assertEqual(subscription.revision, revision + 1)

    def test_the_same_invoice_again_changes_nothing(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription, 7002)
        due = {'sequence': 0, 'period_start': charge.period_start, 'period_end': charge.period_end}
        revision = subscription.revision
        self.assertEqual(subscription._liwan_report_invoice_created(due, 7002), charge)
        self.assertEqual((subscription.revision, len(subscription.charge_ids), len(subscription.log_ids)), (revision, 1, 2))

    def test_other_invoices_for_the_same_charge_or_the_same_invoice_for_another_charge_raise(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription, 7003)
        due = {'sequence': 0, 'period_start': charge.period_start, 'period_end': charge.period_end}
        self.refused(lambda: subscription._liwan_report_invoice_created(due, 7004), 409, 'conflict', reason='charge_invoiced')
        other = self.make(founding_in=0)
        other_due = other._liwan_due_charge(self.today)
        self.refused(lambda: other._liwan_report_invoice_created(other_due, 7003), 409, 'conflict', reason='invoice_taken')

    def test_a_stale_description_an_ended_subscription_and_a_bad_invoice_number_raise(self):
        subscription = self.make(founding_in=0)
        due = subscription._liwan_due_charge(self.today)
        self.refused(lambda: subscription._liwan_report_invoice_created({**due, 'period_end': self.day(99)}, 7010), 409, 'conflict', reason='stale_charge')
        for bad in (0, -1, '5', True, None):
            self.refused(lambda bad=bad: subscription._liwan_report_invoice_created(due, bad), 422, 'invalid', field='invoice_id')
        subscription._liwan_end('x')
        self.refused(lambda: subscription._liwan_report_invoice_created(due, 7011), 409, 'conflict', reason='ended')

    def test_an_invoice_may_be_created_in_advance_and_paid_before_the_first_billing_day(self):
        subscription = self.make()
        charge = self.bill(subscription, 7020)
        self.assertEqual(subscription._liwan_report_invoice_paid(7020), 'applied')
        self.assertEqual((subscription.status, subscription.paid_until), ('active', period_end(subscription.founding_ends_on, 1, 0)))
        self.assertEqual(charge.settlement, 'paid')
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'within_founding'})


@tagged('post_install', '-at_install', 'liwan')
class TestPayments(LiwanSubscriptionsCase):

    def test_a_payment_is_applied_once(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription, 7100)
        self.assertEqual(subscription._liwan_report_invoice_paid(7100), 'applied')
        revision, paid_until = subscription.revision, subscription.paid_until
        self.assertEqual(subscription._liwan_report_invoice_paid(7100), 'already')
        self.assertEqual((subscription.revision, subscription.paid_until, charge.settled_on), (revision, paid_until, self.today))

    def test_an_active_subscription_moves_its_coverage_one_period_per_payment(self):
        subscription = self.active()
        first = subscription.paid_until
        self.today = subscription.renewal_date
        self.assertEqual(self.pay(subscription), 'applied')
        self.assertEqual(subscription.paid_until, period_end(subscription.founding_ends_on, 1, 1))
        self.assertGreater(subscription.paid_until, first)
        self.assertFalse(subscription.anchor_date)

    def test_a_payment_clears_the_grace_clock(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        charge = self.bill(subscription)
        subscription._liwan_settle_timers()
        self.assertTrue(subscription.grace_ends_on)
        subscription._liwan_report_invoice_paid(charge.invoice_id)
        self.assertFalse(subscription.grace_ends_on)

    def test_a_late_payer_is_never_active_and_overdue_on_the_same_day(self):
        subscription = self.make(cycle='monthly')
        self.today = subscription.founding_ends_on
        charge = self.bill(subscription)
        self.settings.grace_days = 90
        subscription._liwan_settle_timers()
        self.today = subscription.founding_ends_on + timedelta(days=60)
        self.assertEqual(subscription.status, 'founding')
        subscription._liwan_report_invoice_paid(charge.invoice_id)
        self.assertEqual(subscription.status, 'active')
        self.assertEqual(subscription.anchor_date, self.today)
        self.assertEqual(subscription.paid_until, period_end(self.today, 1, 0))
        self.assertEqual((charge.period_start, charge.period_end), (self.today, subscription.paid_until))
        self.assertFalse(subscription._liwan_is_overdue(self.today))
        self.today = subscription.renewal_date
        self.assertEqual(self.bill(subscription).period_start, subscription.renewal_date)

    def test_a_reactivation_after_a_suspension_starts_the_paid_period_on_the_payment_day(self):
        subscription = self.active()
        self.today = subscription.renewal_date
        charge = self.bill(subscription)
        subscription._liwan_settle_timers()
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'suspended')
        self.today += timedelta(days=3)
        subscription._liwan_report_invoice_paid(charge.invoice_id)
        self.assertEqual((subscription.status, subscription.anchor_date), ('active', self.today))
        self.assertEqual(subscription.paid_until, period_end(self.today, 1, 0))

    def test_a_payment_on_an_ended_subscription_is_stamped_announced_and_refundable(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription, 7200)
        subscription._liwan_end('gone')
        before = (subscription.status, subscription.paid_until, subscription.revision)
        self.assertEqual(subscription._liwan_report_invoice_paid(7200), 'ended_payment')
        self.assertEqual((subscription.status, subscription.paid_until, subscription.revision), before)
        self.assertEqual((charge.settlement, charge.settled_on), ('paid', self.today))
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'payment_on_ended'})
        self.assertEqual(subscription._liwan_report_invoice_paid(7200), 'already')
        told = subscription.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('kind', '=', 'payment_on_ended'),
        ])
        self.assertEqual((told.mapped('audience'), subscription.refund_due_at), (['team'], self.moment))
        self.assertEqual(subscription._liwan_report_invoice_refunded(7200), 'applied')
        self.assertFalse(subscription.refund_due_at)

    def test_an_unknown_invoice_is_answered_and_never_raises(self):
        self.assertEqual(self.env['liwan.subscription']._liwan_report_invoice_paid(987654), 'unknown')

    def test_a_charge_that_is_not_the_next_period_is_stamped_and_announced(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription, 7300)
        with self.env.cr.savepoint():
            self.env.cr.execute('UPDATE liwan_subscription_charge SET period_start = period_start + 1 WHERE id = %s', (charge.id,))
        charge.invalidate_recordset()
        self.assertEqual(subscription._liwan_report_invoice_paid(7300), 'mismatch')
        self.assertEqual((subscription.status, subscription.paid_until, charge.settlement), ('founding', False, 'paid'))
        self.assertTrue(subscription.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('kind', '=', 'period_mismatch'),
        ]))

    def test_a_charge_with_nothing_to_bill_is_settled_free_by_the_timer(self):
        subscription = self.make(founding_in=0, lines=[{'product_id': self.crm.id, 'quantity': 1, 'unit_price': 0.0}])
        self.assertEqual(subscription._liwan_timer_decision(self.today), 'settle_free')
        subscription._liwan_settle_timers()
        self.assertEqual((subscription.status, subscription.charge_ids.settlement, subscription.charge_ids.invoice_id), ('active', 'free', 0))
        self.assertFalse(subscription.grace_ends_on)


@tagged('post_install', '-at_install', 'liwan')
class TestVoidAndRefund(LiwanSubscriptionsCase):

    def test_a_voided_invoice_frees_the_charge_for_a_new_one_and_remembers_the_number(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription, 7400)
        subscription._liwan_settle_timers()
        self.assertTrue(subscription.grace_ends_on)
        self.assertEqual(subscription._liwan_report_invoice_voided(7400), 'applied')
        self.assertEqual((charge.invoice_id, charge.invoiced_on, subscription.grace_ends_on), (0, False, False))
        self.assertEqual(subscription._liwan_report_invoice_voided(7400), 'already')
        due = subscription._liwan_due_charge(self.today)
        self.assertEqual(due['charge'], charge)
        again = subscription._liwan_report_invoice_created(due, 7401)
        self.assertEqual((again, again.sequence, again.invoice_id), (charge, 0, 7401))

    def test_a_payment_of_a_voided_invoice_is_never_silent(self):
        subscription = self.make(founding_in=0)
        self.bill(subscription, 7410)
        subscription._liwan_report_invoice_voided(7410)
        self.assertEqual(subscription._liwan_report_invoice_paid(7410), 'unknown')
        self.assertEqual(subscription.status, 'founding')
        self.assertTrue(subscription.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('kind', '=', 'unknown_payment'),
        ]))

    def test_voiding_a_settled_charge_changes_nothing_and_tells_the_seller(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription, 7420)
        subscription._liwan_report_invoice_paid(7420)
        self.assertEqual(subscription._liwan_report_invoice_voided(7420), 'settled')
        self.assertEqual((charge.invoice_id, charge.settlement, subscription.status), (7420, 'paid', 'active'))
        self.assertTrue(subscription.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('kind', '=', 'void_after_settlement'),
        ]))

    def test_an_unknown_voided_invoice_is_answered(self):
        self.assertEqual(self.env['liwan.subscription']._liwan_report_invoice_voided(555), 'unknown')

    def test_a_refund_ends_the_subscription_and_marks_the_charge(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription, 7430)
        subscription._liwan_report_invoice_paid(7430)
        self.assertEqual(subscription._liwan_report_invoice_refunded(7430), 'applied')
        self.assertEqual((subscription.status, charge.refunded_on), ('ended', self.today))
        self.assertEqual(subscription._liwan_report_invoice_refunded(7430), 'already')
        self.assertEqual(subscription._liwan_report_invoice_paid(7430), 'already')
        self.assertEqual(self.env['liwan.subscription']._liwan_report_invoice_refunded(1), 'unknown')
        self.assertEqual(subscription.log_ids.filtered(lambda row: row.kind == 'refund').mapped('invoice_id'), [7430])

    def test_a_refund_after_the_first_billing_day_is_not_allowed(self):
        subscription = self.make(founding_in=3)
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'within_founding'})
        self.today = subscription.founding_ends_on
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': False, 'reason': 'after_founding'})

    def test_the_end_hook_runs_when_a_subscription_ends(self):
        calls = []
        self.patch(type(self.env['liwan.subscription']), '_liwan_on_ended', lambda record: calls.append(record.id))
        subscription = self.make()
        subscription._liwan_end('x')
        self.assertEqual(calls, [subscription.id])
