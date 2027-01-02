# Part of Odoo. See LICENSE file for full copyright and licensing details.
import secrets
from datetime import datetime, timezone

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .abstract_interactive import COMMERCE_TYPES
from .constants import (
    MESSAGE_KINDS,
    MESSAGES_OUT_LIMIT,
    OUTBOX_CRON,
    REPLY_PREVIEW_LENGTH,
    REPLY_WINDOWS,
    TIKTOK_MAX_REPLIES,
)
from .template import APPROVED, HEADER_TYPES, MEDIA_HEADERS, PLACEHOLDER
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.adapters import media_rules, tiktok, twilio
from odoo.addons.liwan_inbox.adapters.whatsapp import MEDIA_KINDS

# A status never moves a message backwards (statuses may arrive out of order). `failed` is terminal
# and any other status (deleted, warning, ...) is ignored.
STATE_RANK = {'queued': 0, 'sent': 1, 'delivered': 2, 'read': 3}
ERROR_TEXT_LENGTH = 200


INVALID = 'invalid'


class LiwanInboxMessage(models.Model):
    """A message of a conversation. Outbound rows in `queued` state are the outbox."""
    _name = 'liwan.inbox.message'
    _inherit = 'liwan.inbox.interactive'
    _description = 'Customer Messages message'
    _order = 'date, id'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    conversation_id = fields.Many2one('liwan.inbox.conversation', required=True, ondelete='cascade')
    direction = fields.Selection([('in', 'Inbound'), ('out', 'Outbound'), ('note', 'Internal note')], required=True)
    kind = fields.Selection(MESSAGE_KINDS, required=True, default='text')
    # For an outbound file, a caption or, without one, the placeholder `[<kind>]` (see _liwan_caption).
    body = fields.Text(required=True, index='trigram')  # the list search matches it with ILIKE
    date = fields.Datetime(required=True, default=fields.Datetime.now, index=True)
    author_id = fields.Many2one('res.users', ondelete='set null')
    # Sent by the inbox automation (welcome, away, a rule or the survey): such a message has no author.
    automated = fields.Boolean(default=False)
    # Sent outside LiwanOS: from the provider's own app, a provider auto message, or imported history. Such a message is
    # shown in the thread but is not a LiwanOS send, so it never counts toward the monthly outbound quota.
    external = fields.Boolean(default=False, copy=False)
    # An inbound message the automation engine has already evaluated: it is evaluated once.
    automation_done = fields.Boolean(default=False)
    # A template reply keeps the name, language and positional parameters it is sent with (`body` keeps the
    # rendered text), so it never depends on the synchronised template row still existing and is never sent as text.
    template_name = fields.Char()
    template_language = fields.Char()
    template_params = fields.Json()
    template_id = fields.Many2one('liwan.inbox.template', index=True, ondelete='set null')
    # What fills the template's header: a text (here), a file (the message's attachment) or a location (the fields below).
    template_header = fields.Selection(HEADER_TYPES, required=True, default='none')
    template_header_param = fields.Char()
    # The template as it was when sent, so the thread keeps showing it after the template is edited or deleted.
    template_header_text = fields.Char()
    template_footer = fields.Char()
    template_button_ids = fields.One2many('liwan.inbox.message.button', 'message_id')
    provider_message_id = fields.Char(copy=False)
    # Identifies one outbound form message (an interactive form or a template with a form button): the form's answer
    # carries it back. `flow_id` (from the interactive mixin) names the form.
    flow_token = fields.Char(copy=False)
    flow_submission_ids = fields.One2many('liwan.inbox.flow.submission', 'message_id')
    # The message this one answers (WhatsApp context); always a message of the same conversation.
    reply_to_id = fields.Many2one('liwan.inbox.message', index=True, ondelete='set null')
    # One emoji per side. A reaction the agent set is sent by the outbox while `agent_reaction_pending`.
    customer_reaction = fields.Char()
    agent_reaction = fields.Char()
    agent_reaction_pending = fields.Boolean(default=False, index=True)
    reaction_attempts = fields.Integer(default=0)
    reaction_next_attempt_at = fields.Datetime()
    latitude = fields.Float(digits=(9, 6))
    longitude = fields.Float(digits=(9, 6))
    location_name = fields.Char()
    location_address = fields.Char()
    # An outbound interactive message: its fields come from the shared interactive mixin; `body` is its body text
    # and `option_ids` its buttons or list rows.
    option_ids = fields.One2many('liwan.inbox.message.option', 'message_id')
    # Commerce: the Meta catalog an outbound product message names or an inbound cart was made from, the product an
    # inbound text was sent from, and the lines of an inbound cart (a cart becomes an order).
    catalog_id = fields.Char()
    referred_catalog_id = fields.Char()
    referred_retailer_id = fields.Char()
    order_line_ids = fields.One2many('liwan.inbox.message.order.line', 'message_id')
    # What the customer chose in answer to an interactive message or template.
    selected_option_id = fields.Char()
    selected_option_title = fields.Char()
    # The provider's reference to this message's file. Outbound: the id of the uploaded file, kept so a retry never uploads it
    # again. Received: what the file is fetched with (see `_liwan_expect_media`), a media id or Twilio's file URL.
    media_id = fields.Char(copy=False)
    # Read receipt of an inbound message: set to `pending` when an agent opens the conversation.
    read_receipt = fields.Selection([('pending', 'Pending'), ('sent', 'Sent'), ('failed', 'Failed')], copy=False, index=True)
    receipt_attempts = fields.Integer(default=0)
    receipt_next_attempt_at = fields.Datetime()
    delivery_state = fields.Selection(
        [('received', 'Received'), ('queued', 'Queued'), ('sent', 'Sent'),
         ('delivered', 'Delivered'), ('read', 'Read'), ('failed', 'Failed')],
        required=True, default='queued', index=True,
    )
    error = fields.Char()
    # The provider may have sent it: a read timeout after the request reached Meta; never retried automatically.
    unconfirmed = fields.Boolean(default=False, copy=False)
    attempts = fields.Integer(default=0)
    next_attempt_at = fields.Datetime(index=True)
    # The durable marker of a send attempt in progress: `send_token` names the attempt and is written and committed
    # before the provider is called, so a worker that dies mid-send leaves it behind (see `_liwan_run_outbox`).
    send_token = fields.Char(copy=False)
    send_started_at = fields.Datetime(copy=False)

    _provider_message_unique = models.UniqueIndex(
        '(provider_message_id) WHERE provider_message_id IS NOT NULL',
        'A provider message id is stored once.',
    )
    _flow_token_unique = models.UniqueIndex('(flow_token) WHERE flow_token IS NOT NULL', 'A form token is used by one message.')
    # A thread page is one conversation in `_order`, read in either direction.
    _liwan_thread_idx = models.Index('(conversation_id, date, id)')
    _liwan_outbound_month_idx = models.Index("(create_date) WHERE direction = 'out' AND external IS NOT TRUE")

    @api.constrains('kind', 'catalog_id', 'referred_catalog_id', 'referred_retailer_id')
    def _check_commerce_catalog(self):
        """A commerce message always names its Meta catalog: the thread's `commerce.catalog_id` is never empty."""
        for message in self:
            if message.kind in (*COMMERCE_TYPES, 'order') and not message.catalog_id:
                raise ValidationError(self.env._('A commerce message needs the Meta catalog id.'))
            if message.referred_retailer_id and not message.referred_catalog_id:
                raise ValidationError(self.env._('A product inquiry needs the Meta catalog id.'))

    @api.constrains('external', 'direction', 'delivery_state', 'author_id', 'automated', 'send_token')
    def _check_external_is_never_sent_by_liwan(self):
        """An external message was sent outside LiwanOS: LiwanOS never queues, sends or authors it."""
        for message in self.filtered('external'):
            if (
                message.direction != 'out' or message.delivery_state == 'queued' or message.send_token
                or message.author_id or message.automated
            ):
                raise ValidationError(self.env._('A message sent outside LiwanOS cannot be queued, authored or automated.'))

    @api.model_create_multi
    def create(self, vals_list):
        outbound = sum(1 for vals in vals_list if vals.get('direction') == 'out' and not vals.get('external'))
        if outbound:
            self._liwan_require_monthly_room(outbound)
        messages = super().create(vals_list)
        # An agent's reply ends the customer's wait, so the next wait can be alerted again.
        answered = messages.filtered(lambda message: message.direction == 'out' and message.author_id).conversation_id
        answered.filtered('first_response_alerted').first_response_alerted = False
        return messages

    @api.model
    def _liwan_month_start(self):
        return datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0, tzinfo=None)

    @api.model
    def _liwan_count_outbound_this_month(self):
        """Outbound messages LiwanOS sent for the whole tenant since the start of this UTC month (a rolling flow, not stock usage)."""
        self.env.cr.execute(
            "SELECT count(*) FROM liwan_inbox_message WHERE direction = 'out' AND external IS NOT TRUE AND create_date >= %s",
            [self._liwan_month_start()],
        )
        return self.env.cr.fetchone()[0]

    @api.model
    def _liwan_require_monthly_room(self, count):
        entitlement = self.env['liwan.entitlement.service']
        if entitlement._liwan_limit_value(MESSAGES_OUT_LIMIT) is not None:
            # An exact cap: writing the quota fence first makes a concurrent sender fail
            # serialization instead of counting from an older snapshot (see liwan.ai.audit).
            entitlement._liwan_profile()._liwan_bump_quota_revision()
        entitlement.require_within_limit(MESSAGES_OUT_LIMIT, self._liwan_count_outbound_this_month() + count)

    # staff writes

    @api.model
    def _liwan_post_note(self, conversation, body):
        return self.create({
            'conversation_id': conversation.id, 'company_id': conversation.company_id.id,
            'direction': 'note', 'body': body, 'author_id': self.env.user.id, 'delivery_state': 'sent',
        })

    @api.model
    def _liwan_queue_automated(self, conversation, values):
        """Queue a free-form reply sent by the automation: marked automated, with no author."""
        return self._liwan_queue_free_form(conversation, {**values, 'automated': True, 'author_id': False})

    @api.model
    def _liwan_post_system_note(self, conversation, body):
        """An internal note written by the automation (no author), explaining what it did."""
        return self.create({
            'conversation_id': conversation.id, 'company_id': conversation.company_id.id,
            'direction': 'note', 'body': body, 'delivery_state': 'sent',
        })

    @api.model
    def _liwan_queue_template(self, conversation, template, params=(), header=None, button_params=(), extra=None, wake=True):
        """Queue an approved template reply (allowed at any time, also after the window closed).

        `header` holds the validated header input: `text`, `attachment` (an upload of the conversation) or
        `location` (location message values); `button_params` is a list of (button position, value).
        `extra` are message values that replace the defaults (a campaign sends automated, with its header file already
        uploaded as `media_id`, so the file stays the campaign's); `wake=False` leaves waking the outbox to the caller.
        """
        self._liwan_require_sendable(conversation)
        if conversation.channel_id.kind == 'tiktok':
            raise LiwanAccessRule(
                INVALID, self.env._('TikTok has no approved templates; send text, an image or a button card.'),
                details={'reason': 'inbox_tiktok_unsupported_kind'},
            )
        header, extra = header or {}, extra or {}
        if conversation.channel_id._liwan_is_twilio():
            self._liwan_require_twilio_template(template, header, button_params)
        values = self._liwan_template_values(conversation, template, params, header, button_params)
        values['business_initiated'] = not self._liwan_window_open(conversation)
        message = self.create(self._liwan_outbound_values(conversation, {**values, **extra}))
        if header.get('attachment') and not extra.get('media_id'):
            header['attachment'].write({'res_model': message._name, 'res_id': message.id})
        if wake:
            self._liwan_wake_outbox()
        return message

    @api.model
    def _liwan_queue_free_form(self, conversation, values, reply_to=None, attachment=None):
        """Queue a free-form reply (text, file, location or interactive) inside the 24h window.

        `values` are the message fields of the content (already validated by the controller); a file is
        moved from its upload slot on the conversation to the new message.
        """
        self._liwan_require_sendable(conversation)
        self._liwan_require_window(conversation)
        self._liwan_check_tiktok_content(conversation, values, attachment)
        self._liwan_check_twilio_content(conversation.channel_id, values, attachment, reply_to)
        if reply_to:
            self._liwan_require_reply_target(conversation, reply_to)
        if values.get('kind') in COMMERCE_TYPES:
            values = self._liwan_prepare_commerce(conversation, values)
        values = {**values, 'reply_to_id': reply_to.id if reply_to else False}
        if values.get('interactive_type') == 'flow':
            self._liwan_require_flow(conversation.channel_id, self.env['liwan.inbox.flow'].browse(values.get('flow_id')))
            values['flow_token'] = secrets.token_urlsafe(24)
        if attachment:
            values['kind'] = self._liwan_attachment_kind(attachment)
        message = self.create(self._liwan_outbound_values(conversation, values))
        if attachment:
            attachment.write({'res_model': message._name, 'res_id': message.id})
        self._liwan_wake_outbox()
        return message

    @api.model
    def _liwan_require_flow(self, channel, flow):
        """The form of a message must be a published, unblocked form of the conversation's channel."""
        if not flow._liwan_sendable_in(channel):
            raise ValidationError(self.env._('The form is not a published form of this conversation channel.'))

    def _liwan_prepare_commerce(self, conversation, values):
        """`values` of a commerce message with the channel's catalog id and the product titles snapshotted."""
        channel = conversation.channel_id
        catalog_id = channel._liwan_catalog_id()
        if not catalog_id:
            raise ValidationError(self.env._('No catalog is connected to this channel.'))
        rows = [command[2] for command in values['option_ids']]
        retailer_ids = [row['option_id'] for row in rows]
        self._liwan_check_commerce(channel, retailer_ids)
        titles = self._liwan_commerce_titles(channel, retailer_ids)
        return {
            **values, 'catalog_id': catalog_id,
            'option_ids': [(0, 0, {**row, 'title': titles.get(row['option_id'], row['option_id'])}) for row in rows],
        }

    @api.model
    def _liwan_sendable_items(self, channel, retailer_ids):
        """The items of the channel's catalog the composer may send: listed, in Meta's catalog and not rejected."""
        catalog = channel._liwan_catalog()
        return self.env['liwan.inbox.catalog.item'].search([
            ('catalog_id', '=', catalog.id), ('retailer_id', 'in', list(retailer_ids)), ('listed', '=', True),
            ('sync_state', '=', 'synced'), ('review_status', '!=', 'rejected'),
        ]) if catalog else self.env['liwan.inbox.catalog.item']

    @api.model
    def _liwan_check_commerce(self, channel, retailer_ids):
        """Raise ValidationError unless every retailer id is a product the channel's catalog can send."""
        if not self.env['liwan.inbox.catalog']._liwan_enabled():
            raise ValidationError(self.env._('The product catalog is not included in the plan.'))
        unknown = sorted(set(retailer_ids) - set(self._liwan_sendable_items(channel, retailer_ids).mapped('retailer_id')))
        if unknown:
            raise ValidationError(self.env._('These products cannot be sent from the catalog: %(ids)s', ids=', '.join(unknown)))

    @api.model
    def _liwan_commerce_titles(self, channel, retailer_ids):
        """{retailer id: the product name} to keep with a sent message."""
        items = self.env['liwan.inbox.catalog.item'].search([
            ('catalog_id', '=', channel._liwan_catalog().id), ('retailer_id', 'in', list(retailer_ids)),
        ])
        return {item.retailer_id: item.name for item in items}

    @api.model
    def _liwan_commerce_products(self, channel, retailer_ids):
        """{retailer id: the product as the thread shows it now} (the contract's product block)."""
        catalog = channel._liwan_catalog()
        items = self.env['liwan.inbox.catalog.item'].search([
            ('catalog_id', '=', catalog.id), ('retailer_id', 'in', list(retailer_ids)),
        ])
        return {item.retailer_id: {
            'catalog_item_id': item.id, 'name': item.name, 'price': item.price, 'currency': item.currency,
            'availability': item.availability, 'image_url': item.image_url or None,
        } for item in items}

    def _liwan_commerce_order_summary(self):
        """The order made from this cart message (the contract's order summary), or None."""
        self.ensure_one()
        order = self.env['liwan.inbox.order'].search([('message_id', '=', self.id)], limit=1)
        if not order:
            return None
        return {
            'id': order.id, 'state': order.state, 'reference': order.reference or None,
            'payment_status': order._liwan_payment_status(),
        }

    def _liwan_on_ingested(self):
        """Called once for each inbound message right after it is stored: a cart becomes an order."""
        if self.kind == 'order' and self.env['liwan.inbox.catalog']._liwan_enabled():
            self.env['liwan.inbox.order']._liwan_from_cart(self)

    @api.model
    def _liwan_wake_outbox(self):
        """Ask the cron worker to run the outbox now, so queued work leaves within seconds, not at the next minute."""
        cron_id = self.env['ir.model.data']._xmlid_to_res_id(OUTBOX_CRON)
        self.env['ir.cron'].browse(cron_id)._trigger()

    @api.model
    def _liwan_outbound_values(self, conversation, values):
        return {
            'conversation_id': conversation.id, 'company_id': conversation.company_id.id, 'direction': 'out',
            'author_id': self.env.user.id, 'delivery_state': 'queued', 'next_attempt_at': fields.Datetime.now(),
            **values,
        }

    @api.model
    def _liwan_attachment_kind(self, attachment):
        """The WhatsApp kind of an uploaded file; the type and size are checked again here."""
        kind = media_rules.kind_of(attachment.mimetype)
        if not kind or attachment.file_size > media_rules.limit_of(kind):
            raise ValidationError(self.env._('The file cannot be sent over WhatsApp.'))
        return kind

    @api.model
    def _liwan_require_reply_target(self, conversation, target):
        if target.conversation_id != conversation or target.direction == 'note':
            raise ValidationError(self.env._('The message to reply to is not in this conversation.'))
        if not target.provider_message_id:
            raise ValidationError(self.env._('The message to reply to has not been delivered yet.'))

    @api.model
    def _liwan_require_sendable(self, conversation):
        conversation.channel_id._liwan_require_kind(conversation.channel_id.kind)
        if conversation.state == 'closed':
            raise LiwanAccessRule(
                INVALID, self.env._('The conversation is closed; reopen it first.'), details={'reason': 'inbox_conversation_closed'},
            )
        self._liwan_require_sending_channel(conversation.channel_id)

    @api.model
    def _liwan_require_sending_channel(self, channel):
        if channel.state == 'disabled':
            raise LiwanAccessRule(
                INVALID, self.env._('The channel is disabled.'), details={'reason': 'inbox_channel_disabled'},
            )
        if channel.kind == 'whatsapp' and not channel._liwan_route().send:
            raise LiwanAccessRule(
                INVALID, self.env._('The channel is not connected.'), details={'reason': 'inbox_channel_not_connected'},
            )

    @api.model
    def _liwan_window_open(self, conversation):
        ends = conversation.reply_window_ends_at
        return bool(ends) and fields.Datetime.now() <= ends

    @api.model
    def _liwan_require_window(self, conversation):
        kind = conversation.channel_id.kind
        if not self._liwan_window_open(conversation):
            hours = int(REPLY_WINDOWS[kind].total_seconds() // 3600)
            message = (
                self.env._('The %(hours)s-hour reply window is closed; wait for the customer to write again.', hours=hours)
                if kind == 'tiktok' else
                self.env._('The %(hours)s-hour reply window is closed; send an approved template.', hours=hours)
            )
            raise LiwanAccessRule(INVALID, message, details={'reason': 'inbox_window_closed'})
        if kind == 'tiktok' and self._liwan_tiktok_replies_in_a_row(conversation) >= TIKTOK_MAX_REPLIES:
            raise LiwanAccessRule(
                INVALID,
                self.env._('TikTok allows at most %(count)s messages in a row before the customer writes again.', count=TIKTOK_MAX_REPLIES),
                details={'reason': 'inbox_tiktok_reply_limit'},
            )

    @api.model
    def _liwan_tiktok_replies_in_a_row(self, conversation):
        """The messages sent since the customer's last message (TikTok stops the sender after TIKTOK_MAX_REPLIES).

        A send that definitively failed never reached TikTok, so it does not use up the allowance: a
        replacement reply or a retry must still be possible without the customer writing again.
        """
        if not conversation.last_inbound_at:
            return 0
        return self.search_count([
            ('conversation_id', '=', conversation.id), ('direction', '=', 'out'),
            ('date', '>', conversation.last_inbound_at), ('delivery_state', '!=', 'failed'),
        ])

    @api.model
    def _liwan_check_twilio_content(self, channel, values, attachment=None, reply_to=None):
        if not channel._liwan_is_twilio():
            return
        if reply_to:
            raise ValidationError(self.env._('Twilio does not support quoting a message in this inbox.'))
        kind = values.get('kind', 'text')
        if attachment:
            kind = self._liwan_attachment_kind(attachment)
            if not media_rules.twilio_can_send(attachment.mimetype):
                raise ValidationError(self.env._('This file type cannot be sent through Twilio.'))
            if kind != 'image' and values.get('body') not in (False, None, '', f'[{kind}]'):
                raise ValidationError(self.env._('Twilio only supports captions on images.'))
        elif kind == 'interactive' or kind in COMMERCE_TYPES:
            self._liwan_check_twilio_interactive(channel, values)
        elif kind not in ('text', 'location'):
            raise ValidationError(self.env._('This message type cannot be sent through Twilio.'))
        if kind in ('text', 'image') and len(values.get('body') or '') > twilio.TEXT_MAX:
            raise ValidationError(self.env._('Twilio allows up to %(count)s characters.', count=twilio.TEXT_MAX))

    @api.model
    def _liwan_require_twilio_template(self, template, header, button_params):
        if not twilio.CONTENT_SID.fullmatch(template.provider_template_id or ''):
            raise ValidationError(self.env._('An approved Twilio Content SID is required.'))
        if any(header.values()) or button_params:
            raise ValidationError(self.env._('Twilio template variables must be supplied as positional values.'))

    @api.model
    def _liwan_check_tiktok_content(self, conversation, values, attachment=None):
        """Refuse content TikTok cannot carry, before anything is queued (D3)."""
        if conversation.channel_id.kind != 'tiktok':
            return
        problem = (
            self._liwan_tiktok_image_problem(conversation, values, attachment) if attachment is not None
            else self._liwan_tiktok_message_problem(values)
        )
        if problem:
            raise LiwanAccessRule(INVALID, problem, details={'reason': 'inbox_tiktok_unsupported_kind'})

    @api.model
    def _liwan_tiktok_image_problem(self, conversation, values, attachment):
        """A TikTok image: JPEG or PNG, at most 3 MB, without a caption, and only where TikTok allows one."""
        if attachment.mimetype not in tiktok.IMAGE_MIMETYPES:
            return self.env._('TikTok sends a JPEG or PNG image only.')
        if attachment.file_size > tiktok.IMAGE_MAX_BYTES:
            return self.env._('A TikTok image is at most 3 MB.')
        if not conversation.image_send_capable:
            return self.env._('This TikTok conversation cannot receive an image.')
        placeholder = f'[{media_rules.kind_of(attachment.mimetype)}]'
        if values.get('body') and values['body'] != placeholder:
            return self.env._('A TikTok image cannot carry a caption; send the text as its own message.')
        return False

    @api.model
    def _liwan_tiktok_message_problem(self, values):
        """A TikTok message without a file: a text, or a button card with 1 to 3 buttons."""
        if values.get('template_name') or values.get('template_id'):
            return self.env._('TikTok has no approved templates; send text, an image or a button card.')
        if values.get('interactive_type') == 'buttons':
            return self._liwan_tiktok_card_problem(values)
        if values.get('kind') == 'text':
            body = values.get('body') or ''
            if not 0 < len(body) <= tiktok.TEXT_MAX:
                return self.env._('A TikTok text is 1 to %(count)s characters.', count=tiktok.TEXT_MAX)
            return False
        return self.env._('TikTok can send a text, one image or a button card only.')

    @api.model
    def _liwan_tiktok_card_problem(self, values):
        """A TikTok button card: a title of up to 40 characters and 1 to 3 buttons (title 20, id 40)."""
        title = values.get('body') or ''
        if not 0 < len(title) <= tiktok.CARD_TITLE_MAX:
            return self.env._('A TikTok button card title is 1 to %(count)s characters.', count=tiktok.CARD_TITLE_MAX)
        buttons = [
            command[2] for command in values.get('option_ids') or []
            if isinstance(command, (list, tuple)) and len(command) == 3 and command[0] == 0
        ]
        if not 1 <= len(buttons) <= tiktok.MAX_BUTTONS:
            return self.env._('A TikTok button card has 1 to %(count)s buttons.', count=tiktok.MAX_BUTTONS)
        for button in buttons:
            if not 0 < len(button.get('title') or '') <= tiktok.BUTTON_TITLE_MAX:
                return self.env._('A TikTok button title is 1 to %(count)s characters.', count=tiktok.BUTTON_TITLE_MAX)
            if not 0 < len(button.get('option_id') or '') <= tiktok.BUTTON_ID_MAX:
                return self.env._('A TikTok button id is 1 to %(count)s characters.', count=tiktok.BUTTON_ID_MAX)
        return False

    @api.model
    def _liwan_template_values(self, conversation, template, params, header, button_params):
        if template.channel_id != conversation.channel_id or template.status != APPROVED or not template.supported:
            raise ValidationError(self.env._('The template is not an approved, supported template of this conversation channel.'))
        if len(params) != template.param_count:
            raise ValidationError(self.env._('The template needs %(count)s parameter(s).', count=template.param_count))
        return {
            **self._liwan_template_flow_values(conversation, template),
            'kind': 'template', 'template_id': template.id, 'template_name': template.name,
            'template_language': template.language, 'template_params': list(params),
            'body': template._liwan_render(params),
            **self._liwan_template_header_values(template, header),
            'template_header_text': template._liwan_render_header(header.get('text')) or False,
            'template_footer': template.footer or False,
            'template_button_ids': self._liwan_template_button_commands(template, params, button_params),
        }

    @api.model
    def _liwan_template_flow_values(self, conversation, template):
        """The form and fresh token of a template with a form button; a form LiwanOS does not know (made in WhatsApp Manager) is sent as it is."""
        button = template.button_ids.filtered(lambda button: button.kind == 'flow')
        if not button:
            return {}
        if button.flow_id:
            self._liwan_require_flow(conversation.channel_id, button.flow_id)
        return {'flow_id': button.flow_id.id, 'flow_token': secrets.token_urlsafe(24)}

    @api.model
    def _liwan_template_header_values(self, template, header):
        """The header fields of a template reply; the header input must match what the template's header takes."""
        kind = template.header_type
        wanted = {
            'text': kind == 'text' and bool(PLACEHOLDER.search(template.header_text or '')),
            'attachment': kind in MEDIA_HEADERS,
            'location': kind == 'location',
        }
        if {key for key, value in header.items() if value} != {key for key, value in wanted.items() if value}:
            raise ValidationError(self.env._('The header values do not match the template header.'))
        values = {'template_header': kind if any(wanted.values()) else 'none'}
        if header.get('text'):
            values['template_header_param'] = header['text']
        if header.get('attachment'):
            if media_rules.kind_of(header['attachment'].mimetype) != kind:
                raise ValidationError(self.env._('The header file must be %(kind)s.', kind=kind))
            self._liwan_attachment_kind(header['attachment'])
        return {**values, **(header.get('location') or {})}

    @api.model
    def _liwan_template_button_commands(self, template, params, button_params):
        """One row per template button, with the value it is sent with; a one-time-password button takes the code."""
        needs = template._liwan_button_needs()
        given = dict(button_params)
        if len(given) != len(button_params) or set(given) != {position for position, _kind in needs}:
            raise ValidationError(self.env._('The button values do not match the template buttons.'))
        return [
            (0, 0, {
                'position': button.sequence, 'kind': button.kind, 'text': button.text or False,
                'value': params[0] if button.kind == 'otp' else given.get(button.sequence, False),
            })
            for button in template.button_ids.sorted('sequence')
        ]

    def _liwan_retry(self):
        """Queue a failed outbound message again; a campaign message is only ever sent by its campaign."""
        if self.campaign_id:
            raise LiwanAccessRule(
                INVALID, self.env._('A campaign message cannot be retried from the conversation.'),
                details={'reason': 'inbox_campaign_message_retry'},
            )
        if self.direction != 'out' or self.delivery_state != 'failed':
            raise ValidationError(self.env._('Only a failed outbound message can be retried.'))
        self._liwan_require_sendable(self.conversation_id)
        if not self.template_name:
            self._liwan_require_window(self.conversation_id)
        self.write({
            'delivery_state': 'queued', 'attempts': 0, 'error': False, 'error_code': False, 'held_for_quality': False,
            'unconfirmed': False, 'next_attempt_at': fields.Datetime.now(), 'media_id': False,
            'send_token': False, 'send_started_at': False,
        })
        self._liwan_wake_outbox()

    def _liwan_react(self, emoji):
        """Set (or, with an empty emoji, remove) the agent's reaction; the outbox sends it."""
        self.ensure_one()
        conversation = self.conversation_id
        if conversation.channel_id.kind == 'tiktok':
            raise LiwanAccessRule(
                INVALID, self.env._('TikTok does not accept an outbound reaction.'),
                details={'reason': 'inbox_tiktok_unsupported_kind'},
            )
        if conversation.channel_id._liwan_is_twilio():
            raise ValidationError(self.env._('Twilio does not support sending reactions.'))
        if self.direction == 'note' or not self.provider_message_id:
            raise ValidationError(self.env._('Only a delivered message can be reacted to.'))
        self._liwan_require_sendable(conversation)
        self._liwan_require_window(conversation)
        if (self.agent_reaction or '') != emoji or self.agent_reaction_pending:
            self.write({'agent_reaction': emoji or False, 'agent_reaction_pending': True, 'reaction_attempts': 0,
                        'reaction_next_attempt_at': False})
            self._liwan_wake_outbox()

    def _liwan_request_read_receipt(self):
        """Queue the read receipt of this inbound message unless one was already queued or sent."""
        channel = self.conversation_id.channel_id
        if channel.kind not in channel._liwan_open_kinds():
            return
        # Twilio only marks the message as read when a typing indicator is sent.
        if channel.kind == 'whatsapp' and (channel._liwan_is_twilio() or not channel._liwan_route().send):
            return
        if self.direction == 'in' and self.provider_message_id and not self.read_receipt:
            self.read_receipt = 'pending'
            self._liwan_wake_outbox()

    # content

    def _liwan_caption(self):
        """The caption of an outbound file: its body unless that is the placeholder stored for no caption."""
        return False if self.kind in MEDIA_KINDS and self.body == f'[{self.kind}]' else self.body

    def _liwan_reply_preview(self):
        return ' '.join((self._liwan_caption() or '').split())[:REPLY_PREVIEW_LENGTH]

    def _liwan_location(self):
        return {
            'latitude': self.latitude, 'longitude': self.longitude,
            'name': self.location_name or None, 'address': self.location_address or None,
        }

    @api.model
    def _liwan_apply_status(self, update, channel=None):
        """Apply a provider status to the outbound message it names in the authenticated channel."""
        domain = [('direction', '=', 'out')]
        if channel:
            domain.append(('conversation_id.channel_id', '=', channel.id))
        message = self.search([*domain, ('provider_message_id', '=', update.provider_id)], limit=1)
        is_twilio = channel and channel._liwan_is_twilio()
        if not message and is_twilio and self.search_count([
            *domain, ('send_token', '!=', False), ('send_started_at', '<=', update.sent_at),
        ], limit=1):
            # Twilio can post a status before the send transaction stores the Message SID. A send that started after the
            # status arrived cannot be its message, and with no send in flight the SID is not one this inbox sent.
            raise UserError(self.env._('A Twilio send is still being recorded.'))
        if not message or message.delivery_state == 'failed':
            return message
        if update.status == 'failed':
            if is_twilio and message.delivery_state in ('delivered', 'read'):
                return message
            message.write({
                'delivery_state': 'failed', 'error': (update.error or '')[:ERROR_TEXT_LENGTH] or False,
                'error_code': update.error_code or False,
            })
            message.campaign_recipient_ids._liwan_on_failed()
        elif STATE_RANK.get(update.status, -1) > STATE_RANK.get(message.delivery_state, -1):
            # Meta has let a held message through once it is sent or delivered.
            message.write({'delivery_state': update.status, **({'held_for_quality': False} if update.status != 'queued' else {})})
        return message
