# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A quotation that asks for an online payment that could not be invoiced is not given to its customer."""
from odoo.tests import tagged

from .payment_common import ORDERS, SalesPaymentsCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_payments.models.order_service import InvoicingRefused

REFUSED_REASON = 'tax_setup'


class GivenQuotationCase(SalesPaymentsCase):

    def draft(self, percent=None):
        """A draft that asks for ``percent`` of its total, or for no payment."""
        values = {'require_payment': True, 'prepayment_percent': percent / 100} if percent else {}
        return self.quotation(pricelist_id=self.sar_pricelist.id, **values)

    def give(self, order, action):
        with self.pdf_engine():
            return self.api_as(self.agent, 'POST', f'{ORDERS}/{order.id}/{action}')


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentInvoicingRefused(GivenQuotationCase):

    def setUp(self):
        super().setUp()
        self.refused = True
        self.asked = []
        self.patch(self.registry['liwan.payments.service'], '_liwan_require_order_invoicing', self.require)

    def require(self, company, partner):
        self.asked.append((company, partner))
        if self.refused:
            raise InvoicingRefused(REFUSED_REASON, 'no tax invoicing')

    def test_staff_read_why_and_the_quotation_stays_a_draft(self):
        for percent in (100, 30):
            for action in ('send', 'share-link'):
                with self.subTest(percent=percent, action=action):
                    order = self.draft(percent)
                    self.asked.clear()
                    mails = self.env['mail.mail'].search_count([])
                    answer = self.give(order, action)
                    self.assertEqual((answer.status_code, answer.json()), (422, {
                        'code': 'invalid', 'message': 'no tax invoicing', 'details': {'reason': REFUSED_REASON},
                    }))
                    order.invalidate_recordset()
                    self.assertEqual((order.state, order.liwan_answer_mode, order.access_token), ('draft', False, False))
                    self.assertEqual(self.asked, [(order.company_id, order.partner_id)])
                    self.assertEqual(self.env['mail.mail'].search_count([]), mails)

    def test_a_quotation_that_asks_for_no_payment_is_given(self):
        for action in ('send', 'share-link'):
            with self.subTest(action=action):
                self.assertEqual(self.give(self.draft(), action).status_code, 200)
        self.payments(False)
        self.assertEqual(self.give(self.draft(100), 'share-link').status_code, 200, 'the tenant takes no online payment')
        self.assertFalse(self.asked)

    def test_a_sent_one_is_not_given_again_and_a_confirmed_one_is(self):
        self.refused = False
        sent, confirmed = self.payable('full'), self.payable('full')
        confirmed.action_confirm()
        self.refused = True
        for action in ('send', 'share-link'):
            with self.subTest(action=action):
                self.assertEqual(self.give(sent, action).json().get('details'), {'reason': REFUSED_REASON})
        self.assertEqual(self.give(confirmed, 'share-link').status_code, 200)

    def test_the_page_of_a_sent_one_offers_no_payment_and_never_says_why(self):
        self.refused = False
        for answer, open_state in (('accept', 'payable'), ('accept_and_sign', 'awaiting_signature')):
            with self.subTest(answer=answer):
                self.refused = False
                order = self.payable('full', answer=answer)
                self.assertEqual(self.public(order).json()['payment']['state'], open_state)
                self.refused = True
                page = self.public(order)
                self.assertEqual(page.status_code, 200, page.text)
                self.assertEqual((page.json()['payment']['state'], page.json()['payment']['pay_url']), ('unavailable', None))
                self.assertNotIn(REFUSED_REASON, page.text)
                self.assertNotIn('no tax invoicing', page.text)
                staff = self.api_as(self.agent, 'GET', f'{ORDERS}/{order.id}').json()
                self.assertEqual(staff['payment']['link'], 'unavailable')


@tagged('post_install', '-at_install', 'liwan')
class TestQuotationOfVatCompany(GivenQuotationCase):
    """The rule of ``liwan_finance`` itself, through the routes."""

    def test_a_vat_company_whose_journal_is_not_linked_gives_a_paid_quotation_once_it_is(self):
        orders = {action: self.draft(100) for action in ('send', 'share-link')}
        self.owe_zatca()
        mails = self.env['mail.mail'].search_count([])
        for finance, reason in ((True, 'zatca_not_linked'), (False, 'tax_invoicing_needs_finance')):
            set_probe_feature(self, 'finance.enabled', finance)
            for action, order in orders.items():
                with self.subTest(finance=finance, action=action):
                    answer = self.give(order, action)
                    self.assertEqual((answer.status_code, answer.json().get('details')), (422, {'reason': reason}), answer.text)
                    order.invalidate_recordset()
                    self.assertEqual(order.state, 'draft')
        self.assertEqual(self.env['mail.mail'].search_count([]), mails)
        with self.zatca_linked():
            for action, order in orders.items():
                with self.subTest(linked=action):
                    answer = self.give(order, action)
                    self.assertEqual(answer.status_code, 200, answer.text)
