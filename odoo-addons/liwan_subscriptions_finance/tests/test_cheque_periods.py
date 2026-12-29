# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The table "What a cheque does to the billed period" of the README, cell by cell (each test names its row and event).

Day 0 is 10 March 2025 and the cycle is monthly: the periods are days 0 to 30, 31 to 60, 61 to 91 and 92 to 121. Without a
cheque the grace of the first one ends on day 6, the suspension starts on day 7 and lasts until day 36.
"""
from datetime import timedelta
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_cheque_pause import PauseCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_subscriptions.models import gate
from odoo.addons.liwan_subscriptions.tests.common import period_json, refusal_json

FIRST, SECOND, THIRD, FOURTH = (0, 30), (31, 60), (61, 91), (92, 121)


class PeriodCase(PauseCase):

    def offset(self, day):
        return (day - self.START).days

    def days(self, period):
        """The first and the last day of ``period``, given as offsets."""
        return tuple(map(self.on_day, period))

    def billed_periods(self, subscription):
        """The periods billed so far in order, as days, each checked to have one invoice of its own."""
        charges = subscription.charge_ids.sorted('sequence')
        invoices = self.invoices_of(subscription)
        self.assertEqual(sorted(charges.mapped('invoice_id')), invoices.ids)
        self.assertEqual(len(set(invoices.mapped('invoice_origin'))), len(invoices))
        return [(self.offset(charge.period_start), self.offset(charge.period_end)) for charge in charges]

    def open_invoice(self, subscription):
        """The invoice of the one unpaid period."""
        return self.env['account.move'].browse(subscription._liwan_unsettled_charge().invoice_id)

    def assert_paid_until(self, subscription, offset):
        self.assertEqual((subscription.status, self.offset(subscription.paid_until)), ('active', offset))

    def assert_owes(self, subscription, period, grace_ends):
        """The one unpaid period is ``period``, with its grace running until day ``grace_ends``."""
        self.assertEqual(self.billed_periods(subscription)[-1], period)
        self.assertTrue(self.open_invoice(subscription))
        self.assertEqual(self.offset(subscription.grace_ends_on), grace_ends)

    def pay_on(self, subscription, offset):
        """The open invoice is paid by card on day ``offset``, before the jobs of that day."""
        self.today = self.on_day(offset)
        self.register_payment(self.open_invoice(subscription))

    def collect_on(self, cheque, offset):
        self.today = self.on_day(offset)
        self.collect(cheque)

    def assert_restarts(self, subscription):
        """RESTART: the paid period starts today."""
        self.assertEqual((subscription.status, subscription.anchor_date), ('active', self.today))
        self.assertGreater(subscription.paid_until, self.today)

    def assert_suspension_ends(self, subscription, offset):
        self.assertEqual((subscription.status, self.offset(subscription.suspension_ends_on)), ('suspended', offset))

    def touched(self, subscription):
        return bool(subscription.charge_ids.sorted('sequence')[:1].liwan_clock_resumes_on)

    def waiting(self, dated, arrives=2):
        """Row 2: a cheque dated day ``dated`` arrives on day ``arrives`` (five days are left on day 2)."""
        subscription, invoice = self.overdue(arrives)
        return subscription, self.cheque_of(invoice, dated=dated)

    def suspended_untouched(self):
        """Row 4 on day 10, and its invoice."""
        subscription, invoice = self.overdue(0)
        self.go_to(7)
        self.go_to(10)
        self.assert_suspension_ends(subscription, 36)
        return subscription, invoice

    def suspended_touched(self):
        """Row 6 on day 17, and its invoice: a cheque of day 4 bounced on day 14, so the suspension ends on day 46."""
        subscription, invoice = self.overdue(4)
        cheque = self.cheque_of(invoice, dated=25)
        self.go_to(14)
        self.bounce_today(cheque)
        self.go_to(14)
        self.go_to(17)
        self.assert_suspension_ends(subscription, 46)
        return subscription, invoice

    def bounce_today(self, cheque):
        cheque._liwan_bounce_cheque(self.today, 'Returned')
        self.env.invalidate_all()

    def finance_refuses(self):
        """While it is open Finance posts no invoice."""
        return patch.object(type(self.env['account.move']), 'action_post', side_effect=UserError('refused'))

    def seller_alerts(self, subscription):
        """The days the seller was told that an invoice is missing."""
        notices = self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('audience', '=', 'seller'), ('kind', '=', 'await_invoice'),
        ], order='id')
        return [self.offset(notice.reference_date) for notice in notices]


@tagged('post_install', '-at_install', 'liwan')
class TestLiveRows(PeriodCase):

    def long_grace(self, offset):
        """Row 1 on day ``offset`` with a grace of forty days, which reaches day 39, after the period."""
        self.settings.grace_days = 40
        subscription, invoice = self.billed()
        self.go_to(0)
        self.go_to(offset)
        self.assert_grace_ends(subscription, 39)
        return subscription, invoice

    def test_row_1_cheque_recorded_on_the_last_day_of_the_period_pauses_that_day(self):
        subscription, invoice = self.long_grace(30)
        self.cheque_of(invoice, dated=60)
        self.assert_grace_ends(subscription, 40)
        self.assertTrue(self.touched(subscription))

    def test_row_1_cheque_recorded_after_the_period_pauses_nothing_and_grace_runs_out_into_row_5(self):
        subscription, invoice = self.long_grace(31)
        cheque = self.cheque_of(invoice, dated=60)
        self.assert_suspended_after(subscription, 39)
        self.assertFalse(self.touched(subscription))
        # Thirty days from day 40, and the pause from day 40 to day 60.
        self.assert_suspension_ends(subscription, 90)
        self.collect_on(cheque, 60)
        self.assert_restarts(subscription)

    def test_row_1_paid_by_other_means_without_a_cheque_is_as_before(self):
        for paid, restarts in ((30, False), (35, True)):
            with self.subTest(paid=paid):
                self.today = self.START
                subscription, _invoice = self.long_grace(paid)
                self.pay_on(subscription, paid)
                if restarts:
                    self.assert_restarts(subscription)
                else:
                    self.assert_paid_until(subscription, 30)
                    self.assertFalse(subscription.anchor_date)

    def test_row_2_a_cheque_dated_after_the_period_pauses_the_grace_to_its_end_only(self):
        """The cap: five days are left on day 2, so the grace ends on day 35 whatever the date. The suspension that follows
        starts paused (row 7) until the date of the cheque, and the customer is told of it once, with that end."""
        for dated in (45, 90):
            with self.subTest(dated=dated):
                self.today = self.START
                subscription, _cheque = self.waiting(dated)
                self.assert_grace_ends(subscription, 35)
                self.go_to(30)
                self.assertEqual(self.told(subscription, 'payment_overdue'), [6])
                self.go_to(31)
                self.assertEqual(self.told(subscription, 'payment_overdue'), [6, 35])
                self.assert_suspended_after(subscription, 35)
                ends = 65 + dated - 35
                self.assert_suspension_ends(subscription, ends)
                self.go_to(36)
                self.go_to(dated)
                self.assert_suspension_ends(subscription, ends)
                self.assertEqual(self.told(subscription, 'suspended'), [ends])
                self.assertEqual(self.billed_periods(subscription), [FIRST])

    def test_row_2_collected_or_paid_by_card_pays_the_period_and_the_next_follows(self):
        for way in ('collected', 'card'):
            with self.subTest(way=way):
                self.today = self.START
                subscription, cheque = self.waiting(25)
                self.go_to(20)
                if way == 'collected':
                    self.collect_on(cheque, 20)
                else:
                    self.unallocate(cheque)
                    self.pay_on(subscription, 20)
                self.assert_paid_until(subscription, 30)
                self.assertFalse(subscription.anchor_date)
                self.go_to(31)
                self.assert_owes(subscription, SECOND, 37)

    def test_row_3_settled_in_grace_after_the_period_pays_it_whole_and_the_next_is_invoiced_that_day(self):
        for way in ('collected', 'card', 'by hand'):
            with self.subTest(way=way):
                self.today = self.START
                subscription, cheque = self.waiting(45)
                self.go_to(33)
                if way == 'collected':
                    self.collect_on(cheque, 33)
                else:
                    self.unallocate(cheque)
                    if way == 'card':
                        self.pay_on(subscription, 33)
                    else:
                        subscription.with_user(self.manager)._liwan_manual_settle('agreed', 'activate', *self.days(FIRST))
                        self.env.invalidate_all()
                self.assert_paid_until(subscription, 30)
                self.assertFalse(subscription.anchor_date)
                self.go_to(33)
                self.assertEqual(self.billed_periods(subscription), [FIRST, SECOND])
                self.assert_owes(subscription, SECOND, 39)

    def test_row_3_another_cheque_pauses_again_up_to_the_end_of_the_period_only(self):
        subscription, cheque = self.waiting(10)
        self.go_to(12)
        self.assert_grace_ends(subscription, 15)
        self.unallocate(cheque)
        # Four days are left on day 12.
        cheque = self.cheque_of(self.open_invoice(subscription), dated=45)
        self.assert_grace_ends(subscription, 34)
        self.go_to(32)
        self.unallocate(cheque)
        self.cheque_of(self.open_invoice(subscription), dated=60)
        self.go_to(32)
        self.assert_suspended_after(subscription, 34)

    def test_a_cheque_withdrawn_the_same_day_touches_the_period(self):
        subscription, cheque = self.waiting(25)
        self.unallocate(cheque)
        self.go_to(2)
        self.assert_suspended_after(subscription, 6)
        self.pay_on(subscription, 20)
        self.assert_paid_until(subscription, 30)


@tagged('post_install', '-at_install', 'liwan')
class TestSuspendedRows(PeriodCase):

    def test_row_4_paid_by_other_means_restarts_from_the_payment(self):
        for paid in (11, 34):
            with self.subTest(paid=paid):
                self.today = self.START
                subscription, _invoice = self.suspended_untouched()
                self.go_to(paid - 1)
                self.pay_on(subscription, paid)
                self.assert_restarts(subscription)

    def test_row_5_a_cheque_pauses_the_suspension_past_the_period_and_its_collection_restarts(self):
        subscription, invoice = self.suspended_untouched()
        cheque = self.cheque_of(invoice, dated=50)
        self.assert_suspension_ends(subscription, 77)
        self.go_to(31)
        self.assert_suspension_ends(subscription, 77)
        self.assertFalse(self.touched(subscription))
        self.go_to(50)
        self.collect_on(cheque, 50)
        self.assert_restarts(subscription)
        self.assertEqual(self.offset(subscription.charge_ids.period_start), 50)

    def test_row_6_settled_within_the_period_pays_it_whole_and_the_next_follows(self):
        for paid in (25, 30):
            with self.subTest(paid=paid):
                self.today = self.START
                subscription, _invoice = self.suspended_touched()
                self.pay_on(subscription, paid)
                self.assert_paid_until(subscription, 30)
                self.assertFalse(subscription.anchor_date)
                self.go_to(31)
                self.assert_owes(subscription, SECOND, 37)

    def test_row_6_settled_after_the_period_pays_it_whole_and_the_next_starts_that_day(self):
        for way in ('card', 'by hand'):
            with self.subTest(way=way):
                self.today = self.START
                subscription, _invoice = self.suspended_touched()
                self.go_to(39)
                if way == 'card':
                    self.pay_on(subscription, 40)
                else:
                    self.today = self.on_day(40)
                    subscription.with_user(self.manager)._liwan_manual_settle('agreed', 'activate', *self.days(FIRST))
                    self.env.invalidate_all()
                self.assert_paid_until(subscription, 30)
                self.assertEqual((subscription.renewal_date, subscription.anchor_date), (self.today, self.today))
                self.go_to(40)
                self.assertEqual(self.billed_periods(subscription), [FIRST, (40, 69)])
                self.assert_owes(subscription, (40, 69), 46)
                self.pay_on(subscription, 44)
                self.assert_paid_until(subscription, 69)
                self.assertEqual(self.offset(subscription.renewal_date), 70)

    def test_row_6_the_day_after_the_period_leaves_no_day_between(self):
        subscription, _invoice = self.suspended_touched()
        self.pay_on(subscription, 31)
        self.assert_paid_until(subscription, 30)
        self.go_to(31)
        self.assert_owes(subscription, SECOND, 37)

    def test_row_7_collected_after_the_period_pays_it_whole_and_the_next_starts_that_day(self):
        subscription, cheque = self.waiting(45)
        for offset in (35, 36, 44):
            self.go_to(offset)
        self.assertEqual(subscription.status, 'suspended')
        self.collect_on(cheque, 45)
        self.assert_paid_until(subscription, 30)
        self.assertEqual(subscription.renewal_date, self.today)
        self.go_to(45)
        self.assert_owes(subscription, (45, 74), 51)

    def test_row_7_bounced_resumes_the_suspension_with_the_days_left(self):
        subscription, invoice = self.suspended_touched()
        cheque = self.cheque_of(invoice, dated=60)
        # Thirty days are left on day 17.
        self.assert_suspension_ends(subscription, 90)
        self.go_to(20)
        self.bounce_today(cheque)
        self.go_to(20)
        self.assert_suspension_ends(subscription, 49)


@tagged('post_install', '-at_install', 'liwan')
class TestThreePeriods(PeriodCase):

    def test_three_periods_paid_by_postdated_cheques_have_one_invoice_each(self):
        """In turn: collected within the period, in grace after it (row 3), and within it again."""
        subscription, _invoice = self.overdue(2)
        for arrives, dated, collected, period in ((2, 25, 25, FIRST), (33, 75, 62, SECOND), (63, 80, 80, THIRD)):
            self.go_to(arrives)
            self.assertEqual(self.billed_periods(subscription)[-1], period)
            cheque = self.cheque_of(self.open_invoice(subscription), dated=dated)
            self.go_to(collected)
            self.collect_on(cheque, collected)
            self.assert_paid_until(subscription, period[1])
        self.go_to(80)
        self.assertEqual(self.billed_periods(subscription), [FIRST, SECOND, THIRD])
        self.assertEqual(subscription.charge_ids.mapped('settlement'), ['paid'] * 3)
        self.go_to(92)
        self.assertEqual(self.billed_periods(subscription), [FIRST, SECOND, THIRD, FOURTH])

    def test_a_late_payer_without_a_cheque_is_billed_from_each_payment(self):
        subscription, _invoice = self.suspended_untouched()
        self.pay_on(subscription, 11)
        self.assertEqual(self.billed_periods(subscription), [(11, 41)])
        for offset in (42, 49, 60):
            self.go_to(offset)
        self.pay_on(subscription, 60)
        self.go_to(60)
        self.assertEqual([start for start, _end in self.billed_periods(subscription)], [11, 60])


@tagged('post_install', '-at_install', 'liwan')
class TestEnding(PeriodCase):

    def assert_ended(self, subscription):
        self.assertEqual(subscription.status, 'ended')

    def test_no_end_while_a_cheque_is_uncollected_even_past_its_date(self):
        for undo in ('bounced', 'collected'):
            with self.subTest(undo=undo):
                self.today = self.START
                subscription, invoice = self.suspended_untouched()
                cheque = self.cheque_of(invoice, dated=20)
                for offset in (21, 47, 48, 60):
                    self.go_to(offset)
                    self.assert_suspension_ends(subscription, 47)
                self.today = self.on_day(61)
                if undo == 'collected':
                    self.collect(cheque)
                    self.assert_restarts(subscription)
                    continue
                self.bounce_today(cheque)
                self.go_to(61)
                self.assert_ended(subscription)
                self.go_to(61)
                self.assertEqual(invoice.state, 'cancel')

    def test_the_timer_keeps_the_invoice_of_a_touched_period_and_the_money_for_it_is_settled(self):
        subscription, invoice = self.suspended_touched()
        self.go_to(46)
        self.assert_suspension_ends(subscription, 46)
        for offset in (47, 48):
            self.go_to(offset)
            self.assert_ended(subscription)
            self.assertEqual(invoice.state, 'posted')
        self.register_payment(invoice)
        self.assertEqual((subscription.charge_ids.settlement, subscription.charge_ids.paid_on_ended), ('paid', False))
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': False, 'reason': 'after_founding'})

    def test_the_timer_cancels_the_invoice_of_an_untouched_period(self):
        subscription, invoice = self.suspended_untouched()
        self.go_to(37)
        self.assert_ended(subscription)
        self.go_to(37)
        self.assertEqual(invoice.state, 'cancel')

    def test_the_sellers_end_keeps_a_covered_invoice_until_its_cheque_is_gone(self):
        for touched in (False, True):
            with self.subTest(touched=touched):
                self.today = self.START
                subscription, invoice = self.suspended_touched() if touched else self.suspended_untouched()
                cheque = self.cheque_of(invoice, dated=40)
                subscription.with_user(self.manager)._liwan_end('the customer left')
                self.env.invalidate_all()
                self.assert_ended(subscription)
                self.run_billing()
                self.assertEqual(invoice.state, 'posted')
                self.bounce_today(cheque)
                self.run_billing()
                self.assertEqual(invoice.state, 'posted' if touched else 'cancel')

    def test_no_end_while_a_touched_period_has_no_invoice(self):
        for covered in (False, True):
            with self.subTest(covered=covered):
                self.today = self.START
                subscription, invoice = self.suspended_touched()
                with self.finance_refuses():
                    invoice.button_cancel()
                    for offset in (18, 46):
                        self.go_to(offset)
                    self.assertEqual(self.seller_alerts(subscription), [])
                    for offset in (47, 48):
                        self.go_to(offset)
                        self.assert_suspension_ends(subscription, 46)
                self.assertEqual(self.seller_alerts(subscription), [47, 48])
                self.today = self.on_day(49)
                self.run_billing()
                reissued = self.open_invoice(subscription)
                self.assertEqual((reissued.state, self.touched(subscription)), ('posted', True))
                if covered:
                    self.cheque_of(reissued, dated=49)
                self.go_to(49)
                self.assertEqual(subscription.status, 'suspended' if covered else 'ended')
                self.go_to(50)
                self.assertEqual(reissued.state, 'posted')
                self.assertEqual(self.seller_alerts(subscription), [47, 48])

    def test_a_touched_period_no_invoice_can_come_for_ends_with_its_days(self):
        for why in ('nothing to bill', 'finance off', 'finance retained'):
            with self.subTest(why=why):
                self.today = self.START
                set_probe_feature(self, key='finance.enabled', enabled=True)
                subscription, invoice = self.suspended_touched()
                with self.finance_refuses():
                    invoice.button_cancel()
                    if why != 'nothing to bill':
                        set_probe_feature(self, key='finance.enabled', enabled=False, retained=why == 'finance retained')
                    else:
                        with gate.opened('liwan.subscription.line'):
                            subscription.line_ids.write({'unit_price': 0.0})
                    self.go_to(46)
                    self.assert_suspension_ends(subscription, 46)
                    self.go_to(47)
                self.assert_ended(subscription)
                self.assertEqual(self.seller_alerts(subscription), [])

    def test_an_untouched_period_without_an_invoice_ends_as_before(self):
        subscription, invoice = self.suspended_untouched()
        with self.finance_refuses():
            invoice.button_cancel()
            self.go_to(37)
        self.assert_ended(subscription)
        self.assertEqual(self.seller_alerts(subscription), [])

    def test_a_seller_without_finance_rights_is_never_refused_and_leaves_the_end_to_the_run(self):
        self.assertFalse(self.env['account.move'].with_user(self.manager).has_access('read'))
        for covered in (True, False):
            with self.subTest(covered=covered):
                self.today = self.START
                subscription, invoice = self.suspended_untouched()
                if covered:
                    self.cheque_of(invoice, dated=20)
                self.today = self.on_day(48)
                self.env.invalidate_all()
                subscription.with_user(self.manager)._liwan_edit({'admin_name': 'Noura'}, 'new administrator')
                self.env.invalidate_all()
                self.assertEqual(subscription.status, 'suspended')
                self.go_to(48)
                self.assertEqual(subscription.status, 'suspended' if covered else 'ended')

    def test_a_seller_without_finance_rights_sets_off_a_suspension_that_the_run_pauses(self):
        subscription, _cheque = self.waiting(45)
        self.go_to(35)
        self.today = self.on_day(36)
        self.env.invalidate_all()
        subscription.with_user(self.manager)._liwan_edit({'admin_name': 'Noura'}, 'new administrator')
        self.env.invalidate_all()
        self.assert_suspension_ends(subscription, 65)
        self.go_to(36)
        self.assert_suspension_ends(subscription, 75)


@tagged('post_install', '-at_install', 'liwan')
class TestVoidAndReissue(PeriodCase):

    def test_a_reissue_keeps_the_period_touched(self):
        subscription, invoice = self.overdue(4)
        self.cheque_of(invoice, dated=25)
        self.go_to(8)
        invoice.button_cancel()
        self.go_to(8)
        self.assertNotEqual(self.open_invoice(subscription), invoice)
        self.assertEqual(self.billed_periods(subscription), [FIRST])
        self.assert_suspended_after(subscription, 14)
        self.pay_on(subscription, 40)
        self.assert_paid_until(subscription, 30)
        self.assertEqual(subscription.renewal_date, self.today)

    def test_a_reissue_after_the_period_gives_a_new_grace_and_the_seller_is_alerted_until_then(self):
        subscription, _cheque = self.waiting(45)
        self.go_to(32)
        with self.finance_refuses():
            self.open_invoice(subscription).button_cancel()
            for offset in (32, 33):
                self.go_to(offset)
                self.assertFalse(subscription.grace_ends_on)
        self.assertEqual(self.seller_alerts(subscription), [32, 33])
        self.go_to(34)
        self.assert_owes(subscription, FIRST, 40)
        self.pay_on(subscription, 38)
        self.assert_paid_until(subscription, 30)

    def test_a_void_while_suspended_ends_the_pause_and_the_suspension_runs_on(self):
        subscription, invoice = self.suspended_touched()
        self.cheque_of(invoice, dated=60)
        self.go_to(20)
        invoice.button_cancel()
        self.go_to(20)
        self.assert_suspension_ends(subscription, 49)
        self.assertTrue(self.touched(subscription))


@tagged('post_install', '-at_install', 'liwan')
class TestNamedPeriods(PeriodCase):
    """A manual settlement names its period, also when a cheque kept the dates of one that is over."""

    def offered(self, subscription):
        """The period the detail offers, as the page reads it."""
        return self.call(self.manager, 'GET', f'/api/v1/subscriptions/{subscription.id}')['settle_period']

    def settle(self, subscription, mode, period, expect=200):
        path = f'/api/v1/subscriptions/{subscription.id}/{mode}'
        answer = self.call(self.manager, 'POST', path, {'reason': 'paid otherwise', **period_json(self.days(period))}, expect)
        self.env.invalidate_all()
        return answer

    def assert_repeat_refused(self, subscription, period, following):
        """The settlement of ``period`` sent again covers nothing: it is told the ``following`` period, which was not named."""
        before = (subscription.paid_until, len(subscription.charge_ids), len(subscription.log_ids))
        refusal = self.settle(subscription, 'cover', period, expect=409)
        self.assertEqual(refusal['details'], refusal_json('period_changed', self.days(period), self.days(following)))
        self.assertEqual((subscription.paid_until, len(subscription.charge_ids), len(subscription.log_ids)), before)

    def test_a_repeated_cover_of_a_touched_period_never_covers_the_next_one(self):
        subscription, _invoice = self.overdue(2)
        self.pay_on(subscription, 2)
        self.go_to(33)
        self.cheque_of(self.open_invoice(subscription), dated=75)
        self.go_to(62)
        self.assertEqual(self.offered(subscription), period_json(self.days(SECOND)))
        self.settle(subscription, 'cover', SECOND)
        self.assert_paid_until(subscription, SECOND[1])
        self.assertEqual(self.offered(subscription), period_json(self.days(THIRD)))
        self.assert_repeat_refused(subscription, SECOND, THIRD)
        self.go_to(62)
        self.assert_repeat_refused(subscription, SECOND, THIRD)
        self.assertEqual(self.billed_periods(subscription), [FIRST, SECOND, THIRD])

    def test_a_cover_after_the_activation_of_a_touched_period_must_name_the_period_that_starts_today(self):
        subscription, _invoice = self.suspended_touched()
        self.go_to(39)
        self.today = self.on_day(40)
        self.assertEqual(self.offered(subscription), period_json(self.days(FIRST)))
        self.settle(subscription, 'activate', FIRST)
        self.assert_paid_until(subscription, FIRST[1])
        self.assert_repeat_refused(subscription, FIRST, (40, 69))

    def test_the_period_offered_after_a_touched_period_turned_free_is_the_one_an_action_covers(self):
        """The due timer step settles the free period with its past dates, so the one after it is offered already."""
        subscription, invoice = self.overdue(4)
        self.cheque_of(invoice, dated=25)
        with self.finance_refuses():
            invoice.button_cancel()
            self.go_to(33)
            subscription.with_user(self.manager)._liwan_set_lines([
                {'product_id': self.crm.id, 'quantity': 5, 'unit_price': 0.0},
            ], 'free for now', expected_revision=subscription.with_user(self.manager).revision, expected_lines=subscription.with_user(self.manager)._liwan_reviewed_lines())
            self.env.invalidate_all()
            self.assertEqual((subscription.status, self.offered(subscription)), ('founding', period_json(self.days(SECOND))))
            self.settle(subscription, 'cover', SECOND)
        self.assert_paid_until(subscription, SECOND[1])
        self.assertEqual(subscription.charge_ids.sorted('sequence').mapped('settlement'), ['free', 'manual'])


@tagged('post_install', '-at_install', 'liwan')
class TestAfterTheEnd(PeriodCase):
    """Money after the end: settled for a period served on a cheque, late money, due for refund, for any other."""

    def told_of_payment(self, subscription):
        """``(team, seller)``: how often the team heard of a refund that is due, and the seller of an owed invoice that was paid."""
        Notice = self.env['liwan.subscription.notice']
        return tuple(
            Notice.search_count([('subscription_id', '=', subscription.id), ('audience', '=', audience), ('kind', '=', kind)])
            for audience, kind in (('team', 'payment_on_ended'), ('seller', 'owed_invoice_paid'))
        )

    def ended_with_cheque(self, touched=True, delivery=None):
        """A subscription the seller ended on day 10 or 17 while a cheque of day 40 covers its invoice."""
        subscription, invoice = self.suspended_touched() if touched else self.suspended_untouched()
        cheque = self.cheque_of(invoice, dated=40)
        if delivery:
            subscription._liwan_apply_delivery(delivery, self.moment)
        subscription.with_user(self.manager)._liwan_end('the customer left')
        self.env.invalidate_all()
        return subscription, invoice, cheque

    def assert_settled(self, subscription, sellers=1):
        charge = subscription.charge_ids
        self.assertEqual((subscription.status, charge.settlement, charge.paid_on_ended), ('ended', 'paid', False))
        self.assertEqual((subscription.refund_due_at, self.told_of_payment(subscription)), (False, (0, sellers)))

    def test_the_cheque_of_a_touched_period_collected_after_the_end_settles_it(self):
        subscription, invoice, cheque = self.ended_with_cheque()
        self.go_to(20)
        self.assertEqual((subscription.refund_due_at, self.told_of_payment(subscription)), (False, (0, 0)))
        self.collect_on(cheque, 40)
        for offset in (40, 41):
            self.go_to(offset)
            self.assert_settled(subscription)
        self.assertEqual(self.invoices_of(subscription), invoice)

    def test_what_a_payment_brought_beyond_a_touched_period_is_due_and_told_only_when_it_came_after_the_end(self):
        for by in ('cheque', 'receipt', 'before the end'):
            with self.subTest(by=by):
                self.today = self.START
                subscription, invoice = self.suspended_touched()
                asked = invoice.amount_total
                if by == 'before the end':
                    self.collect(self.record_cheque(invoice, asked + 500.0, day=self.today))
                    self.assert_paid_until(subscription, FIRST[1])
                    cheque = None
                elif by == 'cheque':
                    cheque = self.record_cheque(invoice, asked + 500.0, day=self.today)
                subscription.with_user(self.manager)._liwan_end('the customer left')
                if by == 'cheque':
                    self.collect(cheque)
                elif by == 'receipt':
                    receipt = self.env['account.payment'].create({
                        'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': invoice.partner_id.id,
                        'date': self.today, 'amount': asked + 500.0, 'journal_id': self.bank.id,
                    })
                    receipt.action_post()
                    (self.receivable(invoice) | self.receivable(receipt.move_id)).reconcile()
                    self.env.invalidate_all()
                self.go_to(18)
                late = by != 'before the end'
                self.assertEqual(subscription.charge_ids.paid_on_ended, False)
                self.assertEqual((bool(subscription.refund_due_at), self.told_of_payment(subscription)), (late, (int(late), int(late))))
                self.assertEqual(subscription._liwan_refund_allowed()['allowed'], late)
                # The manager reads no accounting: the answer is the same and nobody is refused.
                self.assertEqual(subscription.with_user(self.manager)._liwan_refund_allowed()['allowed'], late)

    def first_period_paid_with_a_rest(self):
        """A live subscription whose touched first period a cheque paid, with 500 more that are still open."""
        subscription, invoice = self.overdue(2)
        self.collect(self.record_cheque(invoice, invoice.amount_total + 500.0, day=self.today))
        self.assert_paid_until(subscription, FIRST[1])
        self.assertTrue(self.touched(subscription))
        return subscription, invoice

    def test_the_rest_of_a_payment_made_while_live_is_not_due_when_a_later_period_is_paid_after_the_end(self):
        subscription, _first = self.first_period_paid_with_a_rest()
        self.go_to(31)
        invoice = self.open_invoice(subscription)
        self.unallocate(self.cheque_of(invoice, dated=40))
        subscription.with_user(self.manager)._liwan_end('the customer left')
        self.env.invalidate_all()
        self.today = self.on_day(33)
        self.register_payment(invoice)
        self.go_to(33)
        self.assertEqual(subscription.charge_ids.mapped('settlement'), ['paid', 'paid'])
        self.assertEqual((subscription.refund_due_at, self.told_of_payment(subscription)), (False, (0, 1)))

    def test_the_rest_of_a_payment_made_while_live_does_not_hold_the_mark_of_a_failed_delivery(self):
        subscription, invoice = self.first_period_paid_with_a_rest()
        self.today = self.on_day(3)
        subscription._liwan_apply_delivery('failed', self.moment)
        subscription.with_user(self.manager)._liwan_end('the workspace never came')
        self.env.invalidate_all()
        self.moment += timedelta(hours=73)
        self.go_to(6)
        self.assertTrue(subscription.refund_due_at)
        self.register_payment(self.credit_note(invoice))
        self.assertEqual((subscription.charge_ids.refunded_on, subscription.refund_due_at), (self.today, False))

    def test_a_replaced_cheque_paid_back_later_leaves_no_mark(self):
        subscription, invoice, cheque = self.ended_with_cheque()
        self.today = self.on_day(20)
        self.bounce_today(cheque)
        self.go_to(20)
        self.register_payment(invoice)
        self.assert_settled(subscription)
        self.register_payment(self.credit_note(invoice))
        self.assertEqual(subscription.charge_ids.refunded_on, self.today)
        for offset in (20, 21):
            self.go_to(offset)
            self.assert_settled(subscription)

    def test_a_touched_period_whose_delivery_failed_was_not_served_and_its_money_is_due(self):
        subscription, _invoice, cheque = self.ended_with_cheque(delivery='failed')
        self.collect_on(cheque, 40)
        self.go_to(40)
        self.assertTrue(subscription.charge_ids.paid_on_ended and subscription.refund_due_at)
        self.assertEqual(self.told_of_payment(subscription), (1, 0))
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'payment_on_ended'})

    def test_the_hourly_run_pauses_nothing_on_an_ended_subscription_and_keeps_the_mark_of_an_untouched_period(self):
        """The run also visits ended subscriptions that owe a refund: neither the cheque nor the mark starts a clock there."""
        subscription, _invoice, cheque = self.ended_with_cheque(touched=False)
        charge = subscription.charge_ids
        clock = (charge.liwan_clock_resumes_on, charge.liwan_suspension_resumes_on)
        self.go_to(20)
        self.assertEqual((subscription.refund_due_at, self.told_of_payment(subscription)), (False, (0, 0)))
        self.collect_on(cheque, 40)
        for offset in (40, 41):
            self.go_to(offset)
            self.assertEqual((subscription.status, subscription.suspension_ends_on, subscription.grace_ends_on), ('ended', False, False))
            self.assertEqual((charge.liwan_clock_resumes_on, charge.liwan_suspension_resumes_on), clock)
            self.assertEqual((bool(subscription.refund_due_at), self.told_of_payment(subscription)), (True, (1, 0)))
        # The mark is gone while the money is still held: the run makes it again, and starts no clock either.
        subscription._liwan_write({'refund_due_at': False})
        self.go_to(42)
        self.assertTrue(subscription.refund_due_at)
        self.assertEqual((charge.liwan_clock_resumes_on, charge.liwan_suspension_resumes_on), clock)
