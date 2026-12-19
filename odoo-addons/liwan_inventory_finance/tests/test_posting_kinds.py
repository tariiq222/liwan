# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from .common import InventoryFinanceCase
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused
from odoo.addons.liwan_inventory.tests.stock_support import (
    on_hand,
    put_stock,
    storable_product,
)

ADJUSTMENTS = '/api/v1/inventory/adjustments'
SCRAPS = '/api/v1/inventory/scraps'
FINANCE_SETTINGS = '/api/v1/finance/settings'


@tagged('post_install', '-at_install', 'liwan')
class TestStockPostingKinds(InventoryFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.goods = storable_product(cls.env, 'Valued adjustments', standard_price=10.0)
        # Stock posts an entry for a move into or out of a location that has a valuation account, and none has one by default;
        # the scrap location of a company is its ``inventory`` location too.
        cls.loss = cls.env['account.account'].search([('company_ids', 'in', cls.company.id), ('account_type', '=', 'expense')], limit=1)
        cls.env['stock.location'].search([('usage', '=', 'inventory')]).write({'valuation_account_id': cls.loss.id})

    def setUp(self):
        super().setUp()
        self.set_valuation('real_time', 'average')
        put_stock(self.env, self.goods, self.warehouse.lot_stock_id, 10)
        self.entries = self.env['account.move'].search([('stock_move_ids', '!=', False)])

    def new_entries(self):
        return self.env['account.move'].search([('stock_move_ids', '!=', False), ('id', 'not in', self.entries.ids)])

    def count(self, to, user=None):
        body = {'location_id': self.warehouse.lot_stock_id.id, 'lines': [{'product_id': self.goods.id, 'count': to}]}
        return self.api_as(user or self.owner, 'POST', ADJUSTMENTS, body)

    def scrap(self, quantity=2):
        body = {'product_id': self.goods.id, 'location_id': self.warehouse.lot_stock_id.id, 'quantity': quantity}
        return self.api_as(self.owner, 'POST', SCRAPS, body)

    def require_always_approval(self):
        settings = self.api_as(self.owner, 'GET', FINANCE_SETTINGS).json()
        active = self.api_as(self.owner, 'PATCH', FINANCE_SETTINGS, {'revision': settings['revision'], 'modules': {'approvals': True}})
        self.assertEqual(active.status_code, 200, active.text)
        process = self.api_as(self.owner, 'POST', '/api/v1/finance/approval-processes/entry/default', {'revision': active.json()['revision']})
        self.assertEqual(process.status_code, 201, process.text)
        revision = self.api_as(self.owner, 'GET', FINANCE_SETTINGS).json()['revision']
        policy = self.api_as(self.owner, 'PATCH', FINANCE_SETTINGS, {'revision': revision, 'policy': {'entry': {'approval': 'always'}}})
        self.assertEqual(policy.status_code, 200, policy.text)

    def test_the_registry_holds_both_kinds_as_user_kinds_without_a_policy(self):
        kinds = self.env['account.move']._liwan_posting_kinds()
        for name in ('stock_valuation', 'stock_closing'):
            with self.subTest(kind=name):
                kind = kinds[name]
                self.assertEqual((kind.name, kind.policy, kind.system, kind.family, kind.adapter), (name, None, False, None, None))
        registry = self.env['account.move']._liwan_policy_kinds()
        self.assertIn('entry', registry)
        self.assertFalse({'stock_valuation', 'stock_closing'} & {kind.name for kind in registry.values()})

    def test_an_adjustment_and_a_scrap_post_as_stock_valuation_and_need_no_approval(self):
        self.require_always_approval()
        for action, expected in ((lambda: self.count(7), 7), (lambda: self.scrap(2), 5)):
            before = self.new_entries()
            response = action()
            self.assertEqual(response.status_code, 200, response.text)
            [entry] = self.new_entries() - before
            self.assertEqual((entry.state, entry.move_type), ('posted', 'entry'))
            self.assertEqual(entry._liwan_posting_kind().name, 'stock_valuation')
            self.assertFalse(entry.liwan_approval_request_id)
            self.assertEqual(on_hand(self.env, self.goods, self.warehouse.lot_stock_id), expected)

    def test_a_plain_entry_is_still_controlled_by_the_entry_policy(self):
        self.require_always_approval()
        plain = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self.env['account.journal'].search([('type', '=', 'general'), ('company_id', '=', self.company.id)], limit=1).id,
            'line_ids': [(0, 0, {'account_id': self.loss.id, 'debit': 5}), (0, 0, {'account_id': self.stock_account.id, 'credit': 5})],
        })
        with self.assertRaises(PostingRefused) as refused, self.env.cr.savepoint():
            plain._post()
        self.assertEqual(refused.exception.code, 'approval_required')

    def test_a_locked_period_refuses_the_whole_operation_and_leaves_nothing_behind(self):
        self.lock_through(self.company, fields.Date.context_today(self.company))
        moves, entries = self.env['stock.move'].search_count([]), self.env['account.move'].search_count([])
        for action in (lambda: self.count(7), lambda: self.scrap(2)):
            response = action()
            self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
            self.assertIn('locked', response.json()['message'])
        self.fresh()
        self.assertEqual(on_hand(self.env, self.goods, self.warehouse.lot_stock_id), 10)
        self.assertEqual((self.env['stock.move'].search_count([]), self.env['account.move'].search_count([])), (moves, entries))

    def test_a_stock_entry_cannot_be_reset_to_draft_by_anyone_but_can_be_reversed(self):
        self.count(7)
        [entry] = self.new_entries()
        for user in (self.accountant, self.owner, self.env.user):
            with self.subTest(user=user.login), self.assertRaises(PostingRefused) as refused, self.env.cr.savepoint():
                entry.with_user(user).button_draft()
            self.assertEqual(refused.exception.code, 'stock_managed')
        self.assertEqual(entry.state, 'posted')
        reversal = entry._reverse_moves(cancel=True)
        self.assertEqual((reversal.state, reversal.reversed_entry_id), ('posted', entry))
        self.assertEqual(reversal._liwan_posting_kind().name, 'entry')

    def test_a_manual_entry_still_resets_to_draft(self):
        journal = self.env['account.journal'].search([('type', '=', 'general'), ('company_id', '=', self.company.id)], limit=1)
        plain = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': journal.id,
            'line_ids': [(0, 0, {'account_id': self.loss.id, 'debit': 5}), (0, 0, {'account_id': self.stock_account.id, 'credit': 5})],
        })
        plain._post()
        plain.button_draft()
        self.assertEqual(plain.state, 'draft')

    def test_the_closing_is_marked_by_its_route_and_is_refused_in_a_locked_period(self):
        self.sell_stock()
        closing = self.env['account.move']._liwan_as_posting_kind('stock_closing')
        self.assertEqual(closing.env.context['liwan_posting_kind'].name, 'stock_closing')
        self.lock_through(self.company, fields.Date.context_today(self.company))
        with self.assertRaises(PostingRefused) as refused, self.env.cr.savepoint():
            self.post_closing(self.company)
        self.assertEqual(refused.exception.code, 'period_locked')

    def test_the_kind_seen_while_posting_is_stock_valuation(self):
        seen = []
        model = type(self.env['account.move'])
        original = model._liwan_posting_kind

        def spy(record):
            kind = original(record)
            seen.append(kind.name)
            return kind

        with patch.object(model, '_liwan_posting_kind', spy):
            self.count(7)
        self.assertIn('stock_valuation', seen)
        self.assertNotIn('entry', seen)
