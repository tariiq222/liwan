# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""With Finance: the invoices of the hourly run and of an accountant take the prepayment as they post, the subscription
follows, and Sales bills nothing of it."""
from odoo.tests import tagged

from .finance_common import FinanceDealCase
from odoo.addons.liwan_sales.tests.payment_common import ORDERS


@tagged('post_install', '-at_install', 'liwan')
class TestPrepaidInvoices(FinanceDealCase):

    def test_a_deal_paid_in_full_is_invoiced_paid_and_active(self):
        order = self.seats_deal()
        self.pay(order, 345.0)
        subscription, bill = self.first_bill(order)
        self.assertEqual((bill.amount_untaxed, bill.amount_total, bill.amount_residual), (300.0, 345.0, 0.0))
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('active', 'paid'))
        self.assertEqual(subscription.charge_ids.invoice_id, bill.id)
        self.run_billing()
        self.assertEqual(self.bills(subscription), bill)
        self.assertFalse(order.invoice_ids)

    def test_a_price_that_does_not_divide_leaves_no_residual(self):
        for quantity, price in ((3, 50.0), (1, 100.01), (7, 11.11)):
            with self.subTest(quantity=quantity, price=price):
                order = self.seats_deal(quantity=quantity, price=price)
                self.pay(order, order.amount_total)
                subscription, bill = self.first_bill(order)
                self.assertEqual((bill.amount_residual, subscription.status), (0.0, 'active'))
                self.today = self.START

    def test_half_paid_leaves_half_to_pay_and_the_rest_activates_it(self):
        order = self.seats_deal('percent', 50)
        self.pay(order, 172.5)
        subscription, bill = self.first_bill(order)
        self.assertEqual((bill.amount_residual, subscription.status), (172.5, 'founding'))
        self.pay(order, 172.5)
        self.env.invalidate_all()
        self.assertEqual((bill.amount_residual, subscription.status), (0.0, 'active'))

    def test_a_smaller_first_cycle_leaves_the_money_to_the_next(self):
        order = self.seats_deal()
        self.pay(order, 345.0)
        subscription = self.opened(order)
        subscription.with_user(self.seller)._liwan_set_lines(
            [{'product_id': self.seats.id, 'quantity': 2, 'unit_price': 100.0}], 'two seats are enough',
         expected_revision=subscription.with_user(self.seller).revision, expected_lines=subscription.with_user(self.seller)._liwan_reviewed_lines(),
        )
        subscription, first = self.first_bill(order)
        self.assertEqual((first.amount_total, first.amount_residual, subscription.status), (230.0, 0.0, 'active'))
        self.today = subscription.renewal_date
        self.run_billing()
        second = self.bills(subscription) - first
        self.assertEqual((second.amount_total, second.amount_residual), (230.0, 115.0))

    def test_an_accountant_who_posts_by_hand_settles_it_too(self):
        order = self.seats_deal()
        self.pay(order, 345.0)
        subscription = self.opened(order)
        self.today = subscription.founding_ends_on
        due = subscription._liwan_due_charge(self.today)
        journal = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'sale')], limit=1)
        bill = subscription._liwan_make(due, journal)
        self.assertEqual(bill.state, 'draft')
        self.ask(self.accountant, 'POST', f'/api/v1/finance/invoices/{bill.id}/post')
        self.env.invalidate_all()
        self.assertEqual((bill.state, bill.amount_residual, subscription.status), ('posted', 0.0, 'active'))

    def test_a_voided_invoice_gives_the_money_to_the_new_one(self):
        order = self.seats_deal('percent', 50)
        self.pay(order, 172.5)
        subscription, void = self.first_bill(order)
        void.button_cancel()
        self.assertFalse(subscription.charge_ids.invoice_id)
        self.run_billing()
        bill = self.bills(subscription, ('posted',))
        self.assertEqual((len(bill), bill.amount_residual), (1, 172.5))
        self.assertNotEqual(bill, void)

    def test_sales_makes_no_invoice_of_it_by_any_door(self):
        self.env['ir.config_parameter'].set_param('sale.automatic_invoice', 'True')
        order = self.seats_deal('percent', 50)
        self.pay(order, 172.5)
        for body in ({'method': 'order'}, {'method': 'percent', 'percent': 10}, {'method': 'amount', 'amount': 5}):
            with self.subTest(body=body):
                response = self.api_as(self.biller, 'POST', f'{ORDERS}/{order.id}/invoices', body)
                self.assertEqual(response.status_code, 422, response.text)
        block = self.ask(self.biller, 'GET', f'{ORDERS}/{order.id}')['invoicing']
        self.assertEqual((block['status'], block['amount_to_invoice'], block['can_invoice'], block['can_down_payment']), ('none', 0.0, False, False))
        subscription, bill = self.first_bill(order)
        self.assertEqual((self.bills(subscription), order.invoice_ids.ids), (bill, []))

    def test_the_credit_exposure_leaves_a_subscription_order_out_and_counts_an_ordinary_one(self):
        """The two figures Finance adds up for an order's own exposure (``_unbilled_amount`` of its credit limit), and stock's."""
        self.company.account_use_credit_limit = True
        deal = self.accepted(self.seats_deal('off'))
        self.opened(deal)
        ordinary = self.quotation(lines=[self.deal_line(self.seats, 3, 115.0)], pricelist_id=self.sar_pricelist.id)
        ordinary.action_confirm()
        self.env.invalidate_all()
        for order, untaxed, total in ((deal, 0.0, 0.0), (ordinary, 300.0, 345.0)):
            with self.subTest(terms=order.liwan_subscription_cycle):
                self.assertEqual((order.order_line.untaxed_amount_to_invoice, order.amount_to_invoice), (untaxed, total))
                self.assertEqual(order.partner_id.with_company(self.company).credit_to_invoice, total)
