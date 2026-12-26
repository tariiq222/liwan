# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""An address correction with an older snapshot must see mail queued beside it."""
from unittest.mock import MagicMock

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_payments.tests.test_saved_cards import CommittedChargeCase

OLD_ADDRESS = 'former@example.test'
NEW_ADDRESS = 'corrected@example.test'
MAIL_KIND = 'payments.invoice'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceInvoiceAddressRace(CommittedChargeCase):
    """Real committed rows and two real repeatable-read transactions; no SMTP or PDF engine."""

    def setUp(self):
        super().setUp()
        self.patch(type(self.env['mail.mail']), 'send_after_commit', lambda _mails: None)
        self.patch(type(self.env['liwan.mail.send']), '_liwan_sender', lambda _service: 'no-reply@liwanos.example')
        self.patch(type(self.env['ir.actions.report']), '_render_qweb_pdf', lambda *_args, **_kwargs: (b'%PDF-1.4 invoice', 'pdf'))
        self.delivered = []
        server = type(self.env['ir.mail_server'])
        self.patch(server, '_connect__', lambda *_args, **_kwargs: MagicMock())
        self.patch(server, '_disable_send', lambda *_args: False)

        def deliver(_server, message, **_kwargs):
            self.delivered.extend(message.get_all('To', []))
            return '<invoice@liwanos.example>'
        self.patch(server, 'send_email', deliver)

    def discard(self, world):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            mails = self.mails(env, world)
            mails.attachment_ids.unlink()
            mails.unlink()
        super().discard(world)

    @staticmethod
    def mails(env, world):
        return env['mail.mail'].search([
            ('model', '=', 'account.move'), ('res_id', '=', world.move_id), ('liwan_kind', '=', MAIL_KIND),
        ], order='id')

    def correct_beside_send(self, resend):
        world = self.committed_world()
        try:
            with self.registry.cursor() as sender, self.registry.cursor() as correction:
                sending = api.Environment(sender, SUPERUSER_ID, world.context)
                sending['res.partner'].browse(world.partner_id).email = OLD_ADDRESS
                sender.commit()
                move = sending['account.move'].browse(world.move_id)
                if resend:
                    self.assertEqual(move._liwan_mail_to_customer()[move.id].code, 'queued')
                    self.mails(sending, world).state = 'sent'
                    sender.commit()

                correcting = api.Environment(correction, SUPERUSER_ID, world.context)
                partner = correcting['res.partner'].browse(world.partner_id)
                self.assertEqual(partner.email, OLD_ADDRESS)  # establishes the correction's snapshot before the send
                self.assertEqual(move._liwan_mail_to_customer(resend=resend)[move.id].code, 'queued')
                sender.commit()  # the old snapshot still cannot see this delivery row
                try:
                    partner.email = NEW_ADDRESS
                    correction.commit()
                except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
                    # The request service retries a transaction whose address changed beside the send.
                    correction.rollback()
                    correcting = api.Environment(correction, SUPERUSER_ID, world.context)
                    correcting['res.partner'].browse(world.partner_id).email = NEW_ADDRESS
                    correction.commit()

                correction.rollback()
                correcting.invalidate_all()
                if resend:
                    # A missed resend is still outgoing here. The real send path must reject it before SMTP.
                    self.mails(correcting, world).filtered(lambda row: row.state == 'outgoing').send()
                    self.assertEqual(self.delivered, [])
                rows = [(mail.email_to, mail.state) for mail in self.mails(correcting, world)]
                expected = [(OLD_ADDRESS, 'sent')] if resend else []
                self.assertEqual(rows, [*expected, (OLD_ADDRESS, 'cancel')])
                corrected = correcting['account.move'].browse(world.move_id)
                self.assertEqual(corrected.is_move_sent, resend)
                self.assertEqual(corrected._liwan_mail_to_customer(resend=resend)[corrected.id].code, 'queued')
                current = self.mails(correcting, world)[-1]
                self.assertEqual(current.email_to, NEW_ADDRESS)
                current.send()
                self.assertEqual(self.delivered, [NEW_ADDRESS])
                correction.commit()
        finally:
            self.discard(world)

    @mute_logger('odoo.sql_db')
    def test_an_address_correction_with_an_older_snapshot_cancels_the_first_mail(self):
        self.correct_beside_send(resend=False)

    @mute_logger('odoo.sql_db')
    def test_an_address_correction_with_an_older_snapshot_cancels_the_resend(self):
        self.correct_beside_send(resend=True)

    @mute_logger('odoo.sql_db')
    def test_an_older_mail_worker_snapshot_cannot_deliver_a_missed_resend(self):
        world = self.committed_world()
        try:
            with self.registry.cursor() as worker, self.registry.cursor() as correction:
                sending = api.Environment(worker, SUPERUSER_ID, world.context)
                sending['res.partner'].browse(world.partner_id).email = OLD_ADDRESS
                move = sending['account.move'].browse(world.move_id)
                self.assertEqual(move._liwan_mail_to_customer()[move.id].code, 'queued')
                self.mails(sending, world).state = 'sent'
                worker.commit()
                correcting = api.Environment(correction, SUPERUSER_ID, world.context)
                self.assertEqual(correcting['res.partner'].browse(world.partner_id).email, OLD_ADDRESS)
                self.assertEqual(move._liwan_mail_to_customer(resend=True)[move.id].code, 'queued')
                worker.commit()
                waiting = self.mails(sending, world).filtered(lambda row: row.state == 'outgoing')
                self.assertEqual(waiting.email_to, OLD_ADDRESS)  # the worker's snapshot predates the correction
                correcting['res.partner'].browse(world.partner_id).email = NEW_ADDRESS
                correction.commit()
                with self.assertRaises(SerializationFailure):
                    waiting.send()
                self.assertEqual(self.delivered, [])
                worker.rollback()
                sending.invalidate_all()
                self.mails(sending, world).filtered(lambda row: row.state == 'outgoing').send()
                self.assertEqual(self.delivered, [])
                self.assertEqual(self.mails(sending, world).mapped('state'), ['sent', 'cancel'])
                worker.commit()
        finally:
            self.discard(world)

    def test_cancelling_a_stale_row_keeps_a_newer_correct_delivery(self):
        world = self.committed_world()
        try:
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                env['res.partner'].browse(world.partner_id).email = NEW_ADDRESS
                move = env['account.move'].browse(world.move_id)
                # The address changed while this older row was being prepared; a newer row is already correct.
                stale = env['liwan.mail.send']._liwan_send(
                    move._name, move.id, MAIL_KIND, recipients=[OLD_ADDRESS], subject='Invoice', body='<p>Invoice</p>',
                )
                self.assertEqual(move._liwan_mail_to_customer()[move.id].code, 'queued')
                current = self.mails(env, world)[-1]
                stale.send()
                self.assertEqual((stale.state, current.state, move.is_move_sent), ('cancel', 'outgoing', True))
                self.assertEqual(self.delivered, [])
                current.send()
                self.assertEqual(self.delivered, [NEW_ADDRESS])
                cursor.commit()
        finally:
            self.discard(world)

    def test_a_mail_without_its_document_is_cancelled_instead_of_remaining_queued(self):
        mail = self.env['liwan.mail.send']._liwan_send(
            'account.move', 0, MAIL_KIND, recipients=[OLD_ADDRESS], subject='Invoice', body='<p>Invoice</p>',
        )
        mail.send()
        self.assertEqual((mail.state, self.delivered), ('cancel', []))
