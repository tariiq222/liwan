# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The agreed price of a unit for a cycle: tax exclusive, and never one halala more than the customer agreed to pay."""
from odoo.tests import tagged

from .common import DealCase


@tagged('post_install', '-at_install', 'liwan')
class TestAgreedPrices(DealCase):

    def check(self, *lines, expected=None):
        """The prices of a quotation of ``lines`` (quantity, price, tax, discount); their invoice is within its total."""
        plans = (self.seats, self.desk)
        order = self.draft_deal(lines=[
            self.deal_line(plan, quantity, price, tax_ids=[(6, 0, tax.ids)], discount=discount)
            for plan, (quantity, price, tax, discount) in zip(plans, lines, strict=False)
        ])
        prices = order.order_line.mapped('liwan_subscription_price')
        total = order._liwan_total_at_prices(dict(zip(order.order_line, prices, strict=True)))
        self.assertLessEqual(order.currency_id.compare_amounts(total, order.amount_total), 0, (prices, total, order.amount_total))
        # Within a step per unit and its tax: the seller does not lose more than the rounding.
        self.assertLess(order.amount_total - total, 0.03 * (1 + sum(order.order_line.mapped('product_uom_qty'))))
        if expected:
            self.assertEqual(prices, expected)
        return prices

    def test_a_price_with_the_tax_added(self):
        self.check((3, 100.0, self.tax_added, 0), expected=[100.0])

    def test_a_price_that_contains_the_tax(self):
        self.check((3, 50.0, self.tax_included, 0), expected=[43.47])

    def test_a_total_the_nearest_price_would_exceed(self):
        # 100.01 holds 86.97 and 13.04; 86.97 with 15% on top is 100.02.
        self.check((1, 100.01, self.tax_included, 0), expected=[86.96])

    def test_a_discount(self):
        self.check((3, 11.11, self.tax_added, 10))
        self.check((3, 11.11, self.tax_included, 10))

    def two_lines(self):
        for first in (0.33, 9.99, 21.53, 100.01):
            for tax in (self.tax_included, self.tax_added):
                with self.subTest(first=first, tax=tax.name):
                    self.check((1, first, tax, 0), (3, 50.0, tax, 10))
                    self.check((1, first, tax, 0), (1, first, tax, 0))

    def test_two_lines_rounded_on_the_whole_invoice(self):
        self.company.tax_calculation_rounding_method = 'round_globally'
        self.two_lines()

    def test_two_lines_rounded_line_by_line(self):
        # A Saudi company rounds on the whole invoice only (liwan_finance refuses anything else).
        emirates = self.env.ref('base.ae').id
        self.company.write({
            'country_id': emirates, 'account_fiscal_country_id': emirates, 'tax_calculation_rounding_method': 'round_per_line',
        })
        self.two_lines()

    def test_a_free_line_costs_nothing(self):
        self.check((2, 100.0, self.tax_added, 100), expected=[0.0])

    def test_a_branch_seller_reads_the_price_the_root_tax_makes(self):
        seller = self.dealer('deal_branch', 'liwan_sales.role_sales_agent', 'liwan_subscriptions.role_subscriptions_manager', company=self.branch)
        order = self.make_order(
            seller, self.branch, lines=[self.deal_line(self.seats, 3, 50.0, tax_ids=[(6, 0, self.tax_included.ids)])],
            **self.terms(),
        )
        order.partner_id.liwan_party = True
        body = self.ask(seller, 'GET', self.terms_url(order))
        self.assertEqual([line['unit_price'] for line in body['terms']['lines']], [43.47])
        self.assertIsNone(body['problem'])
