# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Cheques (C1) meet vendor withholding (T2): advances, registration against bills, the net amount, bounce and cancel."""
from odoo import Command
from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY, DEPOSITS, ChequeCase
from .test_finance_vendor_withholding import VendorWithholdingCase
from .write_common import INVOICES, PAYMENTS
from odoo.addons.liwan_finance.models.credit_limit import open_cheque_exposure
from odoo.addons.liwan_finance.models.vendor_withholding import _manual_payable_entry

REPORT = '/api/v1/finance/reports/withholding?date_from=2026-10-01&date_to=2026-10-31'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceChequeWithholding(ChequeCase, VendorWithholdingCase):

    def outgoing_cheque(self, partner, **changes):
        return self.api('POST', CHEQUES, json=self.cheque_body('outbound', partner_id=partner.id, **changes))

    def bill_cheque(self, bill, **changes):
        return self.api('POST', CHEQUES, json={'invoice_ids': [bill['id']], 'amount': bill['amount_residual'],
                                               'payment_date': DAY, 'journal_id': self.bank.id, **changes})

    def residual(self, bill):
        return self.answer('GET', f"{INVOICES}/{bill['id']}")['amount_residual']

    def withheld(self):
        return {row['tax']['id']: row['withheld'] for row in self.answer('GET', REPORT)['taxes']}

    def deducted_cheque(self):
        bill = self.bill(self.service_line(self.rent_d))
        result = self.bill_cheque(bill)
        self.assertEqual(result.status_code, 201, result.text)
        return bill, result.json()

    # ---- a cheque naming no bill is an advance ----

    def test_a_standalone_outgoing_cheque_to_a_non_resident_vendor_is_refused_under_enforce(self):
        self.set_mode('enforce')
        count = self.env['account.payment'].search_count([])
        self.assertRefused(self.outgoing_cheque(self.overseas), 422, 'withholding_bill_first', 'partner_id')
        self.assertRefused(self.outgoing_cheque(self.overseas_contact), 422, 'withholding_bill_first', 'partner_id')
        self.assertEqual(self.env['account.payment'].search_count([]), count)
        self.assertEqual(self.outgoing_cheque(self.resident_foreign).status_code, 201)
        self.set_mode('suggest')
        self.assertEqual(self.outgoing_cheque(self.overseas).status_code, 201)

    def test_a_draft_cheque_made_before_enforce_is_refused_when_it_posts(self):
        self.settings.payment_posting_mode = 'draft_then_post'
        result = self.outgoing_cheque(self.overseas)
        self.assertEqual(result.status_code, 201, result.text)
        self.set_mode('enforce')
        refused = self.api('POST', f"{CHEQUES}/{result.json()['id']}/post", json={})
        self.assertRefused(refused, 422, 'withholding_bill_first', 'partner_id')
        self.assertEqual(self.env['account.payment'].browse(result.json()['id']).state, 'draft')

    # ---- a cheque registered against bills ----

    def test_a_cheque_against_an_uncovered_bill_is_refused_under_enforce_before_it_exists(self):
        self.set_mode('enforce')
        bill = self.bill(self.service_line(self.rent_d, name='Rent'), self.service_line(name='Advisory'))
        count = self.env['account.payment'].search_count([])
        result = self.bill_cheque(bill)
        self.assertRefused(result, 422, 'withholding_required', 'invoice_ids')
        self.assertEqual(result.json()['details']['lines'], {str(bill['id']): [1]})
        self.assertEqual(self.env['account.payment'].search_count([]), count)
        self.assertEqual(self.residual(bill), 2000)

    def test_a_partial_cheque_over_several_deducted_bills_must_be_split(self):
        first = self.bill(self.service_line(self.rent_d))
        second = self.bill(self.service_line(self.rent_d))
        result = self.api('POST', CHEQUES, json={'invoice_ids': [first['id'], second['id']], 'amount': 1500,
                                                 'payment_date': DAY, 'journal_id': self.bank.id})
        self.assertRefused(result, 422, 'withholding_split_required', 'invoice_ids')
        self.assertEqual(result.json()['details']['full_amount'], 2000)

    def test_a_cheque_against_a_covered_bill_carries_its_withholding_and_is_written_for_the_net(self):
        self.set_mode('enforce')
        bill, cheque = self.deducted_cheque()
        self.assertEqual((cheque['is_cheque'], cheque['amount'], cheque['net_amount']), (True, 1000, 950))
        self.assertEqual([(row['kind'], row['base'], row['amount'], row['stage']) for row in cheque['withholding_lines']],
                         [('D', 1000, 50, 'posted')])
        self.assertEqual(self.residual(bill), 0)
        payment = self.env['account.payment'].browse(cheque['id'])
        self.assertEqual(-payment._seek_for_lines()[0].balance, 950)
        detail = self.answer('GET', f"{CHEQUES}/{cheque['id']}")
        self.assertEqual(detail['amount_in_words'], payment.currency_id.amount_to_text(950))
        self.assertEqual((detail['net_amount'], detail['withholding_lines']), (950, cheque['withholding_lines']))
        self.assertIn('950', payment._check_get_pages()[0]['amount'])
        self.assertEqual(self.withheld()[self.rent_d.id], 50)

    def test_a_staged_cheque_estimates_its_withholding_and_rechecks_it_when_it_posts(self):
        self.settings.payment_posting_mode = 'draft_then_post'
        bill = self.bill(self.service_line(self.rent_d))
        draft = self.bill_cheque(bill).json()
        self.assertEqual((draft['state'], draft['net_amount']), ('draft', 950))
        self.assertEqual([row['stage'] for row in draft['withholding_lines']], ['estimated'])
        self.assertEqual(self.residual(bill), 1000)
        posted = self.answer('POST', f"{CHEQUES}/{draft['id']}/post", {})
        self.assertEqual([row['stage'] for row in posted['withholding_lines']], ['posted'])
        self.assertEqual(self.residual(bill), 0)

    def test_the_payment_preview_answers_for_the_cheque_body_of_a_bill(self):
        bill = self.bill(self.service_line(self.rent_d))
        body = {'invoice_ids': [bill['id']], 'amount': 1000, 'payment_date': DAY, 'journal_id': self.bank.id}
        preview = self.answer('POST', f'{PAYMENTS}/withholding-preview', body)
        cheque = self.bill_cheque(bill).json()
        self.assertEqual((preview['net_amount'], cheque['net_amount']), (950, 950))
        self.assertEqual([(row['tax'], row['amount']) for row in preview['withholding_lines']],
                         [(row['tax'], row['amount']) for row in cheque['withholding_lines']])

    # ---- bounce and cancel leave nothing half settled ----

    def test_a_bounced_withholding_cheque_reverses_its_withholding_and_reopens_the_bill(self):
        self.set_mode('enforce')
        bill, cheque = self.deducted_cheque()
        bounced = self.return_cheque(cheque)
        self.assertEqual(bounced['cheque_status'], 'bounced')
        self.assertEqual([row['stage'] for row in bounced['withholding_lines']], ['reversed'])
        self.assertEqual(bounced['net_amount'], 1000)
        self.assertEqual(self.residual(bill), 1000)
        self.assertFalse(self.withheld().get(self.rent_d.id))
        again = self.bill_cheque(bill)
        self.assertEqual(again.status_code, 201, again.text)
        self.assertEqual((again.json()['net_amount'], self.residual(bill)), (950, 0))
        self.assertEqual(self.withheld()[self.rent_d.id], 50)

    def test_a_cancelled_withholding_cheque_reverses_its_withholding_and_reopens_the_bill(self):
        self.set_mode('enforce')
        bill, cheque = self.deducted_cheque()
        cancelled = self.answer('POST', f"{CHEQUES}/{cheque['id']}/cancel", {})
        self.assertEqual(cancelled['cheque_status'], 'canceled')
        self.assertEqual([row['stage'] for row in cancelled['withholding_lines']], ['reversed'])
        self.assertEqual(self.residual(bill), 1000)
        self.assertFalse(self.withheld().get(self.rent_d.id))
        self.assertRefused(self.api('POST', f"{CHEQUES}/{cheque['id']}/reset-to-draft", json={}), 422, 'payment_intent_stale')
        paid = self.api('POST', PAYMENTS, json=self.pay_body([bill], payment_date=DAY))
        self.assertEqual(paid.status_code, 201, paid.text)
        self.assertEqual(self.residual(bill), 0)

    def reversed_like(self, payment, reversal):
        """The reversal books the payment's lines again with the sign turned, in company and in foreign currency."""
        def facts(move, sign):
            return sorted((line.account_id.id, sign * line.balance, sign * line.amount_currency) for line in move.line_ids)
        self.assertEqual(facts(reversal, -1), facts(payment.move_id, 1))

    def test_a_bounced_foreign_currency_withholding_cheque_reverses_every_line_exactly(self):
        usd = self.env.ref('base.USD')
        usd.active = True
        self.env['res.currency.rate'].create([
            {'name': day, 'currency_id': usd.id, 'rate': rate, 'company_id': self.company.id}
            for day, rate in (('2026-10-01', 0.25), (DAY, 0.2), ('2026-10-23', 0.3125))
        ])
        self.set_mode('enforce')
        bill = self.bill(self.service_line(self.rent_d, price=400), currency='USD')
        cheque = self.bill_cheque(bill).json()
        self.assertEqual((cheque['currency'], cheque['amount'], cheque['net_amount']), ('USD', 400, 380))
        payment = self.env['account.payment'].browse(cheque['id'])
        bounced = self.return_cheque(cheque, '2026-10-23')
        self.assertEqual((bounced['cheque_status'], bounced['net_amount']), ('bounced', 400))
        self.assertEqual([row['stage'] for row in bounced['withholding_lines']], ['reversed'])
        reversal = payment.liwan_cheque_bounced_move_id
        self.reversed_like(payment, reversal)
        self.assertFalse((reversal.line_ids.matched_debit_ids | reversal.line_ids.matched_credit_ids).exchange_move_id)
        self.assertEqual(self.residual(bill), 400)
        self.assertFalse(self.withheld().get(self.rent_d.id))

    def test_a_bounced_withholding_cheque_paid_inside_the_early_discount_reopens_the_whole_bill(self):
        term = self.env['account.payment.term'].create({
            'name': 'Two percent in ten days', 'early_discount': True, 'discount_percentage': 2, 'discount_days': 10,
            'line_ids': [Command.create({'value': 'percent', 'value_amount': 100, 'nb_days': 30})],
        })
        self.set_mode('enforce')
        bill = self.bill(self.service_line(self.rent_d), payment_term_id=term.id)
        wizard = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=[bill['id']],
        ).create({'payment_date': '2026-10-10', 'journal_id': self.bank.id})
        self.assertTrue(wizard.early_payment_discount_mode)
        result = self.bill_cheque(bill, amount=wizard.amount, payment_date='2026-10-10')
        self.assertEqual(result.status_code, 201, result.text)
        cheque = result.json()
        payment = self.env['account.payment'].browse(cheque['id'])
        self.assertEqual(self.withheld()[self.rent_d.id], cheque['withholding_lines'][0]['amount'])
        bounced = self.return_cheque(cheque, '2026-10-12')
        self.assertEqual([row['stage'] for row in bounced['withholding_lines']], ['reversed'])
        self.reversed_like(payment, payment.liwan_cheque_bounced_move_id)
        self.assertEqual(self.residual(bill), 1000)
        self.assertFalse(self.withheld().get(self.rent_d.id))

    def test_only_the_bounce_entry_of_a_payment_is_not_an_entry_typed_by_hand(self):
        """A reversal of a payment's entry made any other way sits on the payable as an entry booked by hand."""
        def payable(move):
            return move.line_ids.filtered(lambda line: line.account_id.account_type == 'liability_payable')

        self.set_mode('enforce')
        _bill, cheque = self.deducted_cheque()
        payment = self.env['account.payment'].browse(cheque['id'])
        self.return_cheque(cheque)
        self.assertFalse(_manual_payable_entry(payable(payment.liwan_cheque_bounced_move_id)))
        plain = self.env['account.payment'].browse(self.api('POST', f'{PAYMENTS}/standalone', json={
            'payment_type': 'outbound', 'partner_id': self.resident_foreign.id, 'amount': 75,
            'payment_date': '2026-10-10', 'journal_id': self.bank.id,
        }).json()['id'])
        reversal = plain.move_id._reverse_moves([{'date': DAY}])
        self.assertEqual(reversal.reversed_entry_id.origin_payment_id, plain)
        self.assertFalse(_manual_payable_entry(payable(plain.move_id)))
        self.assertTrue(_manual_payable_entry(payable(reversal)))

    # ---- summary totals and the stub ----

    def summary(self):
        return {key: {total['currency']: total['amount'] for total in row['totals']}
                for key, row in self.answer('GET', f'{CHEQUES}/summary')['statuses'].items()}

    def test_the_summary_totals_an_issued_withholding_cheque_at_what_the_bank_pays_out(self):
        self.set_mode('enforce')
        self.assertEqual(self.outgoing_cheque(self.resident_foreign).status_code, 201)
        _bill, cheque = self.deducted_cheque()
        self.assertEqual(self.summary()['issued'], {'SAR': 1050})
        self.return_cheque(cheque)
        totals = self.summary()
        self.assertEqual((totals['issued'], totals['bounced']), ({'SAR': 100}, {'SAR': 1000}))

    def test_the_net_amounts_of_many_cheques_cost_no_query_per_cheque(self):
        cheques = self.env['account.payment']
        for _ in range(4):
            cheques |= self.env['account.payment'].browse(self.deducted_cheque()[1]['id'])

        def queries(records):
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            records.withholding_line_ids.mapped('amount')
            net = sum(cheque._liwan_net_amount() for cheque in records)
            return self.env.cr.sql_log_count - before, net

        one, four = queries(cheques[:1]), queries(cheques)
        self.assertEqual((one[0], one[1], four[1]), (four[0], 950, 3800))

    def test_the_printed_stub_names_the_withheld_tax_beside_the_gross_bills(self):
        _bill, cheque = self.deducted_cheque()
        payment = self.env['account.payment'].browse(cheque['id'])
        first = payment._check_get_pages()[0]
        self.assertIn('50', first['withheld'])
        self.assertIn('1,000', first['stub_lines'][0]['amount_paid'])
        self.assertIn('950', first['amount'])
        html = self.env['ir.actions.report'].with_context(liwan_report_lang='ar')._render_qweb_html(
            'liwan_finance.action_report_cheque_voucher', payment.ids,
        )[0].decode()
        self.assertIn('ضريبة الاستقطاع', html)
        self.assertIn('Net paid by cheque', html)
        invoice = self.invoice_without_vat(move_type='in_invoice')
        plain = self.env['account.payment'].browse(self.invoice_cheque(invoice, self.bank, cheque_number='00031')['id'])
        self.assertFalse(plain._check_get_pages()[0]['withheld'])
        rendered = self.env['ir.actions.report']._render_qweb_html('liwan_finance.action_report_cheque_voucher', plain.ids)[0].decode()
        self.assertNotIn('ضريبة الاستقطاع', rendered)

    # ---- an inbound cheque refunding a credit note ----

    def test_an_inbound_cheque_refunding_a_deducted_credit_note_is_deposited_and_cleared(self):
        self.set_mode('enforce')
        credit = self.bill(self.service_line(self.rent_d, price=400), move_type='in_refund')
        result = self.api('POST', CHEQUES, json={
            'invoice_ids': [credit['id']], 'amount': credit['amount_residual'], 'payment_date': DAY, 'journal_id': self.receiving.id,
            'cheque_number': 'RF-01', 'cheque_bank_name': 'Vendor Bank',
        })
        self.assertEqual(result.status_code, 201, result.text)
        cheque = result.json()
        self.assertEqual((cheque['payment_type'], cheque['cheque_status'], cheque['amount']), ('inbound', 'in_hand', 400))
        paid = cheque['net_amount']
        self.assertEqual(self.residual(credit), 0)
        draft = self.deposit(cheque)
        self.assertEqual(draft['total_amount'], paid)
        batch = self.answer('POST', f"{DEPOSITS}/{draft['id']}/validate", {})
        self.assertEqual((batch['state'], batch['cheques'][0]['net_amount']), ('done', paid))
        self.assertEqual(self.answer('GET', f"{CHEQUES}/{cheque['id']}")['cheque_status'], 'deposited')
        counterpart = self.env['account.check.deposit'].browse(draft['id'])._liwan_deposit_counterpart()
        matching = self.env['account.move'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': DAY, 'line_ids': [
                Command.create({'account_id': counterpart.account_id.id, 'credit': counterpart.balance, 'name': 'bank match'}),
                Command.create({'account_id': self.bank.default_account_id.id, 'debit': counterpart.balance, 'name': 'bank match'}),
            ],
        })
        matching.action_post()
        (counterpart | matching.line_ids.filtered(lambda line: line.account_id == counterpart.account_id)).reconcile()
        cleared = self.answer('GET', f"{CHEQUES}/{cheque['id']}")
        self.assertEqual((cleared['cheque_status'], cleared['net_amount']), ('cleared', paid))
        self.assertEqual(self.residual(credit), 0)

    # ---- the customer credit exposure is about customers only ----

    def test_vendor_withholding_leaves_the_customer_credit_exposure_alone(self):
        self.settings.credit_open_cheques = 'count'
        self.overseas.customer_rank = 1
        incoming = self.cheque(partner_id=self.overseas.id)
        self.assertEqual(incoming['cheque_status'], 'in_hand')
        before = open_cheque_exposure(self.overseas, self.company)
        self.assertEqual(before, 100)
        self.set_mode('enforce')
        _bill, cheque = self.deducted_cheque()
        self.assertEqual(cheque['net_amount'], 950)
        self.assertEqual(open_cheque_exposure(self.overseas, self.company), before)
        self.return_cheque(cheque)
        self.assertEqual(open_cheque_exposure(self.overseas, self.company), before)
