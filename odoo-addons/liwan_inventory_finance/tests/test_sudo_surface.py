# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The two elevated methods of the bridge write and read only what the design names: the two company fields, the category
properties and counts."""
from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import InventoryFinanceCase


@tagged('post_install', '-at_install', 'liwan')
class TestSudoSurface(InventoryFinanceCase):

    def test_the_valuation_write_refuses_a_caller_without_both_capabilities(self):
        for user in (self.inventory_only, self.finance_only, self.accountant, self.keeper, self.employee):
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                self.company.with_user(user)._liwan_write_valuation({'inventory_valuation': 'real_time'})
        self.assertEqual(self.company.inventory_valuation, 'periodic')

    def test_the_valuation_write_acts_on_the_root_only(self):
        with self.assertRaises(AccessError):
            self.branch.with_user(self.branch_owner)._liwan_write_valuation({'cost_method': 'fifo'})
        with self.assertRaises(AccessError):
            self.branch.with_user(self.owner)._liwan_write_valuation({'cost_method': 'fifo'})
        self.assertEqual(self.fresh().branch.cost_method, 'standard')

    def test_the_valuation_write_changes_the_two_fields_and_the_categories_and_logs_it(self):
        events = self.env['liwan.finance.audit.event'].search_count([('action', '=', 'company_written')])
        before = self.company.read(['name', 'currency_id', 'fiscalyear_lock_date', 'account_stock_valuation_id'])
        self.company.with_user(self.owner)._liwan_write_valuation({'inventory_valuation': 'real_time', 'cost_method': 'fifo'})
        self.fresh()
        self.assertEqual(self.company.read(['name', 'currency_id', 'fiscalyear_lock_date', 'account_stock_valuation_id']), before)
        self.assertEqual((self.branch.inventory_valuation, self.branch.cost_method), ('real_time', 'fifo'))
        categories = self.env['product.category'].with_company(self.branch).search([])
        self.assertEqual({(c.property_valuation, c.property_cost_method) for c in categories}, {('real_time', 'fifo')})
        self.assertEqual(self.env['liwan.finance.audit.event'].search_count([('action', '=', 'company_written')]), events + 1)
        event = self.env['liwan.finance.audit.event'].search([('action', '=', 'company_written')], limit=1)
        self.assertEqual(event.fields_written, 'cost_method, inventory_valuation')

    def test_the_valuation_write_cannot_be_asked_to_write_another_field(self):
        with self.assertRaises(ValueError):
            self.company.with_user(self.owner)._liwan_write_valuation({'name': 'Renamed'})
        self.assertNotEqual(self.fresh().company.name, 'Renamed')

    def test_the_closing_gap_read_returns_counts_by_company_and_nothing_else(self):
        self.sell_stock()
        self.sell_stock('Branch goods', warehouse=self.in_branch.warehouse)
        gaps = self.company.with_user(self.owner)._liwan_stock_closing_gaps(fields.Date.context_today(self.company))
        self.assertEqual(set(gaps), {self.company.id, self.branch.id})
        self.assertTrue(all(isinstance(count, int) and count > 0 for count in gaps.values()), gaps)
        self.post_closing(self.company)
        gaps = self.company.with_user(self.owner)._liwan_stock_closing_gaps(fields.Date.context_today(self.company))
        self.assertEqual((gaps[self.company.id], bool(gaps[self.branch.id])), (0, True))

    def test_the_closing_gap_read_writes_nothing(self):
        self.sell_stock()
        moves, entries = self.env['account.move'].search_count([]), self.env['stock.move'].search_count([])
        self.company.with_user(self.owner)._liwan_stock_closing_gaps(fields.Date.context_today(self.company))
        self.assertEqual((self.env['account.move'].search_count([]), self.env['stock.move'].search_count([])), (moves, entries))
