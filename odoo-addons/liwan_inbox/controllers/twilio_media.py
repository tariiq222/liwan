# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.attachment_download import attachment_response
from odoo.addons.liwan_api.controllers.common import requires_feature


class TwilioMediaController(http.Controller):

    @http.route(
        '/api/v1/public/inbox/twilio/media/<int:message_id>',
        type='http', auth='public', methods=['GET'], save_session=False,
    )
    @requires_feature('inbox.enabled', 'inbox.whatsapp', operation='read')
    def twilio_media(self, message_id, **_):
        token = request.httprequest.args.get('access_token')
        # The provider has no user session and no message/attachment ACL. The resolver checks
        # the exact outbound message, private attachment and active sender against the scoped token.
        attachment = request.env['liwan.inbox.message'].sudo()._liwan_twilio_media_for_token(message_id, token)
        if attachment:
            return attachment_response(attachment)
        return request.make_response(b'', [('Cache-Control', 'private, no-store'), ('X-Content-Type-Options', 'nosniff')],
                                     status=404)
