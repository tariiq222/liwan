# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The hooks an application mails a customer document through, as they are without a mail service, and the PDF's file name."""
from unittest.mock import patch

from odoo.tests import tagged

from .common import LiwanPayerCase
from odoo.addons.liwan_payments.models.account_move import AccountMove, MailOutcome


@tagged('post_install', '-at_install', 'liwan')
class TestDocumentMailHooks(LiwanPayerCase):

    def test_without_a_mail_service_nothing_can_be_mailed(self):
        moves = self.invoice | self.customer_invoice(move_type='out_refund')
        for resend in (False, True):
            self.assertEqual(
                AccountMove._liwan_mail_to_customer(moves, resend=resend),
                dict.fromkeys(moves.ids, MailOutcome('unavailable', 'no_sender')),
            )
        self.assertFalse(any(moves.mapped('is_move_sent')))

    def test_without_a_mail_service_the_delivery_is_the_sent_flag(self):
        sent, other = self.invoice, self.customer_invoice()
        sent.is_move_sent = True
        unknown = {'at': None, 'to': None, 'with_document': None}
        self.assertEqual(AccountMove._liwan_mail_delivery(sent | other), {
            sent.id: {'status': 'sent', **unknown}, other.id: {'status': 'not_sent', **unknown},
        })

    def test_the_file_name_is_stock_s_only_with_a_vat_number(self):
        report = self.env.ref('account.account_invoices')
        with patch.object(type(self.invoice), '_get_invoice_report_filename', lambda *_args, **_kwargs: 'stock.pdf'):
            self.invoice.company_id.vat = '300000000000003'
            self.assertEqual(self.invoice._liwan_pdf_filename(report), 'stock.pdf')
            self.invoice.company_id.vat = False
            self.assertEqual(self.invoice._liwan_pdf_filename(report), f'{self.invoice.name.replace("/", "_")}.pdf')
