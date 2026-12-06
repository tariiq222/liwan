# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
import re
from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

_logger = logging.getLogger(__name__)

SENDER = 'no-reply@liwanos.example'
RECIPIENT = 'customer@example.com'
STOCK_BRAND = re.compile(r'odoo|openerp', re.IGNORECASE)


class _Rollback(Exception):
    """Raised by a test to roll its savepoint back."""


@tagged('post_install', '-at_install', 'liwan')
class TestStockMailGate(TransactionCase):
    """Only LiwanOS mail leaves: a ``mail.mail`` row without ``liwan_kind`` is cancelled before the mail server."""

    def setUp(self):
        super().setUp()
        self.env['ir.config_parameter'].set_param('mail.default.from', SENDER)
        self.partner = self.env['res.partner'].create({'name': 'Mail source'})
        self.delivered = []
        self.stock_before = self.env['mail.mail'].search([('liwan_kind', '=', False)])
        server = type(self.env['ir.mail_server'])
        session = SimpleNamespace(from_filter=False, smtp_from=False, quit=lambda: None)
        self.startPatcher(patch.object(server, '_connect__', autospec=True, return_value=session))
        self.startPatcher(patch.object(server, '_disable_send', return_value=False))
        self.smtp = self.startPatcher(patch.object(server, 'send_email', autospec=True, side_effect=self._deliver))

    def _deliver(self, server, message, smtp_session=None, **_kwargs):
        """Stand in for the SMTP call only: the message is prepared by the stock code, as it would go on the wire."""
        _smtp_from, _smtp_to, prepared = server._prepare_email_message__(message, smtp_session)
        self.delivered.append(prepared)
        return prepared['Message-Id']

    def _assert_blocked(self, mails):
        self.smtp.assert_not_called()
        self.assertTrue(mails.exists())
        self.assertEqual(set(mails.mapped('state')), {'cancel'})
        self.assertEqual(set(mails.mapped('failure_reason')), {'stock_mail_blocked'})
        self.assertFalse(self.env['mail.mail'].search([
            ('liwan_kind', '=', False), ('state', '!=', 'cancel'),
        ]) - self.stock_before)

    def test_no_installed_template_sends(self):
        sent_from = self.env['mail.template']
        for template in self.env['mail.template'].search([]):
            record = self.env[template.model].search([], limit=1)
            if not record:
                _logger.info('template %s has no %s record in this database', template.id, template.model)
                continue
            with self.subTest(template=template.display_name):
                mail_id = template.send_mail(record.id, force_send=True, email_values={'email_to': RECIPIENT})
                self._assert_blocked(self.env['mail.mail'].browse(mail_id))
                sent_from += template
        self.assertTrue(sent_from, 'no installed template could be exercised')

    def test_a_follower_notification_does_not_leave(self):
        follower = self.env['res.partner'].create({'name': 'Follower', 'email': RECIPIENT})
        self.partner.message_subscribe(partner_ids=follower.ids)
        message = self.partner.message_post(
            body='A stock note', message_type='comment', subtype_xmlid='mail.mt_comment',
        )
        notification = self.env['mail.notification'].search([
            ('mail_message_id', '=', message.id), ('res_partner_id', '=', follower.id),
        ])
        self.assertEqual(notification.notification_type, 'email')
        self.assertEqual(notification.notification_status, 'canceled')
        mails = self.env['mail.mail'].search([('mail_message_id', '=', message.id)])
        self.assertTrue(mails)
        self._assert_blocked(mails)
        self.assertTrue(message.exists())

    def test_a_blocked_row_keeps_the_inbox_notification_of_its_message(self):
        message = self.env['mail.message'].create({
            'model': 'res.partner', 'res_id': self.partner.id, 'body': 'Inbox note', 'message_type': 'comment',
        })
        inbox = self.env['mail.notification'].create({
            'mail_message_id': message.id, 'res_partner_id': self.partner.id,
            'notification_type': 'inbox', 'notification_status': 'ready',
        })
        mail = self.env['mail.mail'].create({'mail_message_id': message.id, 'email_to': RECIPIENT})
        mail.send()
        self._assert_blocked(mail)
        self.assertTrue(message.exists())
        self.assertTrue(inbox.exists())
        self.assertEqual(inbox.notification_status, 'ready')

    def test_the_queue_cron_does_not_send_a_stock_row(self):
        mail = self.env['mail.mail'].create({'subject': 'Stock', 'body_html': '<p>Stock</p>', 'email_to': RECIPIENT})
        self.env['mail.mail'].process_email_queue()
        self._assert_blocked(mail)

    def test_a_blocked_row_put_back_in_the_queue_is_cancelled_again(self):
        mail = self.env['mail.mail'].create({'subject': 'Stock', 'body_html': '<p>Stock</p>', 'email_to': RECIPIENT})
        mail.send()
        mail.mark_outgoing()
        self.env['mail.mail'].process_email_queue()
        self._assert_blocked(mail)

    def test_a_stock_row_in_exception_stays_unsent_after_a_retry(self):
        mail = self.env['mail.mail'].create({'subject': 'Stock', 'body_html': '<p>Stock</p>', 'email_to': RECIPIENT})
        mail.write({'state': 'exception'})
        mail.action_retry()
        self.env['mail.mail'].process_email_queue()
        self._assert_blocked(mail)

    def test_a_contract_row_leaves_without_the_stock_brand(self):
        mail = self.env['liwan.mail.send']._liwan_send(
            'res.partner', self.partner.id, 'test.kind', [RECIPIENT], 'Your document',
            '<p>Hello <b>customer</b></p>', attachments=[('note.txt', b'hello')],
        ).sudo()
        self.assertEqual(mail.state, 'sent')
        [message] = self.delivered
        self.assertTrue(message['Message-Id'].endswith('@liwanos.example>'))
        for name, value in message.items():
            self.assertNotRegex(f'{name}: {value}', STOCK_BRAND)
        bodies = {
            part.get_content_type(): part.get_content()
            for part in message.walk() if not part.is_multipart() and not part.is_attachment()
        }
        self.assertIn('Hello', bodies['text/plain'])
        self.assertIn('<b>customer</b>', bodies['text/html'])
        for content in bodies.values():
            self.assertNotRegex(str(content), STOCK_BRAND)
        self.assertNotRegex(message.as_string(), STOCK_BRAND)

    def test_a_send_queued_before_a_rolled_back_savepoint_is_skipped(self):
        queued = self.env['mail.mail']

        def queue(mails):
            nonlocal queued
            queued |= mails

        with patch.object(type(self.env['mail.mail']), 'send_after_commit', queue), \
                self.assertRaises(_Rollback), self.env.cr.savepoint():
            self.env['liwan.mail.send']._liwan_send(
                'res.partner', self.partner.id, 'test.kind', [RECIPIENT], 'Your document', '<p>Hello</p>',
            )
            raise _Rollback
        self.assertTrue(queued)
        self.assertFalse(queued.exists())
        queued.send()
        self.smtp.assert_not_called()
