# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor withholding meets the bank reconciliation rules (T2 and B1): under ``enforce`` neither a rule nor the leftover
booked on an account pays a non-resident vendor without a bill, a bank line never settles a bill withholding forbids it
to, and a payment carrying withholding is matched to the bank at its net amount."""
from odoo.tests import tagged

from .test_finance_vendor_withholding import (
    SETTINGS,
    STATEMENT_LINES,
    STATEMENTS,
    VendorWithholdingCase,
)
from .write_common import PAYMENTS

RULES = '/api/v1/finance/reconcile-models'
# Dollars at 4.00 SAR when the bill is booked, at 5.00 when the bank pays it.
BILL_RATE, BANK_RATE = 0.25, 0.2


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceWithholdingBankRules(VendorWithholdingCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Account = cls.env['account.account'].with_company(cls.company)
        cls.fees = Account.create({'code': '600941', 'name': 'Bank charges', 'account_type': 'expense'})
        cls.prepaid = Account.create({'code': '106941', 'name': 'Prepaid services', 'account_type': 'asset_prepayments'})
        cls.interest = Account.create({'code': '420941', 'name': 'Bank interest', 'account_type': 'income'})
        cls.clearing = Account.create({'code': '106942', 'name': 'Funds in transit', 'account_type': 'asset_current', 'reconcile': True})

    def bank_lines(self, *lines):
        """A statement of ``lines`` (``(amount, reference, partner or None)``), its lines in that order."""
        body = []
        for amount, ref, partner in lines:
            body.append({'date': '2026-10-10', 'payment_ref': ref, 'amount': amount, **({'partner_id': partner.id} if partner else {})})
        result = self.api('POST', STATEMENTS, json={'journal_id': self.bank.id, 'date': '2026-10-10', 'lines': body})
        self.assertEqual(result.status_code, 201, result.text)
        return self.env['account.bank.statement'].browse(result.json()['id']).line_ids.sorted('id')

    def bank_line(self, amount=-500, ref='Overseas fee', partner=None):
        return self.bank_lines((amount, ref, partner))

    def rule(self, partner=None, account=None, param='fee'):
        line = {'account_id': (account or self.fees).id, 'amount_type': 'percentage', 'amount_string': 100, 'label': 'Charge'}
        if partner:
            line['partner_id'] = partner.id
        result = self.api('POST', RULES, json={
            'name': f'Rule {param} {partner.name if partner else ""}', 'match_label': 'contains', 'match_label_param': param,
            'lines': [line],
        })
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def call(self, path, body=None):
        """A route call, after which the records the test holds are read again."""
        result = self.api('POST', path, json=body or {})
        self.env.invalidate_all()
        return result

    def preview(self, line, **body):
        return self.call(f'{STATEMENT_LINES}/{line.id}/reconcile-preview', body)

    def book(self, line, **body):
        return self.call(f'{STATEMENT_LINES}/{line.id}/reconcile', body)

    def review_scope(self):
        settings = self.api('GET', SETTINGS).json()
        result = self.api('PATCH', SETTINGS, json={'revision': settings['revision'], 'auto_match_scope': 'rules_with_review'})
        self.assertEqual(result.status_code, 200, result.text)

    def auto(self, statement, apply=False):
        result = self.call(f'{STATEMENTS}/{statement.id}/auto-reconcile', {'apply': apply})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def assertPaysNonResident(self, result, field):  # noqa: N802
        self.assertRefused(result, 422, 'withholding_bill_first', field)
        self.assertEqual(result.json()['details']['partner_ids'], [self.overseas.id])
        self.assertIn('register the vendor bill', result.json()['message'])

    # ---- a rule or an account that books money out for a non-resident vendor ----

    def test_a_rule_naming_a_non_resident_vendor_is_refused_in_preview_and_booking_under_enforce_only(self):
        self.set_mode('enforce')
        for account in (self.fees, self.prepaid):
            with self.subTest(account=account.account_type):
                rule = self.rule(partner=self.overseas, account=account, param=account.code)
                line = self.bank_line(ref=f'Overseas {account.code}')
                self.assertPaysNonResident(self.preview(line, reconcile_model_id=rule['id']), 'reconcile_model_id')
                self.assertPaysNonResident(self.book(line, reconcile_model_id=rule['id']), 'reconcile_model_id')
                self.assertFalse(line.is_reconciled)
        rule = self.rule(partner=self.overseas, param='consulting')
        for mode in ('suggest', 'off'):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                line = self.bank_line(ref=f'Overseas consulting {mode}')
                preview = self.preview(line, reconcile_model_id=rule['id'])
                self.assertEqual((preview.status_code, preview.json().get('balanced')), (200, True), preview.text)
                self.assertEqual(self.book(line, reconcile_model_id=rule['id']).status_code, 200)
                self.assertTrue(line.is_reconciled)

    def test_a_charge_booked_with_no_vendor_passes_and_one_on_a_non_resident_bank_line_says_how_to_book_it(self):
        self.set_mode('enforce')
        rule = self.rule()
        for partner in (None, self.resident_foreign):
            with self.subTest(partner=partner and partner.name):
                line = self.bank_line(-50, 'Bank fee', partner)
                self.assertEqual(self.book(line, reconcile_model_id=rule['id']).status_code, 200)
                self.assertTrue(line.is_reconciled)
        # The rule names no vendor, the bank line does: nothing tells a bank charge from a payment to that vendor.
        line = self.bank_line(-50, 'Bank fee', self.overseas)
        refused = self.book(line, reconcile_model_id=rule['id'])
        self.assertPaysNonResident(refused, 'reconcile_model_id')
        self.assertIn('remove the vendor from the rule line', refused.json()['message'])
        # Money in from a non-resident pays nobody.
        interest = self.rule(account=self.interest, param='interest')
        received = self.bank_line(80, 'Interest', self.overseas)
        self.assertEqual(self.book(received, reconcile_model_id=interest['id']).status_code, 200)

    def test_the_leftover_on_an_account_for_a_non_resident_bank_line_is_refused_but_a_transfer_is_not(self):
        self.set_mode('enforce')
        line = self.bank_line(-300, 'Overseas services', self.overseas)
        self.assertPaysNonResident(self.preview(line, account_id=self.fees.id), 'account_id')
        self.assertPaysNonResident(self.book(line, account_id=self.fees.id, label='Services'), 'account_id')
        self.assertFalse(line.is_reconciled)
        self.assertEqual(self.book(line, account_id=self.clearing.id).status_code, 200)
        resident = self.bank_line(-300, 'London services', self.resident_foreign)
        self.assertEqual(self.book(resident, account_id=self.fees.id).status_code, 200)

    # ---- automatic matching and proposals ----

    def test_automatic_matching_reports_a_rule_that_would_pay_a_non_resident_and_goes_on(self):
        self.set_mode('enforce')
        self.review_scope()
        self.rule()
        overseas, plain = self.bank_lines((-50, 'Bank fee A', self.overseas), (-40, 'Bank fee B', None))
        statement = overseas.statement_id
        for apply in (False, True):
            with self.subTest(apply=apply):
                plan = self.auto(statement, apply=apply)
                self.assertEqual([item['line_id'] for item in plan['proposed']], [plain.id])
                [refused] = [item for item in plan['review'] if item['line_id'] == overseas.id]
                self.assertEqual((refused['reason'], refused['code']), ('failed', 'withholding_bill_first'))
                self.assertIn('non-resident vendor', refused['message'])
        proposals = self.env['liwan.finance.bank.proposal'].search([('statement_line_id', 'in', statement.line_ids.ids)])
        self.assertEqual(proposals.statement_line_id, plain)

    def test_a_proposal_made_before_enforce_is_not_offered_as_clearing_and_is_refused_at_confirmation(self):
        self.review_scope()
        self.rule()
        overseas, plain = self.bank_lines((-50, 'Bank fee A', self.overseas), (-40, 'Bank fee B', None))
        statement = overseas.statement_id
        self.assertEqual(len(self.auto(statement, apply=True)['proposed']), 2)
        Proposal = self.env['liwan.finance.bank.proposal']
        pending = {proposal.statement_line_id: proposal for proposal in Proposal.search([('statement_line_id', 'in', statement.line_ids.ids)])}
        self.set_mode('enforce')
        detail = {line['id']: line for line in self.api('GET', f'{STATEMENTS}/{statement.id}').json()['lines']}
        self.assertEqual((detail[overseas.id]['proposal']['balanced'], detail[overseas.id]['proposal']['lines']), (False, []))
        self.assertTrue(detail[plain.id]['proposal']['balanced'])
        single = self.call(f'{STATEMENT_LINES}/{overseas.id}/proposal/confirm', {'proposal_id': pending[overseas].id})
        self.assertPaysNonResident(single, 'reconcile_model_id')
        batch = self.call(f'{STATEMENTS}/{statement.id}/proposals/confirm', {'proposal_ids': [proposal.id for proposal in pending.values()]})
        self.assertEqual(batch.status_code, 200, batch.text)
        self.assertEqual([line['id'] for line in batch.json()['confirmed']], [plain.id])
        [failed] = batch.json()['failed']
        self.assertEqual((failed['line_id'], failed['code']), (overseas.id, 'withholding_bill_first'))
        self.assertFalse(overseas.is_reconciled)
        # The next run drops the proposal it can no longer offer and reports the line.
        plan = self.auto(statement, apply=True)
        self.assertEqual([item['reason'] for item in plan['review'] if item['line_id'] == overseas.id], ['failed'])
        self.assertFalse(Proposal.search([('statement_line_id', '=', overseas.id), ('state', '=', 'pending')]))

    # ---- a bank line matched with a bill ----

    def test_the_preview_names_the_bill_a_bank_line_may_not_settle(self):
        for mode, taxes, code in (('enforce', (), 'withholding_required'), ('off', (self.rent_d,), 'withholding_registration_required')):
            with self.subTest(code=code):
                self.set_mode(mode)
                bill = self.bill(self.service_line(*taxes))
                item = self.payable(bill)
                line = self.bank_line(-1000, 'Overseas rent', self.overseas)
                for result in (self.preview(line, move_line_ids=item.ids), self.book(line, move_line_ids=item.ids)):
                    self.assertRefused(result, 422, code, 'move_line_ids')
                    details = result.json()['details']
                    self.assertEqual((details['move_line_id'], details['invoice_ids']), (item.id, [bill['id']]))
                plan = self.auto(line.statement_id)
                self.assertEqual((plan['matched'], [(row['reason'], row['code']) for row in plan['review']]), ([], [('failed', code)]))
                self.env['account.move'].browse(bill['id']).button_cancel()
        self.set_mode('enforce')
        covered = self.payable(self.bill(self.service_line(self.rent_g)))
        line = self.bank_line(-1000, 'Overseas rent', self.overseas)
        preview = self.preview(line, move_line_ids=covered.ids)
        self.assertEqual((preview.status_code, preview.json().get('balanced')), (200, True), preview.text)

    # ---- a payment carrying withholding, matched at its net amount ----

    def outstanding(self, payment):
        payment = self.env['account.payment'].browse(payment['id'])
        return payment.move_id.line_ids.filtered(lambda line: line.account_id == payment.outstanding_account_id)

    def registered(self, bill, **overrides):
        result = self.api('POST', PAYMENTS, json=self.pay_body([bill], **{'payment_date': '2026-10-10', **overrides}))
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def test_a_deducted_payment_is_matched_at_its_net_amount_and_undone_under_enforce(self):
        self.set_mode('enforce')
        payment = self.registered(self.bill(self.service_line(self.rent_d)))
        self.assertEqual((payment['amount'], payment['net_amount']), (1000, 950))
        item = self.outstanding(payment)
        line = self.bank_line(-950, 'Overseas rent', self.overseas)
        preview = self.preview(line, move_line_ids=item.ids)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual((preview.json()['balanced'], preview.json()['left']), (True, 0))
        self.assertEqual(self.book(line, move_line_ids=item.ids).status_code, 200)
        self.assertTrue(line.is_reconciled and item.reconciled)
        undone = self.call(f'{STATEMENT_LINES}/{line.id}/unreconcile')
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertFalse(item.reconciled)
        self.assertEqual(self.book(line, move_line_ids=item.ids).status_code, 200)

    def test_a_dollar_deducted_payment_is_matched_at_its_net_amount_with_a_rate_difference_and_undone_under_enforce(self):
        self.set_mode('enforce')
        usd = self.env.ref('base.USD')
        usd.active = True
        for day, rate in (('2026-10-01', BILL_RATE), ('2026-10-08', BANK_RATE)):
            self.env['res.currency.rate'].create({'name': day, 'currency_id': usd.id, 'rate': rate, 'company_id': self.company.id})
        journal = self.env['account.journal'].create({
            'name': 'Dollar bank', 'code': 'USDW', 'type': 'bank', 'currency_id': usd.id, 'company_id': self.company.id,
        })
        journal.outbound_payment_method_line_ids.payment_account_id = self.bank.outbound_payment_method_line_ids[:1].payment_account_id
        bill = self.bill(self.service_line(self.rent_d, price=400), currency='USD', day='2026-10-05')
        payment = self.registered(bill, journal_id=journal.id, payment_date='2026-10-06')
        self.assertEqual(payment['net_amount'], 380)
        item = self.outstanding(payment)
        line = self.env['account.bank.statement.line'].create({
            'journal_id': journal.id, 'date': '2026-10-20', 'payment_ref': 'Overseas rent', 'amount': -380, 'partner_id': self.overseas.id,
        })
        preview = self.preview(line, move_line_ids=item.ids)
        self.assertEqual(preview.status_code, 200, preview.text)
        [settled] = preview.json()['items']
        self.assertTrue(preview.json()['balanced'])
        self.assertNotEqual(settled['exchange_difference'], 0)
        self.assertEqual(self.book(line, move_line_ids=item.ids).status_code, 200)
        exchange = (item.matched_debit_ids | item.matched_credit_ids).exchange_move_id
        self.assertEqual(exchange.state, 'posted')
        undone = self.call(f'{STATEMENT_LINES}/{line.id}/unreconcile')
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(exchange.reversal_move_ids.state, 'posted')
        self.assertFalse(item.reconciled)
