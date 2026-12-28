# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The mail of an online payment's invoice waits for ZATCA: ``liwan_payments_notify`` sends it, installed with this addon."""
import io
from datetime import timedelta
from unittest.mock import MagicMock, patch

from odoo import Command, fields
from odoo.tests import RecordCapturer, tagged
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

    def send(self, transaction, method='_send_invoice'):
        """One run of the mail, or of stock's cron; only the wkhtmltopdf process is replaced, by a PDF of one page."""
        with file_open('base/tests/minimal.pdf', 'rb') as page:
            content = page.read()
        reports = type(self.env['ir.actions.report'])
        with patch.object(reports, 'get_wkhtmltopdf_state', lambda _reports: 'ok'), \
                patch.object(reports, '_run_wkhtmltopdf', lambda *_args, **_kwargs: content):
            getattr(transaction, method)()

    def mails(self, move):
        return self.env['mail.mail'].search([
            ('model', '=', 'account.move'), ('res_id', '=', move.id), ('liwan_kind', '=', MAIL_KIND),
        ])

    def deliver(self, mail):
        """Run the actual delivery path, intercepting only the SMTP connection and transport."""
        delivered = []

        def transport(_server, message, **_kwargs):
            delivered.extend(message.get_all('To', []))
            return '<deferred-invoice@example.test>'
        server = type(self.env['ir.mail_server'])
        with patch.object(server, '_connect__', return_value=MagicMock()), \
                patch.object(server, '_disable_send', return_value=False), \
                patch.object(server, 'send_email', transport):
            mail.send()
        return delivered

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

    def accepted_invoice(self):
        """An invoice paid online that the sandbox accepted, not mailed yet, with its transaction."""
        invoice = self.sale_invoice()
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        move = self.env['account.move'].browse(invoice['id'])
        transaction = self.paid_online(move)
        # What stock's cron looks for: a recent payment that was post-processed.
        self.env['ir.config_parameter'].set_param('sale.automatic_invoice', 'True')
        transaction.write({'state': 'done', 'is_post_processed': True, 'last_state_change': fields.Datetime.now()})
        return move, transaction

    def test_a_test_document_is_never_mailed_after_the_switch_to_production(self):
        self.onboarded_journal()
        move, transaction = self.accepted_invoice()
        self.force_api_mode('prod')
        for resend in (False, True):
            self.assertEqual(move._liwan_mail_to_customer(resend=resend), {move.id: ('not_ready', None)})
        self.send(transaction)
        self.send(transaction, '_cron_send_invoice')
        self.assertEqual((self.mails(move).ids, move.is_move_sent), ([], False))
        # The same pass mails it in the environment that accepted it.
        self.force_api_mode('sandbox')
        self.send(transaction, '_cron_send_invoice')
        self.assertEqual((len(self.mails(move)), move.is_move_sent), (1, True))

    def credited_invoice(self):
        """The posted credit note of an invoice that was mailed, still to be sent to ZATCA, with the transaction that paid the invoice."""
        self.onboarded_journal()
        move, transaction = self.accepted_invoice()
        move.is_move_sent = True
        with self.zatca.patched():
            note = move._reverse_moves([move._liwan_reversal_values()])
            note.action_post()
        return note, transaction

    def assert_note_mailed_only_in_its_environment(self, note):
        """The hourly run mails ``note`` once, after ZATCA accepted it and in that environment; the mail does not leave in another."""
        service = self.env['liwan.payments.service'].with_context(force_report_rendering=True)
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda _cron, *_args, **_kwargs: float('inf'))
        self.send(service, '_liwan_cron_finish_due_invoices')
        self.assertEqual((self.mails(note).ids, note.is_move_sent), ([], False))
        self.assertEqual(self.submit({'id': note.id}).json()['state'], 'accepted')
        self.force_api_mode('prod')
        self.send(service, '_liwan_cron_finish_due_invoices')
        self.assertEqual((self.mails(note).ids, note.is_move_sent), ([], False))
        self.force_api_mode('sandbox')
        for _run in range(2):
            self.send(service, '_liwan_cron_finish_due_invoices')
            self.assertEqual((len(self.mails(note)), note.is_move_sent), (1, True))
        mail = self.mails(note)
        self.force_api_mode('prod')
        self.assertEqual(self.deliver(mail), [])
        self.assertEqual((mail.state, note.is_move_sent), ('cancel', False))
        self.send(service, '_liwan_cron_finish_due_invoices')
        self.assertEqual(self.mails(note), mail)

    def test_the_credit_note_of_a_refund_waits_for_zatca_and_is_never_mailed_in_another_environment(self):
        note, transaction = self.credited_invoice()
        refund = transaction._create_child_transaction(note.amount_total, is_refund=True, invoice_ids=[Command.set(note.ids)])
        refund.write({'state': 'done', 'is_post_processed': True, 'last_state_change': fields.Datetime.now()})
        self.assert_note_mailed_only_in_its_environment(note)

    def test_the_credit_note_of_an_unpaid_part_waits_for_zatca_and_is_never_mailed_in_another_environment(self):
        note, _transaction = self.credited_invoice()
        note.liwan_credits_unpaid = True
        self.assert_note_mailed_only_in_its_environment(note)

    def test_a_corrected_address_gets_the_mail_that_still_waits(self):
        self.onboarded_journal()
        move, transaction = self.accepted_invoice()
        self.send(transaction)
        old = self.mails(move)
        self.assertEqual((old.state, old.email_to), ('outgoing', 'buyer@example.test'))
        with RecordCapturer(self.env['ir.cron.trigger'], [('cron_id', '=', self.env.ref('sale.send_invoice_cron').id)]) as woken:
            self.b2b_buyer.email = 'corrected@example.test'
        self.assertTrue(woken.records)
        self.assertEqual((old.state, move.is_move_sent), ('cancel', False))
        self.send(transaction, '_cron_send_invoice')
        new = self.mails(move) - old
        self.assertEqual((len(new), new.state, new.email_to, move.is_move_sent), (1, 'outgoing', 'corrected@example.test', True))

    def test_a_deferred_test_invoice_cannot_leave_after_the_supported_production_switch(self):
        self.onboarded_journal()
        move, transaction = self.accepted_invoice()
        self.send(transaction)
        mail = self.mails(move)
        self.assertEqual((mail.state, move.is_move_sent), ('outgoing', True))
        mail.scheduled_date = fields.Datetime.now() + timedelta(minutes=5)
        actor = self.user_with(
            'deferred_invoice_environment',
            ['finance.invoices.read', 'finance.zatca.read', 'finance.zatca.environment'],
        )
        self.login_as(actor.login)
        changed = self.api('POST', '/api/v1/finance/zatca/mode', json={
            'mode': 'prod', 'confirmation': 'PRODUCTION', 'acknowledge_responsibility': True,
            'acknowledge_test_documents': True, 'test_documents': 1,
        })
        self.assertEqual(changed.status_code, 200, changed.text)
        self.env.invalidate_all()
        self.assertEqual(self.company.l10n_sa_api_mode, 'prod')
        self.assertFalse(move._is_ready_to_be_sent())
        self.assertEqual(self.deliver(mail), [])
        self.assertEqual((mail.state, move.is_move_sent), ('cancel', False))

    def test_an_accepted_invoice_delivers_in_its_current_environment(self):
        self.onboarded_journal()
        move, transaction = self.accepted_invoice()
        self.send(transaction)
        mail = self.mails(move)
        self.assertEqual(self.deliver(mail), ['buyer@example.test'])
        self.assertEqual((mail.state, move.is_move_sent), ('sent', True))
