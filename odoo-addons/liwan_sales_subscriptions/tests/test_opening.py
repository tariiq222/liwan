# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A quotation with subscription terms opens one subscription when it is confirmed: by the acceptance or the signature when
the tenant's setting says so, by the payment it asks for, or by staff."""
from datetime import date, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from .common import SALES_AGENT, DealCase
from odoo.addons.liwan_sales.tests.common import Scope
from odoo.addons.liwan_sales.tests.payment_common import ORDERS, PUBLIC
from odoo.addons.liwan_subscriptions.tests.common import MANAGER_ROLE, SUBSCRIPTIONS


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

    def test_a_first_billing_day_at_the_end_of_the_calendar_opens_with_no_period_to_settle(self):
        order = self.draft_deal()
        self.ask(self.seller, 'PUT', self.terms_url(order), self.terms_body(founding_ends_on=date.max.isoformat()))
        subscription = self.opened(self.accepted(self.deal(founding_in=(date.max - self.today).days)))
        self.assertEqual(subscription.founding_ends_on, date.max)
        self.assertIsNone(self.ask(self.boss, 'GET', f'{SUBSCRIPTIONS}/{subscription.id}')['settle_period'])

    def test_the_seller_creates_it_and_nothing_stays_elevated(self):
        subscription = self.opened(self.accepted(self.deal()))
        self.assertEqual(subscription.create_uid, self.seller)
        self.assertEqual(subscription.log_ids.user_id, self.seller)

    def test_a_branch_deal_opens_in_its_branch(self):
        seller = self.dealer('deal_branch_seller', SALES_AGENT, MANAGER_ROLE, company=self.branch)
        order = self.sent(
            'accept', confirms=True, scope=Scope(self.branch, seller, seller, seller), lines=[self.deal_line(self.seats)],
            **self.terms(),
        )
        subscription = self.opened(self.accepted(order))
        self.assertEqual((subscription.company_id, subscription.user_id, subscription.create_uid), (self.branch, seller, seller))

    def test_the_signature_opens_it(self):
        order = self.accepted(self.deal(answer='accept_and_sign'), self.sign_body())
        self.assertEqual(self.subscriptions_of(order), self.opened(order))
        self.assertEqual((order.liwan_answer, order.signed_by), ('accepted', 'Mona'))

    def test_a_second_acceptance_opens_nothing(self):
        order = self.accepted(self.deal())
        subscription = self.opened(order)
        self.assertEqual(self.accept(order).status_code, 422)
        self.assertEqual(self.opened(order), subscription)
        self.assertEqual(self.subscriptions_of(order), subscription)

    def test_with_the_setting_off_the_answer_waits_for_staff_who_open_what_was_agreed(self):
        for answer, body, signer in (('accept', None, False), ('accept_and_sign', self.sign_body(), 'Mona')):
            with self.subTest(answer=answer):
                order = self.accepted(self.deal(answer=answer, confirms=False, cycle='quarterly', lines=[
                    self.deal_line(self.seats, 3, 100.0), self.deal_line(self.desk, 2, 50.0, discount=10),
                ]), body)
                agreed = self.today + timedelta(days=14)
                self.assertEqual((order.state, order.liwan_answer, order.signed_by, bool(order.signature)), ('sent', 'accepted', signer, bool(signer)))
                self.assertEqual(
                    (order.liwan_subscription_cycle, order.liwan_founding_ends_on, order.liwan_subscription_admin_name, order.liwan_subscription_admin_login),
                    ('quarterly', agreed, 'Sara', 'sara@rowad.example.sa'),
                )
                self.refused(self.accept(order, body), 422, 'already_answered')
                self.assertFalse(order.liwan_subscription_id or self.subscriptions_of(order))
                self.act(self.boss, order.id, 'confirm')
                subscription = self.opened(order)
                self.assertEqual(
                    (subscription.partner_id, subscription.user_id, subscription.cycle, subscription.founding_ends_on),
                    (order.partner_id, self.seller, 'quarterly', agreed),
                )
                self.assertEqual((subscription.admin_name, subscription.admin_login), ('Sara', 'sara@rowad.example.sa'))
                self.assertEqual(
                    [(line.product_id, line.quantity, line.unit_price) for line in subscription.line_ids],
                    [(self.seats.product_variant_id, 3, 100.0), (self.desk.product_variant_id, 2, 45.0)],
                )
                contract = self.ask(self.seller, 'GET', self.contract_url(subscription))
                self.assertEqual(
                    (contract['order']['id'], contract['answer'], contract['signed_by'], contract['founding_ends_on']),
                    (order.id, 'accepted', signer or None, fields.Date.to_string(agreed)),
                )
                self.refused(self.accept(order, body), 422, 'already_answered')
                self.assertEqual(self.subscriptions_of(order), subscription)

    def test_an_accepted_quotation_that_expired_before_staff_confirmed_it_is_answered_again(self):
        order = self.accepted(self.deal(confirms=False))
        self.lapse(order)
        self.refused(self.api_as(self.seller, 'POST', f'{ORDERS}/{order.id}/confirm'), 422, 'quotation_expired')
        order.invalidate_recordset()
        self.assertEqual((order.state, order.liwan_answer, order.liwan_subscription_admin_name), ('sent', 'accepted', 'Sara'))
        self.assertFalse(self.subscriptions_of(order))
        self.act(self.seller, order.id, 'reopen')
        self.patch_order(self.seller, order.id, {'validity_date': fields.Date.to_string(fields.Date.today() + timedelta(days=7))})
        self.send_via_api(self.seller, order.id)
        order.invalidate_recordset()
        self.assertEqual((order.state, order.liwan_answer, order.liwan_subscription_admin_name), ('sent', False, 'Sara'))
        self.accepted(order)
        self.act(self.seller, order.id, 'confirm')
        self.assertEqual(self.subscriptions_of(order), self.opened(order))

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
        for confirms in (True, False):
            for answer, body in (('accept', None), ('accept_and_sign', self.sign_body())):
                with self.subTest(confirms=confirms, first=answer):
                    answered = self.accepted(self.deal('full', answer=answer, confirms=confirms), body)
                    self.assertEqual((answered.state, answered.liwan_answer), ('sent', 'accepted'))
                    self.assertFalse(self.subscriptions_of(answered))
                    self.pay(answered, 300.0)
                    self.assertEqual(self.subscriptions_of(answered), self.opened(answered))
            with self.subTest(confirms=confirms, first='payment'):
                paid = self.deal('full', answer='accept_and_sign', confirms=confirms)
                tx = self.pay(paid, 300.0)
                self.assertEqual(paid.state, 'sent')
                self.assertFalse(self.subscriptions_of(paid))
                subscription = self.opened(self.accepted(paid, self.sign_body()))
                self.assertEqual((tx.payment_id.liwan_subscription_id, self.subscriptions_of(paid)), (subscription, subscription))

    def test_staff_confirm_a_draft_and_the_one_who_holds_the_right_creates_it(self):
        order = self.draft_deal()
        self.act(self.boss, order.id, 'confirm')
        subscription = self.opened(order)
        self.assertEqual((subscription.create_uid, subscription.user_id), (self.boss, self.seller))
        other = self.draft_deal()
        self.act(self.sales_boss, other.id, 'confirm')
        self.assertEqual(self.opened(other).create_uid, self.seller)

    def test_a_decline_and_a_cancel_open_nothing(self):
        for confirms in (True, False):
            declined = self.deal(confirms=confirms)
            self.anon('POST', f'{PUBLIC}/{declined.id}/decline', {'access_token': declined.access_token})
            cancelled = self.deal(confirms=confirms)
            self.act(self.seller, cancelled.id, 'cancel')
            for order in (declined, cancelled):
                with self.subTest(confirms=confirms, declined=order == declined):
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
