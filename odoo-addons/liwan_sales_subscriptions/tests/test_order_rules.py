# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What an attached subscription changes on its order: reopening, cancelling, refunds and invoicing in Sales."""
from datetime import timedelta

from odoo.tests import tagged

from .common import DealCase
from odoo.addons.liwan_sales.tests.payment_common import ORDERS


@tagged('post_install', '-at_install', 'liwan')
class TestOrderRules(DealCase):

    def actions(self, order):
        return self.ask(self.boss, 'GET', f'{ORDERS}/{order.id}')['actions']

    def end(self, subscription):
        subscription.with_user(self.boss)._liwan_end('the customer left')

    def test_the_order_is_never_reopened_and_not_cancelled_while_the_subscription_lives(self):
        order = self.accepted(self.deal())
        actions = self.actions(order)
        self.assertEqual((actions['reopen'], actions['cancel'], actions['send'], actions['lock']), (False, False, False, True))
        for action in ('cancel', 'reopen'):
            self.act(self.boss, order.id, action, expect=403)

    def test_a_subscription_ended_in_its_founding_period_frees_the_cancel(self):
        order = self.accepted(self.deal())
        subscription = self.opened(order)
        self.end(subscription)
        self.assertTrue(self.actions(order)['cancel'])
        # A salesperson who reads no subscription is told the same.
        self.take_roles(self.seller, 'liwan_sales.role_sales_manager')
        self.act(self.seller, order.id, 'cancel')
        order.invalidate_recordset()
        self.assertEqual((order.state, order.liwan_subscription_id), ('cancel', subscription))
        self.assertFalse(self.actions(order)['reopen'])

    def test_a_subscription_ended_on_or_after_its_first_billing_day_does_not(self):
        order = self.accepted(self.deal())
        self.today += timedelta(days=14)
        self.end(self.opened(order))
        self.assertFalse(self.actions(order)['cancel'])

    def test_a_charge_that_holds_an_invoice_or_was_settled_keeps_the_order(self):
        invoiced = self.accepted(self.deal())
        subscription = self.opened(invoiced)
        self.report_created(subscription, self.subscription_invoice(invoiced))
        self.end(subscription)
        self.assertFalse(self.actions(invoiced)['cancel'])
        subscription._liwan_report_invoice_voided(subscription.charge_ids.invoice_id)
        self.assertTrue(self.actions(invoiced)['cancel'])

    def test_a_resend_keeps_the_terms_and_asks_again(self):
        order = self.deal()
        self.act(self.seller, order.id, 'reopen')
        order.invalidate_recordset()
        self.assertEqual((order.state, order.liwan_subscription_cycle), ('draft', 'monthly'))
        self.send_via_api(self.seller, order.id)
        self.opened(self.accepted(order))

    def test_nothing_is_refundable_while_the_order_stands_and_all_of_it_after_the_cancel(self):
        order = self.deal('percent', 50)
        self.pay(order, 150.0)
        subscription = self.opened(order)
        self.assertEqual(order.liwan_refund_due_amount, 0.0)
        self.end(subscription)
        self.assertEqual(order.liwan_refund_due_amount, 0.0)
        self.act(self.boss, order.id, 'cancel')
        order.invalidate_recordset()
        self.assertEqual(order.liwan_refund_due_amount, 150.0)
        self.env['liwan.payments.service']._liwan_record_refund(order, 150.0, 'GW-REFUND')
        self.assertEqual((order.liwan_refund_due_amount, order._liwan_received()), (0.0, 0.0))

    def test_a_quotation_not_confirmed_yet_gives_its_money_back_as_before(self):
        order = self.deal('percent', 50)
        self.pay(order, 100.0)
        self.assertEqual((order.state, order.liwan_refund_due_amount), ('sent', 100.0))

    def test_sales_has_nothing_to_invoice(self):
        order = self.accepted(self.deal())
        line = order.order_line
        self.assertEqual((line.qty_to_invoice, line.untaxed_amount_to_invoice, line.amount_to_invoice), (0.0, 0.0, 0.0))
        self.assertEqual((order.invoice_status, order.amount_to_invoice, order._liwan_invoice_figures()['to_invoice']), ('no', 0.0, 0.0))
        self.company.account_use_credit_limit = True
        self.assertEqual(order.partner_id.with_company(self.company).credit_to_invoice, 0.0)

    def test_a_settled_payment_makes_no_sales_invoice_with_automatic_invoicing_on(self):
        self.env['ir.config_parameter'].set_param('sale.automatic_invoice', 'True')
        for mode, percent, amount in (('full', None, 300.0), ('percent', 50, 150.0)):
            with self.subTest(mode=mode):
                order = self.deal(mode, percent)
                tx = self.pay(order, amount)
                self.opened(order)
                self.assertFalse(order.invoice_ids | tx.invoice_ids)
