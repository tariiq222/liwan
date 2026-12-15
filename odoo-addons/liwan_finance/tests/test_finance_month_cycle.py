# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A month of a small company and the steps that follow it, run through the LiwanOS routes, against figures worked out by hand.

The expected numbers are in the docstring of the test; an accountant can check them without running anything. The
company charges VAT, so it is registered for it first. The only shortcut is ZATCA: the sales journals of the registered
company are taken off the e-invoicing format (as the fixtures of this addon do), because a registered Saudi company
cannot post a sales invoice before a journal is onboarded to the ZATCA sandbox.
"""
from freezegun import freeze_time

from odoo.tests import tagged

from .common import SAUDI_VAT, LiwanFinanceCase

LOGIN = 'finance_month_cycle_manager'
PASSWORD = 'finance_month_cycle_pass_123'
API = '/api/v1/finance'
OCTOBER = 'date_from=2026-10-01&date_to=2026-10-31'
FURNITURE_CODES = ('106002', '106007', '400064')


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceMonthCycle(LiwanFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fresh = cls._fresh_company_manager('Finance Month Cycle', LOGIN, PASSWORD)

    def call(self, method, path, body=None, status=200):
        result = self.api(method, f'{API}{path}', json=body)
        self.assertEqual(result.status_code, status, f'{method} {path}: {result.text}')
        return result.json()

    def assert_period_locked(self, result):
        self.assertEqual((result.status_code, result.json()['code']), (422, 'period_locked'), result.text)

    def figures(self, report):
        return {line['code']: line['value'] for line in report['lines']}

    def test_october_from_opening_balances_to_the_reports(self):
        """Opening balances at 2026-09-30: bank 50000, customer Noor owes 20000, we owe vendor Gulf 8000, capital 62000.

        October: sale 10000 + 15% = 11500; credit note 1000 + 15% = 1150; bill 4000 + 15% = 4600; customer advance 3000
        set against the sale; the bank statement shows +3000 (the advance), -2000 (part of the bill) and -25 (bank fee).

        Results: revenue 9000, expenses 4000 + 25, net profit 4975; bank 50000 + 3000 - 2000 - 25 = 50975;
        VAT return: box 1 base 9000 tax 1350, box 7 base 4000 tax 600, net VAT 750; cash: opening 50000, closing 50975.

        Then the steps after the month. Depreciation: furniture bought on 2026-10-01 for 12000 from the bank, five years
        in monthly steps, so October books 12000 / 60 = 200 and the book value is 11800. Purchase return: a second bill of
        2000 + 15% = 2300 is credited in full, so the payable, the input VAT and the expenses are as before it. Period
        lock: the books are locked up to 2026-10-31, an entry dated in October is refused with ``period_locked`` and a
        sale of 2000 + 15% = 2300 dated 2026-11-03 posts. Year-end close of 2026 (run on 2027-01-15): revenue 9000 + 2000
        = 11000, expenses 4000 + 25 + 3 x 200 = 4625, profit 6375 moves to retained earnings.

        Trial balance at 2026-12-31 after the close (all profit and loss accounts at zero):

        | Account                                         | Debit | Credit |
        | ----------------------------------------------- | ----- | ------ |
        | Bank (50000 + 3000 - 2000 - 25 - 12000)         | 38975 |        |
        | Receivable (20000 + 11500 - 1150 - 3000 + 2300) | 29650 |        |
        | Furniture                                       | 12000 |        |
        | Input VAT (600 + 300 - 300)                     |   600 |        |
        | Payable (8000 + 4600 - 2000)                    |       |  10600 |
        | Accumulated depreciation                        |       |    600 |
        | Output VAT (1500 - 150 + 300)                   |       |   1650 |
        | Share capital                                   |       |  62000 |
        | Retained earnings                               |       |   6375 |
        | Total                                           | 81225 |  81225 |
        """
        self.authenticate(LOGIN, PASSWORD)
        self.fresh.write({'vat': SAUDI_VAT, 'liwan_vat_registered': True})
        self._unlink_zatca(self.fresh)
        Account = self.env['account.account'].with_company(self.fresh)
        journals = self.env['account.journal'].search([('company_id', '=', self.fresh.id)])
        bank = journals.filtered(lambda journal: journal.type == 'bank')[:1]
        misc = journals.filtered(lambda journal: journal.type == 'general')[:1]
        bank_account = bank.default_account_id
        capital = Account.browse(self.call('POST', '/accounts', {'code': '310900', 'name': 'Share capital', 'account_type': 'equity'}, 201)['id'])
        fees = Account.search([('account_type', '=', 'expense'), ('company_ids', 'in', self.fresh.ids)], limit=1)
        customer = self.call('POST', '/partners', {'name': 'Noor Trading', 'customer': True}, 201)
        vendor = self.call('POST', '/partners', {'name': 'Gulf Supplies', 'vendor': True}, 201)
        # The accounts the invoices and bills of the partners post to, so the opening balances sit beside them.
        receivable = self.env['res.partner'].with_company(self.fresh).browse(customer['id']).property_account_receivable_id
        payable = self.env['res.partner'].with_company(self.fresh).browse(vendor['id']).property_account_payable_id
        taxes = self.call('GET', '/taxes?q=15')['items']
        sale_vat = next(tax['id'] for tax in taxes if tax['type_tax_use'] == 'sale' and tax['amount'] == 15)
        purchase_vat = next(tax['id'] for tax in taxes if tax['type_tax_use'] == 'purchase' and tax['amount'] == 15)

        # 1. Opening balances: one posted entry in the miscellaneous journal.
        opening = self.call('POST', '/entries', {'journal_id': misc.id, 'date': '2026-09-30', 'ref': 'Opening balances', 'lines': [
            {'account_id': bank_account.id, 'name': 'Bank', 'debit': 50000, 'credit': 0},
            {'account_id': receivable.id, 'partner_id': customer['id'], 'name': 'Noor Trading', 'debit': 20000, 'credit': 0},
            {'account_id': payable.id, 'partner_id': vendor['id'], 'name': 'Gulf Supplies', 'debit': 0, 'credit': 8000},
            {'account_id': capital.id, 'name': 'Capital', 'debit': 0, 'credit': 62000},
        ]}, 201)
        self.call('POST', f'/entries/{opening["id"]}/post')

        # 2. Sales, a return and a purchase.
        sale = self.call('POST', '/invoices', {'move_type': 'out_invoice', 'partner_id': customer['id'], 'invoice_date': '2026-10-05', 'lines': [
            {'name': 'Consulting', 'quantity': 1, 'price_unit': 10000, 'tax_ids': [sale_vat]}]}, 201)
        sale = self.call('POST', f'/invoices/{sale["id"]}/post')
        note = self.call('POST', '/invoices', {'move_type': 'out_refund', 'partner_id': customer['id'], 'invoice_date': '2026-10-12', 'lines': [
            {'name': 'Return', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [sale_vat]}]}, 201)
        note = self.call('POST', f'/invoices/{note["id"]}/post')
        bill = self.call('POST', '/invoices', {'move_type': 'in_invoice', 'partner_id': vendor['id'], 'invoice_date': '2026-10-08', 'lines': [
            {'name': 'Supplies', 'quantity': 1, 'price_unit': 4000, 'tax_ids': [purchase_vat]}]}, 201)
        bill = self.call('POST', f'/invoices/{bill["id"]}/post')
        self.assertEqual((sale['amount_total'], note['amount_total'], bill['amount_total']), (11500, 1150, 4600))

        # 3. A customer advance, set against the sale.
        advance = self.call('POST', '/payments/standalone', {
            'payment_type': 'inbound', 'partner_id': customer['id'], 'amount': 3000, 'payment_date': '2026-10-15', 'journal_id': bank.id,
        }, 201)
        self.assertEqual(advance['unallocated'], 3000)
        settled = self.call('POST', f'/payments/{advance["id"]}/allocate', {'invoice_ids': [sale['id']]})
        self.assertEqual(settled['unallocated'], 0)
        self.assertEqual(self.call('GET', f'/invoices/{sale["id"]}')['amount_residual'], 8500)

        # 4. Part of the bill is paid.
        paid = self.call('POST', '/payments', {'invoice_ids': [bill['id']], 'amount': 2000, 'payment_date': '2026-10-20', 'journal_id': bank.id}, 201)
        self.assertEqual(paid['amount'], 2000)
        self.assertEqual(self.call('GET', f'/invoices/{bill["id"]}')['amount_residual'], 2600)

        # 5. Two reports that must agree with the books.
        profit = self.figures(self.call('GET', f'/reports/profit-loss?{OCTOBER}'))
        self.assertEqual((profit['revenue'], profit['net_profit']), (9000, 5000))
        vat = {box['code']: box for box in self.call('GET', f'/reports/vat-return?{OCTOBER}')['boxes']}
        self.assertEqual((vat['sa_1']['base'], vat['sa_1']['tax']), (9000, 1350))
        self.assertEqual((vat['sa_7']['base'], vat['sa_7']['tax']), (4000, 600))
        self.assertEqual(vat['sa_16']['tax'], 750)

        # 6. The bank statement of the month, reconciled: the fee goes to an expense account.
        statement = self.call('POST', '/bank-statements/import', {
            'journal_id': bank.id, 'balance_start': 50000, 'balance_end_real': 50975,
            'content': 'Date,Description,Amount\n2026-10-15,Advance Noor,3000\n2026-10-20,Gulf Supplies,-2000\n2026-10-31,Bank fee,-25\n',
            'mapping': {'date': 'Date', 'payment_ref': 'Description', 'amount': 'Amount'},
        }, 201)
        self.assertEqual((statement['lines_count'], statement['balance_end']), (3, 50975))
        fee_line = next(line for line in statement['lines'] if line['payment_ref'] == 'Bank fee')
        self.call('POST', f'/bank-statement-lines/{fee_line["id"]}/reconcile', {'account_id': fees.id, 'label': 'Bank fee'})

        # 7. The closing figures.
        flow = self.call('GET', f'/reports/cash-flow?{OCTOBER}')
        self.assertEqual((flow['opening_cash'], flow['difference']), (50000, 0))
        profit = self.figures(self.call('GET', f'/reports/profit-loss?{OCTOBER}'))
        self.assertEqual(profit['net_profit'], 4975)
        trial = self.call('GET', f'/reports/trial-balance?{OCTOBER}')
        self.assertEqual(trial['totals']['debit'], trial['totals']['credit'])
        sheet = self.figures(self.call('GET', '/reports/balance-sheet?date_to=2026-10-31'))
        self.assertEqual(sheet['difference'], 0)
        aged = self.call('GET', '/reports/aged-partner-balance?date_to=2026-10-31&kind=receivable')
        self.assertEqual(aged['totals']['total'], 20000 + 8500 - 1150)
        self.assertEqual(self.call('GET', f'/invoices/{sale["id"]}')['payment_state'], 'partial')

        # 8. Depreciation: furniture bought from the bank, depreciated for October.
        accounts = {code: Account.search([('code', '=', code), ('company_ids', 'in', self.fresh.ids)], limit=1) for code in FURNITURE_CODES}
        furniture, accumulated, depreciation_expense = (accounts[code] for code in FURNITURE_CODES)
        purchase = self.call('POST', '/entries', {'journal_id': misc.id, 'date': '2026-10-01', 'ref': 'Furniture', 'lines': [
            {'account_id': furniture.id, 'name': 'Furniture', 'debit': 12000, 'credit': 0},
            {'account_id': bank_account.id, 'name': 'Furniture', 'debit': 0, 'credit': 12000},
        ]}, 201)
        self.call('POST', f'/entries/{purchase["id"]}/post')
        profile = self.call('POST', '/asset-profiles', {
            'name': 'Furniture 5 years monthly', 'asset_account_id': furniture.id, 'depreciation_account_id': accumulated.id,
            'expense_account_id': depreciation_expense.id, 'journal_id': misc.id,
            'method': 'linear', 'method_time': 'number', 'method_number': 60, 'method_period': 'month',
        }, 201)
        asset = self.call('POST', '/assets', {'profile_id': profile['id'], 'name': 'Office furniture', 'purchase_value': 12000, 'date_start': '2026-10-01'}, 201)
        asset = self.call('POST', f'/assets/{asset["id"]}/validate')
        self.assertEqual(asset['state'], 'open')
        done = self.call('POST', '/assets/compute-depreciation', {'date': '2026-10-31'})
        self.assertEqual(len(done['entries']), 1)
        entry = self.env['account.move'].browse(done['entries'][0]['id'])
        self.assertEqual(
            sorted((line.account_id.id, line.debit, line.credit) for line in entry.line_ids),
            sorted([(depreciation_expense.id, 200, 0), (accumulated.id, 0, 200)]),
        )
        self.assertEqual((entry.state, entry.date.isoformat()), ('posted', '2026-10-31'))
        asset = self.call('GET', f'/assets/{asset["id"]}')
        self.assertEqual((asset['value_depreciated'], asset['value_residual']), (200, 11800))

        # 9. Purchase return: a second bill credited in full.
        second_bill = self.call('POST', '/invoices', {'move_type': 'in_invoice', 'partner_id': vendor['id'], 'invoice_date': '2026-10-26', 'lines': [
            {'name': 'Equipment parts', 'quantity': 1, 'price_unit': 2000, 'tax_ids': [purchase_vat]}]}, 201)
        second_bill = self.call('POST', f'/invoices/{second_bill["id"]}/post')
        self.assertEqual(second_bill['amount_total'], 2300)
        refund = self.call('POST', f'/invoices/{second_bill["id"]}/credit-note', {'date': '2026-10-28'}, 201)
        refund = self.call('POST', f'/invoices/{refund["id"]}/post')
        self.assertEqual((refund['move_type'], refund['amount_total']), ('in_refund', 2300))
        self.assertEqual(self.call('GET', f'/invoices/{second_bill["id"]}')['amount_residual'], 0)
        payable_report = self.call('GET', '/reports/aged-partner-balance?date_to=2026-10-31&kind=payable')
        # The aged report shows what we owe suppliers as a positive amount.
        self.assertEqual(payable_report['totals']['total'], 8000 + 4600 - 2000)
        vat = {box['code']: box for box in self.call('GET', f'/reports/vat-return?{OCTOBER}')['boxes']}
        self.assertEqual((vat['sa_7']['base'], vat['sa_7']['tax'], vat['sa_16']['tax']), (4000, 600, 750))
        profit = self.figures(self.call('GET', f'/reports/profit-loss?{OCTOBER}'))
        self.assertEqual(profit['net_profit'], 4975 - 200)

        # 10. Period lock: the two statement lines left are matched with their payments, then October is closed.
        for line in (line for line in statement['lines'] if line['payment_ref'] != 'Bank fee'):
            proposal = self.call('GET', f'/bank-statement-lines/{line["id"]}/reconcile-proposals')['items'][0]
            self.assertTrue(proposal['exact'], line['payment_ref'])
            self.assertTrue(self.call('POST', f'/bank-statement-lines/{line["id"]}/reconcile', {'move_line_ids': [proposal['id']]})['is_reconciled'])
        user = self.env['res.users'].search([('login', '=', LOGIN)])
        locked = self.setup_api('PATCH', f'{API}/setup/fiscal', user=user, company=self.fresh, json={'fiscalyear_lock_date': '2026-10-31'})
        self.assertEqual(locked.status_code, 200, locked.text)
        late_entry = self.api('POST', f'{API}/entries', json={'journal_id': misc.id, 'date': '2026-10-30', 'lines': [
            {'account_id': fees.id, 'name': 'Late', 'debit': 10, 'credit': 0},
            {'account_id': bank_account.id, 'name': 'Late', 'debit': 0, 'credit': 10},
        ]})
        self.assert_period_locked(late_entry)
        late_sale = self.api('POST', f'{API}/invoices', json={'move_type': 'out_invoice', 'partner_id': customer['id'], 'invoice_date': '2026-10-30', 'lines': [
            {'name': 'Late', 'quantity': 1, 'price_unit': 100, 'tax_ids': [sale_vat]}]})
        self.assert_period_locked(late_sale)
        november = self.call('POST', '/invoices', {'move_type': 'out_invoice', 'partner_id': customer['id'], 'invoice_date': '2026-11-03', 'lines': [
            {'name': 'Consulting', 'quantity': 1, 'price_unit': 2000, 'tax_ids': [sale_vat]}]}, 201)
        november = self.call('POST', f'/invoices/{november["id"]}/post')
        self.assertEqual((november['state'], november['amount_total']), ('posted', 2300))

        # 11. Year-end close of 2026, run once the year has ended.
        income_account = self.env['account.move'].browse(sale['id']).line_ids.filtered(lambda line: line.display_type == 'product').account_id
        expense_account = self.env['account.move'].browse(bill['id']).line_ids.filtered(lambda line: line.display_type == 'product').account_id
        output_vat = self.env['account.move'].browse(sale['id']).line_ids.filtered('tax_line_id').account_id
        input_vat = self.env['account.move'].browse(bill['id']).line_ids.filtered('tax_line_id').account_id
        retained = Account.search([('account_type', '=', 'equity_unaffected'), ('company_ids', 'in', self.fresh.ids)], limit=1)
        with freeze_time('2027-01-15 09:00:00'):
            # The close refuses a year with depreciation still due: November and December are posted first.
            refused = self.api('POST', f'{API}/fiscal-years/2026/close', json={})
            self.assertEqual((refused.status_code, refused.json()['code'], refused.json()['details']), (422, 'unposted_depreciation', {'count': 2}), refused.text)
            rest = self.call('POST', '/assets/compute-depreciation', {'date': '2026-12-31'})
            self.assertEqual(len(rest['entries']), 2)
            year = self.call('POST', '/fiscal-years/2026/close', {})
        self.assertEqual((year['state'], year['result']), ('closed', 6775 - 2 * 200))
        closing = self.env['account.move'].browse(year['closing_entry']['id'])
        self.assertEqual((closing.state, closing.date.isoformat()), ('posted', '2026-12-31'))
        self.assertEqual((sum(closing.line_ids.mapped('debit')), sum(closing.line_ids.mapped('credit'))), (11000, 11000))
        retained_line = closing.line_ids.filtered(lambda line: line.account_id == retained)
        self.assertEqual((retained_line.debit, retained_line.credit), (0, 6775 - 2 * 200))
        trial = self.call('GET', '/reports/trial-balance?date_from=2026-01-01&date_to=2026-12-31')
        ending = {row['account']['id']: row['ending_balance'] for row in trial['accounts']}
        expected = {
            bank_account: 38975, receivable: 29650, furniture: 12000, input_vat: 600,
            payable: -10600, accumulated: -600, output_vat: -1650, capital: -62000, retained: -6375,
        }
        for account, balance in expected.items():
            self.assertEqual(ending.get(account.id), balance, account.display_name)
        for account in (income_account, expense_account, fees, depreciation_expense):
            self.assertEqual(ending.get(account.id, 0), 0, account.display_name)
        self.assertEqual(sum(ending.values()), 0)
        self.assertEqual(sum(balance for balance in ending.values() if balance > 0), 81225)
