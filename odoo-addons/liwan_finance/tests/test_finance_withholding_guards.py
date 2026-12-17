# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor withholding (T2) on the other routes: bank matching, advances and refunds, revival, archiving, numbering,
replay and the shared party's root authority."""
from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import Command, fields
from odoo.tests import new_test_user, tagged

from .common import company_values
from .test_finance_vendor_withholding import STATEMENTS, VendorWithholdingCase
from .write_common import PARTNERS, PASSWORD, PAYMENTS
from odoo.addons.liwan_finance.models.account_tax import WITHHOLDING_SEQUENCE_CODE
from odoo.addons.liwan_finance.models.fiscal_position import resolve_template_record
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused
from odoo.addons.liwan_finance.models.vendor_withholding import (
    check_manual_payment_entry,
    liquidity_accounts,
    manual_entry_refusal,
)

TAXES = '/api/v1/finance/taxes'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceWithholdingGuards(VendorWithholdingCase):

    def pay(self, bill, day='2026-10-10', **overrides):
        return self.api('POST', PAYMENTS, json=self.pay_body([bill], payment_date=day, **overrides))

    def advance(self, partner=None, amount=100, **overrides):
        return self.api('POST', f'{PAYMENTS}/standalone', json={
            'payment_type': 'outbound', 'partner_id': (partner or self.overseas).id, 'amount': amount,
            'payment_date': '2026-10-10', 'journal_id': self.bank.id, **overrides,
        })

    def manual_payable_entry(self, amount=1000):
        """A credit on the vendor's payable booked by hand: no bill, no withholding."""
        journal = self._journal(self.company, 'general')
        payable = self.overseas.with_company(self.company).property_account_payable_id
        expense = self.env['account.account'].search([
            ('company_ids', 'in', self.company.ids), ('account_type', '=', 'expense'),
        ], limit=1)
        entry = self.env['account.move'].with_company(self.company).create({
            'move_type': 'entry', 'journal_id': journal.id, 'date': '2026-10-05',
            'line_ids': [
                Command.create({'account_id': expense.id, 'debit': amount, 'partner_id': self.overseas.id}),
                Command.create({'account_id': payable.id, 'credit': amount, 'partner_id': self.overseas.id}),
            ],
        })
        entry.action_post()
        return entry.line_ids.filtered(lambda line: line.account_id == payable)

    def manual_payable_payment(self, amount=1000, partner=None, post=True):
        """Money out booked by hand to the vendor's payable: a debit on it against the bank, no payment, no bill (a
        negative ``amount`` books money in). Posted unless ``post`` is false; the draft entry is then returned."""
        partner = partner or self.overseas
        payable = partner.with_company(self.company).property_account_payable_id
        entry = self.env['account.move'].with_company(self.company).create({
            'move_type': 'entry', 'journal_id': self._journal(self.company, 'general').id, 'date': '2026-10-08',
            'line_ids': [
                Command.create({'account_id': payable.id, 'balance': amount, 'partner_id': partner.id}),
                Command.create({'account_id': self.bank.default_account_id.id, 'balance': -amount}),
            ],
        })
        if not post:
            return entry
        entry.action_post()
        return entry.line_ids.filtered(lambda line: line.account_id == payable)

    def allocate(self, payment, bill):
        return self.api('POST', f"{PAYMENTS}/{payment['id']}/allocate", json={'invoice_ids': [bill['id']]})

    # ---- bank: manual and automatic matching ----

    def test_a_bank_line_settles_a_covered_bill_but_never_a_deducted_or_uncovered_one(self):
        self.set_mode('enforce')
        covered = self.bill(self.service_line(self.rent_g))
        result = self.reconcile(self.statement_line(), self.payable(covered))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.env['account.move'].browse(covered['id']).payment_state in ('paid', 'in_payment'), True)
        deducted, uncovered = self.bill(self.service_line(self.rent_d)), self.bill(self.service_line())
        for bill, code in ((deducted, 'withholding_registration_required'), (uncovered, 'withholding_required')):
            with self.subTest(code=code):
                refused = self.reconcile(self.statement_line(), self.payable(bill))
                self.assertRefused(refused, 422, code)
                self.assertEqual(refused.json()['details']['invoice_ids'], [bill['id']])

    def test_a_bank_line_booked_to_the_vendor_payable_without_a_bill_is_an_advance(self):
        self.set_mode('enforce')
        item = self.manual_payable_entry()
        refused = self.reconcile(self.statement_line(), item)
        self.assertRefused(refused, 422, 'withholding_bill_first')
        # Owner decision 1: an entry on the payable is never paid; the message sends the user to the bill.
        self.assertIn('register the vendor bill', refused.json()['message'])
        self.set_mode('suggest')
        self.assertEqual(self.reconcile(self.statement_line(), item).status_code, 200)

    def test_automatic_matching_refuses_a_deducted_bill_and_matches_a_covered_one(self):
        self.set_mode('enforce')
        deducted = self.bill(self.service_line(self.rent_d))
        statement = self.statement_line()
        result = self.api('POST', f'{STATEMENTS}/{statement.id}/auto-reconcile', json={'apply': True})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual([row['reason'] for row in result.json()['review']], ['failed'])
        self.assertIn('withholding', result.json()['review'][0]['message'])
        self.assertFalse(statement.line_ids.is_reconciled)
        self.assertEqual(self.env['account.move'].browse(deducted['id']).amount_residual, 1000)
        self.env['account.move'].browse(deducted['id']).button_cancel()
        self.bill(self.service_line(self.rent_g))
        matched = self.api('POST', f'{STATEMENTS}/{statement.id}/auto-reconcile', json={'apply': True}).json()
        self.assertEqual(len(matched['matched']), 1)
        self.assertTrue(statement.line_ids.is_reconciled)

    def test_a_deducted_bill_is_never_settled_at_gross_in_suggest_or_off_nor_for_a_resident(self):
        for mode in ('suggest', 'off'):
            self.set_mode(mode)
            for partner in (self.overseas, self.resident_foreign):
                with self.subTest(mode=mode, partner=partner.name):
                    bill = self.bill(self.service_line(self.rent_d), partner=partner)
                    self.assertRefused(
                        self.reconcile(self.statement_line(partner=partner), self.payable(bill)), 422, 'withholding_registration_required',
                    )
                    advance = self.advance(partner=partner, amount=1000)
                    self.assertEqual(advance.status_code, 201, advance.text)
                    self.assertRefused(self.allocate(advance.json(), bill), 422, 'withholding_registration_required')
                    self.assertEqual(self.env['account.move'].browse(bill['id']).amount_residual, 1000)
                    # A gross (company-borne) bill is settled by the same routes.
                    gross = self.bill(self.service_line(self.rent_g), partner=partner)
                    self.assertEqual(self.allocate(advance.json(), gross).status_code, 200)

    def test_a_bank_line_settles_a_foreign_currency_bill_under_enforce_whichever_way_the_rate_moved(self):
        self.set_mode('enforce')
        usd = self.env.ref('base.USD')
        usd.active = True
        rates = self.env['res.currency.rate']
        rates.create({'name': '2026-10-01', 'currency_id': usd.id, 'rate': 0.25, 'company_id': self.company.id})
        for later in (0.2, 0.3125):
            with self.subTest(later=later):
                rate = rates.create({'name': '2026-10-08', 'currency_id': usd.id, 'rate': later, 'company_id': self.company.id})
                try:
                    bill = self.bill(self.service_line(self.rent_g, price=400), currency='USD')
                    result = self.reconcile(self.statement_line(amount=-round(400 / later, 2)), self.payable(bill))
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertEqual(self.env['account.move'].browse(bill['id']).amount_residual, 0)
                finally:
                    rate.unlink()

    def test_a_payable_debit_against_the_bank_is_refused_when_it_posts_under_enforce(self):
        self.set_mode('enforce')
        with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
            self.manual_payable_payment()
        self.assertEqual(caught.exception.code, 'withholding_bill_first')
        # Drafted while it was allowed (an approved or a scheduled entry): refused when it posts, by any poster.
        self.set_mode('suggest')
        draft = self.manual_payable_payment(post=False)
        self.set_mode('enforce')
        for post in (draft.with_user(self.manager).with_company(self.company).action_post, draft._post):
            with self.subTest(post=post.__name__), self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
                post()
            self.assertEqual(caught.exception.code, 'withholding_bill_first')
        self.assertEqual(draft.state, 'draft')
        # A resident vendor posts as before. The reversal of money booked in by hand is money out: judged like a payment.
        self.assertEqual(self.manual_payable_payment(partner=self.resident_foreign).move_id.state, 'posted')
        refund_in = self.manual_payable_payment(amount=-300)
        with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
            refund_in.move_id._reverse_moves(cancel=True)
        self.assertEqual(caught.exception.code, 'withholding_bill_first')
        self.set_mode('suggest')
        self.assertEqual(self.manual_payable_payment().move_id.state, 'posted')

    def test_a_payable_debit_booked_by_hand_settles_no_bill_of_a_non_resident_under_enforce(self):
        # Posted before the company enforced withholding: under enforce it no longer posts.
        debit = self.manual_payable_payment()
        self.set_mode('enforce')
        for bill in (self.bill(self.service_line(self.rent_g)), self.bill(self.goods_line(price=1000))):
            with self.subTest(bill=bill['id']):
                payable = self.payable(bill).with_user(self.manager).with_company(self.company)
                with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
                    (payable | debit.with_env(payable.env)).reconcile()
                self.assertEqual(caught.exception.code, 'withholding_bill_first')
                self.assertIn('register the vendor bill', caught.exception.args[0])
        self.set_mode('suggest')
        gross = self.bill(self.service_line(self.rent_g))
        (self.payable(gross) | debit).reconcile()
        self.assertEqual(self.env['account.move'].browse(gross['id']).payment_state in ('paid', 'in_payment', 'partial'), True)

    # ---- a journal entry typed by hand: the debit of the payable is judged, not the whole entry ----

    def hand_entry(self, *lines, day='2026-10-08', post=True, **values):
        """A journal entry typed by hand of ``(account, balance, partner)`` lines."""
        entry = self.env['account.move'].with_company(self.company).create({
            'move_type': 'entry', 'journal_id': self._journal(self.company, 'general').id, 'date': day, **values,
            'line_ids': [
                Command.create({'account_id': account.id, 'balance': balance, 'partner_id': partner.id if partner else False})
                for account, balance, partner in lines
            ],
        })
        if post:
            entry.action_post()
        return entry

    def assert_hand_entry_refused(self, *lines, **values):
        with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
            self.hand_entry(*lines, **values)
        self.assertEqual(caught.exception.code, 'withholding_bill_first')

    def payable_account(self, partner=None):
        return (partner or self.overseas).with_company(self.company).property_account_payable_id

    def account_of(self, account_type):
        return self.env['account.account'].search([('company_ids', 'in', self.company.ids), ('account_type', '=', account_type)], limit=1)

    def second_payable(self):
        return self.env['account.account'].with_company(self.company).create({
            'code': '2109931', 'name': 'Other vendors', 'account_type': 'liability_payable',
            'company_ids': [Command.link(self.company.id)],
        })

    def test_an_entry_paying_a_resident_vendor_and_reclassifying_a_non_resident_debit_posts(self):
        self.set_mode('enforce')
        other, bank = self.second_payable(), self.bank.default_account_id
        resident = self.payable_account(self.resident_foreign)
        paid = (resident, 500, self.resident_foreign), (bank, -500, None)
        moved = self.hand_entry(*paid, (self.payable_account(), 300, self.overseas), (other, -300, self.overseas))
        self.assertEqual(moved.state, 'posted')
        # Only the credits of the same party show a reclassification: none, or another party's, is money out.
        for party in (None, self.resident_foreign):
            with self.subTest(credit_party=party and party.name):
                self.assert_hand_entry_refused(*paid, (self.payable_account(), 300, self.overseas), (other, -300, party))
        # The credits must cover the debit.
        self.assert_hand_entry_refused(
            *paid, (self.payable_account(), 300, self.overseas), (other, -100, self.overseas), (bank, -200, None),
        )

    def test_a_debit_of_a_non_resident_payable_against_an_outstanding_payments_account_is_refused(self):
        # The outstanding payments accounts are current assets, never of a liquidity account type.
        outstanding = self.env['account.account'].with_company(self.company).create({
            'code': '1109931', 'name': 'Outstanding payments', 'account_type': 'asset_current',
            'company_ids': [Command.link(self.company.id)],
        })
        self.bank.outbound_payment_method_line_ids.payment_account_id = outstanding
        self.bank.inbound_payment_method_line_ids.payment_account_id = outstanding
        self.set_mode('enforce')
        for party in (self.overseas, None):
            with self.subTest(party=party and party.name):
                self.assert_hand_entry_refused((self.payable_account(), 1000, self.overseas), (outstanding, -1000, party))
        # No credit of the party at all is no reclassification either, whatever account it sits on.
        self.assert_hand_entry_refused((self.payable_account(), 1000, self.overseas), (self.account_of('expense'), -1000, None))
        self.set_mode('suggest')
        entry = self.hand_entry((self.payable_account(), 1000, self.overseas), (outstanding, -1000, None))
        self.assertEqual(entry.state, 'posted')

    def test_the_default_outstanding_accounts_are_money_for_every_caller(self):
        """A payment whose method line names no outstanding account posts to the chart's (stock
        ``account.payment._get_outstanding_account``): an entry crediting it pays as the bank does, and a branch user who
        reads none of the root's journals gets the same accounts. The cheque method of a bank journal names the outstanding
        payments account (``_liwan_fill_check_accounts``): that one is money too; it is cleared here so the payment falls
        back to the chart's."""
        named = self.bank.outbound_payment_method_line_ids.filtered('payment_account_id')
        self.assertTrue(named.payment_account_id)
        self.assertLessEqual(named.payment_account_id, liquidity_accounts(self.company))
        named.payment_account_id = False
        self.assertFalse(self.bank.outbound_payment_method_line_ids.payment_account_id)
        chart = self.env['account.chart.template'].with_company(self.company)
        defaults = chart.ref('account_journal_payment_debit_account_id') | chart.ref('account_journal_payment_credit_account_id')
        self.set_mode('enforce')
        for account in defaults:
            with self.subTest(account=account.name):
                self.assert_hand_entry_refused((self.account_of('expense'), 1000, self.overseas), (account, -1000, None))
        branch = self.env['res.company'].create(company_values(
            'Withholding money branch', parent_id=self.company.id, country_id=self.env.ref('base.sa').id,
            currency_id=self.env.ref('base.SAR').id,
        ))
        user = new_test_user(
            self.env, login='wht_branch_money', password=PASSWORD, groups='liwan_core.group_employee',
            company_id=branch.id, company_ids=[Command.set(branch.ids)],
        )
        role = self.env.ref('liwan_finance.role_finance_manager').id
        self.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role, 'company_id': branch.id}])
        self.assertLessEqual(defaults, liquidity_accounts(branch.with_user(user).with_company(branch)))

    def test_each_party_of_an_entry_is_judged_on_its_own_debit(self):
        self.set_mode('enforce')
        other_vendor = self.env['res.partner'].create({
            'name': 'Berlin Advisers GmbH', 'country_id': self.env.ref('base.de').id, 'supplier_rank': 1, 'is_company': True,
            'liwan_party': True, 'liwan_non_resident': True,
        })
        other, bank = self.second_payable(), self.bank.default_account_id
        payable = self.payable_account()
        netted = (payable, 300, self.overseas), (other, -300, self.overseas)
        self.assertEqual(self.hand_entry(*netted, (payable, 200, other_vendor), (other, -200, other_vendor)).state, 'posted')
        # One party netted, the other paid from the bank.
        self.assert_hand_entry_refused(*netted, (payable, 200, other_vendor), (bank, -200, None))
        # A credit of one party never covers the debit of another.
        self.assert_hand_entry_refused((payable, 300, self.overseas), (other, -300, other_vendor))
        # A contact counts as its commercial party.
        self.assertEqual(self.hand_entry((payable, 100, self.overseas_contact), (other, -100, self.overseas)).state, 'posted')

    def test_an_opening_entry_debiting_a_non_resident_payable_is_refused_under_enforce(self):
        bank = self.bank.default_account_id
        equity = self.env['account.account'].with_company(self.company).create({
            'code': '3109931', 'name': 'Opening balances', 'account_type': 'equity', 'company_ids': [Command.link(self.company.id)],
        })
        lines = (bank, 500, None), (self.payable_account(), 1000, self.overseas), (equity, -1500, None)
        self.set_mode('enforce')
        self.assert_hand_entry_refused(*lines, day='2026-01-01', ref='Opening balance')
        # Its credit balance (a bill still to pay) opens as before.
        opening = self.hand_entry((bank, 500, None), (self.payable_account(), -500, self.overseas), day='2026-01-01', ref='Opening balance')
        self.assertEqual(opening.state, 'posted')
        for mode in ('suggest', 'off'):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                self.assertEqual(self.hand_entry(*lines, day='2026-01-01', ref='Opening balance').state, 'posted')

    def test_a_refused_scheduled_entry_leaves_the_others_of_the_cron_run_posted(self):
        today = fields.Date.today()
        day = today + timedelta(days=1)
        bank, payable = self.bank.default_account_id, self.payable_account()
        self.set_mode('suggest')
        resident = (self.payable_account(self.resident_foreign), 500, self.resident_foreign), (bank, -500, None)
        scheduled = {'day': day, 'post': False, 'auto_post': 'at_date'}
        first = self.hand_entry(*resident, **scheduled)
        refused = self.hand_entry((payable, 700, self.overseas), (bank, -700, None), **scheduled)
        last = self.hand_entry(*resident, **scheduled)
        self.set_mode('enforce')
        with freeze_time(today + timedelta(days=2)), patch.object(type(self.env['ir.cron']), '_commit_progress'), patch.object(self.env.cr, 'rollback'):
            self.env['account.move']._autopost_draft_entries()
        self.assertEqual((first.state, last.state), ('posted', 'posted'))
        self.assertEqual((refused.state, refused.auto_post), ('draft', 'no'))
        self.assertIn('register the vendor bill', ' '.join(refused.message_ids.mapped('body')))

    def test_money_that_reaches_a_non_resident_through_any_account_is_refused(self):
        self.set_mode('enforce')
        bank, payable = self.bank.default_account_id, self.payable_account()
        clearing = self.env['account.account'].with_company(self.company).create({
            'code': '2109932', 'name': 'Clearing', 'account_type': 'liability_current',
            'company_ids': [Command.link(self.company.id)],
        })
        prepayment = self.account_of('asset_prepayments') or self.account_of('asset_current')
        receivable = self.overseas.with_company(self.company).property_account_receivable_id
        for name, account in (('expense', self.account_of('expense')), ('prepayment', prepayment), ('receivable', receivable)):
            with self.subTest(debit=name):
                self.assert_hand_entry_refused((account, 1000, self.overseas), (bank, -1000, None))
        # Through a clearing account: the first step is a reclassification, the second one pays.
        self.assertEqual(self.hand_entry((payable, 1000, self.overseas), (clearing, -1000, self.overseas)).state, 'posted')
        self.assert_hand_entry_refused((clearing, 1000, self.overseas), (bank, -1000, None))
        # The party's own credits on accounts that are not money cover it; another party's or the bank's do not.
        expense = self.account_of('expense')
        covered = (expense, 400, self.overseas), (clearing, -400, self.overseas)
        self.assertEqual(self.hand_entry(*covered, (expense, 500, self.resident_foreign), (bank, -500, None)).state, 'posted')
        self.assert_hand_entry_refused(*covered, (expense, 100, self.overseas), (bank, -100, None))
        # A resident vendor, and an entry that names no party and touches no payable, cannot be told from an expense.
        self.assertEqual(self.hand_entry((expense, 700, self.resident_foreign), (bank, -700, None)).state, 'posted')
        self.assertEqual(self.hand_entry((expense, 700, None), (bank, -700, None)).state, 'posted')
        for mode in ('suggest', 'off'):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                self.assertEqual(self.hand_entry((expense, 1000, self.overseas), (bank, -1000, None)).state, 'posted')

    def test_a_debit_on_a_payable_that_names_no_vendor_is_refused(self):
        self.set_mode('enforce')
        payable, expense = self.payable_account(), self.account_of('expense')
        for credit_account in (expense, self.bank.default_account_id):
            with self.subTest(credit=credit_account.account_type), self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
                self.hand_entry((payable, 500, None), (credit_account, -500, None))
            self.assertEqual(caught.exception.code, 'withholding_bill_first')
            self.assertIn('Name the vendor', caught.exception.args[0])
            self.assertEqual(caught.exception.details['partner_ids'], [])
        # A credit on the payable with no vendor is not a payment, and the other modes are unchanged.
        self.assertEqual(self.hand_entry((expense, 500, None), (payable, -500, None)).state, 'posted')
        self.set_mode('suggest')
        self.assertEqual(self.hand_entry((payable, 500, None), (expense, -500, None)).state, 'posted')

    def test_the_refusal_names_the_vendor_the_ways_out_and_only_vendors_the_caller_can_read(self):
        self.set_mode('enforce')
        with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
            self.manual_payable_payment()
        refusal = caught.exception
        self.assertEqual(refusal.details['partner_ids'], [self.overseas.id])
        for text in (self.overseas.name, 'register the vendor bill', 'set the vendor on the counter line', 'use a payment'):
            self.assertIn(text, refusal.args[0])
        hidden = self.env['res.partner'].create({
            'name': 'Hidden Overseas Co', 'company_id': self.other_company.id, 'liwan_party': True, 'liwan_non_resident': True,
        })
        company = self.company.with_user(self.manager)
        readable = manual_entry_refusal(company, (self.overseas | hidden).with_user(self.manager))
        self.assertEqual(readable.details['partner_ids'], [self.overseas.id])
        self.assertNotIn(hidden.name, readable.args[0])
        unnamed = manual_entry_refusal(company, hidden.with_user(self.manager))
        self.assertEqual(unnamed.details['partner_ids'], [])
        self.assertNotIn('Vendors:', unnamed.args[0])

    def test_ordinary_bookings_still_post_under_enforce(self):
        self.set_mode('enforce')
        bank, expense = self.bank.default_account_id, self.account_of('expense')
        output, receivable = self.account_of('liability_current'), self.account_of('asset_current')
        # An expense paid, a tax settlement and a salary shaped entry name no non-resident vendor.
        self.assertEqual(self.hand_entry((expense, 800, None), (bank, -800, None)).state, 'posted')
        self.assertEqual(self.hand_entry((expense, 800, self.resident_foreign), (bank, -800, None)).state, 'posted')
        self.assertEqual(self.hand_entry((output, 300, None), (receivable, -100, None), (bank, -200, None)).state, 'posted')
        self.assertEqual(self.hand_entry((expense, 500, None), (output, -500, None)).state, 'posted')
        # An entry of any other kind (payroll, closing, asset, bank statement line, rate difference ...) is no entry
        # typed by hand: the gate does not judge it even when it is shaped like a payment.
        shaped = self.hand_entry((self.payable_account(), 1000, self.overseas), (bank, -1000, None), post=False)
        moves = self.env['account.move']
        kinds = set(moves._liwan_posting_kinds()) - {'entry'}
        self.assertTrue({'payment', 'bank_statement_line', 'asset', 'closing', 'fx_revaluation'} <= kinds)
        for name in sorted(kinds):
            with self.subTest(kind=name):
                check_manual_payment_entry(shaped._liwan_as_posting_kind(name))
        with self.assertRaises(PostingRefused):
            check_manual_payment_entry(shaped)

    # ---- the declaration of a contact ----

    def test_a_former_root_clears_its_own_declaration_and_the_detail_shows_the_effective_value(self):
        person = self.env['res.partner'].create({
            'name': 'Former overseas root', 'supplier_rank': 1, 'liwan_party': True, 'liwan_non_resident': True,
        })
        person.parent_id = self.resident_foreign
        path = f'{PARTNERS}/{person.id}'
        self.assertIs(self.api('GET', path).json()['non_resident'], True)
        self.assertRefused(self.api('PATCH', path, json={'non_resident': True}), 422, 'invalid', 'non_resident')
        cleared = self.api('PATCH', path, json={'non_resident': False})
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertIs(cleared.json()['non_resident'], False)
        self.assertFalse(person.liwan_non_resident)
        self.assertRefused(self.api('PATCH', path, json={'non_resident': False}), 422, 'invalid', 'non_resident')

    # ---- advances and refunds: decided by the party and the direction ----

    def test_a_customer_label_does_not_turn_an_advance_into_a_refund(self):
        self.set_mode('enforce')
        self.assertRefused(self.advance(partner_type='customer'), 422, 'withholding_bill_first', 'partner_id')
        self.assertRefused(self.advance(), 422, 'withholding_bill_first', 'partner_id')
        self.assertEqual(self.advance(partner_type='customer', payment_type='inbound').status_code, 201)

    def test_a_refund_to_a_non_resident_customer_fits_its_open_credit(self):
        credit = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_refund', 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05',
            'invoice_line_ids': [Command.create({'name': 'Returned service', 'quantity': 1, 'price_unit': 500, 'tax_ids': [Command.set([])]})],
        })
        credit.action_post()
        self.set_mode('enforce')
        self.assertEqual(self.advance(partner_type='customer', amount=300).status_code, 201)
        self.assertRefused(self.advance(partner_type='customer', amount=600), 422, 'withholding_bill_first')

    def test_refunds_to_a_non_resident_customer_never_exceed_the_net_open_credit(self):
        def credit_note(amount, move_type='out_refund'):
            move = self.env['account.move'].with_company(self.company).create({
                'move_type': move_type, 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05',
                'invoice_line_ids': [Command.create({'name': 'Service', 'quantity': 1, 'price_unit': amount, 'tax_ids': [Command.set([])]})],
            })
            move.action_post()
            return move

        credit_note(500)
        self.set_mode('enforce')
        # An earlier refund left unallocated already used 300 of the 500.
        self.assertEqual(self.advance(partner_type='customer', amount=300).status_code, 201)
        self.assertRefused(self.advance(partner_type='customer', amount=300), 422, 'withholding_bill_first')
        self.assertEqual(self.advance(partner_type='customer', amount=200).status_code, 201)
        # A refund waiting to post counts too.
        credit_note(500)
        self.payment_mode('draft_then_post')
        draft = self.advance(partner_type='customer', amount=300)
        self.assertEqual((draft.status_code, draft.json()['state']), (201, 'draft'))
        self.assertRefused(self.advance(partner_type='customer', amount=300), 422, 'withholding_bill_first')
        self.assertEqual(self.api('POST', f"{PAYMENTS}/{draft.json()['id']}/post").status_code, 200)
        # What the customer owes on an open invoice nets the credit away.
        credit_note(200)
        credit_note(1000, 'out_invoice')
        self.assertRefused(self.advance(partner_type='customer', amount=100), 422, 'withholding_bill_first')

    def test_a_draft_made_before_enforce_is_refused_at_post_by_route_offer_and_orm(self):
        self.payment_mode('draft_then_post')
        draft = self.advance().json()
        self.assertEqual(draft['state'], 'draft')
        self.set_mode('enforce')
        detail = self.api('GET', f"{PAYMENTS}/{draft['id']}").json()
        self.assertIn({'action': 'post', 'reason': 'withholding_bill_first'}, detail['blocked_actions'])
        self.assertRefused(self.api('POST', f"{PAYMENTS}/{draft['id']}/post"), 422, 'withholding_bill_first')
        payment = self.env['account.payment'].browse(draft['id']).with_user(self.manager).with_company(self.company)
        with self.assertRaises(PostingRefused) as caught:
            payment.action_post()
        self.assertEqual(caught.exception.code, 'withholding_bill_first')

    def test_a_draft_whose_party_is_flagged_later_is_refused_at_post(self):
        self.payment_mode('draft_then_post')
        self.set_mode('enforce')
        draft = self.advance(partner=self.resident_foreign).json()
        self.resident_foreign.liwan_non_resident = True
        self.assertRefused(self.api('POST', f"{PAYMENTS}/{draft['id']}/post"), 422, 'withholding_bill_first')

    def test_an_edit_that_makes_a_draft_an_advance_is_refused(self):
        self.payment_mode('draft_then_post')
        self.set_mode('enforce')
        draft = self.env['account.payment'].browse(self.advance(partner=self.resident_foreign).json()['id'])
        manager = draft.with_user(self.manager).with_company(self.company)
        for values in ({'partner_id': self.overseas.id}, ):
            with self.subTest(values=values), self.assertRaises(PostingRefused), self.env.cr.savepoint():
                manager.write(values)
        inbound = self.env['account.payment'].browse(
            self.advance(partner=self.overseas, payment_type='inbound', partner_type='customer').json()['id'],
        ).with_user(self.manager).with_company(self.company)
        with self.assertRaises(PostingRefused), self.env.cr.savepoint():
            inbound.write({'payment_type': 'outbound'})
        refund = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_refund', 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05',
            'invoice_line_ids': [Command.create({'name': 'Returned', 'quantity': 1, 'price_unit': 200, 'tax_ids': [Command.set([])]})],
        })
        refund.action_post()
        small = self.advance(partner_type='customer', amount=150).json()
        self.assertRefused(self.api('PATCH', f"{PAYMENTS}/{small['id']}", json={'amount': 500}), 422, 'withholding_bill_first')

    # ---- revival, archiving, numbering ----

    def test_a_cancelled_withholding_payment_is_not_revived_and_keeps_one_set_of_lines(self):
        payment = self.pay(self.bill(self.service_line(self.rent_d))).json()
        path = f"{PAYMENTS}/{payment['id']}"
        cancelled = self.api('POST', f'{path}/cancel').json()
        self.assertIn({'action': 'reset_to_draft', 'reason': 'payment_intent_stale'}, cancelled['blocked_actions'])
        self.assertRefused(self.api('POST', f'{path}/reset-to-draft'), 422, 'payment_intent_stale')
        record = self.env['account.payment'].browse(payment['id'])
        self.assertEqual((record.state, len(record.withholding_line_ids)), ('canceled', 1))

    def test_a_reset_advance_is_rechecked_when_it_posts_again(self):
        advance = self.advance().json()
        path = f"{PAYMENTS}/{advance['id']}"
        self.assertEqual(self.api('POST', f'{path}/cancel').status_code, 200)
        self.assertEqual(self.api('POST', f'{path}/reset-to-draft').status_code, 200)
        self.set_mode('enforce')
        self.assertRefused(self.api('POST', f'{path}/post'), 422, 'withholding_bill_first')
        self.set_mode('suggest')
        self.assertEqual(self.api('POST', f'{path}/post').status_code, 200)

    def test_a_withholding_tax_used_by_open_bills_is_not_archived(self):
        bill = self.bill(self.service_line(self.royalty_d))
        result = self.api('POST', f'{TAXES}/{self.royalty_d.id}/archive')
        self.assertRefused(result, 422, 'invalid')
        self.assertEqual(result.json()['details']['reason'], 'withholding_in_use')
        with self.assertRaises(PostingRefused) as caught:
            self.royalty_d.with_user(self.manager).with_company(self.company).write({'active': False})
        self.assertEqual(caught.exception.details['reason'], 'withholding_in_use')
        self.assertEqual(self.pay(bill).status_code, 201)
        settled = self.api('POST', f'{TAXES}/{self.royalty_d.id}/archive')
        self.assertEqual(settled.json()['details']['reason'], 'protected_position')
        self.assertTrue(self.royalty_d.active)

    def test_a_root_tax_used_by_a_branch_bill_is_not_archived_from_the_root_alone(self):
        branch = self.env['res.company'].create(company_values(
            'Withholding archive branch', parent_id=self.company.id, country_id=self.env.ref('base.sa').id,
            currency_id=self.env.ref('base.SAR').id,
        ))
        # A branch made through the ORM gets no payable property of its own: the vendor names the root's for it, as a
        # branch bill needs one (the release template happens to carry a global default, a lone install does not).
        payable = self.overseas.with_company(self.company).property_account_payable_id
        self.overseas.with_company(branch).property_account_payable_id = payable
        self.env['account.move'].with_company(branch).create({
            'move_type': 'in_invoice', 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05',
            'invoice_line_ids': [Command.create({
                'name': 'Branch licence', 'quantity': 1, 'price_unit': 100, 'liwan_purchase_nature': 'service',
                'tax_ids': [Command.set(self.royalty_d.ids)],
            })],
        })
        role = self.env.ref('liwan_finance.role_finance_manager').id
        user = new_test_user(
            self.env, login='wht_root_archiver', password=PASSWORD, groups='liwan_core.group_employee',
            company_id=branch.id, company_ids=[Command.set((branch | self.company).ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role, 'company_id': branch.id}])
        user.company_id = self.company
        self.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role, 'company_id': self.company.id}])
        # The session works in the root alone; the branch bill still holds the root's tax.
        self.authenticate('wht_root_archiver', PASSWORD)
        result = self.api('POST', f'{TAXES}/{self.royalty_d.id}/archive')
        self.assertRefused(result, 422, 'invalid')
        self.assertEqual(result.json()['details']['reason'], 'withholding_in_use')
        self.assertTrue(self.royalty_d.active)

    def test_a_clean_company_numbers_its_deducted_withholding_out_of_the_box(self):
        company = self._fresh_company_manager('Fresh withholding company', 'wht_fresh', PASSWORD)
        rent_d = resolve_template_record(self.env, company, 'sa_withholding_tax_5_rental_d')
        sequence = self.env['ir.sequence'].search([('code', '=', WITHHOLDING_SEQUENCE_CODE), ('company_id', '=', company.id)])
        self.assertEqual((rent_d.active, rent_d.withholding_sequence_id), (False, sequence))
        self.env['liwan.finance.settings']._liwan_provision_all()
        self.assertEqual(len(self.env['ir.sequence'].search([('code', '=', WITHHOLDING_SEQUENCE_CODE), ('company_id', '=', company.id)])), 1)
        self.authenticate('wht_fresh', PASSWORD)
        self.assertEqual(self.api('POST', f'{TAXES}/{rent_d.id}/unarchive').status_code, 200)
        rcp = resolve_template_record(self.env, company, 'sa_rcp_tax_15')
        bank = self._journal(company, 'bank')
        bill = self.posted_invoice({
            'move_type': 'in_invoice', 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05',
            'lines': [{'name': 'Office rent', 'quantity': 1, 'price_unit': 1000, 'purchase_nature': 'service',
                       'tax_ids': [rcp.id, rent_d.id]}],
        })
        result = self.api('POST', PAYMENTS, json={
            'invoice_ids': [bill['id']], 'amount': 1000, 'payment_date': '2026-10-10', 'journal_id': bank.id,
        })
        self.assertEqual(result.status_code, 201, result.text)
        line = self.env['account.payment'].browse(result.json()['id']).withholding_line_ids
        self.assertEqual(len(line), 1)
        self.assertTrue(line.name.startswith('WHT/'), line.name)
        self.assertEqual(result.json()['net_amount'], 950)

    def test_a_configured_sequence_is_never_replaced(self):
        configured = self.rent_d.withholding_sequence_id
        self.env['account.tax']._liwan_provision_withholding_sequences(self.company)
        self.assertEqual(self.rent_d.withholding_sequence_id, configured)

    # ---- replay ----

    def test_a_replayed_withholding_registration_answers_the_same_and_creates_nothing(self):
        bill = self.bill(self.service_line(self.rent_d))
        body = self.pay_body([bill], payment_date='2026-10-10')
        headers = {'Content-Type': 'application/json', 'Idempotency-Key': 'wht-replay-1'}
        first = self.url_open(PAYMENTS, json=body, headers=headers, method='POST')
        self.assertEqual(first.status_code, 201, first.text)
        count = self.env['account.payment.withholding.line'].search_count([])
        second = self.url_open(PAYMENTS, json=body, headers=headers, method='POST')
        self.assertEqual((second.status_code, second.json()), (201, first.json()))
        self.assertEqual(self.env['account.payment.withholding.line'].search_count([]), count)
        self.assertEqual(first.json()['net_amount'], 950)

    # ---- shared party ----

    def test_a_branch_manager_alone_cannot_declare_a_shared_party_but_may_send_a_value_that_changes_nothing(self):
        branch = self.env['res.company'].create(company_values(
            'Withholding branch office', parent_id=self.company.id, country_id=self.env.ref('base.sa').id,
            currency_id=self.env.ref('base.SAR').id,
        ))
        role = self.env.ref('liwan_finance.role_finance_manager').id
        branch_only = new_test_user(
            self.env, login='wht_branch_only', password=PASSWORD, groups='liwan_core.group_employee',
            company_id=branch.id, company_ids=[Command.set(branch.ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(branch_only, [{'role_id': role, 'company_id': branch.id}])
        both = new_test_user(
            self.env, login='wht_branch_root', password=PASSWORD, groups='liwan_core.group_employee',
            company_id=self.company.id, company_ids=[Command.set((branch | self.company).ids)],
        )
        # Assignments are replaced for the user's working company, one company at a time.
        self.env['liwan.access.service']._liwan_replace_assignments(both, [{'role_id': role, 'company_id': self.company.id}])
        both.company_id = branch
        self.env['liwan.access.service']._liwan_replace_assignments(both, [{'role_id': role, 'company_id': branch.id}])
        self.assertFalse(self.overseas.company_id)
        self.authenticate('wht_branch_only', PASSWORD)
        self.assertRefused(self.api('PATCH', f'{PARTNERS}/{self.overseas.id}', json={'non_resident': False}), 403, 'forbidden')
        self.assertTrue(self.overseas.liwan_non_resident)
        # Owner decision 3: a value that changes nothing needs no root authority, a declaration does.
        self.assertEqual(self.api('PATCH', f'{PARTNERS}/{self.overseas.id}', json={'non_resident': True}).status_code, 403)
        unchanged = self.api('PATCH', f'{PARTNERS}/{self.resident_foreign.id}', json={'non_resident': False, 'name': 'London Office'})
        self.assertEqual(unchanged.status_code, 200, unchanged.text)
        self.assertRefused(self.api('PATCH', f'{PARTNERS}/{self.resident_foreign.id}', json={'non_resident': True}), 403, 'forbidden')
        created = self.api('POST', PARTNERS, json={'name': 'Branch vendor', 'vendor': True, 'non_resident': False})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertFalse(created.json()['non_resident'])
        self.assertRefused(self.api('POST', PARTNERS, json={'name': 'Declared vendor', 'vendor': True, 'non_resident': True}), 403, 'forbidden')
        self.assertFalse(self.env['res.partner'].search([('name', '=', 'Declared vendor')]))
        self.authenticate('wht_branch_root', PASSWORD)
        result = self.api('PATCH', f'{PARTNERS}/{self.overseas.id}', json={'non_resident': False})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(self.overseas.liwan_non_resident)

    def test_branch_payment_and_bank_readers_read_the_roots_withholding_taxes(self):
        branch = self.env['res.company'].create(company_values(
            'Withholding reader branch', parent_id=self.company.id, country_id=self.env.ref('base.sa').id,
            currency_id=self.env.ref('base.SAR').id,
        ))
        for key, permission, reads in (
            ('wht_branch_payments', 'finance.payments.read', True), ('wht_branch_bank', 'finance.bank.read', True),
            ('wht_branch_journals', 'finance.journals.read', False),
        ):
            with self.subTest(permission=permission):
                user = new_test_user(
                    self.env, login=key, password=PASSWORD, groups='liwan_core.group_employee',
                    company_id=branch.id, company_ids=[Command.set(branch.ids)],
                )
                role = self.env['liwan.access.role'].with_company(branch)._liwan_access_create({
                    'key': key, 'name_ar': key,
                    'permission_ids': [Command.set(self.env['liwan.access.permission'].search([('key', '=', permission)]).ids)],
                })
                self.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': branch.id}])
                self.env.invalidate_all()
                visible = self.env['account.tax'].with_user(user).with_company(branch).search([('id', '=', self.rent_d.id)])
                self.assertEqual(bool(visible), reads)
