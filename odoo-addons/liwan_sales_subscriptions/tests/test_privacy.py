# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The administrator a quotation names: dropped with a cancel, exported with the customer, and never left by an erase."""
from contextlib import suppress

from odoo.tests import tagged

from .common import DealCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_sales.tests.payment_common import PUBLIC

NAMED = ('Sara', 'sara@rowad.example.sa')


@tagged('post_install', '-at_install', 'liwan')
class TestAdministratorPrivacy(DealCase):

    def named(self, order):
        order.invalidate_recordset()
        return order.liwan_subscription_admin_name, order.liwan_subscription_admin_login

    def hooks(self):
        """The privacy hooks of the system administrator, who holds the erase and no right of Sales or Subscriptions."""
        return self.env['liwan.customers.privacy.hooks'].with_user(self.admin)

    def test_a_decline_and_a_cancel_drop_the_administrator_and_keep_the_terms(self):
        chosen = {'liwan_subscription_workspace_slug': 'rowad'}
        declined, cancelled, draft = self.deal(**chosen), self.deal(**chosen), self.draft_deal(**chosen)
        response = self.anon('POST', f'{PUBLIC}/{declined.id}/decline', {'access_token': declined.access_token})
        self.assertEqual(response.status_code, 200, response.text)
        for order in (cancelled, draft):
            self.act(self.seller, order.id, 'cancel')
        for order in (declined, cancelled, draft):
            self.assertEqual(self.named(order), (False, False))
            self.assertFalse(order.liwan_subscription_workspace_slug)
            self.assertEqual((order.state, order.liwan_subscription_cycle), ('cancel', 'monthly'))

    def test_a_reopened_quotation_says_the_administrator_is_missing_until_the_terms_are_saved_again(self):
        order = self.deal()
        for action in ('cancel', 'reopen'):
            self.act(self.seller, order.id, action)
        body = self.ask(self.seller, 'GET', self.terms_url(order))
        self.assertEqual((body['problem']['reason'], body['terms']['admin_name']), ('administrator_missing', None))
        self.assertEqual(self.held_reason(order._liwan_require_openable), 'administrator_missing')
        self.assertIsNone(self.ask(self.seller, 'PUT', self.terms_url(order), self.terms_body())['problem'])
        self.send_via_api(self.seller, order.id)
        self.assertEqual(self.opened(self.accepted(order)).admin_name, 'Sara')

    def test_an_erase_waits_for_the_open_terms_and_writes_nothing_before(self):
        for order in (self.draft_deal(), self.deal()):
            with self.subTest(state=order.state):
                customer = order.partner_id
                with self.assertRaises(LiwanAccessRule) as caught:
                    self.hooks()._liwan_subject_erase(customer)
                self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
                self.assertEqual(caught.exception.details['incomplete'], [{
                    'key': 'sales_subscription_terms', 'owner': 'liwan_sales_subscriptions', 'reason': 'open_subscription_terms',
                }])
                # With no savepoint around it, a write made before the refusal would show.
                before = (customer.name, customer.email)
                with suppress(LiwanAccessRule):
                    self.hooks()._liwan_subject_erase(customer)
                self.env.invalidate_all()
                self.assertEqual((customer.name, customer.email, *self.named(order)), (*before, *NAMED))
                self.act(self.seller, order.id, 'cancel')
                self.hooks()._liwan_subject_erase(customer)
                self.env.invalidate_all()
                self.assertNotEqual(customer.name, before[0])
                self.assertEqual(self.named(order), (False, False))

    def test_the_customer_export_carries_the_open_terms_alone(self):
        draft = self.draft_deal(liwan_subscription_workspace_slug='rowad')
        plain = self.quotation()
        plain.partner_id = draft.partner_id
        for order, rows in (
            (draft, [[draft.id, draft.name, 'monthly', draft.liwan_founding_ends_on, *NAMED, 'rowad']]), (self.accepted(self.deal()), []),
        ):
            sheet = next(
                sheet for sheet in self.hooks()._liwan_subject_export(order.partner_id) if sheet['key'] == 'sales_subscription_terms'
            )
            self.assertEqual((sheet['rows'], len(sheet['header'])), (rows, 7))
