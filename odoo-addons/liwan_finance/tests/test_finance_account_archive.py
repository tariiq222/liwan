# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""An account that a setting names for future postings cannot be archived, also where the caller cannot read the setting."""
from itertools import count

from odoo import Command
from odoo.tests import tagged

from .write_common import PASSWORD, LiwanFinanceWriteCase
from odoo.addons.liwan_finance.models.account_account import ACCOUNT_USES

ACCOUNTS = '/api/v1/finance/accounts'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceAccountArchive(LiwanFinanceWriteCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.codes = count(778001)
        cls.branch = cls.env['res.company'].create({'name': 'Hidden Branch', 'parent_id': cls.company.id})
        cls._unlink_zatca(cls.branch)

    def account(self, account_type='asset_current', company=None):
        code = str(next(self.codes))
        return self.env['account.account'].with_company(company or self.company).create({
            'code': code, 'name': f'Archive {code}', 'account_type': account_type, 'reconcile': True,
            'company_ids': [Command.set((company or self.company).ids)],
        })

    def archive(self, account):
        return self.api('POST', f'{ACCOUNTS}/{account.id}/archive')

    def assertBlocked(self, account, reason):  # noqa: N802
        result = self.archive(account)
        self.assertRefused(result, 422, 'account_in_use')
        self.assertEqual(result.json()['details'], {'reason': reason}, result.text)
        self.assertTrue(account.active)
        return result.json()['message']

    def fields_of(self, model, first):
        """The fields of the use of ``model`` whose first field is ``first``."""
        return next(use.fields for use in ACCOUNT_USES if use.model == model and use.fields[0] == first)

    def assertFieldsBlock(self, record, first, reason, account_type='asset_current'):  # noqa: N802
        for name in self.fields_of(record._name, first):
            with self.subTest(model=record._name, field=name):
                account = self.account(account_type)
                record[name] = account
                self.assertBlocked(account, reason)

    def assertRestoredWithItsAccounts(self, resource, record, accounts):  # noqa: N802
        """The archived ``record`` lets go of ``accounts`` and comes back only once all of them are active again."""
        restore = f'/api/v1/finance/{resource}/{record.id}/unarchive'
        for account in accounts:
            result = self.archive(account)
            self.assertEqual(result.status_code, 200, result.text)
        for account in accounts:
            self.assertRefused(self.api('POST', restore), 422, 'account_archived')
            self.assertEqual(self.api('POST', f'{ACCOUNTS}/{account.id}/unarchive').status_code, 200)
        result = self.api('POST', restore)
        self.assertEqual((result.status_code, result.json()['active']), (200, True), result.text)

    def entry(self, account, amount, company, **values):
        other = self.account('income', company)
        return self.env['account.move'].with_company(company).create({
            'move_type': 'entry', 'journal_id': self._journal(company, 'general').id, 'date': '2026-10-05',
            'line_ids': [
                Command.create({'name': 'x', 'account_id': account.id, 'balance': amount}),
                Command.create({'name': 'x', 'account_id': other.id, 'balance': -amount}),
            ], **values,
        })

    def test_an_account_no_setting_names_is_archived(self):
        account = self.account()
        result = self.archive(account)
        self.assertEqual((result.status_code, result.json()['active']), (200, False), result.text)

    def test_a_journal_and_its_payment_methods_block(self):
        self.assertBlocked(self.bank.default_account_id, 'account_journal')
        self.assertFieldsBlock(self.bank, 'suspense_account_id', 'account_journal')
        for lines in (self.bank.inbound_payment_method_line_ids, self.bank.outbound_payment_method_line_ids):
            account = self.account()
            lines[0].payment_account_id = account
            self.assertIn('outstanding account', self.assertBlocked(account, 'account_journal'))

    def test_an_archived_journal_does_not_block(self):
        journal = self.env['account.journal'].create({'name': 'Closed', 'code': 'CLS', 'type': 'bank', 'company_id': self.company.id})
        accounts = self.account() | self.account()
        journal.inbound_payment_method_line_ids[0].payment_account_id, journal.profit_account_id = accounts
        journal.action_archive()
        self.assertRestoredWithItsAccounts('journals', journal, accounts)

    def test_a_tax_and_a_fiscal_position_block_and_a_tax_group_does_not(self):
        account = self.account()
        self.sale_vat.invoice_repartition_line_ids.filtered(lambda line: line.repartition_type == 'tax')[0].account_id = account
        self.assertBlocked(account, 'account_tax')
        self.assertFieldsBlock(self.sale_vat, 'cash_basis_transition_account_id', 'account_tax')
        unposted = self.account()
        self.sale_vat.tax_group_id.tax_payable_account_id = unposted
        self.assertEqual(self.archive(unposted).status_code, 200)
        source, target = self.account(), self.account()
        self.env['account.fiscal.position'].with_company(self.company).create({
            'name': 'Mapped accounts', 'company_id': self.company.id,
            'account_ids': [Command.create({'account_src_id': source.id, 'account_dest_id': target.id})],
        })
        self.assertBlocked(source, 'account_tax')
        self.assertBlocked(target, 'account_tax')

    def test_a_bank_rule_blocks(self):
        account = self.account('expense')
        rule = self.env['account.reconcile.model'].with_company(self.company).create({
            'name': 'Bank fees', 'company_id': self.company.id,
            'line_ids': [Command.create({'account_id': account.id, 'amount_type': 'percentage', 'amount_string': '100'})],
        })
        self.assertBlocked(account, 'account_bank_rule')
        rule.action_archive()
        self.assertRestoredWithItsAccounts('reconcile-models', rule, account)

    def test_an_asset_profile_blocks_and_an_archived_one_until_its_assets_are_disposed_of(self):
        profile = self.env['account.asset.profile'].with_company(self.company).create({
            'name': 'Vehicles', 'company_id': self.company.id, 'journal_id': self._journal(self.company, 'general').id,
            'account_asset_id': self.account('asset_fixed').id, 'account_depreciation_id': self.account('asset_fixed').id,
            'account_expense_depreciation_id': self.account('expense_depreciation').id,
        })
        self.assertFieldsBlock(profile, 'account_asset_id', 'account_asset_profile')
        asset = self.env['account.asset'].with_company(self.company).create({
            'name': 'Van', 'profile_id': profile.id, 'purchase_value': 1000, 'date_start': '2026-01-01',
        })
        profile.active = False
        for state in ('draft', 'open', 'close'):
            with self.subTest(state=state):
                asset.state = state
                self.assertBlocked(profile.account_depreciation_id, 'account_asset_profile')
        asset.state = 'removed'
        self.assertRestoredWithItsAccounts('asset-profiles', profile, profile.account_depreciation_id)

    def test_an_entry_template_and_a_scheduled_entry_block(self):
        account, optional = self.account(), self.account()
        self.env['account.move.template'].with_company(self.company).create({
            'name': 'Rent', 'company_id': self.company.id, 'journal_id': self._journal(self.company, 'general').id,
            'line_ids': [Command.create({
                'name': 'Rent', 'sequence': 1, 'account_id': account.id, 'opt_account_id': optional.id, 'move_line_type': 'dr', 'type': 'input',
            })],
        })
        self.assertBlocked(account, 'account_recurring')
        self.assertBlocked(optional, 'account_recurring')
        scheduled, plain = self.account(), self.account()
        self.entry(scheduled, 100, self.company, date='2030-01-31', auto_post='at_date')
        self.entry(plain, 100, self.company)
        self.assertBlocked(scheduled, 'account_recurring')
        self.assertEqual(self.archive(plain).status_code, 200)

    def test_the_default_accounts_of_the_company_block(self):
        self.assertFieldsBlock(self.company, 'transfer_account_id', 'account_company')
        outstanding = self.env.ref(f'account.{self.company.id}_account_journal_payment_debit_account_id')
        self.env['account.payment.method.line'].search([('payment_account_id', '=', outstanding.id)]).payment_account_id = False
        self.assertIn('outstanding', self.assertBlocked(outstanding, 'account_company'))

    def test_the_only_retained_earnings_account_of_a_company_blocks(self):
        earnings = self.env['account.account']._liwan_retained_earnings(self.company)
        self.assertEqual(len(earnings), 1)
        self.account('equity_unaffected', self.branch)
        self.assertIn('retained earnings', self.assertBlocked(earnings, 'account_company'))
        other = self.account('equity_unaffected')
        self.assertEqual(self.archive(earnings).status_code, 200)
        self.assertBlocked(other, 'account_company')

    def test_the_only_retained_earnings_account_of_a_company_keeps_its_type(self):
        earnings = self.env['account.account']._liwan_retained_earnings(self.company)
        url = f'{ACCOUNTS}/{earnings.id}'
        result = self.api('PATCH', url, json={'account_type': 'equity'})
        self.assertRefused(result, 422, 'account_in_use', 'account_type')
        self.assertEqual(result.json()['details'], {'reason': 'account_company'}, result.text)
        self.assertEqual(earnings.account_type, 'equity_unaffected')
        self.account('equity_unaffected')
        result = self.api('PATCH', url, json={'account_type': 'equity'})
        self.assertEqual((result.status_code, result.json()['account_type']), (200, 'equity'), result.text)

    def test_a_partner_a_product_and_a_category_block_by_their_own_value(self):
        product = self.env['product.template'].create({'name': 'Consulting'})
        category = self.env['product.category'].create({'name': 'Services'})
        for record, first, reason, account_type in (
            (self.partner, 'property_account_payable_id', 'account_partner', 'liability_payable'),
            (product, 'property_account_income_id', 'account_product', 'income'),
            (category, 'property_account_income_categ_id', 'account_product', 'income'),
        ):
            self.assertFieldsBlock(record.with_company(self.company), first, reason, account_type)

    def test_a_company_wide_default_blocks_without_any_record(self):
        account = self.account('income')
        self.env['ir.default'].set('product.template', 'property_account_income_id', account.id, company_id=self.company.id)
        self.env['product.template'].with_company(self.company).search([]).property_account_income_id = False
        self.assertBlocked(account, 'account_product')

    def test_a_use_in_a_branch_the_caller_cannot_read_blocks_without_naming_it(self):
        self.user_with('accounts_only', ['finance.accounts.manage', 'finance.accounts.read'])
        self.authenticate('accounts_only', PASSWORD)
        journal = self._journal(self.branch, 'bank')
        journal.name = 'Secret branch bank'
        by_journal, by_partner, by_company = self.account(), self.account('asset_receivable'), self.account()
        journal.outbound_payment_method_line_ids[0].payment_account_id = by_journal
        self.partner.with_company(self.branch).property_account_receivable_id = by_partner
        self.branch.account_cash_basis_base_account_id = by_company
        for account, reason in ((by_journal, 'account_journal'), (by_partner, 'account_partner'), (by_company, 'account_company')):
            message = self.assertBlocked(account, reason)
            for hidden in (journal.name, self.branch.name, self.partner.name):
                self.assertNotIn(hidden, message)

    def test_an_item_in_a_branch_the_caller_cannot_read_keeps_the_type(self):
        self.user_with('accounts_entries', ['finance.accounts.manage', 'finance.accounts.read', 'finance.entries.read'])
        self.authenticate('accounts_entries', PASSWORD)
        account = self.account()
        self.entry(account, 100, self.branch)
        result = self.api('PATCH', f'{ACCOUNTS}/{account.id}', json={'account_type': 'expense_other'})
        self.assertRefused(result, 422, 'account_in_use', 'account_type')
        self.assertEqual(account.account_type, 'asset_current')

    def test_a_branch_balance_blocks_also_when_the_parent_offsets_it(self):
        account = self.account()
        self.entry(account, 100, self.branch).action_post()
        self.assertBlocked(account, 'account_balance')
        self.entry(account, -100, self.company).action_post()
        self.assertBlocked(account, 'account_balance')
