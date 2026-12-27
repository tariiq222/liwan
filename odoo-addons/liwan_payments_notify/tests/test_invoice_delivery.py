# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What the mail of an invoice is checked for when it leaves: its address, its document, and a server that does not answer."""
from datetime import timedelta
from unittest.mock import MagicMock, patch

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api, fields
from odoo.tests import RecordCapturer, tagged
from odoo.tools import mute_logger

from .test_invoice_mail import SENDER, InvoiceMailCase
from .test_mail_to_customer import FAILED
from odoo.addons.liwan_payments.tests.test_saved_cards import CommittedChargeCase
from odoo.addons.liwan_payments_notify.models.invoice_mail import MAIL_KIND

ADDRESS = 'payer@example.test'
NEW_ADDRESS = 'corrected@example.test'
LOGGER = 'odoo.addons.liwan_payments_notify.models.mail_mail'


@tagged('post_install', '-at_install', 'liwan')
class TestInvoiceDelivery(InvoiceMailCase):

    def setUp(self):
        super().setUp()
        self.delivered = []

        def transport(_server, message, **_kwargs):
            self.delivered.extend(message.get_all('To', []))
            return '<invoice@liwanos.example>'
        server = type(self.env['ir.mail_server'])
        self.patch(server, '_connect__', lambda *_args, **_kwargs: MagicMock())
        self.patch(server, 'send_email', transport)

    def deliver(self, mails):
        """The addresses one run of the real delivery path gives to the transport."""
        self.delivered.clear()
        with patch.object(type(self.env['ir.mail_server']), '_disable_send', return_value=False):
            mails.send()
        return self.delivered

    def queued(self, invoice, resend=False):
        """The new mail of ``invoice``, still waiting."""
        before = self.mails(invoice)
        self.assertEqual(invoice._liwan_mail_to_customer(resend=resend)[invoice.id].code, 'queued')
        mail = self.mails(invoice) - before
        self.assertEqual((len(mail), mail.state), (1, 'outgoing'))
        return mail

    def correct_unseen(self, address):
        """Correct the customer's address in a transaction that does not see the mail queued beside it."""
        with patch.object(type(self.invoice), '_liwan_redirect_customer_mail', lambda _moves: None):
            self.customer.email = address

    def test_a_busy_document_or_address_leaves_the_mail_queued_and_wakes_the_queue_within_a_minute(self):
        def changed(*_args, **_kwargs):
            raise SerializationFailure
        mail = self.queued(self.invoice)
        queue = [('cron_id', '=', self.env.ref('mail.ir_cron_mail_scheduler_action').id)]
        for records in (self.invoice, self.customer):
            for lock in (lambda rows, **_kwargs: rows.browse(), changed):
                with self.subTest(model=records._name, raises=lock is changed), \
                        patch.object(type(records), 'try_lock_for_update', lock), \
                        RecordCapturer(self.env['ir.cron.trigger'], queue) as woken:
                    asked = fields.Datetime.now()
                    self.assertEqual(self.deliver(mail), [])
                self.assertEqual((mail.state, self.invoice.is_move_sent), ('outgoing', True))
                self.assertEqual(len(woken.records), 1)
                self.assertLessEqual(abs(woken.records.call_at - asked - timedelta(minutes=1)), timedelta(seconds=10))
        self.assertEqual(self.deliver(mail), [ADDRESS])
        self.assertEqual(mail.state, 'sent')

    def test_a_resend_the_correction_missed_after_a_failed_mail_leaves_the_invoice_to_the_cron(self):
        invoice = self.paid_invoice()
        self.run_cron()
        failed = self.assert_mailed(invoice)
        failed.write(FAILED)
        resent = self.queued(invoice, resend=True)
        self.correct_unseen(NEW_ADDRESS)
        with self.woken() as woken:
            self.assertEqual(self.deliver(resent), [])
        self.assertTrue(woken.records)
        self.assertEqual((failed.state, resent.state, invoice.is_move_sent), ('exception', 'cancel', False))
        self.run_cron()
        corrected = self.mails(invoice) - failed - resent
        self.assertEqual((corrected.mapped('email_to'), invoice.is_move_sent), ([NEW_ADDRESS], True))

    def test_a_mail_cancelled_at_delivery_wakes_the_cron_that_mails_its_document(self):
        for move_type, wakes in (('out_invoice', 0), ('out_refund', 1)):
            with self.subTest(move_type=move_type):
                self.customer.email = ADDRESS
                mail = self.queued(self.customer_invoice(move_type=move_type))
                self.correct_unseen(NEW_ADDRESS)
                with self.woken() as stock, self.woken_to_finish() as finishing:
                    self.assertEqual(self.deliver(mail), [])
                self.assertEqual((mail.state, len(stock.records), len(finishing.records)), ('cancel', 1, wakes))

    def test_a_cancelled_mail_keeps_the_flag_while_another_was_sent_or_may_still_leave(self):
        retried = {'state': 'exception', 'failure_type': 'mail_smtp', 'failure_reason': 'relay down'}
        for other in ({'state': 'sent'}, retried):
            with self.subTest(other=other['state']):
                invoice = self.customer_invoice()
                self.customer.email = ADDRESS
                self.queued(invoice).write({'state': 'sent'})
                obsolete = self.queued(invoice, resend=True)
                (self.mails(invoice) - obsolete).write(other)
                self.correct_unseen(NEW_ADDRESS)
                self.assertEqual(self.deliver(obsolete), [])
                self.assertEqual((obsolete.state, invoice.is_move_sent), ('cancel', True))

    def test_letter_case_a_name_and_spaces_do_not_make_another_address(self):
        for address in ('Payer@Example.test', f' {ADDRESS} ', f'Payer <{ADDRESS}>'):
            with self.subTest(address=address):
                self.customer.email = ADDRESS
                before, after = self.customer_invoice(), self.customer_invoice()
                first = self.queued(before)
                self.customer.email = address
                before._liwan_redirect_customer_mail()
                second = self.queued(after)
                self.assertEqual((first | second).mapped('state'), ['outgoing', 'outgoing'])
                self.assertEqual(len(self.deliver(first | second)), 2)
                self.assertEqual((first | second).mapped('state'), ['sent', 'sent'])

    def test_a_mail_cancelled_at_delivery_records_and_logs_why_without_the_address(self):
        def held(_move):
            return False
        for reason in ('recipient_changed', 'document_not_ready'):
            with self.subTest(reason=reason):
                self.customer.email = ADDRESS
                invoice = self.customer_invoice()
                mail = self.queued(invoice)
                if reason == 'recipient_changed':
                    self.correct_unseen(NEW_ADDRESS)
                with self.assertLogs(LOGGER, 'INFO') as logs:
                    if reason == 'document_not_ready':
                        with patch.object(type(invoice), '_is_ready_to_be_sent', held):
                            self.deliver(mail)
                    else:
                        self.deliver(mail)
                self.assertEqual((self.delivered, mail.state, mail.failure_reason), ([], 'cancel', reason))
                [line] = [record.getMessage() for record in logs.records]
                for part in (str(mail.id), str(invoice.id), reason):
                    self.assertIn(part, line)
                self.assertNotIn('@', line)


