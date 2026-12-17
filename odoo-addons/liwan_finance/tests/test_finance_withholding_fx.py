# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor withholding (T2) and the currency revaluation: under ``enforce`` a revaluation entry that moves a non-resident
vendor's payable and a foreign bank account together is the ``fx_revaluation`` kind, never a payment typed by hand."""
from odoo.tests import tagged

from .fx_common import FxRevaluationCase
from .test_finance_vendor_withholding import VendorWithholdingCase


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceWithholdingFx(VendorWithholdingCase, FxRevaluationCase):

    fixture_item = False

    def fx_moves(self, role):
        return self.env['account.move'].search([('company_id', '=', self.company.id), ('liwan_fx_role', '=', role)])

    def assert_money_and_payable_moved(self, move, usd_bank):
        """The entry really holds what a hand-typed payment would: a debit on the non-resident's payable and a bank line."""
        self.assertEqual((move.state, move._liwan_posting_kind().name), ('posted', 'fx_revaluation'))
        payable = move.line_ids.filtered(lambda line: line.account_id.account_type == 'liability_payable')
        self.assertEqual(payable.partner_id, self.overseas)
        self.assertTrue(payable.balance > 0 or move.liwan_fx_role == 'reversal', move.liwan_fx_role)
        self.assertTrue(move.line_ids.filtered(lambda line: line.account_id == usd_bank))

    def test_every_revaluation_entry_of_a_non_resident_payable_and_a_bank_account_posts_under_enforce(self):
        self.set_mode('enforce')
        # The closing rate lowers the payable (400 USD: 1,500 to 1,400) and the bank account (500 USD: 1,875 to 1,750).
        self.rate.rate = 1 / 3.5
        self.rate_row(self.company, '2025-01-01', 3.75)
        usd_bank = self.env['account.account'].with_company(self.company).create({
            'code': '11009892', 'name': 'USD bank', 'account_type': 'asset_cash', 'currency_id': self.usd.id,
        })
        self.entry(500, 1875, '2025-01-01', account=usd_bank)
        bill = self.bill(self.service_line(self.rent_g, price=400), currency='USD', day='2025-01-01')
        self.assertEqual(self.payable(bill).partner_id, self.overseas)
        # A run, its reversal (dated in the past, so posted with it) and its cancellation.
        self.settings(fx_reversal='next_day')
        run = self.post()
        revaluation = self.env['account.move'].browse(run['move_id'])
        self.assert_money_and_payable_moved(revaluation, usd_bank)
        reversal = self.env['account.move'].browse(run['reversal_move_id'])
        self.assert_money_and_payable_moved(reversal, usd_bank)
        self.cancel(run)
        cancellation = self.fx_moves('cancellation')
        self.assertTrue(cancellation)
        self.assertEqual(set(cancellation.mapped('state')), {'posted'})
        self.assertEqual({move._liwan_posting_kind().name for move in cancellation}, {'fx_revaluation'})
        # A carried run, the release a settlement of the payable books, and the cancellation of both.
        self.settings(fx_reversal='none')
        run = self.post()
        self.assert_money_and_payable_moved(self.env['account.move'].browse(run['move_id']), usd_bank)
        settled = self.reconcile(self.statement_line(amount=-1400), self.payable(bill))
        self.assertEqual(settled.status_code, 200, settled.text)
        releases = self.fx_moves('release')
        self.assertTrue(releases)
        self.assertEqual({(move.state, move._liwan_posting_kind().name) for move in releases}, {('posted', 'fx_revaluation')})
        self.cancel(run)
        self.assertEqual(self.env['liwan.finance.fx.revaluation'].browse(run['id']).state, 'cancelled')
        self.assertEqual(set(self.fx_moves('cancellation').mapped('state')), {'posted'})
        self.assertGreater(len(self.fx_moves('cancellation')), len(cancellation) + len(releases))
