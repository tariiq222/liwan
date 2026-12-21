# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re
from time import time
from urllib.parse import urlencode

from odoo import api, models
from odoo.exceptions import UserError
from odoo.tools.misc import (
    limited_field_access_token,
    verify_limited_field_access_token,
)

from odoo.addons.liwan_inbox.adapters import media_rules, twilio

MEDIA_ROOT = '/api/v1/public/inbox/twilio/media'
TOKEN_SCOPE = 'liwan.inbox.twilio.media'
TOKEN_LIFETIME_SECONDS = 15 * 60
MEDIA_TOKEN = re.compile(r'[0-9a-f]{64}o0x[0-9a-f]{1,10}')


class LiwanInboxTwilioMedia(models.Model):
    _inherit = 'liwan.inbox.message'

    def _liwan_twilio_media_attachment(self):
        """The private binary of one outbound Twilio media message."""
        self.ensure_one()
        Attachment = self.env['ir.attachment']
        conversation = self.conversation_id
        channel = conversation.channel_id
        if (
            self.direction != 'out' or self.kind not in media_rules.MAX_BYTES
            or not channel._liwan_is_twilio() or not channel._liwan_route().send
            or not self.company_id or self.company_id != conversation.company_id
            or self.company_id != channel.owner_company_id
        ):
            return Attachment.browse()
        files = Attachment.search([
            ('res_model', '=', self._name), ('res_id', '=', self.id),
            ('company_id', '=', self.company_id.id), ('type', '=', 'binary'), ('public', '=', False),
            ('res_field', '=', False),
        ], limit=2)
        if len(files) != 1 or not files.checksum or not 0 < files.file_size <= media_rules.limit_of(self.kind):
            return Attachment.browse()
        if media_rules.kind_of(files.mimetype) != self.kind:
            return Attachment.browse()
        return files

    def _liwan_twilio_media_scope(self, attachment):
        return f'{TOKEN_SCOPE}:{self.company_id.id}:{self.conversation_id.channel_id.id}:{attachment.id}:{attachment.checksum}'

    def _liwan_twilio_media_url(self):
        self.ensure_one()
        attachment = self._liwan_twilio_media_attachment()
        url = twilio.callback_url(self.get_base_url(), f'{MEDIA_ROOT}/{self.id}')
        if not attachment or not url:
            return None
        if not media_rules.twilio_can_send(attachment.mimetype):
            raise UserError(self.env._('This file type cannot be sent through Twilio.'))
        expiry = hex(int(time()) + TOKEN_LIFETIME_SECONDS)
        token = limited_field_access_token(self, 'id', expiry, scope=self._liwan_twilio_media_scope(attachment))
        return f'{url}?{urlencode({"access_token": token})}'

    @api.model
    def _liwan_twilio_media_for_token(self, message_id, token):
        """Resolve the link afresh; a changed file or inactive sender invalidates it."""
        empty = self.env['ir.attachment']
        if not isinstance(token, str) or not MEDIA_TOKEN.fullmatch(token):
            return empty
        expiry = int(token.rsplit('o', 1)[1], 16)
        now = time()
        if not now < expiry <= now + TOKEN_LIFETIME_SECONDS:
            return empty
        message = self.browse(message_id).exists()
        if not message:
            return empty
        attachment = message._liwan_twilio_media_attachment()
        if attachment and media_rules.twilio_can_send(attachment.mimetype) and verify_limited_field_access_token(
            message, 'id', token, scope=message._liwan_twilio_media_scope(attachment),
        ):
            return attachment
        return empty
