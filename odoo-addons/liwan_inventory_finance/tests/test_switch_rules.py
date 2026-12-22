# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A valuation or cost-method switch is refused while stock is held (or valued moves sit in an open period) and the books
of some company are not closed to today, and is allowed on an empty slate and after a posted closing."""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .common import MODES, InventoryFinanceCase


@tagged('post_install', '-at_install', 'liwan')
class TestSwitchRules(InventoryFinanceCase):

    def refusal(self, user=None, **payload):
        body = self.patch_settings(user or self.owner, expect=422, **payload)
        self.assertEqual(body['code'], 'valuation_in_use', body)
        return body

    def test_an_empty_slate_switches_freely(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                self.set_mode(mode)
                self.assertEqual(self.patch_settings(self.owner, cost_method='fifo')['cost_method'], 'fifo')
                self.assertEqual(self.patch_settings(self.owner, cost_method='standard', valuation='real_time')['valuation'], 'real_time')
                self.assertEqual(self.patch_settings(self.owner, valuation='periodic')['valuation'], 'periodic')

    def test_held_stock_with_an_unclosed_book_refuses_both_keys_and_names_the_next_step(self):
        self.sell_stock()
        for key, value in (('valuation', 'real_time'), ('cost_method', 'average')):
            with self.subTest(key=key):
                body = self.refusal(**{key: value})
                self.assertEqual(body['field'], key)
                details = body['details']
                self.assertEqual((details['stock_on_hand'], details['open_period_moves'], details['next_step']), (1, 1, 'stock_closing'))
                self.assertEqual(details['unclosed_companies'], 1)
        self.assertEqual(self.fresh().company.inventory_valuation, 'periodic')

    def test_the_same_value_is_not_a_switch(self):
        self.sell_stock()
        self.assertEqual(self.patch_settings(self.owner, valuation='periodic', cost_method='standard')['valuation'], 'periodic')

    def test_a_posted_closing_allows_the_switch_and_a_new_valued_move_refuses_it_again(self):
        self.sell_stock()
        self.refusal(cost_method='fifo')
        self.post_closing(self.company)
        self.assertEqual(self.patch_settings(self.owner, cost_method='fifo')['cost_method'], 'fifo')
        self.sell_stock('More goods', quantity=4, price=7.0)
        self.refusal(cost_method='average')
        self.assertEqual(self.fresh().company.cost_method, 'fifo')

    def test_a_posted_closing_is_needed_in_every_company_of_the_tenant(self):
        self.sell_stock('Root goods')
        self.sell_stock('Branch goods', warehouse=self.in_branch.warehouse)
        self.post_closing(self.company)
        body = self.refusal(valuation='real_time')
        self.assertEqual((body['details']['unclosed_companies'], body['details']['stock_on_hand']), (1, 2))
        self.assertNotIn(self.branch.name, str(body))

    def test_a_branch_the_caller_cannot_read_is_counted_and_never_named(self):
        self.sell_stock('Hidden goods', warehouse=self.in_branch.warehouse)
        body = self.refusal(cost_method='fifo')
        self.assertEqual(body['details']['stock_on_hand'], 1)
        self.assertEqual(self.api_as(self.owner, 'GET', '/api/v1/inventory/stock').json()['total'], 0)
        self.assertNotIn(str(self.branch.id), str(body['details']))

    def test_moves_inside_a_locked_period_are_not_open_moves(self):
        self.sell_stock()
        self.assertEqual(self.refusal(cost_method='fifo')['details']['open_period_moves'], 1)
        self.lock_through(self.company, fields.Date.context_today(self.company) + timedelta(days=1))
        details = self.refusal(cost_method='fifo')['details']
        self.assertEqual((details['open_period_moves'], details['stock_on_hand']), (0, 1))

    def test_a_refused_switch_changes_nothing(self):
        self.sell_stock()
        before = self.read(self.owner)
        self.refusal(valuation='real_time', cost_method='fifo', negative_stock='allow')
        self.fresh()
        self.assertEqual(self.read(self.owner), before)
        self.assertEqual({(c.property_valuation, c.property_cost_method) for c in self.env['product.category'].search([])}, {('periodic', 'standard')})
        self.assertEqual(self.settings().revision, before['revision'])
