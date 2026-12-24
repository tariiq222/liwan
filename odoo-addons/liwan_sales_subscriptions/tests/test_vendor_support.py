# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor support prepares a quotation with subscription terms and the customer's own staff commit to it: whoever starts the
confirmation is judged before the subscription is opened in the salesperson's name."""
from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import DealCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_sales.tests.common import BUYER_EMAIL
from odoo.addons.liwan_sales.tests.payment_common import ORDERS, PUBLIC
from odoo.addons.liwan_subscriptions.tests.common import SUBSCRIPTIONS

WITHHELD = ('confirm', 'send', 'share-link', 'cancel')


@tagged('post_install', '-at_install', 'liwan')
class TestVendorSupportDeals(DealCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': True})
        cls.support = new_test_user(
            cls.env, login='deal_support', password='deal_support_pass_123',
            groups='liwan_core.group_vendor_support', company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )
        cls.buyer.email = BUYER_EMAIL

    def ordinary(self, **extra):
        """A draft support wrote through the route for the seller."""
        body = self.order_body(salesperson_id=self.seller.id, lines=[self.product_line(self.seats, 3)], **extra)
        return self.env['sale.order'].browse(self.post(self.support, body)['id'])

    def with_terms(self, order):
        self.ask(self.seller, 'PUT', self.terms_url(order), self.terms_body())
        self.env.invalidate_all()
        return order

    def prepared(self, **extra):
        """A draft support wrote, which the seller then gave its subscription terms."""
        return self.with_terms(self.ordinary(**extra))

    def sent_by_staff(self, order):
        self.send_via_api(self.seller, order.id)
        self.env.invalidate_all()
        return order

    def footprint(self, order):
        """All a refused commitment must leave as it was."""
        self.env.invalidate_all()
        return (
            order.state, order.access_token, order.liwan_answer, order.liwan_subscription_cycle, order.liwan_subscription_admin_login,
            order.liwan_subscription_id, order.message_ids, self.subscriptions_of(order), self.env['mail.mail'].search_count([]),
        )

    def assert_withheld(self, order, *actions):
        for action in actions:
            with self.subTest(state=order.state, action=action), self.pdf_engine():
                before = self.footprint(order)
                response = self.api_as(self.support, 'POST', f'{ORDERS}/{order.id}/{action}')
                self.refused(response, 403, 'support_cannot_decide')
                self.assertEqual(self.footprint(order), before)

    def detail(self, user, order):
        return self.ask(user, 'GET', f'{ORDERS}/{order.id}')

    def test_support_commits_to_no_subscription_quotation_and_the_staff_do(self):
        order = self.prepared()
        self.assertEqual((order.create_uid, order.user_id), (self.support, self.seller))
        self.assert_withheld(order, *WITHHELD)
        self.sent_by_staff(order)
        self.assert_withheld(order, *WITHHELD, 'reopen')
        self.act(self.seller, order.id, 'confirm')
        self.assertEqual(self.subscriptions_of(order), self.opened(order))
        self.assert_withheld(order, 'share-link', 'cancel')

    def test_the_wire_says_what_is_withheld_and_from_whom(self):
        order = self.prepared()
        support, seller = self.detail(self.support, order), self.detail(self.seller, order)
        offered = {name: support['actions'][name] for name in ('edit', 'send', 'confirm', 'cancel')}
        self.assertEqual(offered, {'edit': True, 'send': False, 'confirm': False, 'cancel': False})
        self.assertEqual((support['support_refused'], support['resend_refused']), (True, False))
        self.assertTrue(all(seller['actions'][name] for name in ('edit', 'send', 'confirm', 'cancel')))
        self.assertFalse(seller['support_refused'])

    def test_support_reopens_a_cancelled_one_and_never_an_answered_one(self):
        order = self.accepted(self.sent_by_staff(self.prepared()))
        self.assertEqual((order.state, order.liwan_answer), ('sent', 'accepted'))
        self.assertFalse(self.detail(self.support, order)['actions']['reopen'])
        self.assertTrue(self.detail(self.seller, order)['actions']['reopen'])
        self.assert_withheld(order, 'reopen')
        self.act(self.seller, order.id, 'cancel')
        self.assertEqual(self.act(self.support, order.id, 'reopen')['state'], 'draft')

    def test_support_edits_the_lines_of_a_draft_with_terms_and_cannot_confirm_it(self):
        order = self.prepared()
        self.patch_order(self.support, order.id, {'lines': [self.product_line(self.seats, 5)]})
        self.env.invalidate_all()
        self.assertEqual((order.order_line.product_uom_qty, order.liwan_subscription_cycle), (5, 'monthly'))
        self.assert_withheld(order, 'confirm')

    def test_an_ordinary_quotation_stays_open_to_support(self):
        order = self.ordinary()
        self.assertFalse(self.detail(self.support, order)['support_refused'])
        self.assertIn(f'/quote/{order.id}?access_token=', self.act(self.support, order.id, 'share-link')['path'])
        self.send_via_api(self.support, order.id)
        self.assertEqual(self.act(self.support, order.id, 'confirm')['state'], 'confirmed')
        self.assertFalse(self.subscriptions_of(order))
        self.assertEqual(self.act(self.support, self.ordinary().id, 'cancel')['state'], 'cancelled')

    def test_the_customer_accepts_through_the_mail_the_staff_sent(self):
        self.set_answer('accept', True)
        order = self.accepted(self.sent_by_staff(self.prepared()))
        self.assertEqual(self.opened(order).create_uid, self.seller)

    def test_the_customer_accepts_through_the_link_the_staff_shared(self):
        self.set_answer('accept', True)
        order = self.prepared()
        path = self.act(self.seller, order.id, 'share-link')['path']
        self.env.invalidate_all()
        self.assertEqual(path, f'/quote/{order.id}?access_token={order.access_token}')
        self.opened(self.accepted(order))

    def taken_link(self, pending):
        """``(order, token)``: a quotation with terms and the token support took while it was an ordinary one. With
        ``pending``, a payment still under way moved the draft to ``sent`` before staff sent it."""
        order = self.ordinary()
        token = self.act(self.support, order.id, 'share-link')['path'].split('access_token=', 1)[1]
        self.act(self.seller, order.id, 'reopen')
        self.with_terms(order)
        if pending:
            tx = self.paymob_transaction(300.0, sale_order_ids=[Command.set(order.ids)])
            tx._set_pending()
            tx._post_process()
            self.env.invalidate_all()
        self.assertEqual((order.state, order.liwan_answer_mode), ('sent' if pending else 'draft', False))
        return order, token

    def test_a_link_support_took_before_the_terms_answers_nothing_after(self):
        self.set_answer('accept', True)
        for pending in (False, True):
            for opening in ('send', 'share-link'):
                with self.subTest(pending=pending, opening=opening), self.pdf_engine():
                    order, old = self.taken_link(pending)
                    self.act(self.seller, order.id, opening)
                    before = self.footprint(order)
                    for action in ('accept', 'decline'):
                        self.refused(self.anon('POST', f'{PUBLIC}/{order.id}/{action}', {'access_token': old}), 404, 'not_found')
                    self.assertEqual(self.footprint(order), before)
                    self.assertEqual(self.public(order).status_code, 200)

    def test_the_link_of_an_open_quotation_survives_a_resend(self):
        order = self.sent_by_staff(self.prepared())
        token = order.access_token
        self.assertEqual(self.sent_by_staff(order).access_token, token)

    def test_an_acceptance_in_the_support_session_that_would_confirm_records_nothing(self):
        self.set_answer('accept', True)
        order = self.sent_by_staff(self.prepared())
        before = self.footprint(order)
        response = self.api_as(self.support, 'POST', f'{PUBLIC}/{order.id}/accept', {'access_token': order.access_token})
        self.refused(response, 403, 'support_cannot_decide')
        self.assertEqual(self.footprint(order), before)

    def test_the_customers_payment_confirms_what_support_prepared(self):
        order = self.sent_by_staff(self.prepared(payment_to_confirm='full'))
        self.assert_withheld(order, 'confirm')
        self.pay(order, order.amount_total)
        self.assertEqual(self.subscriptions_of(order), self.opened(order))

    def test_a_payment_under_way_opens_nothing_on_lines_support_edited_after_a_reopen(self):
        order = self.sent_by_staff(self.prepared(payment_to_confirm='full'))
        amount = order.amount_total
        tx = self.paymob_transaction(amount, sale_order_ids=[Command.set(order.ids)], partner_id=order.partner_id.id)
        self.act(self.seller, order.id, 'reopen')
        self.patch_order(self.support, order.id, {'lines': [self.product_line(self.seats, 1)]})
        tx._set_pending()
        tx._post_process()
        tx._process('paymob', self.paymob_notification(tx, round(amount * 100)))
        tx._post_process()
        self.env.invalidate_all()
        self.assertEqual((order.state, order._liwan_held_reason()), ('sent', 'reopened'))
        self.assertFalse(order.liwan_subscription_id or self.subscriptions_of(order))

    def test_a_confirmed_order_keeps_its_link_when_staff_share_it(self):
        order = self.prepared()
        self.act(self.seller, order.id, 'confirm')
        order._portal_ensure_token()
        token = order.access_token
        self.assertIn(token, self.act(self.seller, order.id, 'share-link')['path'])

    def test_support_holds_none_of_the_subscription_and_refund_routes(self):
        draft = self.prepared()
        subscription = self.live_subscription(draft)
        item = f'{SUBSCRIPTIONS}/{subscription.id}'
        for method, url, body in (
            ('PUT', self.terms_url(draft), self.terms_body()), ('DELETE', self.terms_url(draft), None),
            ('POST', f'{item}/activate', {}), ('POST', f'{item}/cover', {}), ('POST', f'{item}/renewal/stop', {}),
            ('POST', f'{item}/end', {}), ('POST', f'{ORDERS}/{draft.id}/refunds', {'amount': 1, 'reference': 'GW-1'}),
        ):
            with self.subTest(method=method, url=url):
                self.refused(self.api_as(self.support, method, url, body), 403, 'forbidden')
