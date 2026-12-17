# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor withholding meets the bank reconciliation rules (T2 and B1): under ``enforce`` neither a rule nor the leftover
booked on an account pays a non-resident vendor without a bill, money paid out never settles a bill withholding forbids
it to nor a non-resident vendor's item that is no document, and a payment carrying withholding is matched to the bank at
its net amount."""
from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_finance_vendor_withholding import (
    SETTINGS,
    STATEMENT_LINES,
    STATEMENTS,
    VendorWithholdingCase,
)
from .write_common import PAYMENTS
from odoo.addons.liwan_finance.models.vendor_withholding import (
    default_outstanding_accounts,
)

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
        cls.clearing = Account.create({'code': '106942', 'name': 'Supplier advances', 'account_type': 'asset_current', 'reconcile': True})
        cls.clearing_liability = Account.create({
            'code': '206941', 'name': 'Payments clearing', 'account_type': 'liability_current', 'reconcile': True,
        })
        cls.general = cls._journal(cls.company, 'general')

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
        # Money is not paid away by moving it to another money account: the outstanding payments account of the chart.
        outstanding = default_outstanding_accounts(self.company).filtered(lambda account: account.account_type == 'asset_current')[:1]
        self.assertEqual(self.book(line, account_id=outstanding.id).status_code, 200)
        resident = self.bank_line(-300, 'London services', self.resident_foreign)
        self.assertEqual(self.book(resident, account_id=self.fees.id).status_code, 200)

    def test_every_account_that_is_not_money_pays_a_non_resident_in_preview_and_booking(self):
        self.set_mode('enforce')
        for account in (self.clearing, self.clearing_liability):
            with self.subTest(account=account.name):
                line = self.bank_line(-300, f'Overseas {account.code}', self.overseas)
                self.assertPaysNonResident(self.preview(line, account_id=account.id), 'account_id')
                self.assertPaysNonResident(self.book(line, account_id=account.id), 'account_id')
                self.assertFalse(line.is_reconciled)
        rule = self.receivable_rule()
        line = self.bank_line(-300, 'Overseas credit', None)
        self.assertPaysNonResident(self.preview(line, reconcile_model_id=rule.id), 'reconcile_model_id')
        self.assertPaysNonResident(self.book(line, reconcile_model_id=rule.id), 'reconcile_model_id')
        # A charge that names no party still books on any of them.
        plain = self.bank_line(-30, 'Bank charge', None)
        self.assertEqual(self.book(plain, account_id=self.clearing_liability.id).status_code, 200)

    def receivable_rule(self):
        """A rule whose line books the non-resident party's receivable (the API offers no such account; a seeded or older
        rule may hold one)."""
        receivable = self.overseas.with_company(self.company).property_account_receivable_id
        return self.env['account.reconcile.model'].create({
            'name': 'Overseas credit', 'company_id': self.company.id,
            'match_label': 'contains', 'match_label_param': 'credit',
            'line_ids': [Command.create({'account_id': receivable.id, 'partner_id': self.overseas.id, 'amount_type': 'percentage', 'amount_string': '100'})],
        })

    def test_a_rule_on_the_receivable_is_not_proposed_and_its_older_proposal_is_refused(self):
        self.review_scope()
        self.receivable_rule()
        line = self.bank_line(-300, 'Overseas credit', None)
        self.assertEqual([item['line_id'] for item in self.auto(line.statement_id, apply=True)['proposed']], [line.id])
        proposal = self.env['liwan.finance.bank.proposal'].search([('statement_line_id', '=', line.id), ('state', '=', 'pending')])
        self.set_mode('enforce')
        [detail] = self.api('GET', f'{STATEMENTS}/{line.statement_id.id}').json()['lines']
        self.assertEqual((detail['proposal']['balanced'], detail['proposal']['refusal']), (False, 'withholding_bill_first'))
        confirmed = self.call(f'{STATEMENT_LINES}/{line.id}/proposal/confirm', {'proposal_id': proposal.id})
        self.assertPaysNonResident(confirmed, 'reconcile_model_id')
        plan = self.auto(line.statement_id)
        self.assertEqual((plan['proposed'], [(row['reason'], row['code']) for row in plan['review']]), ([], [('failed', 'withholding_bill_first')]))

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
        self.assertEqual(
            (detail[overseas.id]['proposal']['balanced'], detail[overseas.id]['proposal']['lines'], detail[overseas.id]['proposal']['refusal']),
            (False, [], 'withholding_bill_first'),
        )
        self.assertTrue(detail[plain.id]['proposal']['balanced'])
        self.assertNotIn('refusal', detail[plain.id]['proposal'])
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

    # ---- money paid out against a non-resident vendor's item that is no document (two steps through a clearing account) ----

    def entry(self, *lines):
        """A posted entry typed by hand of ``lines`` (``(account, balance, partner or None)``)."""
        move = self.env['account.move'].with_company(self.company).create({
            'move_type': 'entry', 'journal_id': self.general.id, 'date': '2026-10-05',
            'line_ids': [Command.create({'account_id': account.id, 'balance': balance, **({'partner_id': partner.id} if partner else {})})
                         for account, balance, partner in lines],
        })
        move.action_post()
        return move

    def clearing_credit(self, partner=None, amount=1000):
        """Step one: "Dr payable / Cr clearing", the vendor named on both, a reclassification that posts under enforce."""
        partner = partner or self.overseas
        payable = partner.with_company(self.company).property_account_payable_id
        move = self.entry((payable, amount, partner), (self.clearing_liability, -amount, partner))
        return move.line_ids.filtered(lambda line: line.account_id == self.clearing_liability)

    def assertUnbacked(self, result):  # noqa: N802
        self.assertRefused(result, 422, 'withholding_bill_first', 'move_line_ids')
        self.assertEqual(result.json()['details']['partner_ids'], [self.overseas.id])

    def test_a_bank_line_never_pays_a_non_resident_through_a_clearing_account(self):
        self.set_mode('enforce')
        item = self.clearing_credit()
        line = self.bank_line(-1000, 'Overseas services', self.overseas)
        for result in (self.preview(line, move_line_ids=item.ids), self.book(line, move_line_ids=item.ids)):
            self.assertUnbacked(result)
            self.assertEqual(result.json()['details']['move_line_id'], item.id)
        for apply in (False, True):
            with self.subTest(apply=apply):
                plan = self.auto(line.statement_id, apply=apply)
                self.assertEqual((plan['matched'], [(row['reason'], row['code']) for row in plan['review']]), ([], [('failed', 'withholding_bill_first')]))
        self.assertFalse(line.is_reconciled or item.reconciled)

    def test_a_direct_reconciliation_with_money_paid_out_is_refused(self):
        self.set_mode('enforce')
        # By hand, with no party on the bank side.
        item = self.clearing_credit()
        paid = self.entry((self.clearing_liability, 1000, None), (self.bank.default_account_id, -1000, None))
        debit = paid.line_ids.filtered(lambda line: line.account_id == self.clearing_liability)
        with self.assertRaisesRegex(UserError, 'non-resident vendor'), self.env.cr.savepoint():
            (item | debit).reconcile()
        # Through a payment to a resident vendor whose counterpart is the clearing account.
        item = self.clearing_credit()
        payment = self.env['account.payment'].with_company(self.company).create({
            'payment_type': 'outbound', 'partner_type': 'supplier', 'partner_id': self.resident_foreign.id, 'amount': 1000,
            'journal_id': self.bank.id, 'date': '2026-10-06', 'destination_account_id': self.clearing_liability.id,
        })
        payment.action_post()
        debit = payment.move_id.line_ids.filtered(lambda line: line.account_id == self.clearing_liability)
        with self.assertRaisesRegex(UserError, 'non-resident vendor'), self.env.cr.savepoint():
            (item | debit).reconcile()
        # A netting that moves no money is not judged.
        netting = self.entry((self.clearing_liability, 1000, self.overseas), (self.fees, -1000, self.overseas))
        (item | netting.line_ids.filtered(lambda line: line.account_id == self.clearing_liability)).reconcile()
        self.assertTrue(item.reconciled)

    def test_what_money_paid_out_may_still_settle(self):
        for mode in ('off', 'suggest'):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                item = self.clearing_credit()
                line = self.bank_line(-1000, f'Overseas {mode}', self.overseas)
                self.assertEqual(self.book(line, move_line_ids=item.ids).status_code, 200)
        self.set_mode('enforce')
        with self.subTest('resident vendor'):
            item = self.clearing_credit(self.resident_foreign)
            line = self.bank_line(-1000, 'London services', self.resident_foreign)
            self.assertEqual(self.book(line, move_line_ids=item.ids).status_code, 200)
        with self.subTest('salary with no party'):
            salaries = self.entry((self.fees, 800, None), (self.clearing_liability, -800, None))
            line = self.bank_line(-800, 'Salaries', None)
            item = salaries.line_ids.filtered(lambda move_line: move_line.account_id == self.clearing_liability)
            self.assertEqual(self.book(line, move_line_ids=item.ids).status_code, 200)
        with self.subTest('refund of a credit note'):
            refund = self.env['account.move'].with_company(self.company).create({
                'move_type': 'out_refund', 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05',
                'invoice_line_ids': [Command.create({'name': 'Returned service', 'quantity': 1, 'price_unit': 500, 'tax_ids': []})],
            })
            refund.action_post()
            item = refund.line_ids.filtered(lambda move_line: move_line.account_id.account_type == 'asset_receivable')
            line = self.bank_line(-500, 'Overseas refund', self.overseas)
            self.assertEqual(self.book(line, move_line_ids=item.ids).status_code, 200)

    # ---- one request reads the company's withholding facts once ----

    def test_lines_of_non_resident_parties_cost_no_withholding_query_each(self):
        self.review_scope()
        self.rule()

        def statement(count):
            return self.bank_lines(*((-(50 + number), f'Bank fee {number}', self.overseas) for number in range(count))).statement_id

        def queries(call):
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            call()
            return self.env.cr.sql_log_count - before

        def plan_queries(count):
            target = statement(count)
            return queries(lambda: self.assertEqual(
                [row['code'] for row in self.auto(target)['review']], ['withholding_bill_first'] * count,
            ))

        def detail_queries(count):
            self.set_mode('suggest')
            target = statement(count)
            self.assertEqual(len(self.auto(target, apply=True)['proposed']), count)
            self.set_mode('enforce')
            return queries(lambda: self.assertEqual(
                [line['proposal']['refusal'] for line in self.api('GET', f'{STATEMENTS}/{target.id}').json()['lines']],
                ['withholding_bill_first'] * count,
            ))

        self.set_mode('enforce')
        plan_queries(1)  # the first plan fills the access and rule caches
        self.assertEqual(plan_queries(10), plan_queries(3))
        detail_queries(1)
        self.assertEqual(detail_queries(10), detail_queries(3))
