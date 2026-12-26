# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The mail of an online payment's invoice waits for ZATCA: ``liwan_payments_notify`` sends it, installed with this addon."""
import io
from unittest.mock import patch

from odoo import Command
from odoo.tests import tagged
from odoo.tools import file_open
from odoo.tools.pdf import OdooPdfFileReader

from .zatca_common import ERROR, LiwanZatcaCase, answer, results

MAIL_KIND = 'payments.invoice'


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaInvoiceMail(LiwanZatcaCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].set_param('mail.default.from', 'no-reply@liwanos.example')
        cls.b2b_buyer.email = 'buyer@example.test'

    def paid_online(self, move):
        """The gateway transaction that paid ``move`` for a confirmed order; its context asks for the real PDF pipeline, which tests skip."""
        provider = self.env['payment.provider'].search([('code', '=', 'paymob')], limit=1).copy({'company_id': self.company.id})
        order = self.env['sale.order'].with_company(self.company).create({
            'company_id': self.company.id, 'partner_id': move.partner_id.id, 'state': 'sale',
        })
        return self.env['payment.transaction'].with_context(force_report_rendering=True).create({
            'provider_id': provider.id, 'payment_method_id': self.env.ref('payment.payment_method_card').id,
            'reference': 'ZATCA-MAIL-1', 'amount': move.amount_total, 'currency_id': move.currency_id.id,
            'partner_id': move.partner_id.id, 'invoice_ids': [Command.set(move.ids)], 'sale_order_ids': [Command.set(order.ids)],
        })

    def send(self, transaction):
        """One run of the mail; only the wkhtmltopdf process is replaced, by a PDF of one page."""
        with file_open('base/tests/minimal.pdf', 'rb') as page:
            content = page.read()
        reports = type(self.env['ir.actions.report'])
        with patch.object(reports, 'get_wkhtmltopdf_state', lambda _reports: 'ok'), \
                patch.object(reports, '_run_wkhtmltopdf', lambda *_args, **_kwargs: content):
            transaction._send_invoice()

    def mails(self, move):
        return self.env['mail.mail'].search([
            ('model', '=', 'account.move'), ('res_id', '=', move.id), ('liwan_kind', '=', MAIL_KIND),
        ])

    def test_a_standard_invoice_is_mailed_with_its_xml_only_once_zatca_accepted_it(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        move = self.env['account.move'].browse(invoice['id'])
        transaction = self.paid_online(move)
        document = move.edi_document_ids
        self.assertEqual(document.state, 'to_send')
        self.send(transaction)
        self.assertEqual((self.mails(move).ids, move.is_move_sent), ([], False))

        self.zatca.answers['invoices/clearance/single'] = answer(400, {
            'validationResults': results('ERROR', errors=[ERROR]), 'clearanceStatus': 'NOT_CLEARED',
        })
        self.assertRefused(self.submit(invoice), 422, 'zatca_rejected')
        self.assertEqual((document.state, document.blocking_level), ('to_send', 'error'))
        self.send(transaction)
        self.assertEqual((self.mails(move).ids, move.is_move_sent), ([], False))

        del self.zatca.answers['invoices/clearance/single']
        self.elapse_retry_spacing(invoice)
        accepted = self.submit(invoice, 'retry')
        self.assertEqual((accepted.status_code, accepted.json()['state']), (200, 'accepted'), accepted.text)
        self.send(transaction)
        self.send(transaction)
        mail = self.mails(move)
        self.assertEqual((len(mail), mail.email_to, move.is_move_sent), (1, 'buyer@example.test', True))
        self.assertEqual(len(mail.attachment_ids), 1)
        embedded = dict(OdooPdfFileReader(io.BytesIO(mail.attachment_ids.raw), strict=False).getAttachments())
        self.assertEqual(list(embedded), [document.sudo().attachment_id.name])
        self.assertEqual(embedded[document.sudo().attachment_id.name], document.sudo().attachment_id.raw)
        self.assertNotIn('factur-x.xml', embedded)
