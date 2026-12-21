# Part of Odoo. See LICENSE file for full copyright and licensing details.
from time import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from odoo.tests import tagged

from .common import LiwanInboxCase
from .test_twilio_transport import make_twilio_channel

MEDIA_ROOT = '/api/v1/public/inbox/twilio/media'
CONTENT = b'%PDF-1.4\nA sample document'


@tagged('post_install', '-at_install', 'liwan')
class TestTwilioMedia(LiwanInboxCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.twilio_channel = make_twilio_channel(cls.env)
        cls.conversation = cls.make_conversation(cls.twilio_channel)

    def queue_media(self, body=CONTENT):
        attachment = self.env['ir.attachment'].create({
            'name': 'sample.pdf', 'raw': body, 'mimetype': 'application/pdf', 'type': 'binary',
            'company_id': self.conversation.company_id.id,
            'res_model': self.conversation._name, 'res_id': self.conversation.id,
        })
        message = self.env['liwan.inbox.message']._liwan_queue_free_form(
            self.conversation, {'kind': 'document', 'body': '[document]'}, attachment=attachment,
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
        message, attachment = self.queue_media()
        token = self.token_for(message)
        response = self.request_media(message, token)
        self.assertEqual((response.status_code, response.content), (200, CONTENT))
        self.assertIn('no-store', response.headers['Cache-Control'])
        self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
        self.assertFalse(attachment.public or attachment.access_token)

    def test_absence_tampering_expiry_other_message_and_revocation_are_uniform(self):
        message, attachment = self.queue_media()
        other, _ = self.queue_media()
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
