# Part of Odoo. See LICENSE file for full copyright and licensing details.
from functools import partial
from inspect import unwrap
from unittest.mock import patch
from uuid import uuid4

from odoo import SUPERUSER_ID, Command, api
from odoo.models import Model
from odoo.service import model as service_model
from odoo.tests import TransactionCase, new_test_user, tagged

from .oca_common import BANK, BANK_LINES, LiwanFinanceOcaCase
from .write_common import PASSWORD
from odoo.addons.liwan_finance.controllers import finance_bank


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceBank(LiwanFinanceOcaCase):
    """Bank statements and reconciliation over stock statements and OCA account_reconcile_oca."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.other_statement = cls.env['account.bank.statement'].with_company(cls.other_company).create({
            'date': '2026-10-31',
            'line_ids': [Command.create({
                'journal_id': cls.other_bank.id, 'date': '2026-10-31', 'payment_ref': 'Foreign line', 'amount': 10,
            })],
        })

    def statement_body(self, **overrides):
        return {
            'journal_id': self.bank.id, 'date': '2026-10-31', 'name': 'October', 'balance_start': 0, 'balance_end_real': 540,
            'lines': [
                {'date': '2026-10-25', 'payment_ref': 'INV/2026/00001', 'partner_id': self.partner.id, 'amount': 750},
                {'date': '2026-10-26', 'payment_ref': 'Gulf Supplies bill', 'partner_id': self.vendor.id, 'amount': -460},
                {'date': '2026-10-27', 'payment_ref': 'Bank interest', 'amount': 50},
                {'date': '2026-10-28', 'payment_ref': 'Unknown deposit', 'amount': 200},
            ],
            **overrides,
        }

    def statement(self, **overrides):
        result = self.api('POST', BANK, json=self.statement_body(**overrides))
        self.assertEqual(result.status_code, 201, result.text)
        body = result.json()
        return body, {line['payment_ref']: line['id'] for line in body['lines']}

    def receivable(self, invoice):
        return invoice.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')

    def reconcile(self, line_id, **body):
        return self.api('POST', f'{BANK_LINES}/{line_id}/reconcile', json=body)

    # --- statements ------------------------------------------------------------------------------------

    def test_a_statement_is_created_with_its_lines(self):
        body, lines = self.statement()
        self.assertEqual(
            (body['name'], body['date'], body['currency'], body['lines_count']), ('October', '2026-10-31', 'SAR', 4),
        )
        self.assertEqual(body['journal'], {'id': self.bank.id, 'name': self.bank.name})
        self.assertEqual((body['balance_start'], body['balance_end'], body['balance_end_real']), (0, 540, 540))
        first = body['lines'][0]
        self.assertEqual(set(first), {
            'id', 'date', 'payment_ref', 'partner', 'amount', 'foreign_currency', 'amount_currency', 'is_reconciled', 'amount_residual', 'proposal',
        })
        self.assertEqual((first['foreign_currency'], first['amount_currency'], first['proposal']), (None, None, None))
        self.assertEqual((first['payment_ref'], first['amount'], first['is_reconciled']), ('INV/2026/00001', 750, False))
        self.assertEqual(first['partner'], {'id': self.partner.id, 'name': 'Al Noor Trading'})
        # An open line still has its whole amount to clear, in its own sign (#235).
        self.assertEqual([line['amount_residual'] for line in body['lines']], [line['amount'] for line in body['lines']])
        self.assertEqual([line['date'] for line in body['lines']], ['2026-10-25', '2026-10-26', '2026-10-27', '2026-10-28'])
        self.assertEqual(len(lines), 4)

    def test_statements_are_listed_and_read(self):
        body, _lines = self.statement()
        listing = self.api('GET', BANK).json()
        self.assertEqual((listing['total'], [item['id'] for item in listing['items']]), (1, [body['id']]))
        self.assertNotIn('lines', listing['items'][0])
        self.assertEqual(self.api('GET', f'{BANK}/{body["id"]}').json(), body)
        self.assertEqual(self.api('GET', BANK + f'?journal_id={self.bank.id}&date_from=2026-10-01&date_to=2026-10-31').json()['total'], 1)
        self.assertEqual(self.api('GET', BANK + '?date_from=2026-11-01').json()['total'], 0)

    def test_a_statement_of_another_company_is_404(self):
        result = self.api('GET', f'{BANK}/{self.other_statement.id}')
        self.assertEqual((result.status_code, result.json()['code']), (404, 'not_found'))
        line = self.other_statement.line_ids
        for method, path, body in (
            ('GET', f'{BANK_LINES}/{line.id}/reconcile-proposals', None),
            ('POST', f'{BANK_LINES}/{line.id}/reconcile', {'account_id': self.account('500009').id}),
        ):
            with self.subTest(path=path):
                result = self.api(method, path, json=body)
                self.assertEqual((result.status_code, result.json()['code']), (404, 'not_found'))
        self.assertEqual(self.api('GET', BANK).json()['total'], 0)

    def test_a_bad_statement_body_is_422_invalid(self):
        line = {'date': '2026-10-25', 'payment_ref': 'x', 'amount': 1}
        for overrides, field in (
            ({'unknown': 1}, 'unknown'),
            ({'lines': []}, 'lines'),
            ({'lines': 'x'}, 'lines'),
            ({'lines': [{**line, 'amount': 0}]}, 'lines[0].amount'),
            ({'lines': [{**line, 'amount': '1'}]}, 'lines[0].amount'),
            ({'lines': [{**line, 'extra': 1}]}, 'lines[0].extra'),
            ({'lines': [{**line, 'date': '25/10/2026'}]}, 'lines[0].date'),
            ({'lines': [{**line, 'partner_id': self.foreign_partner.id}]}, 'lines[0].partner_id'),
            ({'lines': [{'date': '2026-10-25', 'amount': 1}]}, 'lines[0].payment_ref'),
            ({'journal_id': self._journal(self.company, 'sale').id}, 'journal_id'),
            ({'journal_id': self.other_bank.id}, 'journal_id'),
            ({'date': 'today'}, 'date'),
            ({'balance_end_real': 'x'}, 'balance_end_real'),
        ):
            with self.subTest(overrides=overrides):
                result = self.api('POST', BANK, json=self.statement_body(**overrides))
                self.assertRefused(result, 422, 'invalid', field)
        body = self.statement_body()
        del body['journal_id']
        self.assertRefused(self.api('POST', BANK, json=body), 422, 'invalid', 'journal_id')

    # --- proposals -------------------------------------------------------------------------------------

    def test_the_proposals_of_a_line_with_a_partner_are_that_partners_open_items(self):
        # The partner's open debits: the invoice (750 left) and the outstanding receipt of the 400 payment.
        _body, lines = self.statement()
        result = self.api('GET', f'{BANK_LINES}/{lines["INV/2026/00001"]}/reconcile-proposals')
        self.assertEqual(result.status_code, 200, result.text)
        proposals = result.json()
        self.assertEqual((proposals['total'], [item['exact'] for item in proposals['items']]), (2, [True, False]))
        self.assertEqual(proposals['items'][1]['amount_residual'], 400)
        item = proposals['items'][0]
        self.assertEqual(set(item), {
            'id', 'date', 'entry', 'label', 'partner', 'account', 'currency', 'amount_residual', 'amount_residual_currency',
            'amount_residual_line_currency', 'estimated_exchange_difference', 'exact',
        })
        self.assertEqual(
            (item['currency'], item['amount_residual_currency'], item['amount_residual_line_currency'], item['estimated_exchange_difference']),
            ('SAR', 750, 750, 0),
        )
        self.assertEqual(item['id'], self.receivable(self.invoice).id)
        self.assertEqual((item['entry'], item['amount_residual'], item['exact']), (self.invoice.name, 750, True))
        self.assertEqual(item['partner']['id'], self.partner.id)

    def test_the_proposals_of_a_line_without_a_partner_put_the_exact_amount_first(self):
        # Another open receivable of exactly 50 (no VAT): the interest line matches it to the cent.
        small = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_invoice', 'partner_id': self.riyadh.id, 'invoice_date': '2026-10-18', 'invoice_date_due': '2026-11-01',
            'invoice_line_ids': [Command.create({'name': 'Small', 'quantity': 1, 'price_unit': 50, 'tax_ids': [Command.clear()]})],
        })
        small.action_post()
        _body, lines = self.statement()
        proposals = self.api('GET', f'{BANK_LINES}/{lines["Bank interest"]}/reconcile-proposals').json()
        self.assertEqual(proposals['total'], 5)
        self.assertEqual([item['exact'] for item in proposals['items']], [True, False, False, False, False])
        self.assertEqual(proposals['items'][0]['id'], self.receivable(small).id)
        page = self.api('GET', f'{BANK_LINES}/{lines["Bank interest"]}/reconcile-proposals?limit=1&offset=1').json()
        self.assertEqual((page['total'], len(page['items'])), (5, 1))
        outflow = self.api('GET', f'{BANK_LINES}/{lines["Gulf Supplies bill"]}/reconcile-proposals').json()
        self.assertEqual([item['amount_residual'] for item in outflow['items']], [-460])

    # --- reconcile -------------------------------------------------------------------------------------

    def test_matching_a_customer_line_clears_the_invoice(self):
        _body, lines = self.statement()
        result = self.reconcile(lines['INV/2026/00001'], move_line_ids=[self.receivable(self.invoice).id])
        self.assertEqual(result.status_code, 200, result.text)
        line = result.json()
        self.assertEqual((line['id'], line['is_reconciled'], line['amount_residual']), (lines['INV/2026/00001'], True, 0))
        self.invoice.invalidate_recordset()
        self.assertEqual((self.invoice.amount_residual, self.invoice.payment_state), (0, 'paid'))
        statement = self.api('GET', f'{BANK}/{self._body_id(lines)}').json()
        self.assertEqual([item['is_reconciled'] for item in statement['lines']], [True, False, False, False])

    def _body_id(self, lines):
        return self.env['account.bank.statement.line'].browse(next(iter(lines.values()))).statement_id.id

    def test_matching_a_vendor_line_clears_the_bill(self):
        _body, lines = self.statement()
        payable = self.bill.line_ids.filtered(lambda line: line.account_id.account_type == 'liability_payable')
        result = self.reconcile(lines['Gulf Supplies bill'], move_line_ids=[payable.id])
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()['is_reconciled'])
        self.bill.invalidate_recordset()
        self.assertEqual((self.bill.amount_residual, self.bill.payment_state), (0, 'paid'))

    def test_what_the_items_leave_over_goes_to_the_named_account(self):
        _body, lines = self.statement()
        interest = self.account('500009')
        result = self.reconcile(lines['Bank interest'], account_id=interest.id, label='Q3 interest')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()['is_reconciled'])
        line = self.env['account.bank.statement.line'].browse(lines['Bank interest'])
        booked = line.move_id.line_ids.filtered(lambda item: item.account_id == interest)
        self.assertEqual((booked.credit, booked.debit, booked.name), (50, 0, 'Q3 interest'))

    def test_a_partial_match_books_the_rest_on_the_named_account(self):
        # 750 received from Al Noor, a 230 sale matched: the other 520 is booked on the named account.
        _body, lines = self.statement()
        small = self.sale(self.partner, 200, '2026-11-01')
        deferred = self.account('201018')
        refused = self.reconcile(lines['INV/2026/00001'], move_line_ids=[self.receivable(small).id])
        self.assertRefused(refused, 422, 'not_balanced', 'move_line_ids')
        result = self.reconcile(
            lines['INV/2026/00001'], move_line_ids=[self.receivable(small).id], account_id=deferred.id, label='On account',
        )
        self.assertEqual(result.status_code, 200, result.text)
        small.invalidate_recordset()
        self.assertEqual((small.payment_state, small.amount_residual), ('paid', 0))
        line = self.env['account.bank.statement.line'].browse(lines['INV/2026/00001'])
        on_account = line.move_id.line_ids.filtered(lambda item: item.account_id == deferred and item.name == 'On account')
        self.assertEqual((on_account.credit, on_account.reconciled), (520, False))

    def test_the_leftover_cannot_go_to_a_receivable_payable_or_liquidity_account(self):
        _body, lines = self.statement()
        for code in ('102011', '201002', '101001', '201031'):
            with self.subTest(account=code):
                result = self.reconcile(lines['Bank interest'], account_id=self.account(code).id)
                self.assertRefused(result, 422, 'invalid', 'account_id')

    def test_items_that_do_not_clear_a_line_without_a_partner_are_not_balanced(self):
        _body, lines = self.statement()
        result = self.reconcile(lines['Unknown deposit'], move_line_ids=[self.receivable(self.sale_late).id])
        self.assertRefused(result, 422, 'not_balanced', 'move_line_ids')
        self.assertFalse(self.env['account.bank.statement.line'].browse(lines['Unknown deposit']).is_reconciled)

    def test_a_reconciled_line_is_refused(self):
        _body, lines = self.statement()
        self.assertEqual(self.reconcile(lines['Bank interest'], account_id=self.account('500009').id).status_code, 200)
        self.assertRefused(self.reconcile(lines['Bank interest'], account_id=self.account('500009').id), 422, 'invalid_state')

    def test_a_bad_reconcile_body_is_422_invalid(self):
        _body, lines = self.statement()
        line = lines['INV/2026/00001']
        invoice_item = self.receivable(self.invoice).id
        for body, field in (
            ({}, 'move_line_ids'),
            ({'move_line_ids': []}, 'move_line_ids'),
            ({'move_line_ids': [invoice_item], 'extra': 1}, 'extra'),
            ({'move_line_ids': 'x'}, 'move_line_ids'),
            ({'move_line_ids': [invoice_item, invoice_item]}, 'move_line_ids'),
            ({'move_line_ids': [invoice_item], 'label': 'x'}, 'label'),
            ({'move_line_ids': [self.receivable(self.other_invoice).id]}, 'move_line_ids'),
            ({'move_line_ids': [self.receivable(self.sale_late).id, 0]}, 'move_line_ids'),
            ({'account_id': self.account('500009', self.other_company).id}, 'account_id'),
            ({'account_id': 'x'}, 'account_id'),
        ):
            with self.subTest(body=body):
                self.assertRefused(self.reconcile(line, **body), 422, 'invalid', field)

    def test_an_item_on_the_wrong_side_is_refused(self):
        # A payable item (money out) cannot clear a deposit.
        _body, lines = self.statement()
        payable = self.bill.line_ids.filtered(lambda item: item.account_id.account_type == 'liability_payable')
        self.assertRefused(self.reconcile(lines['INV/2026/00001'], move_line_ids=[payable.id]), 422, 'invalid', 'move_line_ids')

    # --- undoing, correcting and removing ----------------------------------------------------------------

    def test_a_reconciliation_is_undone_and_the_invoice_is_open_again(self):
        _body, lines = self.statement()
        line_id = lines['INV/2026/00001']
        self.reconcile(line_id, move_line_ids=[self.receivable(self.invoice).id])
        undone = self.api('POST', f'{BANK_LINES}/{line_id}/unreconcile')
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual((undone.json()['is_reconciled'], undone.json()['amount_residual']), (False, 750))
        self.invoice.invalidate_recordset()
        self.assertEqual((self.invoice.amount_residual, self.invoice.payment_state), (750, 'partial'))
        self.assertEqual(self.reconcile(line_id, move_line_ids=[self.receivable(self.invoice).id]).status_code, 200)

    def test_unreconcile_refusals(self):
        _body, lines = self.statement()
        line_id = lines['INV/2026/00001']
        self.assertRefused(self.api('POST', f'{BANK_LINES}/{line_id}/unreconcile'), 422, 'invalid_state')
        foreign = self.other_statement.line_ids
        self.assertRefused(self.api('POST', f'{BANK_LINES}/{foreign.id}/unreconcile'), 404, 'not_found')

    def test_a_statement_header_is_corrected(self):
        body, _lines = self.statement()
        changed = self.api('PATCH', f'{BANK}/{body["id"]}', json={'name': 'October (corrected)', 'balance_end_real': 545})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual((changed.json()['name'], changed.json()['balance_end_real']), ('October (corrected)', 545))
        for bad, field in (({}, None), ({'balance_start': 'x'}, 'balance_start'), ({'lines': []}, 'lines')):
            with self.subTest(bad=bad):
                self.assertRefused(self.api('PATCH', f'{BANK}/{body["id"]}', json=bad), 422, 'invalid', field)
        self.assertRefused(self.api('PATCH', f'{BANK}/{self.other_statement.id}', json={'name': 'x'}), 404, 'not_found')

    def test_a_statement_is_deleted_only_when_nothing_is_reconciled(self):
        body, lines = self.statement()
        self.reconcile(lines['INV/2026/00001'], move_line_ids=[self.receivable(self.invoice).id])
        refused = self.api('DELETE', f'{BANK}/{body["id"]}')
        self.assertRefused(refused, 422, 'has_reconciliations')
        self.assertEqual(refused.json()['details']['line_ids'], [lines['INV/2026/00001']])
        undone = self.api('POST', f'{BANK_LINES}/{lines["INV/2026/00001"]}/unreconcile')
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertTrue(self.env['account.bank.statement'].browse(body['id']).exists(), 'statement kept by the undo')
        self.assertEqual(self.api('DELETE', f'{BANK}/{body["id"]}').status_code, 204)
        self.assertRefused(self.api('GET', f'{BANK}/{body["id"]}'), 404, 'not_found')
        self.assertRefused(self.api('DELETE', f'{BANK}/{self.other_statement.id}'), 404, 'not_found')

    # --- automatic matching ------------------------------------------------------------------------------

    def auto(self, statement_id, **body):
        result = self.api('POST', f'{BANK}/{statement_id}/auto-reconcile', json=body)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_a_dry_run_lists_the_certain_matches_and_writes_nothing(self):
        body, lines = self.statement()
        plan = self.auto(body['id'])
        self.assertEqual((plan['applied'], plan['scope'], plan['proposed']), (False, 'certain_only', []))
        self.assertEqual(sorted(item['line_id'] for item in plan['matched']), sorted([lines['INV/2026/00001'], lines['Gulf Supplies bill']]))
        self.assertEqual({item['line_id']: item['reason'] for item in plan['review']}, {lines['Bank interest']: 'no_match', lines['Unknown deposit']: 'no_match'})
        self.assertEqual(self.api('GET', f'{BANK}/{body["id"]}').json()['lines'][0]['is_reconciled'], False)

    def test_applying_reconciles_only_the_certain_lines(self):
        body, _lines = self.statement()
        result = self.auto(body['id'], apply=True)
        self.assertEqual((result['applied'], len(result['matched']), len(result['review'])), (True, 2, 2))
        state = {line['payment_ref']: line['is_reconciled'] for line in self.api('GET', f'{BANK}/{body["id"]}').json()['lines']}
        self.assertEqual(state, {'INV/2026/00001': True, 'Gulf Supplies bill': True, 'Bank interest': False, 'Unknown deposit': False})
        self.invoice.invalidate_recordset()
        self.assertEqual(self.invoice.payment_state, 'paid')
        self.assertEqual(self.auto(body['id'], apply=True)['matched'], [])
        events = self.env['liwan.finance.audit.event'].search([('action', '=', 'bank_statement_auto_reconciled'), ('res_id', '=', body['id'])])
        self.assertEqual(len(events), 1)

    def test_two_candidates_are_ambiguous_and_left_for_review(self):
        for _ in range(2):
            self.sale(self.partner, 100, '2026-11-30')
        body, lines = self.statement(lines=[{'date': '2026-10-28', 'payment_ref': 'Receipt', 'partner_id': self.partner.id, 'amount': 115}], balance_end_real=115)
        plan = self.auto(body['id'], apply=True)
        self.assertEqual(plan['matched'], [])
        self.assertEqual([(item['line_id'], item['reason'], len(item['candidates'])) for item in plan['review']], [(lines['Receipt'], 'ambiguous', 2)])

    def test_the_entry_number_in_the_reference_matches_without_a_partner(self):
        body, lines = self.statement(lines=[{'date': '2026-10-28', 'payment_ref': f'Payment for {self.invoice.name}', 'amount': 750}], balance_end_real=750)
        plan = self.auto(body['id'])
        self.assertEqual([item['line_id'] for item in plan['matched']], [next(iter(lines.values()))])

    def test_candidates_across_search_pages_are_ambiguous_until_one_is_settled(self):
        second = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id,
            'invoice_date': '2026-10-18', 'invoice_date_due': '2026-11-01',
            'invoice_line_ids': [Command.create({
                'name': 'Second receipt', 'quantity': 1, 'price_unit': 750, 'tax_ids': [Command.clear()],
            })],
        })
        second.action_post()
        body, lines = self.statement(lines=[{
            'date': '2026-10-28', 'payment_ref': 'Receipt', 'partner_id': self.partner.id, 'amount': 750,
        }], balance_end_real=750)
        line_id = lines['Receipt']
        items = self.receivable(self.invoice) | self.receivable(second)
        self.assertEqual(len(items), 2)
        before = self.api('GET', f'{BANK}/{body["id"]}').json()
        audit = self.env['liwan.finance.audit.event'].search_count([
            ('action', '=', 'bank_statement_auto_reconciled'), ('res_id', '=', body['id']),
        ])
        with patch.object(finance_bank, 'AUTO_MATCH_PAGE_SIZE', 1):
            for apply in (False, True):
                plan = self.auto(body['id'], apply=apply)
                self.assertEqual(set(plan), {'applied', 'scope', 'matched', 'proposed', 'review'})
                self.assertEqual(plan['applied'], apply)
                self.assertEqual(plan['matched'], [])
                self.assertEqual([(row['line_id'], row['reason']) for row in plan['review']], [(line_id, 'ambiguous')])
                self.assertEqual(set(plan['review'][0]['candidates']), set(items.ids))
                items.invalidate_recordset()
                self.assertEqual(sorted(items.mapped('amount_residual')), [750, 750])
                self.assertEqual(self.api('GET', f'{BANK}/{body["id"]}').json(), before)
                self.assertEqual(self.env['liwan.finance.audit.event'].search_count([
                    ('action', '=', 'bank_statement_auto_reconciled'), ('res_id', '=', body['id']),
                ]), audit)

            _other, other_lines = self.statement(lines=[{
                'date': '2026-10-29', 'payment_ref': 'Manual receipt', 'partner_id': self.partner.id, 'amount': 750,
            }], balance_end_real=750)
            settled = self.receivable(second)
            self.assertEqual(len(settled), 1)
            result = self.reconcile(other_lines['Manual receipt'], move_line_ids=settled.ids)
            self.assertEqual(result.status_code, 200, result.text)
            plan = self.auto(body['id'], apply=True)
            self.assertEqual([(row['line_id'], row['move_line_id']) for row in plan['matched']], [
                (line_id, (items - settled).id),
            ])
            self.assertEqual(plan['review'], [])

    def test_lines_are_matched_in_chunks_with_one_search_per_chunk(self):
        rows = [{'date': '2026-10-28', 'payment_ref': f'Deposit {number}', 'amount': 1000 + number} for number in range(25)]
        body, _lines = self.statement(lines=rows, balance_end_real=sum(row['amount'] for row in rows))
        original = Model.search_fetch
        searches = []

        def counting(model, *args, **kwargs):
            if model._name == 'account.move.line':
                searches.append(args)
            return original(model, *args, **kwargs)

        for chunk, expected in ((10, 3), (finance_bank.AUTO_MATCH_CHUNK, 1)):
            searches.clear()
            with patch.object(finance_bank, 'AUTO_MATCH_CHUNK', chunk), patch.object(Model, 'search_fetch', counting):
                plan = self.auto(body['id'])
            self.assertEqual((len(searches), plan['matched']), (expected, []))
            self.assertEqual({row['reason'] for row in plan['review']}, {'no_match'})
            self.assertEqual(len(plan['review']), 25)

    def test_uniquely_matched_lines_cost_no_query_each(self):
        def matched_plan_queries(count):
            invoices = [self.sale(self.partner, 200 + number, '2026-11-30') for number in range(count)]
            rows = [
                {'date': '2026-10-28', 'payment_ref': f'Receipt {invoice.name}', 'amount': invoice.amount_total}
                for invoice in invoices
            ]
            body, _lines = self.statement(lines=rows, balance_end_real=sum(row['amount'] for row in rows))
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            plan = self.auto(body['id'])
            self.assertEqual(len(plan['matched']), count)
            return self.env.cr.sql_log_count - before

        matched_plan_queries(1)  # the first plan fills the access and rule caches
        self.assertEqual(matched_plan_queries(10), matched_plan_queries(3))

    def test_chunked_matching_gives_the_plan_of_one_big_chunk(self):
        body, _lines = self.statement()
        whole = self.auto(body['id'])
        with patch.object(finance_bank, 'AUTO_MATCH_CHUNK', 1):
            self.assertEqual(self.auto(body['id']), whole)
        self.assertEqual(len(whole['matched']), 2)

    def test_an_item_settled_for_an_earlier_line_leaves_the_later_lines_candidates(self):
        first, second = self.sale(self.partner, 100, '2026-11-30'), self.sale(self.partner, 100, '2026-11-30')
        body, lines = self.statement(lines=[
            {'date': '2026-10-29', 'payment_ref': f'Payment {first.name}', 'amount': 115},
            {'date': '2026-10-28', 'payment_ref': 'Receipt', 'partner_id': self.partner.id, 'amount': 115},
        ], balance_end_real=230)
        by_entry, by_partner = lines[f'Payment {first.name}'], lines['Receipt']
        plan = self.auto(body['id'])
        self.assertEqual([item['line_id'] for item in plan['matched']], [by_entry])
        self.assertEqual([(row['line_id'], row['reason']) for row in plan['review']], [(by_partner, 'ambiguous')])
        # the line dated later is settled first, so the partner's line is left with the one item still open
        plan = self.auto(body['id'], apply=True)
        self.assertEqual(
            [(item['line_id'], item['move_line_id']) for item in plan['matched']],
            [(by_entry, self.receivable(first).id), (by_partner, self.receivable(second).id)],
        )
        self.assertEqual(plan['review'], [])

    def test_auto_match_requires_a_full_case_insensitive_entry_token(self):
        entry = self.invoice.name
        body, lines = self.statement(lines=[
            {'date': '2026-10-28', 'payment_ref': f'Payment {entry}0', 'amount': 750},
            {'date': '2026-10-29', 'payment_ref': f'Payment {entry.lower()}', 'amount': 750},
        ], balance_end_real=1500)
        plan = self.auto(body['id'])
        self.assertEqual([(row['line_id'], row['reason']) for row in plan['review']], [
            (lines[f'Payment {entry}0'], 'no_match'),
        ])
        self.assertEqual([(row['line_id'], row['move_line_id']) for row in plan['matched']], [
            (lines[f'Payment {entry.lower()}'], self.receivable(self.invoice).id),
        ])
        self.invoice.invalidate_recordset()
        self.assertEqual(self.invoice.amount_residual, 750)
        self.assertFalse(any(row['is_reconciled'] for row in self.api('GET', f'{BANK}/{body["id"]}').json()['lines']))

    def test_auto_match_without_candidates_reports_no_match(self):
        body, lines = self.statement(lines=[{
            'date': '2026-10-28', 'payment_ref': 'No candidate', 'amount': 123.45,
        }], balance_end_real=123.45)
        plan = self.auto(body['id'], apply=True)
        self.assertEqual(plan['matched'], [])
        self.assertEqual([(row['line_id'], row['reason']) for row in plan['review']], [
            (lines['No candidate'], 'no_match'),
        ])

    def test_auto_match_excludes_other_company_and_wrong_sign(self):
        body, lines = self.statement(lines=[
            {'date': '2026-10-28', 'payment_ref': 'Foreign amount', 'partner_id': self.partner.id, 'amount': 1150},
            {'date': '2026-10-29', 'payment_ref': 'Wrong sign', 'partner_id': self.vendor.id, 'amount': 460},
        ], balance_end_real=1610)
        plan = self.auto(body['id'], apply=True)
        self.assertEqual(plan['matched'], [])
        self.assertEqual({row['line_id']: row['reason'] for row in plan['review']}, {
            lines['Foreign amount']: 'no_match', lines['Wrong sign']: 'no_match',
        })
        self.other_invoice.invalidate_recordset()
        self.bill.invalidate_recordset()
        self.assertEqual((self.other_invoice.amount_residual, self.bill.amount_residual), (1150, 460))

    def test_auto_match_stays_inside_the_branch_of_the_line(self):
        currency = self.company.currency_id
        branch = self.env['res.company'].create({'name': 'Bank Branch', 'parent_id': self.company.id, 'currency_id': currency.id})
        sibling = self.env['res.company'].create({'name': 'Bank Sibling', 'parent_id': self.company.id, 'currency_id': currency.id})
        partner = self.env['res.partner'].create({'name': 'Branch scope customer', 'liwan_party': True})
        accounts = self.env['account.account'].search([('company_ids', 'in', self.company.ids)])
        receivable = self.partner.with_company(self.company).property_account_receivable_id
        payable = self.partner.with_company(self.company).property_account_payable_id
        income = accounts.filtered(lambda account: account.account_type == 'income')[:1]
        for company in (branch, sibling):
            partner.with_company(company).write({
                'property_account_receivable_id': receivable.id, 'property_account_payable_id': payable.id,
            })

        def open_item(company):
            # Stock picks a parent's journal for a branch document; the API uses the company's own journal, which
            # is also the only one a branch user can read.
            journal = self.env['account.journal'].search([('company_id', '=', company.id), ('type', '=', 'sale')], limit=1)
            invoice = self.env['account.move'].with_company(company).create({
                'move_type': 'out_invoice', 'partner_id': partner.id, 'journal_id': journal.id,
                'invoice_date': '2026-10-18', 'invoice_date_due': '2026-11-01',
                'invoice_line_ids': [Command.create({
                    'name': 'Branch scope', 'quantity': 1, 'price_unit': 333, 'account_id': income.id, 'tax_ids': [Command.clear()],
                })],
            })
            # A branch's journal can regain its EDI format when the first invoice is created.
            self._unlink_zatca(company)
            invoice.action_post()
            return invoice

        in_parent, in_sibling = open_item(self.company), open_item(sibling)
        for other in (in_parent, in_sibling):
            item = self.receivable(other)
            self.assertEqual((item.partner_id, item.account_id.reconcile, item.amount_residual), (partner, True, 333))
        user = new_test_user(
            self.env, login='branch_bank_manager', password=PASSWORD, groups='liwan_core.group_employee',
            company_id=branch.id, company_ids=[Command.set(branch.ids)],
        )
        role = self.env['liwan.access.role'].with_company(branch)._liwan_access_create({
            'key': 'branch_bank_manager_branch', 'name_ar': 'Branch bank manager',
            'permission_ids': [Command.set(self.env.ref('liwan_finance.role_finance_manager').permission_ids.ids)],
        })
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': user.id, 'role_id': role.id, 'company_id': branch.id,
        })
        journal = self.env['account.journal'].with_company(branch).create({
            'name': 'Branch scope bank', 'code': 'BSCB', 'type': 'bank', 'company_id': branch.id,
        })
        statement = self.env['account.bank.statement'].with_company(branch).create({
            'date': '2026-10-28',
            'line_ids': [Command.create({
                'journal_id': journal.id, 'date': '2026-10-28', 'payment_ref': 'Branch receipt',
                'partner_id': partner.id, 'amount': 333,
            })],
        })
        line = statement.line_ids
        self.authenticate('branch_bank_manager', PASSWORD)

        plan = self.auto(statement.id, apply=True)
        self.assertEqual(plan['matched'], [])
        self.assertEqual([(row['line_id'], row['reason']) for row in plan['review']], [(line.id, 'no_match')])
        (in_parent | in_sibling).invalidate_recordset()
        self.assertEqual((in_parent.amount_residual, in_sibling.amount_residual), (333, 333))

        in_branch = open_item(branch)
        # The branch item is a candidate in principle: reconcilable, open and readable by the branch user.
        item = self.receivable(in_branch)
        self.assertEqual((item.company_id, item.account_id.reconcile, item.amount_residual), (branch, True, 333))
        self.assertEqual(self.env['account.move.line'].with_user(user).with_company(branch).search([('id', '=', item.id)]), item)
        plan = self.auto(statement.id, apply=True)
        self.assertEqual([(row['line_id'], row['move_line_id']) for row in plan['matched']], [
            (line.id, self.receivable(in_branch).id),
        ])
        (in_parent | in_sibling | in_branch).invalidate_recordset()
        self.assertEqual((in_parent.amount_residual, in_sibling.amount_residual, in_branch.amount_residual), (333, 333, 0))

    def test_auto_match_one_remaining_candidate_after_manual_reconciliation(self):
        second = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id,
            'invoice_date': '2026-10-18', 'invoice_date_due': '2026-11-01',
            'invoice_line_ids': [Command.create({
                'name': 'Second receipt', 'quantity': 1, 'price_unit': 750, 'tax_ids': [Command.clear()],
            })],
        })
        second.action_post()
        body, lines = self.statement(lines=[{
            'date': '2026-10-28', 'payment_ref': 'Receipt', 'partner_id': self.partner.id, 'amount': 750,
        }], balance_end_real=750)
        _other, manual = self.statement(lines=[{
            'date': '2026-10-29', 'payment_ref': 'Manual receipt', 'partner_id': self.partner.id, 'amount': 750,
        }], balance_end_real=750)
        result = self.reconcile(manual['Manual receipt'], move_line_ids=self.receivable(second).ids)
        self.assertEqual(result.status_code, 200, result.text)
        plan = self.auto(body['id'], apply=True)
        self.assertEqual([(row['line_id'], row['move_line_id']) for row in plan['matched']], [
            (lines['Receipt'], self.receivable(self.invoice).id),
        ])
        self.assertEqual(plan['review'], [])

    def test_auto_match_requires_the_same_amount_at_one_cent_boundary(self):
        partner = self.env['res.partner'].create({'name': 'Cent boundary', 'liwan_party': True})

        def invoice(amount):
            move = self.env['account.move'].with_company(self.company).create({
                'move_type': 'out_invoice', 'partner_id': partner.id,
                'invoice_date': '2026-10-18', 'invoice_date_due': '2026-11-01',
                'invoice_line_ids': [Command.create({
                    'name': 'Cent boundary', 'quantity': 1, 'price_unit': amount, 'tax_ids': [Command.clear()],
                })],
            })
            move.action_post()
            return move

        different = invoice(750.01)
        body, lines = self.statement(lines=[{
            'date': '2026-10-28', 'payment_ref': 'Cent receipt', 'partner_id': partner.id, 'amount': 750,
        }], balance_end_real=750)
        line_id = lines['Cent receipt']
        plan = self.auto(body['id'])
        self.assertEqual(plan['matched'], [])
        self.assertEqual([(row['line_id'], row['reason']) for row in plan['review']], [(line_id, 'no_match')])
        exact = invoice(750)
        plan = self.auto(body['id'])
        self.assertEqual([(row['line_id'], row['move_line_id']) for row in plan['matched']], [
            (line_id, self.receivable(exact).id),
        ])
        self.assertEqual(plan['review'], [])
        different.invalidate_recordset()
        exact.invalidate_recordset()
        self.assertEqual((different.amount_residual, exact.amount_residual), (750.01, 750))

    def test_auto_reconcile_refusals(self):
        body, _lines = self.statement()
        self.assertRefused(self.api('POST', f'{BANK}/{body["id"]}/auto-reconcile', json={'apply': 'yes'}), 422, 'invalid', 'apply')
        self.assertRefused(self.api('POST', f'{BANK}/{body["id"]}/auto-reconcile', json={'colour': 1}), 422, 'invalid', 'colour')
        self.assertRefused(self.api('POST', f'{BANK}/{self.other_statement.id}/auto-reconcile', json={}), 404, 'not_found')
        self.user_with('bank_reader', ['finance.bank.read'])
        self.authenticate('bank_reader', PASSWORD)
        self.assertRefused(self.api('POST', f'{BANK}/{body["id"]}/auto-reconcile', json={}), 403, 'forbidden')


class BankRaceRequest:
    def __init__(self, env):
        self.env = env

    def __bool__(self):
        return False


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceBankRace(TransactionCase):
    """Exercise the route's accounting logic with committed, independent transactions."""

    def _fixture(self):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'race requires a scratch database')
        tag = uuid4().hex[:8]
        company_id = self.env.ref('base.main_company').id
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
            company = env['res.company'].browse(company_id)
            partner = env['res.partner'].create({'name': f'Bank race {tag}', 'company_id': company.id})
            code_base = 900000 + int(tag[:6], 16) * 10
            accounts = env['account.account'].create([
                {'code': str(code_base + offset), 'name': f'Bank race {tag} {name}', 'account_type': kind,
                 'reconcile': reconcile, 'company_ids': [Command.set(company.ids)]}
                for offset, (name, kind, reconcile) in enumerate((
                    ('receivable', 'asset_receivable', True),
                    ('income', 'income', False),
                    ('cash', 'asset_cash', False),
                    ('suspense', 'asset_current', True),
                ), start=1)
            ])
            receivable, income, cash, suspense = accounts
            general = env['account.journal'].create({
                'name': f'Bank race {tag}', 'code': 'G' + tag[:4], 'type': 'general', 'company_id': company.id,
            })
            bank = env['account.journal'].create({
                'name': f'Bank race {tag}', 'code': 'B' + tag[:4], 'type': 'bank', 'company_id': company.id,
                'default_account_id': cash.id, 'suspense_account_id': suspense.id,
            })
            move = env['account.move'].create({
                'move_type': 'entry', 'date': '2026-10-18', 'journal_id': general.id,
                'line_ids': [
                    Command.create({'name': 'Race receivable', 'account_id': receivable.id,
                                    'partner_id': partner.id, 'debit': 750}),
                    Command.create({'name': 'Race income', 'account_id': income.id, 'credit': 750}),
                ],
            })
            move.action_post()
            item = move.line_ids.filtered(lambda line: line.account_id == receivable)
            statement = env['account.bank.statement'].create({
                'date': '2026-10-31', 'line_ids': [Command.create({
                    'journal_id': bank.id, 'date': '2026-10-28', 'payment_ref': f'Race {tag}',
                    'partner_id': partner.id, 'amount': 750,
                })],
            })
            fixture = (company.id, partner.id, accounts.ids, general.id, bank.id, move.id, item.id, statement.id)
            cursor.commit()
        return fixture

    def _cleanup(self, fixture):
        company_id, partner_id, account_ids, general_id, bank_id, move_id, _item_id, statement_id = fixture
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
            statement = env['account.bank.statement'].browse(statement_id).exists()
            statement_lines = statement.line_ids
            moves = env['account.move'].browse(move_id).exists() | statement_lines.move_id
            partials = env['account.partial.reconcile'].search([
                '|', ('debit_move_id.move_id', 'in', moves.ids), ('credit_move_id.move_id', 'in', moves.ids),
            ])
            partials.unlink()
            events = env['liwan.finance.audit.event'].search([
                ('company_id', '=', company_id), '|', '|',
                '&', ('res_model', '=', 'account.bank.statement'), ('res_id', '=', statement_id),
                '&', ('res_model', '=', 'account.bank.statement.line'), ('res_id', 'in', statement_lines.ids),
                '&', ('res_model', '=', 'account.move'), ('res_id', 'in', moves.ids),
            ])
            Model.unlink(events)
            if statement:
                statement.unlink()
            moves.exists().with_context(force_delete=True).unlink()
            env['account.journal'].browse([general_id, bank_id]).exists().unlink()
            env['account.account'].browse(account_ids).exists().unlink()
            env['res.partner'].browse(partner_id).exists().unlink()
            cursor.commit()

    def test_concurrent_applies_reconcile_an_item_once(self):
        """The second review may be empty, no_match or ambiguous; this test does not assert it."""
        fixture = self._fixture()
        company_id, _partner_id, _accounts, _general, _bank, _move, item_id, statement_id = fixture
        request_stub = BankRaceRequest(None)
        route = unwrap(finance_bank.FinanceBankController.auto_reconcile)

        def apply(env):
            request_stub.env = env
            return route(finance_bank.FinanceBankController(), statement_id, apply=True)

        try:
            with patch.object(finance_bank, 'request', request_stub), patch.object(finance_bank, 'require_capability'):
                with self.registry.cursor() as loser:
                    loser_env = api.Environment(loser, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
                    loser_line = loser_env['account.bank.statement'].browse(statement_id).line_ids
                    self.assertFalse(loser_line.is_reconciled)
                    self.assertEqual(loser_env['account.move.line'].browse(item_id).amount_residual, 750)
                    with self.registry.cursor() as winner:
                        winner_env = api.Environment(winner, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
                        first = apply(winner_env)
                        winner.commit()
                    self.assertEqual([row['move_line_id'] for row in first['matched']], [item_id])
                    second = service_model.retrying(partial(apply, loser_env), env=loser_env)
                    self.assertEqual(second['matched'], [])
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
                item = env['account.move.line'].browse(item_id)
                self.assertEqual(item.amount_residual, 0)
                self.assertTrue(item.reconciled)
                self.assertEqual(len(item.matched_debit_ids | item.matched_credit_ids), 1)
        finally:
            self._cleanup(fixture)
