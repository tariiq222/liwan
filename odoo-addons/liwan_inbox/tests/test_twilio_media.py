# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
from time import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import LiwanInboxCase
from .test_twilio_transport import make_twilio_channel
from odoo.addons.liwan_api.tests.common import cover_isolation_routes
from odoo.addons.liwan_inbox.adapters import twilio

MEDIA_ROOT = '/api/v1/public/inbox/twilio/media'
CONTENT = b'%PDF-1.4\nA sample document'


@tagged('post_install', '-at_install', 'liwan')
class TestTwilioMedia(LiwanInboxCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.twilio_channel = make_twilio_channel(cls.env)
        cls.conversation = cls.make_conversation(cls.twilio_channel)

    def queue_media(self, conversation, body=CONTENT):
        attachment = self.env['ir.attachment'].create({
            'name': 'sample.pdf', 'raw': body, 'mimetype': 'application/pdf', 'type': 'binary',
            'company_id': conversation.company_id.id,
            'res_model': conversation._name, 'res_id': conversation.id,
        })
        message = self.env['liwan.inbox.message']._liwan_queue_free_form(
            conversation, {'kind': 'document', 'body': '[document]'}, attachment=attachment,
        )
        return message, attachment

    def request_media(self, message, token=None):
        query = f'?access_token={token}' if token is not None else ''
        return self.url_open(f'{MEDIA_ROOT}/{message.id}{query}')

    def token_for(self, message):
        url = urlsplit(message._liwan_twilio_media_url())
        self.assertEqual((url.scheme, url.netloc, url.path), ('https', 'liwan.test', f'{MEDIA_ROOT}/{message.id}'))
        return parse_qs(url.query)['access_token'][0]

    def test_valid_token_streams_one_private_attachment_and_sets_no_store(self):
        message, attachment = self.queue_media(self.conversation)
        token = self.token_for(message)
        response = self.request_media(message, token)
        self.assertEqual((response.status_code, response.content), (200, CONTENT))
        self.assertIn('no-store', response.headers['Cache-Control'])
        self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
        self.assertFalse(attachment.public or attachment.access_token)

    def test_absence_tampering_expiry_other_message_and_revocation_are_uniform(self):
        message, attachment = self.queue_media(self.conversation)
        other, _ = self.queue_media(self.conversation)
        token = self.token_for(message)
        with patch('odoo.addons.liwan_inbox.models.twilio_media.time', return_value=time() - 1000):
            expired = self.token_for(message)
        for row, invalid in (
            (message, None), (message, token + '0'), (message, 'o0x' + 'f' * 100),
            (message, expired), (other, token),
        ):
            with self.subTest(message=row.id, invalid=invalid):
                response = self.request_media(row, invalid)
                self.assertEqual((response.status_code, response.content), (404, b''))
        attachment.raw = b'%PDF-1.4\nsome other data'
        self.assertEqual(self.request_media(message, token).status_code, 404)
        token = self.token_for(message)
        self.twilio_channel.state = 'disabled'
        self.assertEqual(self.request_media(message, token).status_code, 404)

    def upload(self, conversation, name, mimetype, content):
        return self.api('POST', f'/api/v1/inbox/conversations/{conversation.id}/uploads', {
            'name': name, 'mimetype': mimetype, 'data': base64.b64encode(content).decode(),
        })

    def test_parent_session_uploads_and_sends_branch_media(self):
        parent = self.env.company
        branch = self.env['res.company'].create({'name': 'Branch media', 'parent_id': parent.id})
        self.supervisor.company_ids = [Command.link(branch.id)]
        role = self.env.ref('liwan_inbox.role_inbox_supervisor')
        self.env['liwan.access.assignment'].create({
            'user_id': self.supervisor.id, 'company_id': branch.id, 'role_id': role.id,
        })
        channel = make_twilio_channel(
            self.env['liwan.inbox.channel'].with_company(branch).env,
            account='AC' + '6' * 32, sender='+966500000003',
        )
        conversation = self.make_conversation(channel)
        self.login(self.supervisor)

        upload = self.upload(conversation, 'branch.pdf', 'application/pdf', CONTENT)
        self.assertEqual(upload.status_code, 201, upload.text)
        attachment = self.env['ir.attachment'].browse(upload.json()['id'])
        self.assertEqual((self.supervisor.company_id, attachment.company_id), (parent, branch))
        reply = self.api('POST', f'/api/v1/inbox/conversations/{conversation.id}/messages', {'attachment_id': attachment.id})
        self.assertEqual(reply.status_code, 200, reply.text)
        message = self.env['liwan.inbox.message'].browse(reply.json()['id'])
        token = self.token_for(message)
        denied = self.request_media(message)
        self.assertEqual((denied.status_code, denied.content), (404, b''))
        self.opener.cookies.clear()
        fetched = self.request_media(message, token)
        self.assertEqual((fetched.status_code, fetched.content), (200, CONTENT))

        company = self.env['res.company'].create({'name': 'Independent media company'})
        self.outsider.write({'company_id': company.id, 'company_ids': [Command.set(company.ids)]})
        self.env['liwan.access.assignment'].create({
            'user_id': self.outsider.id, 'company_id': company.id, 'role_id': role.id,
        })
        other_channel = make_twilio_channel(
            self.env['liwan.inbox.channel'].with_company(company).env,
            account='AC' + '7' * 32, sender='+966500000004',
        )
        other_content = CONTENT + b' from the independent company'
        other_message, _ = self.queue_media(self.make_conversation(other_channel), other_content)
        other_token = self.token_for(other_message)
        self.login(self.outsider)
        allowed = self.request_media(other_message, other_token)
        self.assertEqual((allowed.status_code, allowed.content), (200, other_content))
        for candidate in (None, other_token):
            with self.subTest(token_supplied=candidate is not None):
                denied = self.request_media(message, candidate)
                self.assertEqual((denied.status_code, denied.content), (404, b''))

    def test_twilio_rejects_plain_text_upload_without_changing_meta_uploads(self):
        self.login(self.supervisor)
        self.assertError(self.upload(self.conversation, 'notes.txt', 'text/plain', b'notes'), 422, 'invalid')
        meta = self.upload(self.make_conversation(), 'notes.txt', 'text/plain', b'notes')
        self.assertEqual(meta.status_code, 201, meta.text)

    def test_twilio_refuses_a_legacy_text_file_at_queue_and_provider_boundaries(self):
        Message = self.env['liwan.inbox.message']
        attachment = self.env['ir.attachment'].create({
            'name': 'notes.txt', 'mimetype': 'text/plain', 'type': 'binary', 'raw': b'notes',
            'company_id': self.conversation.company_id.id,
            'res_model': self.conversation._name, 'res_id': self.conversation.id,
        })
        values = {'kind': 'document', 'body': '[document]'}
        with self.assertRaisesRegex(ValidationError, 'file type cannot be sent through Twilio'):
            Message._liwan_queue_free_form(self.conversation, values, attachment=attachment)
        legacy_message = Message.create(Message._liwan_outbound_values(self.conversation, values))
        attachment.write({'res_model': legacy_message._name, 'res_id': legacy_message.id})
        with patch.object(twilio, 'send') as send:
            Message._liwan_run_outbox()
        send.assert_not_called()
        self.assertEqual(legacy_message.delivery_state, 'failed')
        self.assertIn('file type cannot be sent through Twilio', legacy_message.error)


cover_isolation_routes(
    (f'{MEDIA_ROOT}/<int:message_id>',), source='liwan_inbox/tests/test_twilio_media.py',
)
