# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A media upload body above the limit is refused before Odoo reads it."""
from unittest.mock import patch

from odoo.tests import tagged

from .common import LiwanInboxCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.controllers import helpers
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
        ):
            with self.subTest(path=path), patch.object(helpers, 'MAX_UPLOAD_BODY_BYTES', LIMIT):
                response = self.url_open(path, data=body, headers={'Content-Type': 'application/json'}, method=method)
                self.assertError(response, 413, 'payload_too_large')
