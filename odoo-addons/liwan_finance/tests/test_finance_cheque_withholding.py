# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Cheques (C1) meet vendor withholding (T2): advances, registration against bills, the net amount, bounce and cancel."""
from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY, ChequeCase
from .test_finance_vendor_withholding import VendorWithholdingCase
from .write_common import INVOICES, PAYMENTS
from odoo.addons.liwan_finance.models.credit_limit import open_cheque_exposure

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
