# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import ValidationError

from .abstract_interactive import COMMERCE_TYPES, NO_PRODUCT_BODY
from .constants import META_ID
from odoo.addons.liwan_inbox.adapters import twilio_content

CONTENT_FIELDS = (
    'kind', 'body', 'interactive_type', 'interactive_header', 'interactive_footer', 'interactive_button',
    'cta_display_text', 'cta_url', 'flow_cta', 'flow_token', 'catalog_id',
)
OPTION_FIELDS = ('option_id', 'title', 'description', 'section_title')


class LiwanInboxMessageTwilioContent(models.Model):
    _inherit = 'liwan.inbox.message'

    @api.model
    def _liwan_check_twilio_interactive(self, conversation, values):
        """Validate the content before queueing, without creating remote provider state."""
        options = [command[2] for command in values.get('option_ids') or ()]
        flow = self.env['liwan.inbox.flow'].browse(values.get('flow_id'))
        self._liwan_twilio_interactive_payload(conversation, values, options, flow)

    @api.model
    def _liwan_twilio_interactive_payload(self, conversation, values, options, flow):
        channel = conversation.channel_id
        kind = values.get('interactive_type')
        if kind == 'flow':
            if not channel._liwan_has_meta():
                raise ValidationError(self.env._('Link the WhatsApp number to Meta to send forms through Twilio.'))
            self._liwan_require_flow(conversation, flow)
            first_page = flow.screen_ids.sorted('sequence')[:1].key
            if not first_page or not META_ID.fullmatch(flow.provider_flow_id or ''):
                raise ValidationError(self.env._('The Twilio form needs a published Meta form with a known first screen.'))
            values = {**values, 'provider_flow_id': flow.provider_flow_id, 'flow_first_page_id': first_page}
        elif kind in COMMERCE_TYPES:
            catalog_id = channel._liwan_catalog_id()
            if not catalog_id or (values.get('catalog_id') and values['catalog_id'] != catalog_id):
                raise ValidationError(self.env._('Link the WhatsApp number to its Meta catalog to send products through Twilio.'))
            values = {**values, 'catalog_id': catalog_id}
            if kind == 'product' and values.get('body') == NO_PRODUCT_BODY:
                values['body'] = None
            if kind == 'catalog_message':
                if not options:
                    raise ValidationError(self.env._('Choose a thumbnail product to send the full catalog through Twilio.'))
                values['thumbnail_id'] = options[0]['option_id']
        return twilio_content.build(values, options)

    def _liwan_twilio_content(self):
        """Get the account's Content SID and this message's send-time variables."""
        self.ensure_one()
        conversation = self.conversation_id
        self._liwan_require_window(conversation)
        values = {field: self[field] for field in CONTENT_FIELDS}
        if self.interactive_type == 'flow' and not self.flow_token:
            raise ValidationError(self.env._('The Twilio form needs a submission token.'))
        options = [{field: option[field] for field in OPTION_FIELDS} for option in self.option_ids.sorted('sequence')]
        payload, variables = self._liwan_twilio_interactive_payload(conversation, values, options, self.flow_id)
        if self.interactive_type in COMMERCE_TYPES:
            self._liwan_check_commerce(conversation.channel_id, [row['option_id'] for row in options])
        access = conversation.channel_id._liwan_twilio_access()
        # Serialize lookup/create for this shape across local workers, including connections to a shared account.
        self.env.cr.execute(
            'SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))',
            [f'liwan.inbox.twilio-content:{access["external_id"]}:{payload["friendly_name"]}'],
        )
        return twilio_content.content_sid(access, payload), variables
