# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A quotation that cannot open its subscription is not sent, and one that stopped being able to stays unconfirmed with the
acceptance or the payment kept, until staff fix the reason and confirm it."""
from odoo.tests import tagged

from .common import SALES_AGENT, SUBSCRIPTIONS_FEATURE, DealCase
from odoo.addons.liwan_sales.tests.payment_common import ORDERS
from odoo.addons.liwan_subscriptions.tests.common import MANAGER_ROLE


@tagged('post_install', '-at_install', 'liwan')
class TestHeldConfirmation(DealCase):

    def problem(self, order):
        return (self.ask(self.boss, 'GET', self.terms_url(order))['problem'] or {}).get('reason')

    def staff_payment(self, order):
        return self.ask(self.boss, 'GET', f'{ORDERS}/{order.id}')['payment']

    def close(self, reason, order):
        """Make ``reason`` true for ``order`` and return what undoes it."""
        if reason == 'customer_has_live_subscription':
            live = self.live_subscription(order)
            return lambda: live.with_user(self.seller)._liwan_end('moved to another plan')
        if reason == 'seller_not_allowed':
            self.take_roles(self.seller, SALES_AGENT)
            return lambda: self.take_roles(self.seller, SALES_AGENT, MANAGER_ROLE)
        self.feature(SUBSCRIPTIONS_FEATURE, False)
        return lambda: self.feature(SUBSCRIPTIONS_FEATURE, True)

    REASONS = ('customer_has_live_subscription', 'seller_not_allowed', 'subscriptions_closed')

    def test_an_acceptance_is_kept_and_confirmed_after_the_fix(self):
        for reason in self.REASONS:
            with self.subTest(reason=reason):
                order = self.deal()
                fix = self.close(reason, order)
                self.accepted(order)
                self.assertEqual((order.state, order.liwan_answer, order.liwan_subscription_id.id), ('sent', 'accepted', False))
                if reason != 'subscriptions_closed':
                    self.assertEqual(self.problem(order), reason)
                fix()
                self.assertIsNone(self.problem(order))
                self.act(self.sales_boss, order.id, 'confirm')
                self.opened(order)

    def test_a_payment_is_kept_and_prepays_after_the_fix(self):
        for reason in self.REASONS:
            with self.subTest(reason=reason):
                order = self.deal('full')
                fix = self.close(reason, order)
                tx = self.pay(order, 300.0)
                self.assertEqual((order.state, tx.state, order._liwan_received()), ('sent', 'done', 300.0))
                self.assertFalse(tx.payment_id.liwan_subscription_id)
                self.assertEqual(self.staff_payment(order)['attention'], 'payment_awaits_confirmation')
                fix()
                self.act(self.sales_boss, order.id, 'confirm')
                self.assertEqual(tx.payment_id.liwan_subscription_id, self.opened(order))
                self.assertIsNone(self.staff_payment(order)['attention'])

    def test_a_quotation_that_cannot_open_is_not_offered_for_payment(self):
        first = self.deal('full')
        second = self.deal('full', partner_id=first.partner_id.id)
        self.assertEqual((first._liwan_pay_state(), second._liwan_pay_state()), ('payable', 'payable'))
        self.pay(first, 300.0)
        self.opened(first)
        self.assertEqual((second._liwan_pay_state(), self.staff_payment(second)['link']), ('not_payable', 'unavailable'))
        started = self.api('POST', f'/api/v1/public/payments/orders/{second.id}/transactions', json={
            'access_token': second._portal_ensure_token(), 'provider_id': self.paymob.id, 'payment_method_id': self.card.id,
        })
        self.assertEqual((started.status_code, started.json()['code']), (409, 'not_payable'))
        first.liwan_subscription_id.with_user(self.seller)._liwan_end('moved to another plan')
        self.assertEqual(second._liwan_pay_state(), 'payable')

    def test_staff_read_the_reason_when_they_confirm(self):
        order = self.deal()
        self.live_subscription(order)
        response = self.api_as(self.sales_boss, 'POST', f'{ORDERS}/{order.id}/confirm')
        body = self.refused(response, 422, 'subscription_not_opened')
        self.assertEqual(body['details'], {'reason': 'customer_has_live_subscription'})
        order.invalidate_recordset()
        self.assertEqual(order.state, 'sent')

    def test_a_quotation_that_cannot_open_is_neither_sent_nor_shared(self):
        order = self.draft_deal()
        self.live_subscription(order)
        mails = self.env['mail.mail'].search_count([])
        for action in ('send', 'share-link'):
            with self.subTest(action=action), self.pdf_engine():
                response = self.api_as(self.seller, 'POST', f'{ORDERS}/{order.id}/{action}')
                self.assertEqual(self.refused(response, 422, 'invalid')['details'], {'reason': 'customer_has_live_subscription'})
                order.invalidate_recordset()
                self.assertEqual((order.state, order.liwan_answer_mode), ('draft', False))
        self.assertEqual(self.env['mail.mail'].search_count([]), mails)

    def test_a_share_link_and_a_resend_of_a_good_one_work(self):
        self.set_answer('accept', confirms=True)
        order = self.draft_deal()
        self.assertIn(f'/quote/{order.id}', self.act(self.seller, order.id, 'share-link')['path'])
        self.send_via_api(self.seller, order.id)
        self.opened(self.accepted(order))
        self.assertIn(f'/quote/{order.id}', self.act(self.seller, order.id, 'share-link')['path'])

    def test_the_salesperson_is_judged_when_a_manager_sends_for_them(self):
        order = self.draft_deal()
        self.take_roles(self.seller, SALES_AGENT)
        with self.pdf_engine():
            response = self.api_as(self.boss, 'POST', f'{ORDERS}/{order.id}/send')
        self.assertEqual(self.refused(response, 422, 'invalid')['details'], {'reason': 'seller_not_allowed'})

    def test_every_reason_the_lines_and_the_customer_give(self):
        coded = self.plan('No code yet', 'DEAL-NONE')
        coded.default_code = False
        cases = {
            'no_product_line': [self.deal_line(self.seats, 0)],
            'quantity_not_whole': [self.deal_line(self.seats, 1.5)],
            'price_negative': [self.deal_line(self.seats, 1, -5.0), self.deal_line(self.desk, 1, 50.0)],
            'product_repeated': [self.deal_line(self.seats), self.deal_line(self.seats)],
            'product_code_missing': [self.deal_line(coded)],
            'product_unavailable': [self.deal_line(self.variant_template())],
        }
        for reason, lines in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(self.held_reason(self.draft_deal(lines=lines)._liwan_require_openable), reason)
        stranger = self.draft_deal()
        stranger.partner_id.liwan_party = False
        self.assertEqual(self.held_reason(stranger._liwan_require_openable), 'customer_unavailable')
        dollars = self.env['product.pricelist'].create({'name': 'USD', 'currency_id': self.env.ref('base.USD').id})
        foreign = self.draft_deal()
        foreign.pricelist_id = dollars
        self.assertEqual(self.held_reason(foreign._liwan_require_openable), 'currency')

    def test_a_section_and_a_line_of_zero_are_skipped(self):
        section = {'display_type': 'line_section', 'name': 'Plan'}
        order = self.deal(lines=[(0, 0, section), self.deal_line(self.seats, 2), self.deal_line(self.desk, 0)])
        subscription = self.opened(self.accepted(order))
        self.assertEqual([(line.product_id, line.quantity) for line in subscription.line_ids], [(self.seats.product_variant_id, 2)])

    def test_the_contact_of_a_company_opens_it_for_the_company(self):
        service = self.env['liwan.customers.service']
        company = service._liwan_create({'name': 'Rowad', 'is_company': True})
        contact = service._liwan_create({'name': 'Contact of Rowad', 'parent_id': company.id})
        order = self.draft_deal(partner_id=contact.id)
        self.act(self.seller, order.id, 'confirm')
        self.assertEqual(self.opened(order).partner_id, company)
