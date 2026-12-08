# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""An upload body above its route's limit is refused before Odoo reads it; one at the limit is accepted."""
import base64
import json
from unittest.mock import patch

from odoo.tests import tagged

from .common import LiwanInboxCase
from .media_samples import PNG
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.controllers import contact_marketing, helpers
from odoo.addons.liwan_inbox.models.constants import INBOX_FEATURE

LIMIT = 1024


@tagged('post_install', '-at_install', 'liwan')
class TestUploadLimits(LiwanInboxCase):

    def setUp(self):
        super().setUp()
        set_probe_feature(self, key=INBOX_FEATURE, enabled=True)
        self.login(self.manager)

    def test_an_oversized_upload_body_is_413_before_it_is_parsed(self):
        # The body is not JSON: reading it would answer 400, so 413 proves it was refused unread.
        body = b'x' * (LIMIT + 1)
        conversation = self.make_conversation()
        for method, path in (
            ('POST', f'/api/v1/inbox/conversations/{conversation.id}/uploads'),
            ('POST', f'/api/v1/inbox/channels/{self.channel.id}/templates/uploads'),
            ('POST', '/api/v1/inbox/campaigns/uploads'),
            ('PUT', f'/api/v1/inbox/channels/{self.channel.id}/profile/picture'),
            ('POST', '/api/v1/inbox/contacts/import'),
        ):
            with (
                self.subTest(path=path),
                patch.object(helpers, 'MAX_UPLOAD_BODY_BYTES', LIMIT),
                patch.object(contact_marketing, 'MAX_IMPORT_BODY_BYTES', LIMIT),
            ):
                response = self.url_open(path, data=body, headers={'Content-Type': 'application/json'}, method=method)
                self.assertError(response, 413, 'payload_too_large')

    def test_a_media_upload_body_exactly_at_the_limit_is_accepted(self):
        conversation = self.make_conversation()
        body = json.dumps({'name': 'a.png', 'mimetype': 'image/png', 'data': base64.b64encode(PNG).decode()})
        response = self.url_open(
            f'/api/v1/inbox/conversations/{conversation.id}/uploads',
            # JSON allows trailing spaces, so the padded body is still the same upload.
            data=body.ljust(helpers.MAX_UPLOAD_BODY_BYTES).encode(), headers={'Content-Type': 'application/json'},
            method='POST',
        )
        self.assertEqual(response.status_code, 201, response.text)
