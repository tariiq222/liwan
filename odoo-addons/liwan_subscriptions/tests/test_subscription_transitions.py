# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo.tests import tagged

from .common import LiwanSubscriptionsCase, billing_period
from odoo.addons.liwan_subscriptions.models.periods import period_end
from odoo.addons.liwan_subscriptions.models.subscription import LEGAL_EDGES, STATUSES

ILLEGAL_EDGES = [(before, to) for before in STATUSES for to in STATUSES if (before, to) not in LEGAL_EDGES]


@tagged('post_install', '-at_install', 'liwan')
class TestLegalTransitions(LiwanSubscriptionsCase):
    """One test per legal edge of the status machine, each by the trigger that really moves it."""

    def overdue_past_grace(self, subscription):
        """Run the timers until the grace days passed: the subscription is then suspended on the day after."""
        self.today = subscription.founding_ends_on
        subscription._liwan_settle_timers()
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()

    def test_founding_to_active_when_the_first_invoice_is_paid(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        self.assertEqual(self.pay(subscription), 'applied')
        self.assertEqual(subscription.status, 'active')
        self.assertEqual(subscription.paid_until, self.day(30))
        self.assertEqual(subscription.renewal_date, self.day(31))
        self.assertEqual(self.log_kinds(subscription)[-1], 'status')

    def test_founding_to_suspended_by_the_timer(self):
        subscription = self.make()
        self.overdue_past_grace(subscription)
        self.assertEqual(subscription.status, 'suspended')
        self.assertEqual(subscription.suspension_ends_on, self.today + timedelta(days=29))
        self.assertFalse(subscription.grace_ends_on)

    def test_founding_to_ended_by_the_seller(self):
        subscription = self.make()
        subscription._liwan_end('customer left')
        self.assertEqual((subscription.status, subscription.ended_on), ('ended', self.today))

    def test_active_to_suspended_by_the_timer(self):
        subscription = self.active()
        self.today = subscription.renewal_date
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.grace_ends_on, self.today + timedelta(days=6))
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'suspended')

    def test_active_to_ended_by_the_seller(self):
        subscription = self.active()
        subscription._liwan_end('cancelled')
        self.assertEqual(subscription.status, 'ended')

    def test_suspended_to_active_when_the_invoice_is_paid(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        charge = self.bill(subscription)
        self.overdue_past_grace(subscription)
        self.assertEqual(subscription.status, 'suspended')
        self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'applied')
        self.assertEqual((subscription.status, subscription.suspension_ends_on), ('active', False))

    def test_suspended_to_ended_by_the_timer_and_by_the_seller(self):
        subscription = self.make()
        self.overdue_past_grace(subscription)
        self.today = subscription.suspension_ends_on
        self.assertIsNone(subscription._liwan_timer_decision(self.today))
        self.today += timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'ended')
        other = self.make()
        self.overdue_past_grace(other)
        other._liwan_end('seller decision')
        self.assertEqual(other.status, 'ended')


@tagged('post_install', '-at_install', 'liwan')
class TestIllegalTransitions(LiwanSubscriptionsCase):
    """Every pair of statuses that is not one of the seven legal edges raises, whatever the trigger."""

    def in_status(self, status):
        subscription = self.make()
        if status == 'active':
            subscription._liwan_write({'status': 'active', 'paid_until': self.day(30)})
        elif status == 'suspended':
            subscription._liwan_write({'status': 'suspended', 'suspension_ends_on': self.day(30)})
        elif status == 'ended':
            subscription._liwan_write({'status': 'ended', 'ended_on': self.today})
        return subscription

    def test_the_illegal_cells_of_the_matrix_raise_and_change_nothing(self):
        self.assertEqual(len(ILLEGAL_EDGES), 9)
        for before, to in ILLEGAL_EDGES:
            with self.subTest(before=before, to=to):
                subscription = self.in_status(before)
                revision = subscription.revision
                error = self.refused(
                    lambda s=subscription, to=to: s._liwan_transition(to, 'seller', 'matrix'), 409, 'conflict',
                    reason='illegal_transition',
                )
                self.assertEqual(error.details['from'], before)
                self.assertEqual((subscription.status, subscription.revision), (before, revision))

    def test_the_legal_cells_are_exactly_the_seven_edges(self):
        self.assertEqual(len(LEGAL_EDGES), 7)
        self.assertNotIn(('ended', 'active'), LEGAL_EDGES)
        self.assertNotIn(('suspended', 'founding'), LEGAL_EDGES)


