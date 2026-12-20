# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor withholding at settlement (T2): registration, staged posting, alternate routes, payment wire shape, report."""
from itertools import product

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import MANAGER_LOGIN, MANAGER_PASSWORD, company_values
from .test_finance_vendor_withholding import (
    SETTINGS,
    STATEMENT_LINES,
    VendorWithholdingCase,
)
from .write_common import INVOICES, PASSWORD, PAYMENTS
from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    rows_of,
)
from odoo.addons.liwan_finance.serializers.payment import dump_payments

REPORT = '/api/v1/finance/reports/withholding'
PREVIEW = f'{PAYMENTS}/withholding-preview'
OCTOBER = '?date_from=2026-10-01&date_to=2026-10-31'
# What a further row of the payment list costs in queries: its own records only (7 measured). Before the page read the
# withholding setup once, each row resolved the company's 16 withholding taxes and the return tags again.
PER_ROW_QUERIES = 10
NOVEMBER = '?date_from=2026-11-01&date_to=2026-11-30'
# The keys of every withholding refusal's details, on a route error as in the contract and the preview.
DETAIL_KEYS = {'invoice_ids', 'lines', 'setup', 'full_amount', 'partner_ids'}
# Dollars at 4.00 SAR when a bill is booked; at the payment the rate has risen (5.00) or fallen (3.20).
BILL_RATE = 0.25
LATER_RATES = (0.2, 0.3125)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceWithholdingSettlement(VendorWithholdingCase):

    def pay(self, bill, day='2026-10-10', **overrides):
        return self.api('POST', PAYMENTS, json=self.pay_body([bill], payment_date=day, **overrides))

    def paid(self, bill, **overrides):
        result = self.pay(bill, **overrides)
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def report_rows(self, period=OCTOBER):
        result = self.api('GET', REPORT + period)
        self.assertEqual(result.status_code, 200, result.text)
        return {row['tax']['id']: (row['base'], row['withheld']) for row in result.json()['taxes']}

    def usd(self, later=None):
        """Dollars active at ``BILL_RATE`` from 1 October, and at ``later`` from 8 October when given."""
        usd = self.env.ref('base.USD')
        usd.active = True
        rates = [('2026-10-01', BILL_RATE)] + ([('2026-10-08', later)] if later else [])
        self.env['res.currency.rate'].search([('currency_id', '=', usd.id), ('company_id', '=', self.company.id)]).unlink()
        for day, rate in rates:
            self.env['res.currency.rate'].create({'name': day, 'currency_id': usd.id, 'rate': rate, 'company_id': self.company.id})

    def rate_differences(self):
        return self.env['account.partial.reconcile'].search_count([('exchange_move_id', '!=', False)])

    def residual(self, bill):
        return self.api('GET', f"{INVOICES}/{bill['id']}").json()['amount_residual']

    # ---- acceptance: enforce refuses before money moves ----

    def test_enforce_refuses_a_service_bill_without_withholding_before_any_payment_exists(self):
        self.set_mode('enforce')
        bill = self.bill(self.service_line(self.rent_d, name='Rent'), self.service_line(name='Advisory'))
        count = self.env['account.payment'].search_count([])
        result = self.pay(bill)
        self.assertRefused(result, 422, 'withholding_required', 'invoice_ids')
        self.assertEqual(set(result.json()['details']), DETAIL_KEYS)
        self.assertEqual(result.json()['details']['invoice_ids'], [bill['id']])
        self.assertEqual(result.json()['details']['lines'], {str(bill['id']): [1]})
        self.assertEqual(self.env['account.payment'].search_count([]), count)
        self.assertEqual(self.residual(bill), 1000 + 1000)

    def test_suggest_and_off_let_an_uncovered_bill_be_paid_and_a_resident_vendor_is_never_checked(self):
        for mode in ('suggest', 'off'):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                self.paid(self.bill(self.service_line()))
        self.set_mode('enforce')
        self.paid(self.bill(self.service_line(), partner=self.resident_foreign))

    def test_mixed_goods_and_service_need_withholding_only_on_the_service(self):
        self.set_mode('enforce')
        payment = self.paid(self.bill(self.service_line(self.rent_d), self.goods_line()))
        self.assertIn(payment['state'], ('paid', 'in_process'))
        self.assertEqual([(row['kind'], row['base'], row['amount']) for row in payment['withholding_lines']], [('D', 1000, 50)])

    # ---- D: 1,000 / 50 / 950 ----

    def test_a_deducted_tax_settles_1000_pays_950_and_owes_50(self):
        self.set_mode('enforce')
        bill = self.bill(self.service_line(self.rent_d))
        self.assertEqual(bill['amount_residual'], 1000)
        payment = self.paid(bill)
        self.assertEqual((payment['amount'], payment['net_amount']), (1000, 950))
        self.assertEqual(payment['withholding_lines'], [{
            'tax': {'id': self.rent_d.id, 'name': self.rent_d.name}, 'kind': 'D', 'base': 1000, 'amount': 50,
            'currency': 'SAR', 'stage': 'posted',
        }])
        self.assertEqual(self.residual(bill), 0)
        move = self.env['account.payment'].browse(payment['id']).move_id
        payable = move.line_ids.filtered(lambda line: line.account_id.account_type == 'liability_payable')
        liability = move.line_ids.filtered(lambda line: line.tax_line_id == self.rent_d)
        outstanding = move.line_ids.filtered(lambda line: line.account_id == move.origin_payment_id.outstanding_account_id)
        self.assertEqual((payable.debit, outstanding.credit, liability.credit), (1000, 950, 50))
        self.assertAlmostEqual(sum(move.line_ids.mapped('balance')), 0)
        self.assertEqual(self.report_rows()[self.rent_d.id], (1000, 50))
        self.assertEqual(self.api('GET', f"{PAYMENTS}/{payment['id']}").json()['withholding_lines'], payment['withholding_lines'])

    def test_a_partial_deducted_payment_withholds_in_proportion(self):
        bill = self.bill(self.service_line(self.rent_d))
        payment = self.paid(bill, amount=400)
        self.assertEqual([(row['base'], row['amount']) for row in payment['withholding_lines']], [(400, 20)])
        self.assertEqual(payment['net_amount'], 380)
        self.assertEqual(self.residual(bill), 600)

    def test_valid_mixed_categories_withhold_each_tax(self):
        self.set_mode('enforce')
        bill = self.bill(self.service_line(self.rent_d), self.service_line(self.royalty_d, price=2000, name='Licence'))
        payment = self.paid(bill)
        self.assertEqual(
            sorted((row['tax']['id'], row['base'], row['amount']) for row in payment['withholding_lines']),
            sorted([(self.rent_d.id, 1000, 50), (self.royalty_d.id, 2000, 300)]),
        )
        self.assertEqual(payment['net_amount'], 3000 - 350)

    def test_a_grouped_partial_payment_of_deducted_bills_must_be_split(self):
        first = self.bill(self.service_line(self.rent_d))
        second = self.bill(self.service_line(self.rent_d))
        body = self.pay_body([first, second], amount=1500, payment_date='2026-10-10')
        result = self.api('POST', PAYMENTS, json=body)
        self.assertRefused(result, 422, 'withholding_split_required')
        split = {'invoice_ids': sorted([first['id'], second['id']]), 'lines': {}, 'setup': [], 'full_amount': 2000, 'partner_ids': []}
        self.assertEqual({key: value for key, value in result.json()['details'].items() if key != 'detail'}, split)
        self.assertEqual(self.api('POST', PREVIEW, json=body).json()['blockers'], [{'code': 'withholding_split_required', 'details': split}])
        full = self.api('POST', PAYMENTS, json=self.pay_body([first, second], payment_date='2026-10-10'))
        self.assertEqual(full.status_code, 201, full.text)
        self.assertEqual(full.json()['net_amount'], 1900)

    def test_a_grouped_payment_at_the_early_discount_is_a_partial_payment_and_is_split(self):
        """Stock books no discount write-off on a payment with withholding lines, so the discounted amount settles part."""
        term = self.env['account.payment.term'].create({
            'name': 'Two percent in ten days', 'early_discount': True, 'discount_percentage': 2, 'discount_days': 10,
            'line_ids': [Command.create({'value': 'percent', 'value_amount': 100, 'nb_days': 30})],
        })
        first = self.bill(self.service_line(self.rent_d), payment_term_id=term.id)
        second = self.bill(self.service_line(self.rent_d), payment_term_id=term.id)
        wizard = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=[first['id'], second['id']],
        ).create({'payment_date': '2026-10-10', 'journal_id': self.bank.id, 'group_payment': True})
        self.assertTrue(wizard.early_payment_discount_mode)
        self.assertLess(wizard.amount, 2000)
        result = self.api('POST', PAYMENTS, json=self.pay_body([first, second], amount=wizard.amount, payment_date='2026-10-10'))
        self.assertRefused(result, 422, 'withholding_split_required')
        self.assertEqual((self.residual(first), self.residual(second)), (1000, 1000))

    # ---- credit notes ----

    def test_a_credit_note_of_a_withheld_bill_offsets_it_and_the_rest_withholds_in_proportion(self):
        self.set_mode('enforce')
        bill = self.bill(self.service_line(self.rent_d))
        credit = self.bill(self.service_line(self.rent_d, price=400), move_type='in_refund')
        moves = self.env['account.move'].browse([bill['id'], credit['id']])
        moves.line_ids.filtered(lambda line: line.account_id.account_type == 'liability_payable').with_user(self.manager).with_company(self.company).reconcile()
        self.assertEqual(self.residual(bill), 600)
        payment = self.paid({**bill, 'amount_residual': 600})
        self.assertEqual([(row['base'], row['amount']) for row in payment['withholding_lines']], [(600, 30)])
        self.assertEqual((payment['net_amount'], self.residual(bill)), (570, 0))

    def test_a_vendor_refund_of_a_withheld_credit_note_is_registered(self):
        self.set_mode('enforce')
        credit = self.bill(self.service_line(self.rent_d, price=400), move_type='in_refund')
        result = self.pay(credit)
        self.assertEqual(result.status_code, 201, result.text)
        self.assertEqual(result.json()['payment_type'], 'inbound')
        self.assertEqual(self.residual(credit), 0)

    # ---- who may register ----

    def test_payments_manage_alone_registers_a_deducted_payment(self):
        """The smallest roles that pay bills withhold: ``finance.payments.manage`` (with the keys it requires) stages a
        draft whose withholding lines stock creates, and with ``finance.payments.post`` it pays at once."""
        keys = ['finance.payments.manage', 'finance.payments.read', 'finance.invoices.read']
        stager = self.user_with('wht_payer_only', keys)
        poster = self.user_with('wht_payer_poster', [*keys, 'finance.payments.post'])
        self.payment_mode('draft_then_post')
        staged_bill = self.bill(self.service_line(self.rent_d))
        self.authenticate(stager.login, PASSWORD)
        draft = self.paid(staged_bill)
        self.assertEqual((draft['state'], draft['net_amount']), ('draft', 950))
        self.assertEqual(len(self.env['account.payment'].browse(draft['id']).withholding_line_ids), 1)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.payment_mode('immediate')
        bill = self.bill(self.service_line(self.rent_d))
        self.authenticate(poster.login, PASSWORD)
        payment = self.paid(bill)
        self.assertEqual((payment['net_amount'], [row['stage'] for row in payment['withholding_lines']]), (950, ['posted']))
        self.assertEqual(self.residual(bill), 0)

    # ---- G: company-borne ----

    def test_a_gross_tax_pays_the_vendor_in_full_and_reports_52_63(self):
        self.set_mode('enforce')
        bill = self.bill(self.service_line(self.rent_g))
        payment = self.paid(bill)
        self.assertEqual((payment['amount'], payment['net_amount']), (1000, 1000))
        self.assertEqual([(row['kind'], row['base'], row['amount'], row['stage']) for row in payment['withholding_lines']],
                         [('G', 1000, 52.63, 'posted')])
        self.assertEqual(self.report_rows()[self.rent_g.id], (1000, 52.63))

    def test_a_gross_tax_paid_40_60_over_two_periods_counts_each_base_once(self):
        bill = self.bill(self.service_line(self.rent_g))
        self.paid(bill, amount=400)
        self.paid(bill, amount=600, day='2026-11-10')
        october, november = self.report_rows()[self.rent_g.id], self.report_rows(NOVEMBER)[self.rent_g.id]
        self.assertEqual(october, (400, 21.05))
        self.assertEqual(november, (600, 31.58))
        self.assertAlmostEqual(october[1] + november[1], 52.63)

    def test_undoing_a_partial_gross_settlement_after_its_period_locked_nets_the_next_period(self):
        bill = self.bill(self.service_line(self.rent_g))
        payment = self.env['account.payment'].browse(self.paid(bill, amount=400)['id'])
        self.company.tax_lock_date = '2026-10-31'
        payment.move_id.line_ids.filtered(lambda line: line.account_id.account_type == 'liability_payable').remove_move_reconcile()
        # The closed period keeps the 40% it reported; the reversal of the cash-basis entry lands in the next one.
        self.assertEqual(self.report_rows()[self.rent_g.id], (400, 21.05))
        self.assertEqual(self.report_rows(NOVEMBER)[self.rent_g.id], (-400, -21.05))

    def test_vat_and_withholding_on_the_same_line_keep_both_reports(self):
        bill = self.bill(self.service_line(self.rent_d))
        move = self.env['account.move'].browse(bill['id'])
        self.assertTrue(move.line_ids.filtered(lambda line: line.tax_line_id == self.rcp))
        self.paid(bill)
        vat = self.api('GET', f'/api/v1/finance/reports/vat-return{OCTOBER}')
        self.assertEqual(vat.status_code, 200, vat.text)
        self.assertEqual(self.report_rows()[self.rent_d.id], (1000, 50))

    # ---- foreign currency ----

    def test_a_foreign_currency_bill_withholds_in_its_currency(self):
        usd = self.env.ref('base.USD')
        usd.active = True
        self.env['res.currency.rate'].create({'name': '2026-10-01', 'currency_id': usd.id, 'rate': 0.25, 'company_id': self.company.id})
        bill = self.bill(self.service_line(self.rent_d, price=400), currency='USD')
        payment = self.paid(bill)
        self.assertEqual((payment['currency'], payment['amount'], payment['net_amount']), ('USD', 400, 380))
        self.assertEqual([(row['base'], row['amount'], row['currency']) for row in payment['withholding_lines']], [(400, 20, 'USD')])
        self.assertEqual(self.report_rows()[self.rent_d.id], (1600, 80))

    def test_enforce_settles_a_foreign_currency_bill_whichever_way_the_rate_moved_and_after_undo_and_redo(self):
        self.set_mode('enforce')
        for later in LATER_RATES:
            with self.subTest(later=later):
                self.usd(later)
                bill = self.bill(self.service_line(self.rent_d, price=400), currency='USD')
                differences = self.rate_differences()
                payment = self.paid(bill)
                self.assertEqual((payment['amount'], payment['net_amount']), (400, 380))
                self.assertEqual(self.residual(bill), 0)
                self.assertGreater(self.rate_differences(), differences)
                record = self.env['account.payment'].browse(payment['id'])
                payable = (record.move_id | self.env['account.move'].browse(bill['id'])).line_ids.filtered(
                    lambda line: line.account_id.account_type == 'liability_payable',
                ).with_user(self.manager).with_company(self.company)
                payable.remove_move_reconcile()
                self.assertEqual(self.residual(bill), 400)
                payable.reconcile()
                self.assertEqual(self.residual(bill), 0)

    def test_undoing_a_dollar_bank_match_reverses_its_rate_difference_under_enforce_whichever_way_the_rate_moved(self):
        """Matching a dollar statement line with the outstanding item of a payment to a non-resident at another rate books
        a rate difference on the outstanding account. Undoing the match, or cancelling the payment, reverses it (stock
        ``account.partial.reconcile.unlink``): that reversal is the rate difference's, not money paid by hand."""
        self.set_mode('enforce')
        usd = self.env.ref('base.USD')
        journal = self.env['account.journal'].create({
            'name': 'Dollar bank', 'code': 'USDB', 'type': 'bank', 'currency_id': usd.id, 'company_id': self.company.id,
        })
        journal.outbound_payment_method_line_ids.payment_account_id = self.bank.outbound_payment_method_line_ids[:1].payment_account_id
        undo = {
            'unreconcile': lambda line, payment: f'{STATEMENT_LINES}/{line.id}/unreconcile',
            'cancel': lambda line, payment: f'{PAYMENTS}/{payment.id}/cancel',
        }
        for (way, path), later in product(undo.items(), LATER_RATES):
            with self.subTest(way=way, later=later):
                self.usd()
                self.env['res.currency.rate'].create({'name': '2026-10-15', 'currency_id': usd.id, 'rate': later, 'company_id': self.company.id})
                bill = self.bill(self.service_line(self.rent_d, price=400), currency='USD')
                payment = self.env['account.payment'].browse(self.paid(bill, journal_id=journal.id)['id'])
                outstanding = payment.move_id.line_ids.filtered(lambda line: line.account_id == payment.outstanding_account_id)
                line = self.env['account.bank.statement.line'].create({
                    'journal_id': journal.id, 'date': '2026-10-20', 'payment_ref': 'Overseas rent', 'amount': -380,
                    'partner_id': self.overseas.id,
                })
                matched = self.api('POST', f'{STATEMENT_LINES}/{line.id}/reconcile', json={'move_line_ids': outstanding.ids})
                self.assertEqual(matched.status_code, 200, matched.text)
                exchange = (outstanding.matched_debit_ids | outstanding.matched_credit_ids).exchange_move_id
                self.assertEqual(exchange.state, 'posted')
                undone = self.api('POST', path(line, payment))
                self.assertEqual(undone.status_code, 200, undone.text)
                self.assertEqual(exchange.reversal_move_ids.state, 'posted')
                self.assertFalse(outstanding.reconciled)

    def test_undoing_a_gross_dollar_settlement_reverses_its_rate_difference_and_cash_basis_when_entries_need_another_poster(self):
        """The reversals stock books when a reconciliation is undone are system entries: the entry policy (another user
        must post) does not hold them, as it does not hold the entries they reverse."""
        self.usd(LATER_RATES[0])
        bill = self.bill(self.service_line(self.rent_g, price=400), currency='USD')
        payment = self.env['account.payment'].browse(self.paid(bill)['id'])
        payable = (payment.move_id | self.env['account.move'].browse(bill['id'])).line_ids.filtered(
            lambda line: line.account_id.account_type == 'liability_payable',
        )
        exchange = (payable.matched_debit_ids | payable.matched_credit_ids).exchange_move_id
        cash_basis = self.env['account.move'].search([('tax_cash_basis_origin_move_id', '=', bill['id'])])
        self.assertTrue(exchange and cash_basis)
        revision = self.api('GET', SETTINGS).json()['revision']
        result = self.api('PATCH', SETTINGS, json={
            'revision': revision, 'modules': {'approvals': True}, 'policy': {'entry': {'segregation': 'creator_cannot_post'}},
        })
        self.assertEqual(result.status_code, 200, result.text)
        payable.with_user(self.manager).with_company(self.company).remove_move_reconcile()
        reversals = (exchange | cash_basis).reversal_move_ids
        self.assertEqual(len(reversals), len(exchange | cash_basis))
        self.assertEqual(set(reversals.mapped('state')), {'posted'})

    def test_enforce_settles_a_foreign_currency_bill_in_two_payments_at_two_rates(self):
        self.set_mode('enforce')
        self.usd(LATER_RATES[0])
        self.env['res.currency.rate'].create({
            'name': '2026-10-15', 'currency_id': self.env.ref('base.USD').id, 'rate': LATER_RATES[1], 'company_id': self.company.id,
        })
        bill = self.bill(self.service_line(self.rent_d, price=400), currency='USD')
        first = self.paid(bill, amount=160)
        self.assertEqual((first['amount'], first['net_amount']), (160, 152))
        self.assertEqual(self.residual(bill), 240)
        second = self.paid(bill, day='2026-10-20', amount=240)
        self.assertEqual((second['amount'], second['net_amount']), (240, 228))
        self.assertEqual(self.residual(bill), 0)

    # ---- staged posting ----

    def test_a_staged_payment_carries_its_withholding_to_the_posting(self):
        self.set_mode('enforce')
        self.payment_mode('draft_then_post')
        bill = self.bill(self.service_line(self.rent_d))
        draft = self.paid(bill)
        self.assertEqual((draft['state'], draft['net_amount']), ('draft', 950))
        self.assertEqual([(row['kind'], row['amount'], row['stage']) for row in draft['withholding_lines']], [('D', 50, 'estimated')])
        posted = self.api('POST', f"{PAYMENTS}/{draft['id']}/post")
        self.assertEqual(posted.status_code, 200, posted.text)
        self.assertEqual([(row['amount'], row['stage']) for row in posted.json()['withholding_lines']], [(50, 'posted')])
        payment = self.env['account.payment'].browse(draft['id'])
        self.assertEqual(len(payment.withholding_line_ids), 1)
        self.assertEqual(self.residual(bill), 0)
        self.assertEqual(self.report_rows()[self.rent_d.id], (1000, 50))

    def test_a_staged_gross_payment_shows_its_estimate(self):
        self.payment_mode('draft_then_post')
        draft = self.paid(self.bill(self.service_line(self.rent_g)))
        self.assertEqual([(row['kind'], row['amount'], row['stage']) for row in draft['withholding_lines']],
                         [('G', 52.63, 'estimated')])
        self.assertEqual(draft['net_amount'], 1000)

    def test_switching_to_enforce_rechecks_a_staged_payment_at_post(self):
        self.payment_mode('draft_then_post')
        bill = self.bill(self.service_line())
        draft = self.paid(bill)
        self.set_mode('enforce')
        detail = self.api('GET', f"{PAYMENTS}/{draft['id']}").json()
        self.assertIn({'action': 'post', 'reason': 'withholding_required'}, detail['blocked_actions'])
        result = self.api('POST', f"{PAYMENTS}/{draft['id']}/post")
        self.assertRefused(result, 422, 'withholding_required')
        payment = self.env['account.payment'].browse(draft['id'])
        self.assertEqual((payment.state, bool(payment.move_id)), ('draft', False))
        self.assertEqual(self.residual(bill), 1000)

    # ---- advances, allocation, cancellation ----

    def test_an_advance_to_a_non_resident_vendor_is_refused_under_enforce_only(self):
        body = {'payment_type': 'outbound', 'partner_id': self.overseas.id, 'amount': 100,
                'payment_date': '2026-10-10', 'journal_id': self.bank.id}
        self.set_mode('enforce')
        self.assertRefused(self.api('POST', f'{PAYMENTS}/standalone', json=body), 422, 'withholding_bill_first', 'partner_id')
        resident = self.api('POST', f'{PAYMENTS}/standalone', json={**body, 'partner_id': self.resident_foreign.id})
        self.assertEqual(resident.status_code, 201, resident.text)
        self.set_mode('suggest')
        self.assertEqual(self.api('POST', f'{PAYMENTS}/standalone', json=body).status_code, 201)

    def test_an_old_advance_cannot_settle_an_uncovered_or_a_deducted_bill_under_enforce(self):
        advance = self.api('POST', f'{PAYMENTS}/standalone', json={
            'payment_type': 'outbound', 'partner_id': self.overseas.id, 'amount': 1000,
            'payment_date': '2026-10-10', 'journal_id': self.bank.id,
        }).json()
        uncovered = self.bill(self.service_line())
        deducted = self.bill(self.service_line(self.rent_d))
        gross = self.bill(self.service_line(self.rent_g))
        self.set_mode('enforce')
        allocate = f"{PAYMENTS}/{advance['id']}/allocate"
        self.assertRefused(self.api('POST', allocate, json={'invoice_ids': [uncovered['id']]}), 422, 'withholding_required')
        self.assertRefused(self.api('POST', allocate, json={'invoice_ids': [deducted['id']]}), 422, 'withholding_registration_required')
        self.assertEqual(self.residual(deducted), 1000)
        result = self.api('POST', allocate, json={'invoice_ids': [gross['id']]})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.residual(gross), 0)

    def test_a_withholding_payment_is_cancelled_never_unallocated_or_reused(self):
        bill = self.bill(self.service_line(self.rent_d))
        payment = self.paid(bill)
        path = f"{PAYMENTS}/{payment['id']}"
        self.assertIn({'action': 'unallocate', 'reason': 'withholding_payment_reallocation'}, payment['blocked_actions'])
        self.assertIn('cancel', payment['allowed_actions'])
        refused = self.api('POST', f'{path}/unallocate')
        self.assertRefused(refused, 422, 'withholding_payment_reallocation', 'payment_ids')
        self.assertIn('cancel it', refused.json()['message'])
        self.assertEqual(set(refused.json()['details']), DETAIL_KEYS)
        self.assertEqual(self.residual(bill), 0)
        other = self.bill(self.service_line(self.rent_d))
        self.assertRefused(self.api('POST', f'{path}/allocate', json={'invoice_ids': [other['id']]}), 422, 'withholding_payment_reallocation')
        self.assertEqual(self.api('POST', f'{path}/cancel').status_code, 200)
        self.assertEqual(self.residual(bill), 1000)

    def test_cancelling_a_deducted_payment_nets_the_report_and_reverses_its_rows(self):
        payment = self.paid(self.bill(self.service_line(self.rent_d)))
        cancelled = self.api('POST', f"{PAYMENTS}/{payment['id']}/cancel")
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual([row['stage'] for row in cancelled.json()['withholding_lines']], ['reversed'])
        self.assertEqual(cancelled.json()['net_amount'], 1000)
        self.assertNotIn(self.rent_d.id, self.report_rows())

    def test_a_direct_reconciliation_cannot_bypass_the_withholding(self):
        self.set_mode('enforce')
        bill = self.env['account.move'].browse(self.bill(self.service_line(self.rent_d))['id'])
        payment = self.env['account.payment'].with_company(self.company).create({
            'payment_type': 'outbound', 'partner_type': 'supplier', 'partner_id': self.resident_foreign.id,
            'amount': 1000, 'date': '2026-10-10', 'journal_id': self.bank.id,
        })
        payment.action_post()
        payable = (bill | payment.move_id).line_ids.filtered(lambda line: line.account_id.account_type == 'liability_payable')
        with self.assertRaises(UserError) as caught:
            payable.reconcile()
        self.assertEqual(caught.exception.code, 'withholding_registration_required')

    # ---- setup ----

    def test_an_archived_deducted_tax_or_missing_cash_basis_refuses_with_setup_missing(self):
        bill = self.bill(self.service_line(self.royalty_d))
        self.royalty_d.active = False
        result = self.pay(bill)
        self.assertRefused(result, 422, 'withholding_setup_missing')
        setup = {'invoice_ids': [bill['id']], 'lines': {}, 'setup': ['tax_active'], 'full_amount': None, 'partner_ids': []}
        self.assertEqual({key: value for key, value in result.json()['details'].items() if key != 'detail'}, setup)
        blockers = self.api('POST', PREVIEW, json=self.pay_body([bill], payment_date='2026-10-10')).json()['blockers']
        self.assertEqual(blockers, [{'code': 'withholding_setup_missing', 'details': setup}])
        self.managerial_d.active = True
        unnumbered = self.bill(self.service_line(self.managerial_d))
        # The chart load numbered it; a sequence removed later is refused as missing setup, the safety net.
        self.assertTrue(self.managerial_d.withholding_sequence_id)
        self.managerial_d.withholding_sequence_id = False
        result = self.pay(unnumbered)
        self.assertRefused(result, 422, 'withholding_setup_missing')
        self.assertEqual(result.json()['details']['setup'], ['withholding_sequence_id'])
        gross = self.bill(self.service_line(self.rent_g))
        self.company.tax_cash_basis_journal_id = False
        result = self.pay(gross)
        self.assertRefused(result, 422, 'withholding_setup_missing')
        self.assertIn('tax_cash_basis_journal_id', result.json()['details']['setup'])

    # ---- preview ----

    def test_the_preview_shows_gross_net_and_blockers_and_persists_nothing(self):
        self.set_mode('enforce')
        bill = self.bill(self.service_line(self.rent_d), self.service_line(self.rent_g, name='Storage'))
        count = self.env['account.payment'].search_count([])
        result = self.api('POST', PREVIEW, json=self.pay_body([bill], payment_date='2026-10-10'))
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual((body['amount'], body['net_amount'], body['currency'], body['blockers']), (2000, 1950, 'SAR', []))
        self.assertEqual(sorted((row['kind'], row['amount'], row['stage']) for row in body['withholding_lines']),
                         [('D', 50, 'estimated'), ('G', 52.63, 'estimated')])
        self.assertEqual(self.env['account.payment'].search_count([]), count)
        uncovered = self.bill(self.service_line())
        blocked = self.api('POST', PREVIEW, json=self.pay_body([uncovered], payment_date='2026-10-10')).json()
        self.assertEqual(blocked['blockers'], [{'code': 'withholding_required', 'details': {
            'invoice_ids': [uncovered['id']], 'lines': {str(uncovered['id']): [0]}, 'setup': [], 'full_amount': None, 'partner_ids': [],
        }}])

    def test_the_preview_is_scoped_and_needs_payments_manage(self):
        other = self.api('POST', PREVIEW, json={
            'invoice_ids': [self.other_invoice.id], 'amount': 10, 'payment_date': '2026-10-10', 'journal_id': self.bank.id,
        })
        self.assertIn(other.status_code, (404, 422), other.text)
        self.assertRefused(self.api('POST', PREVIEW, json={'invoice_ids': [1], 'withholding_lines': []}), 422, 'invalid')
        reader = self.user_with('wht_payment_reader', ['finance.payments.read', 'finance.invoices.read'])
        self.authenticate(reader.login, PASSWORD)
        bill_id = self.invoice.id
        result = self.api('POST', PREVIEW, json={'invoice_ids': [bill_id], 'amount': 10, 'payment_date': '2026-10-10', 'journal_id': self.bank.id})
        self.assertEqual(result.status_code, 403, result.text)

    # ---- ORM guards ----

    def test_withholding_lines_are_written_only_by_registration(self):
        bill = self.bill(self.service_line(self.rent_d))
        payment = self.env['account.payment'].browse(self.paid(bill)['id'])
        user_env = self.env(user=self.manager)
        with self.assertRaises(AccessError):
            user_env['account.payment'].with_company(self.company).create({
                'payment_type': 'outbound', 'partner_type': 'supplier', 'partner_id': self.overseas.id, 'amount': 10,
                'date': '2026-10-10', 'journal_id': self.bank.id,
                'withholding_line_ids': [Command.create({'tax_id': self.rent_d.id, 'name': 'X', 'base_amount': 10})],
            })
        line = payment.withholding_line_ids.with_env(user_env)
        with self.assertRaises(AccessError):
            line.write({'base_amount': 1})
        with self.assertRaises(AccessError):
            line.unlink()

    # ---- tenant export ----

    def test_the_tenant_export_carries_the_payment_withholding_of_every_company(self):
        root_line = self.env['account.payment'].browse(self.paid(self.bill(self.service_line(self.rent_d)))['id']).withholding_line_ids
        branch = self.env['res.company'].create(company_values(
            'Withholding export branch', parent_id=self.company.id, country_id=self.env.ref('base.sa').id,
            currency_id=self.env.ref('base.SAR').id,
        ))
        branch_payment = self.env['account.payment'].with_company(branch).create({
            'payment_type': 'outbound', 'partner_type': 'supplier', 'partner_id': self.overseas.id, 'amount': 100,
            'date': '2026-10-10', 'journal_id': self._journal(branch, 'bank').id,
        })
        branch_line = self.env['account.payment.withholding.line'].create({
            'payment_id': branch_payment.id, 'tax_id': self.rent_d.id, 'name': 'Branch withholding', 'base_amount': 100,
            'account_id': self.company.withholding_tax_base_account_id.id,
        })
        dataset = assert_contribution(self, ('finance_payment_withholding',))['finance_payment_withholding']
        rows = rows_of(dataset)
        self.assertFalse(dataset.get('filter'))
        self.assertEqual(len(rows), self.env['account.payment.withholding.line'].search_count([]))
        exported = dict(zip(column(dataset, rows, 'id'), column(dataset, rows, 'company_id')))
        self.assertEqual((exported[root_line.id], exported[branch_line.id]), (self.company.id, branch.id))
        for name in ('payment_id', 'tax_id', 'base_amount', 'amount', 'account_id'):
            self.assertIn(name, dataset['header'])

    # ---- list query load ----

    def test_a_payment_list_reads_the_withholding_setup_once_per_page(self):
        payments = self.env['account.payment']
        for _index in range(5):
            payments |= self.env['account.payment'].browse(self.paid(self.bill(self.service_line(self.rent_g)))['id'])
        manager = payments.with_user(self.manager).with_company(self.company)

        def queries(page):
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            rows = dump_payments(page)
            self.assertTrue(all(row['withholding_lines'] for row in rows))
            return self.env.cr.sql_log_count - before

        queries(manager)  # the registry caches (settings, accounts) are warm for both counts
        one, five = queries(manager[:1]), queries(manager)
        # Each further row costs its own records only, never the company's withholding options (16 lookups) again.
        self.assertLessEqual((five - one) / 4, PER_ROW_QUERIES, (one, five))
