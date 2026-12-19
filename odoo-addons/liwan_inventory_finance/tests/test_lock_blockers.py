# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The year-end close and the fiscal-lock route are blocked while a periodic company's stock closing is not posted."""
from odoo import fields
from odoo.tests import tagged

from .common import InventoryFinanceCase
from odoo.addons.liwan_api.tests.common import set_probe_feature

CODE = 'stock_closing_pending'
SETUP = '/api/v1/finance/setup/fiscal'
YEARS = '/api/v1/finance/fiscal-years'


@tagged('post_install', '-at_install', 'liwan')
class TestStockClosingBlocker(InventoryFinanceCase):

    @property
    def today(self):
        return fields.Date.context_today(self.company)

    def blockers(self, user=None):
        """The blocker codes of the year-end close of the current year, as the preview route lists them."""
        response = self.api_as(user or self.owner, 'GET', f'{YEARS}/{self.today.year}/closing-preview')
        self.assertEqual(response.status_code, 200, response.text)
        return {item['code']: item for item in response.json()['blockers']}

    def lock(self, user=None, day=None):
        user = user or self.owner
        self.as_user(user)
        headers = {'Content-Type': 'application/json', 'X-Liwan-Expected-User-Id': str(user.id), 'X-Liwan-Expected-Company-Id': str(user.company_id.id)}
        return self.url_open(SETUP, json={'fiscalyear_lock_date': str(day or self.today)}, headers=headers, method='PATCH')

    def test_an_unclosed_periodic_stock_blocks_the_year_end_and_the_lock_with_one_count(self):
        self.sell_stock()
        found = self.blockers()
        self.assertEqual(found[CODE]['details'], {'count': 1})
        close = self.api_as(self.owner, 'POST', f'{YEARS}/{self.today.year}/close')
        self.assertEqual((close.status_code, close.json()['code']), (422, CODE), close.text)
        lock = self.lock()
        self.assertEqual((lock.status_code, lock.json()['code'], lock.json()['field']), (422, CODE, 'fiscalyear_lock_date'), lock.text)
        self.assertFalse(self.fresh().company.fiscalyear_lock_date)

    def test_after_the_closing_both_pass(self):
        self.sell_stock()
        self.post_closing(self.company)
        self.assertNotIn(CODE, self.blockers())
        lock = self.lock()
        self.assertEqual(lock.status_code, 200, lock.text)
        self.assertEqual(self.fresh().company.fiscalyear_lock_date, self.today)

    def test_a_tenant_without_stock_is_not_blocked(self):
        self.assertNotIn(CODE, self.blockers())

    def test_a_real_time_tenant_is_not_blocked(self):
        self.sell_stock()
        self.set_valuation('real_time', 'average')
        self.assertTrue(any(self.company._liwan_stock_closing_gaps(self.today).values()))
        self.assertNotIn(CODE, self.blockers())

    def test_a_branch_is_counted_without_being_named(self):
        self.sell_stock('Branch goods', warehouse=self.in_branch.warehouse)
        found = self.blockers()
        self.assertEqual(found[CODE]['details'], {'count': 1})
        self.assertNotIn(self.branch.name, str(found[CODE]))
        self.post_closing(self.branch)
        self.assertNotIn(CODE, self.blockers())

    def test_a_branch_session_is_blocked_only_by_its_own_books(self):
        self.sell_stock('Root goods')
        self.assertNotIn(CODE, self.blockers(self.branch_owner))
        self.sell_stock('Branch goods', warehouse=self.in_branch.warehouse)
        self.assertEqual(self.blockers(self.branch_owner)[CODE]['details'], {'count': 1})

    def test_a_tenant_without_finance_or_inventory_asks_nothing(self):
        self.sell_stock()
        for key in ('inventory.enabled', 'finance.enabled'):
            with self.subTest(key=key):
                set_probe_feature(self, key=key, enabled=False)
                blockers = self.env['liwan.finance.fx.revaluation']._liwan_lock_blockers(self.company, self.today)
                self.assertNotIn(CODE, [code for code, _message, _details in blockers])
                set_probe_feature(self, key=key, enabled=True)