@tagged('post_install', '-at_install', 'liwan')
class TestSellerActions(LiwanSubscriptionsCase):

    def test_every_seller_action_needs_a_reason(self):
        subscription = self.make()
        for call in (
            lambda: subscription._liwan_end(' '),
            lambda: subscription._liwan_stop_renewal(None),
            lambda: subscription._liwan_set_founding_end(self.day(30), ''),
            lambda: subscription._liwan_edit({'admin_name': 'X'}, None),
        ):
            self.refused(call, 422, 'invalid', field='reason')

    # ---- the founding end ----

    def test_the_founding_end_is_extended_and_ended_early_with_a_reason(self):
        subscription = self.make()
        old = subscription.founding_ends_on
        subscription._liwan_set_founding_end(self.day(30), 'customer asked for more time')
        self.assertEqual(subscription.founding_ends_on, self.day(30))
        row = subscription.log_ids.sorted('id')[-1]
        self.assertEqual((row.kind, row.old_date, row.new_date, row.trigger), ('founding_end', old, self.day(30), 'seller'))
        subscription._liwan_set_founding_end(self.day(2), 'start billing sooner')
        self.assertEqual(subscription.founding_ends_on, self.day(2))
        subscription._liwan_set_founding_end(self.today, 'bill today')
        self.assertEqual(subscription.founding_ends_on, self.today)

    def test_the_founding_end_refusals(self):
        subscription = self.make()
        self.refused(lambda: subscription._liwan_set_founding_end(subscription.founding_ends_on, 'x'), 422, 'invalid', reason='unchanged')
        self.refused(lambda: subscription._liwan_set_founding_end(self.day(-1), 'x'), 422, 'invalid', field='founding_ends_on')
        self.today = subscription.founding_ends_on
        self.bill(subscription)
        self.refused(lambda: subscription._liwan_set_founding_end(self.day(20), 'x'), 409, 'conflict', reason='charge_invoiced')
        active = self.active()
        self.refused(lambda: active._liwan_set_founding_end(self.day(90), 'x'), 409, 'conflict', reason='not_founding')

    # ---- renewal ----

    def test_stop_and_resume_the_renewal(self):
        subscription = self.active()
        subscription._liwan_stop_renewal('customer leaves at the end')
        self.assertTrue(subscription.renewal_stopped)
        self.assertEqual(subscription.renewal_date, False)
        self.assertEqual(subscription.covered_until, subscription.paid_until)
        self.assertIsNone(subscription._liwan_next_invoice_on())
        self.refused(lambda: subscription._liwan_stop_renewal('again'), 409, 'conflict', reason='already_stopped')
        subscription._liwan_resume_renewal('stays')
        self.assertFalse(subscription.renewal_stopped)
        self.refused(lambda: subscription._liwan_resume_renewal('again'), 409, 'conflict', reason='not_stopped')

    def test_the_renewal_cannot_be_stopped_while_a_payment_is_overdue(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        self.refused(lambda: subscription._liwan_stop_renewal('x'), 409, 'conflict', reason='overdue')

    def test_the_renewal_actions_need_a_billing_subscription(self):
        subscription = self.make()
        subscription._liwan_end('x')
        self.refused(lambda: subscription._liwan_stop_renewal('x'), 409, 'conflict', reason='not_billing')
        self.refused(lambda: subscription._liwan_resume_renewal('x'), 409, 'conflict', reason='not_billing')

    # ---- ending ----

    def test_ending_twice_is_refused(self):
        subscription = self.make()
        subscription._liwan_end('first')
        self.refused(lambda: subscription._liwan_end('second'), 409, 'conflict', reason='ended')

    # ---- manual activation and cover ----

    def test_a_founding_subscription_is_activated_by_hand_only_after_its_first_billing_day(self):
        subscription = self.make()
        self.refused(lambda: subscription._liwan_manual_settle('paid by cheque', 'activate', *billing_period(subscription.founding_ends_on)), 409, 'conflict', reason='founding_not_ended')
        self.today = subscription.founding_ends_on
        subscription._liwan_manual_settle('paid by cheque', 'activate', *billing_period(subscription.founding_ends_on))
        self.assertEqual((subscription.status, subscription.paid_until), ('active', self.day(30)))
        charge = subscription.charge_ids
        self.assertEqual((charge.settlement, charge.invoice_id, charge.sequence), ('manual', 0, 0))
        self.assertEqual(sum(charge.line_ids.mapped(lambda line: line.quantity * line.unit_price)), 700.0)

    def test_a_manual_activation_long_after_the_first_billing_day_starts_the_period_today(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on + timedelta(days=45)
        subscription._liwan_manual_settle('late', 'activate', *billing_period(self.today))
        self.assertEqual(subscription.anchor_date, self.today)
        self.assertEqual(subscription.paid_until, period_end(self.today, 1, 0))
        self.assertFalse(subscription._liwan_is_overdue(self.today))

    def test_a_manual_cover_needs_an_active_overdue_subscription(self):
        subscription = self.active()
        self.refused(lambda: subscription._liwan_manual_settle('x', 'cover', *billing_period(subscription.founding_ends_on, 1)), 409, 'conflict', reason='nothing_due')
        self.today = subscription.renewal_date
        subscription._liwan_manual_settle('cheque', 'cover', *billing_period(subscription.founding_ends_on, 1))
        self.assertEqual(subscription.paid_until, period_end(subscription.founding_ends_on, 1, 1))
        self.assertEqual(subscription.log_ids.sorted('id')[-1].kind, 'manual_cover')
        founding = self.make()
        self.refused(lambda: founding._liwan_manual_settle('x', 'cover', *billing_period(founding.founding_ends_on)), 409, 'conflict', reason='not_active')

    def test_a_suspended_subscription_is_activated_by_hand_and_an_ended_one_is_not(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        subscription._liwan_settle_timers()
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'suspended')
        subscription._liwan_manual_settle('paid in person', 'activate', *billing_period(self.today))
        self.assertEqual((subscription.status, subscription.anchor_date), ('active', self.today))
        subscription._liwan_end('x')
        self.refused(lambda: subscription._liwan_manual_settle('x', 'activate', *billing_period(self.today)), 409, 'conflict', reason='not_activatable')

    def test_an_invoice_paid_after_a_manual_cover_moves_nothing_again(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        charge = self.bill(subscription)
        subscription._liwan_manual_settle('cheque', 'activate', *billing_period(subscription.founding_ends_on))
        paid_until = subscription.paid_until
        self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'applied')
        self.assertEqual((subscription.paid_until, charge.settlement), (paid_until, 'paid'))
        self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'already')

    # ---- editing ----

    def test_the_administrator_the_reference_and_the_salesperson_change_with_a_reason(self):
        subscription = self.make()
        subscription._liwan_edit({'admin_name': 'Mona', 'external_ref': 'EXT-5', 'user_id': self.reader.id}, 'handover')
        self.assertEqual((subscription.admin_name, subscription.external_ref, subscription.user_id), ('Mona', 'EXT-5', self.reader))
        row = subscription.log_ids.sorted('id')[-1]
        self.assertEqual((row.kind, row.reason), ('edit', 'handover'))
        self.assertIn('admin_name', row.detail)

    def test_the_customer_never_changes(self):
        subscription = self.make()
        self.refused(lambda: subscription._liwan_edit({'customer_id': self.new_party().id}, 'x'), 409, 'conflict', reason='customer_fixed')

    def test_the_login_and_the_reference_are_fixed_once_the_workspace_is_delivered(self):
        subscription = self.make()
        subscription._liwan_write({'delivery_state': 'delivered'})
        self.refused(lambda: subscription._liwan_edit({'admin_login': 'new@x.sa'}, 'x'), 409, 'conflict', reason='frozen')
        self.refused(lambda: subscription._liwan_edit({'external_ref': 'NEW'}, 'x'), 409, 'conflict', reason='frozen')
        subscription._liwan_edit({'admin_name': 'Still editable'}, 'x')

    # ---- lines ----

    def test_lines_change_while_founding_and_active_and_not_after_an_invoice_in_founding(self):
        subscription = self.make()
        specs = self.default_lines()
        specs[0]['quantity'] = 7
        subscription._liwan_set_lines(specs, 'more seats', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.assertEqual(subscription.line_ids.filtered(lambda line: line.product_id == self.crm.product_variant_id).quantity, 7)
        self.today = subscription.founding_ends_on
        self.bill(subscription)
        self.refused(lambda: subscription._liwan_set_lines(specs, 'x', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines()), 409, 'conflict', reason='charge_invoiced')

    def test_an_active_subscription_edits_lines_for_the_next_charge_and_keeps_the_invoiced_lines(self):
        subscription = self.active()
        frozen = subscription.charge_ids.line_ids.mapped('quantity')
        specs = self.default_lines()
        specs[0]['quantity'] = 9
        subscription._liwan_set_lines(specs, 'growth', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.assertEqual(subscription.charge_ids.line_ids.mapped('quantity'), frozen)
        self.today = subscription.renewal_date
        due = subscription._liwan_due_charge(self.today)
        self.assertIn(9, [item['quantity'] for item in due['lines']])

    def test_suspended_and_ended_subscriptions_keep_their_lines(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        subscription._liwan_settle_timers()
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.refused(lambda: subscription._liwan_set_lines(self.default_lines(), 'x', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines()), 409, 'conflict', reason='not_editable')
        subscription._liwan_end('x')
        self.refused(lambda: subscription._liwan_set_lines(self.default_lines(), 'x', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines()), 409, 'conflict', reason='not_editable')

    def test_every_money_edit_is_logged_with_its_old_and_new_value(self):
        subscription = self.make()
        specs = self.default_lines()
        specs[0].update(quantity=6, unit_price=110.0, free_until=self.day(20))
        subscription._liwan_set_lines(specs, 'renegotiated', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        notes = subscription.log_ids.filtered(lambda row: row.kind == 'line').mapped('detail')
        self.assertEqual(len(notes), 3)
        self.assertTrue(any('quantity 5 -> 6' in note for note in notes))
        self.assertTrue(any('unit_price 100.0 -> 110.0' in note for note in notes))
        self.assertTrue(any('free_until - ->' in note for note in notes))

    # ---- the cycle ----

    def test_the_cycle_changes_while_founding_with_new_prices(self):
        subscription = self.make()
        prices = {self.crm.id: 1100.0, self.desk.id: 440.0}
        subscription._liwan_change_cycle('yearly', prices, 'annual deal')
        self.assertEqual(subscription.cycle, 'yearly')
        self.assertEqual(sorted(subscription.line_ids.mapped('unit_price')), [440.0, 1100.0])
        self.assertEqual(subscription.revision, 2)
        self.assertEqual(subscription.log_ids.filtered(lambda row: row.kind == 'cycle').detail, 'monthly -> yearly')

    def test_the_cycle_change_refusals(self):
        subscription = self.make()
        prices = {self.crm.id: 1.0, self.desk.id: 1.0}
        self.refused(lambda: subscription._liwan_change_cycle('weekly', prices, 'x'), 422, 'invalid', field='cycle')
        self.refused(lambda: subscription._liwan_change_cycle('monthly', prices, 'x'), 422, 'invalid', reason='unchanged')
        self.refused(lambda: subscription._liwan_change_cycle('yearly', {self.crm.id: 1.0}, 'x'), 422, 'invalid', field='prices')
        active = self.active()
        self.refused(lambda: active._liwan_change_cycle('yearly', prices, 'x'), 409, 'conflict', reason='not_founding')
        self.refused(lambda: active.write({'cycle': 'yearly'}), 409, 'conflict', reason='not_founding')
