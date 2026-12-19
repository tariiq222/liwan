# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The valuation state and the periodic stock closing routes: what the preview shows is what the post books, the
digest guards the change, and nothing but a posted entry ever comes out of it."""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import InventoryFinanceCase

VALUATION = '/api/v1/inventory/valuation'
PREVIEW = f'{VALUATION}/closing-preview'


@tagged('post_install', '-at_install', 'liwan')
class TestStockClosing(InventoryFinanceCase):

    @property
    def today(self):
        return fields.Date.context_today(self.company)

    def preview(self, user=None, date=None):
        path = PREVIEW + (f'?date={date}' if date else '')
        response = self.api_as(user or self.owner, 'GET', path)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def post(self, digest=None, date=None, user=None, expect=200):
        body = {'digest': digest or self.preview()['digest']}
        if date:
            body['date'] = str(date)
        response = self.api_as(user or self.owner, 'POST', f'{VALUATION}/closing', body)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def test_the_preview_lines_equal_the_posted_lines(self):
        self.sell_stock()
        self.sell_stock('Other goods', quantity=3, price=4.0)
        found = self.preview()
        posted = self.post()
        self.assertEqual(posted['lines'], found['lines'])
        self.assertEqual(posted['totals'], found['totals'])
        self.assertEqual(posted['entry']['date'], str(self.today))
        self.assertTrue(posted['entry']['name'])

    def test_the_posted_closing_is_a_stock_closing_entry(self):
        self.sell_stock()
        # With the plain-entry policy set to always, the closing still posts through its own kind and books no approval.
        settings = self.api_as(self.owner, 'GET', '/api/v1/finance/settings').json()
        active = self.api_as(self.owner, 'PATCH', '/api/v1/finance/settings', {'revision': settings['revision'], 'modules': {'approvals': True}})
        self.assertEqual(active.status_code, 200, active.text)
        process = self.api_as(self.owner, 'POST', '/api/v1/finance/approval-processes/entry/default', {'revision': active.json()['revision']})
        self.assertEqual(process.status_code, 201, process.text)
        revision = self.api_as(self.owner, 'GET', '/api/v1/finance/settings').json()['revision']
        policy = self.api_as(self.owner, 'PATCH', '/api/v1/finance/settings', {'revision': revision, 'policy': {'entry': {'approval': 'always'}}})
        self.assertEqual(policy.status_code, 200, policy.text)
        posted = self.post()
        entry = self.env['account.move'].browse(posted['entry']['id'])
        self.assertEqual(entry.state, 'posted')
        self.assertFalse(entry.liwan_approval_request_id)

    def test_a_digest_change_answers_409_and_books_nothing(self):
        self.sell_stock()
        stale = self.preview()['digest']
        self.sell_stock('More goods')
        refused = self.post(stale, expect=409)
        self.assertEqual(refused['code'], 'closing_changed')
        self.assertFalse(self.env['account.move'].search([('stock_move_ids', '=', False), ('ref', '=', 'Stock Closing')]))

    def test_a_repeat_answers_nothing_to_close(self):
        self.sell_stock()
        self.post()
        refused = self.post(expect=422)
        self.assertEqual(refused['code'], 'nothing_to_close')

    def test_a_locked_period_is_refused_and_leaves_nothing(self):
        self.sell_stock()
        digest = self.preview()['digest']
        moves = self.env['account.move'].search([])
        quants = self.env['stock.quant'].search([])
        self.lock_through(self.company, self.today)
        refused = self.post(digest, expect=422)
        self.assertEqual(refused['code'], 'period_locked')
        self.env.invalidate_all()
        self.assertEqual(self.env['account.move'].search([]), moves)
        self.assertEqual(self.env['stock.quant'].search([]), quants)

    def test_the_preview_names_its_blockers(self):
        self.sell_stock()
        self.post()
        self.assertCountEqual(self.preview(date=str(self.today))['blockers'], ['nothing_to_close'])
        future = self.today + timedelta(days=3)
        self.assertIn('date_in_future', self.preview(date=str(future))['blockers'])
        self.assertIn('date_before_last_closing', self.preview(date=str(self.today - timedelta(days=1)))['blockers'])
        self.company.account_stock_journal_id = False
        self.assertIn('stock_accounts_missing', self.preview()['blockers'])

    def test_a_future_date_is_refused_even_with_its_own_digest(self):
        self.sell_stock()
        future = self.today + timedelta(days=3)
        found = self.preview(date=str(future))
        self.assertEqual(found['blockers'], ['date_in_future'])
        moves = self.env['account.move'].search([])
        refused = self.post(found['digest'], date=str(future), expect=422)
        self.assertEqual(refused['code'], 'date_in_future')
        self.env.invalidate_all()
        self.assertEqual(self.env['account.move'].search([]), moves)

    def test_a_refusal_never_leaves_a_draft(self):
        self.sell_stock()
        self.lock_through(self.company, self.today)
        self.post(expect=422)
        self.assertFalse(self.env['account.move'].search([('state', '=', 'draft'), ('ref', '=', 'Stock Closing')]))

    def test_a_branch_session_closes_only_its_branch(self):
        self.sell_stock()
        self.sell_stock('Branch goods', warehouse=self.in_branch.warehouse)
        posted = self.post(self.preview(self.branch_owner)['digest'], user=self.branch_owner)
        entry = self.env['account.move'].browse(posted['entry']['id'])
        self.assertEqual(entry.company_id, self.branch)
        # The root's own books are still open: the branch session never closed them.
        self.assertTrue(self.fresh().company._liwan_closing_lines(self.today))
        self.assertEqual(sorted(self.company._liwan_stock_closing_gaps(self.today)), sorted([self.company.id, self.branch.id]))

    def test_the_state_route_reports_the_closing_and_the_counts(self):
        found = self.api_as(self.owner, 'GET', VALUATION).json()
        self.assertEqual(found['valuation'], 'periodic')
        self.assertEqual(found['readiness'], {'ready': True, 'missing': []})
        self.assertFalse(found['deliveries_enabled'])
        self.assertFalse(found['closing']['due'])
        self.assertTrue(found['can_close'])
        self.sell_stock()
        found = self.api_as(self.owner, 'GET', VALUATION).json()
        self.assertTrue(found['closing']['due'])
        self.assertGreater(found['in_use']['stock_on_hand'], 0)

    def test_the_routes_ask_for_both_sides_of_the_bridge(self):
        self.sell_stock()
        for user, capability in ((self.inventory_only, 'finance.closing.read'), (self.finance_only, 'inventory.stock.read')):
            with self.subTest(user=user.login):
                response = self.api_as(user, 'GET', VALUATION)
                self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)
        for user in (self.inventory_only, self.finance_only):
            with self.subTest(user=user.login):
                response = self.api_as(user, 'POST', f'{VALUATION}/closing', {'digest': 'x'})
                self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)

    def test_the_cron_posts_nothing_and_the_period_cannot_leave_manual(self):
        self.sell_stock()
        entries = self.env['account.move'].search([])
        self.env['res.company']._cron_post_stock_valuation()
        self.assertEqual(self.env['account.move'].search([]), entries)
        with self.assertRaises(ValidationError):
            self.company.inventory_period = 'daily'

    def test_the_post_writes_the_audit_row(self):
        self.sell_stock()
        posted = self.post()
        row = self.env['liwan.finance.audit.event'].search([('res_model', '=', 'account.move'), ('res_id', '=', posted['entry']['id'])])
        self.assertEqual((row.action, row.outcome), ('entry_posted', 'stock_closing'))