@tagged('post_install', '-at_install', 'liwan')
class TestInvoiceDeliveryOnRealCursors(CommittedChargeCase):
    """A run of the mail cron, which commits as it goes."""

    def rows(self, env, world):
        return env['mail.mail'].search([
            ('model', '=', 'account.move'), ('res_id', '=', world.move_id), ('liwan_kind', '!=', False),
        ], order='id')

    def discard(self, world):
        with self.registry.cursor() as cursor:
            self.rows(api.Environment(cursor, SUPERUSER_ID, world.context), world).unlink()
        super().discard(world)

    def unanswered_run(self, *kinds):
        """One run of the mail cron over a mail of each of ``kinds`` while the server does not answer, killed right after it:
        the state of each mail as committed. The run tries the server once and reports every mail to the cron."""
        self.patch(type(self.env['mail.mail']), 'send_after_commit', lambda _mails: None)
        self.patch(type(self.env['liwan.mail.send']), '_liwan_sender', lambda _service: SENDER)
        attempts, reported = [], []

        def unanswered(*_args, **_kwargs):
            attempts.append(1)
            raise TimeoutError
        server = type(self.env['ir.mail_server'])
        self.patch(server, '_connect__', unanswered)
        self.patch(server, '_disable_send', lambda _server: False)
        world = self.committed_world()
        try:
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                env['res.partner'].browse(world.partner_id).email = ADDRESS
                for kind in kinds:
                    env['liwan.mail.send']._liwan_send(
                        'account.move', world.move_id, kind, recipients=[ADDRESS], subject='Invoice', body='<p>Invoice</p>',
                    )
                cursor.commit()
                self.rows(env, world).send(auto_commit=True, post_send_callback=reported.extend)
                cursor.rollback()
            with self.registry.cursor() as cursor:
                kept = self.rows(api.Environment(cursor, SUPERUSER_ID, world.context), world)
                self.assertEqual((len(attempts), set(reported)), (1, set(kept.ids)))
                self.assertEqual(kept[0].failure_type, 'mail_smtp')
                return kept.mapped('state')
        finally:
            self.discard(world)

    @mute_logger(LOGGER)
    def test_a_server_that_does_not_answer_costs_one_attempt_and_the_outcome_is_kept(self):
        self.assertEqual(self.unanswered_run(MAIL_KIND, MAIL_KIND, MAIL_KIND), ['exception', 'outgoing', 'outgoing'])

    @mute_logger(LOGGER)
    def test_no_invoice_is_tried_after_another_mail_found_no_server(self):
        self.assertEqual(self.unanswered_run('test.kind', MAIL_KIND), ['exception', 'outgoing'])
