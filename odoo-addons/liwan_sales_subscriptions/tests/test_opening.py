# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""An accepted, signed, paid or staff-confirmed quotation with subscription terms opens one subscription."""
from datetime import timedelta
from unittest.mock import patch

from odoo.tests import tagged

from .common import SALES_AGENT, DealCase
from odoo.addons.liwan_sales.tests.common import Scope
from odoo.addons.liwan_sales.tests.payment_common import PUBLIC
from odoo.addons.liwan_subscriptions.tests.common import MANAGER_ROLE


@tagged('post_install', '-at_install', 'liwan')
class TestOpening(DealCase):

    def test_the_acceptance_opens_the_subscription_as_it_was_agreed(self):
        for mode in ('saas', 'non_saas'):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                order = self.deal(cycle='quarterly', lines=[
                    self.deal_line(self.seats, 3, 100.0), self.deal_line(self.desk, 2, 50.0, discount=10),
                ])
                subscription = self.opened(self.accepted(order))
                self.assertEqual(
                    (subscription.partner_id, subscription.user_id, subscription.cycle, subscription.status),
                    (order.partner_id, self.seller, 'quarterly', 'founding'),
                )
                self.assertEqual(subscription.founding_ends_on, self.today + timedelta(days=14))
                self.assertEqual((subscription.admin_name, subscription.admin_login), ('Sara', 'sara@rowad.example.sa'))
                self.assertEqual(
                    [(line.product_id, line.quantity, line.unit_price) for line in subscription.line_ids],
                    [(self.seats.product_variant_id, 3, 100.0), (self.desk.product_variant_id, 2, 45.0)],
                )
                self.assertFalse(order.liwan_subscription_admin_name or order.liwan_subscription_admin_login)
                self.assertEqual(
                    (order.liwan_subscription_cycle, order.liwan_founding_ends_on),
                    ('quarterly', subscription.founding_ends_on),
                )

    def test_the_seller_creates_it_and_nothing_stays_elevated(self):
        subscription = self.opened(self.accepted(self.deal()))
        self.assertEqual(subscription.create_uid, self.seller)
        self.assertEqual(subscription.log_ids.user_id, self.seller)

    def test_a_branch_deal_opens_in_its_branch(self):
        seller = self.dealer('deal_branch_seller', SALES_AGENT, MANAGER_ROLE, company=self.branch)
        order = self.sent(
            'accept', scope=Scope(self.branch, seller, seller, seller), lines=[self.deal_line(self.seats)], **self.terms(),
        )
        subscription = self.opened(self.accepted(order))
        self.assertEqual((subscription.company_id, subscription.user_id, subscription.create_uid), (self.branch, seller, seller))

    def test_the_signature_opens_it(self):
        order = self.accepted(self.deal(answer='accept_and_sign'), self.sign_body())
        self.opened(order)
        self.assertEqual((order.liwan_answer, order.signed_by), ('accepted', 'Mona'))

    def test_a_second_acceptance_opens_nothing(self):
        order = self.accepted(self.deal())
        subscription = self.opened(order)
        self.assertEqual(self.accept(order).status_code, 422)
        self.assertEqual(self.opened(order), subscription)
        self.assertEqual(self.subscriptions_of(order), subscription)

    def test_the_acceptance_confirms_whatever_the_setting_says_and_only_for_terms(self):
        order = self.deal(confirms=False)
        self.assertFalse(order.liwan_acceptance_confirms)
        self.opened(self.accepted(order))
        plain = self.accepted(self.payable('off', scope=self.office))
        self.assertEqual((plain.state, plain.liwan_answer), ('sent', 'accepted'))

    def test_a_payment_opens_it_once_however_often_it_is_reported(self):
        order = self.deal('full')
        tx = self.pay(order, 300.0)
        subscription = self.opened(order)
        tx._post_process()
        self.assertEqual(self.opened(order), subscription)
        self.assertEqual(self.subscriptions_of(order), subscription)
        self.assertEqual(tx.payment_id.liwan_subscription_id, subscription)
        self.assertEqual(subscription.create_uid, self.seller)

    def test_a_quotation_to_be_paid_waits_for_the_payment_and_the_signature_in_either_order(self):
        accepted = self.accepted(self.deal('full'))
        self.assertEqual((accepted.state, accepted.liwan_answer), ('sent', 'accepted'))
        self.assertFalse(self.subscriptions_of(accepted))
        self.pay(accepted, 300.0)
        self.opened(accepted)
        paid_first = self.deal('full', answer='accept_and_sign')
        tx = self.pay(paid_first, 300.0)
        self.assertEqual(paid_first.state, 'sent')
        subscription = self.opened(self.accepted(paid_first, self.sign_body()))
        self.assertEqual(tx.payment_id.liwan_subscription_id, subscription)

    def test_staff_confirm_a_draft_and_the_one_who_holds_the_right_creates_it(self):
        order = self.draft_deal()
        self.act(self.boss, order.id, 'confirm')
        subscription = self.opened(order)
        self.assertEqual((subscription.create_uid, subscription.user_id), (self.boss, self.seller))
        other = self.draft_deal()
        self.act(self.sales_boss, other.id, 'confirm')
        self.assertEqual(self.opened(other).create_uid, self.seller)

    def test_a_decline_and_a_cancel_open_nothing(self):
        declined = self.deal()
        self.anon('POST', f'{PUBLIC}/{declined.id}/decline', {'access_token': declined.access_token})
        cancelled = self.deal()
        self.act(self.seller, cancelled.id, 'cancel')
        for order in (declined, cancelled):
            order.invalidate_recordset()
            self.assertEqual((order.state, order.liwan_subscription_id.id), ('cancel', False))
            self.assertFalse(self.subscriptions_of(order))

    def test_a_first_billing_day_that_passed_becomes_the_day_of_the_confirmation(self):
        order = self.deal(founding_in=2)
        agreed = order.liwan_founding_ends_on
        self.today += timedelta(days=5)
        self.assertEqual(self.opened(self.accepted(order)).founding_ends_on, self.today)
        self.assertEqual(order.liwan_founding_ends_on, agreed)

    def test_a_quotation_without_terms_is_unchanged(self):
        order = self.payable('off', scope=self.office, confirms=True)
        self.accepted(order)
        self.assertEqual((order.state, order.liwan_subscription_id.id), ('sale', False))
        self.assertEqual(order.invoice_status, 'to invoice')
        self.assertEqual(order.order_line.liwan_subscription_price, 0.0)

    def test_a_duplicate_carries_no_terms(self):
        order = self.accepted(self.deal())
        copy = self.env['sale.order'].browse(self.act(self.seller, order.id, 'duplicate')['id'])
        self.assertFalse(copy.liwan_subscription_cycle or copy.liwan_founding_ends_on or copy.liwan_subscription_id)

    def test_a_programming_error_is_not_a_refusal(self):
        order = self.deal()
        subscriptions = type(self.env['liwan.subscription'])
        with patch.object(subscriptions, '_liwan_create_subscription', side_effect=ValueError('bug')), self.assertRaises(ValueError):
            self.env['liwan.sales.service']._liwan_move(order, 'confirm')
