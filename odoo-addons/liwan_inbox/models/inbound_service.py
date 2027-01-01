# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import UserError

from odoo.addons.liwan_inbox.adapters import errors, twilio, whatsapp

ERROR_TEXT_LENGTH = 200
REOPENED_STATES = ('pending', 'resolved')


class LiwanInboxInbound(models.AbstractModel):
    """Turns the parsed events of one channel into contacts, conversations and messages.

    Runs from the events cron as the superuser; every record is created in the channel's company.
    """
    _name = 'liwan.inbox.inbound'
    _description = 'Customer Messages inbound ingestion'
    _liwan_scope = 'global'

    @api.model
    def _liwan_ingest(self, channel, items):
        """Apply `items` (parsed messages, reactions, statuses and template and form changes); returns the conversations that changed."""
        changed = self.env['liwan.inbox.conversation']
        for item in items:
            if isinstance(item, whatsapp.InboundMessage):
                changed |= self._liwan_ingest_message(channel, item)
            elif isinstance(item, whatsapp.InboundReaction):
                changed |= self._liwan_ingest_reaction(channel, item)
            elif isinstance(item, whatsapp.TEMPLATE_UPDATES):
                self.env['liwan.inbox.template']._liwan_apply_update(channel, item)
            elif isinstance(item, whatsapp.FLOW_UPDATES):
                self.env['liwan.inbox.flow']._liwan_apply_update(channel, item)
            elif isinstance(item, whatsapp.HEALTH_UPDATES):
                channel._liwan_apply_health_update(item)
            elif isinstance(item, whatsapp.UserPreferenceUpdate):
                self.env['liwan.inbox.contact']._liwan_apply_preference(channel, item)
            else:
                changed |= self.env['liwan.inbox.message']._liwan_apply_status(item, channel=channel).conversation_id
        return changed

    @api.model
    def _liwan_ingest_message(self, channel, item):
        Message = self.env['liwan.inbox.message']
        if Message.search_count([('provider_message_id', '=', item.provider_id)]):
            return self.env['liwan.inbox.conversation']
        conversation = self._liwan_conversation(channel, self._liwan_identity(channel, item))
        message = Message.create({
            'conversation_id': conversation.id, 'company_id': channel.owner_company_id.id, 'direction': 'in',
            'body': item.body, 'date': item.sent_at, 'delivery_state': 'received',
            'provider_message_id': item.provider_id, **self._liwan_content_values(conversation, item),
        })
        if item.media_id:
            self._liwan_attach_media(channel, message, item)
        message._liwan_on_ingested()
        automation = self.env['liwan.inbox.automation']
        if automation._liwan_record_csat(conversation, message):
            return conversation  # a survey answer neither reopens the conversation nor triggers the rules
        self.env['liwan.inbox.conversation.cycle']._liwan_open_for(conversation, message.date)
        conversation.write({
            'unread': True,
            **({'state': 'open'} if conversation.state in REOPENED_STATES else {}),
        })
        if item.flow_response:
            self.env['liwan.inbox.flow.submission']._liwan_receive(channel, conversation, message, item.flow_response, item.context_id)
        if self.env['liwan.inbox.campaign.inbound']._liwan_on_inbound(conversation, message):
            message.automation_done = True  # a stop or start keyword is answered by the opt-out handling, not by the rules
        else:
            automation._liwan_run(conversation, message)
        return conversation

    @api.model
    def _liwan_content_values(self, conversation, item):
        """The kind-specific fields of an inbound message: reply target, location and the chosen option."""
        values = {'kind': item.kind}
        if item.context_id:
            target = self.env['liwan.inbox.message'].search([
                ('provider_message_id', '=', item.context_id), ('conversation_id', '=', conversation.id),
            ], limit=1)
            values['reply_to_id'] = target.id
        if item.location:
            values.update({
                'latitude': item.location.latitude, 'longitude': item.location.longitude,
                'location_name': item.location.name, 'location_address': item.location.address,
            })
        if item.option:
            values.update({'selected_option_id': item.option.id, 'selected_option_title': item.option.title})
        if item.order:
            values.update({'catalog_id': item.order.catalog_id, 'order_line_ids': [(0, 0, {
                'sequence': index, 'retailer_id': line.retailer_id, 'quantity': line.quantity,
                'item_price': line.item_price, 'currency': line.currency,
            }) for index, line in enumerate(item.order.items)]})
        if item.referred_product:
            values.update({
                'referred_catalog_id': item.referred_product.catalog_id,
                'referred_retailer_id': item.referred_product.retailer_id,
            })
        return values

    @api.model
    def _liwan_ingest_reaction(self, channel, item):
        """Set (or clear) the customer's reaction on the message it names; a reaction is never a message."""
        target = self.env['liwan.inbox.message'].search([
            ('provider_message_id', '=', item.target_id), ('conversation_id.channel_id', '=', channel.id),
        ], limit=1)
        target.customer_reaction = item.emoji or False
        return target.conversation_id

    @api.model
    def _liwan_identity(self, channel, item):
        Identity = self.env['liwan.inbox.contact.identity']
        domain = [('company_id', '=', channel.owner_company_id.id), ('channel_kind', '=', channel.kind), ('address', '=', item.wa_id)]
        identity = Identity.search(domain, limit=1)
        if identity:
            return identity
        Contact = self.env['liwan.inbox.contact']
        phone = Contact._liwan_phone_from_address(item.wa_id)
        contact = Contact.create({
            'company_id': channel.owner_company_id.id, 'name': item.profile_name or phone, 'phone': phone,
        })
        contact._liwan_auto_link(channel.kind, item.wa_id)
        return Identity.create({
            'company_id': channel.owner_company_id.id, 'contact_id': contact.id,
            'channel_kind': channel.kind, 'address': item.wa_id,
        })

    @api.model
    def _liwan_conversation(self, channel, identity):
        """The customer's conversation on the channel that is not closed, or a new one in the channel's receiving team.

        One received while the team module was off has no team: once teams act again and nobody holds it, it joins the team
        here, as a new conversation would.
        """
        Conversation = self.env['liwan.inbox.conversation']
        conversation = Conversation.search([
            ('channel_id', '=', channel.id), ('identity_id', '=', identity.id), ('state', '!=', 'closed'),
        ], limit=1)
        team = channel._liwan_receiving_team()
        if not conversation:
            return Conversation.create({
                'company_id': channel.owner_company_id.id, 'channel_id': channel.id, 'contact_id': identity.contact_id.id,
                'identity_id': identity.id, 'team_id': team.id,
            })
        if team and not conversation.assignee_id and not conversation.team_id:
            conversation.team_id = team
        return conversation

    @api.model
    def _liwan_attach_media(self, channel, message, item):
        """Store the media of an inbound message; a failure is recorded on the message, never fails the event."""
        try:
            with self.env.cr.savepoint():
                if channel._liwan_is_twilio():
                    media = twilio.fetch_media(channel._liwan_twilio_access(), item)
                else:
                    media = whatsapp.fetch_media(channel._liwan_credentials(), item.media_id)
                self.env['ir.attachment'].create({
                    'name': item.filename or item.kind, 'raw': media.content, 'mimetype': media.mimetype,
                    'type': 'binary', 'res_model': message._name, 'res_id': message.id,
                })
        except (errors.ProviderError, UserError) as error:
            message.error = str(error)[:ERROR_TEXT_LENGTH]
