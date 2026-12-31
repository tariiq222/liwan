# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re
from typing import NamedTuple

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .access_service import MANAGE_CHANNELS
from .constants import (
    CHANNEL_FEATURES,
    CHANNEL_USES,
    CSAT_OPTIONS,
    TEAM_FEATURE,
    TWILIO_PHONE,
    TWILIO_USE,
)
from .integration_registry import CHANNEL_PROVIDERS, USE_PROVIDERS
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.adapters import errors, tiktok, twilio_sender, whatsapp
from odoo.addons.liwan_inbox.adapters.whatsapp import Credentials
from odoo.addons.liwan_integrations_sa.providers import errors as integration_errors

PROVIDER_ID = re.compile(r'^\d{5,32}$')
INVALID = 'invalid'
FORBIDDEN = 'forbidden'
# The destination itself: the number the webhook resolves a delivery by (unique in the database), the provider
# account it is connected through (a TikTok channel is its account, and a delivery that names an account reaches
# every channel of it) and the company whose inbox the row routes the conversations into. Everything else on a
# channel (its name, its state, its own automation and health) is the row's own business and follows the capability
# of the route that writes it.
PRIMARY_DESTINATION_FIELDS = frozenset({'kind', 'phone_number_id', 'connection_id', 'owner_company_id'})
META_FIELDS = frozenset({'meta_connection_id', 'meta_phone_number_id'})
DESTINATION_FIELDS = PRIMARY_DESTINATION_FIELDS | META_FIELDS


# Twilio already stores the confirmed E.164 sender as its destination. Meta learns its number from
# Graph health. The comparison strips presentation formatting and leaves short or missing readings null.
CONFIRMED_PHONE_SQL = r'''
    substring(
        regexp_replace(
            CASE WHEN left(phone_number_id, 1) = '+' THEN phone_number_id ELSE display_phone_number END,
            '[+().[:space:]-]', '', 'g'
        ) FROM '^[1-9][0-9]{6,14}$'
    )
'''.strip()
CONNECTED_WHATSAPP_SQL = "kind = 'whatsapp' AND state = 'connected'"
# The states a channel may send in: a draft or disabled one is a hand-off, an errored one only failed its last health check.
SENDING_STATES = ('connected', 'error')


class Route(NamedTuple):
    """The four routing decisions of one channel (`LiwanInboxChannel._liwan_route`)."""
    send: bool  # outbound: replies, the outbox, typing, reactions, read receipts, media
    messages: bool  # a signed customer message is stored for this channel
    statuses: bool  # a signed status report of an earlier send is stored for this channel
    campaigns: bool  # a campaign launches and advances on this channel


def twilio_holds(owner, number):
    """Whether OWNER, the holder of the confirmed NUMBER, is a Twilio channel: its destination is that E.164 number."""
    return owner.phone_number_id == f'+{number}'


class LiwanInboxChannel(models.Model):
    """The tenant's webhook routing record: the provider number, and the account, whose deliveries it owns.

    Writing the destination (`DESTINATION_FIELDS`) is authorized by `_liwan_require_destination_writer`: from the
    company that owns the row, by a caller holding the channel settings capability in that company's tenant root,
    so a branch grant never takes the tenant's number or account over and no session writes another company's
    destination. Every row names a destination, so a deletion takes the same check; the rest of the row keeps the
    ordinary checks of its routes.
    """
    _name = 'liwan.inbox.channel'
    _description = 'Customer Messages channel'
    _order = 'name, id'
    # Tenant scope: the channel is the tenant's webhook routing record (phone_number_id is unique in
    # the database) and the webhook resolves it before any company context exists, so it must reach
    # channels of every company, which liwan_core's per-request company fence (keyed on a field
    # called company_id) would refuse. Each channel still has an owning company: staff reach only
    # their companies' channels through the group rule on owner_company_id (security/inbox_rules.xml)
    # and the per-company capability check in controllers/helpers.py.
    _liwan_scope = 'tenant'
    # Its new conversations take it: under the team visibility it decides who reads them, in the company that owns
    # the channel.
    _liwan_approval_fields = frozenset({'team_id', 'owner_company_id'})

    owner_company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                       default=lambda self: self.env.company)
    name = fields.Char(required=True)
    kind = fields.Selection([('whatsapp', 'WhatsApp'), ('tiktok', 'TikTok')], required=True, default='whatsapp')
    state = fields.Selection(
        [('draft', 'Draft'), ('connected', 'Connected'), ('error', 'Error'), ('disabled', 'Disabled')],
        required=True, default='draft', index=True,
    )
    team_id = fields.Many2one('liwan.inbox.team', ondelete='set null')
    # The provider account (its id, tokens and webhook secrets) lives on the connection of the integrations service.
    # A restricted delete keeps an account that a channel still uses.
    connection_id = fields.Many2one('liwan.integration.connection', required=True, index=True, ondelete='restrict')
    # The WhatsApp number of the account this channel serves; a TikTok channel is its account and has none.
    phone_number_id = fields.Char()
    # A verified management connection leaves inbound and outbound delivery with Twilio.
    meta_connection_id = fields.Many2one('liwan.integration.connection', index=True, ondelete='restrict', copy=False)
    meta_phone_number_id = fields.Char(copy=False)
    last_error = fields.Char()
    last_event_at = fields.Datetime()
    conversation_ids = fields.One2many('liwan.inbox.conversation', 'channel_id')
    # Automation: the welcome and away messages (auto_message_ids) and the satisfaction survey.
    auto_message_ids = fields.One2many('liwan.inbox.auto.message', 'channel_id')
    welcome_enabled = fields.Boolean(default=False)
    welcome_idle_days = fields.Integer(default=0)
    away_enabled = fields.Boolean(default=False)
    away_repeat_hours = fields.Integer(default=12)
    csat_enabled = fields.Boolean(default=False)
    csat_question = fields.Char(required=True, default='كيف كانت تجربتك معنا؟')
    csat_good = fields.Char(required=True, default='ممتاز')
    csat_neutral = fields.Char(required=True, default='مقبول')
    csat_bad = fields.Char(required=True, default='سيئ')

    _phone_number_unique = models.Constraint(
        'UNIQUE(phone_number_id)', 'This WhatsApp phone number id is already connected.',
    )

    _meta_destination_unique = models.UniqueIndex(
        "(COALESCE(meta_phone_number_id, phone_number_id)) WHERE kind = 'whatsapp' AND state != 'disabled'",
        'The Meta phone number id is already used by a WhatsApp channel.',
    )
    _confirmed_number_unique = models.UniqueIndex(
        f'({CONFIRMED_PHONE_SQL}) WHERE {CONNECTED_WHATSAPP_SQL}',
        'This WhatsApp number already has an active channel. Disable that channel before connecting this one.',
    )

    @api.constrains('welcome_idle_days', 'away_repeat_hours')
    def _check_automation_ranges(self):
        for channel in self:
            if not 0 <= channel.welcome_idle_days <= 365 or not 1 <= channel.away_repeat_hours <= 168:
                raise ValidationError(self.env._('welcome_idle_days must be 0 to 365 and away_repeat_hours 1 to 168.'))

    @api.constrains('csat_question', 'csat_good', 'csat_neutral', 'csat_bad')
    def _check_survey_texts(self):
        for channel in self:
            if len(channel.csat_question) > 1024 or any(
                not 1 <= len(label) <= 20 for label in (channel.csat_good, channel.csat_neutral, channel.csat_bad)
            ):
                raise ValidationError(self.env._('The survey question is at most 1024 characters and each answer 1 to 20.'))
            self.env['liwan.inbox.message']._liwan_check_twilio_content(channel, channel._liwan_csat_values())

    def _liwan_csat_values(self):
        self.ensure_one()
        return {
            'kind': 'interactive', 'interactive_type': 'buttons', 'body': self.csat_question,
            'option_ids': [
                (0, 0, {'sequence': index, 'option_id': option_id, 'title': self[label_field]})
                for index, (option_id, label_field, _score) in enumerate(CSAT_OPTIONS)
            ],
        }

    @api.constrains('kind', 'phone_number_id', 'connection_id')
    def _check_phone_number_id(self):
        for channel in self.filtered(lambda channel: channel.kind == 'whatsapp'):
            if channel._liwan_is_twilio():
                if not TWILIO_PHONE.fullmatch(channel.phone_number_id or ''):
                    raise ValidationError(self.env._('The Twilio number must be in E.164 format.'))
            elif not PROVIDER_ID.fullmatch(channel.phone_number_id or ''):
                raise ValidationError(self.env._('The phone number id must be 5 to 32 digits.'))

    @api.constrains('kind', 'connection_id', 'owner_company_id')
    def _check_connection(self):
        """A channel serves the account of the provider of its kind, connected by its own company."""
        for channel in self:
            connection = channel.connection_id
            if connection.provider not in CHANNEL_PROVIDERS[channel.kind] or connection.company_id != channel.owner_company_id:
                raise ValidationError(self.env._('The channel needs a supported provider connection of its own company.'))

    @api.constrains(*DESTINATION_FIELDS)
    def _check_meta_connection(self):
        for channel in self:
            connection = channel.meta_connection_id
            phone_id = channel.meta_phone_number_id
            if not connection and not phone_id:
                continue
            if (
                not channel._liwan_is_twilio() or connection.provider != 'meta'
                or connection.company_id != channel.owner_company_id or not PROVIDER_ID.fullmatch(phone_id or '')
            ):
                raise ValidationError(self.env._('A Twilio channel needs a Meta management connection and number id of its own company.'))

    @api.constrains('team_id', 'owner_company_id')
    def _check_team_company(self):
        for channel in self.filtered('team_id'):
            if channel.team_id.company_id != channel.owner_company_id:
                raise ValidationError(self.env._('The team of a channel belongs to its own company.'))

    def _liwan_approval_baseline(self, name):
        return self[name] if name == 'owner_company_id' else super()._liwan_approval_baseline(name)

    def _liwan_approval_company(self):
        return self.owner_company_id

    def _liwan_fence_approvals(self, vals=None, *, deleted=False):
        """Only a channel that already has a team is fenced: naming its first one, at its creation or later, stays part
        of the setup. Deleting it is fenced too, or the number could be connected again without the team."""
        held = self.browse() if vals is None and not deleted else self.filtered('team_id')
        super(LiwanInboxChannel, held)._liwan_fence_approvals(vals, deleted=deleted)

    @api.model
    def _liwan_require_destination_writer(self, companies):
        """Refuse a destination write this session may not make; COMPANIES are the rows' owning companies.

        The number routes the tenant's inbound traffic, so it is written from the owning company's own session only,
        by a caller holding the channel settings capability in that company's tenant root. A grant held in a branch
        alone therefore never authorizes a destination, and no session writes another company's destination.
        """
        if self.env.su:
            return
        service = self.env['liwan.access.service']
        for company in companies:
            if company != self.env.company:
                raise LiwanAccessRule(
                    FORBIDDEN, self.env._('The inbound destination of another company cannot be written here.'),
                    status=403,
                )
            root = service._liwan_policy_company(company)
            # The tenant root is pinned only when the caller belongs to it: env.company refuses a company the
            # caller is not a member of, and a caller outside the root holds no capability there anyway.
            if root.id not in self.env.user._get_company_ids() or not service.with_company(root)._liwan_has_capability(
                self.env.user, MANAGE_CHANNELS, company=root,
            ):
                raise LiwanAccessRule(
                    FORBIDDEN,
                    self.env._('Writing the inbound destination needs the channel settings capability in the tenant root.'),
                    status=403,
                )

    @api.model_create_multi
    def create(self, vals_list):
        """Gate a new destination by who may own one, then each channel by its kind's sub-feature and the limit."""
        self._liwan_require_destination_writer(
            self.env['res.company'].browse(values.get('owner_company_id') or self.env.company.id)
            for values in vals_list
        )
        entitlement = self.env['liwan.entitlement.service']
        for feature in sorted({
            CHANNEL_FEATURES[kind] for kind in (vals.get('kind') or 'whatsapp' for vals in vals_list)
            if kind in CHANNEL_FEATURES
        }):
            entitlement.require(feature)
        with self.env.cr.savepoint():
            entitlement._liwan_claim_channels(len(vals_list))
            channels = super().create(vals_list)
            for channel in channels.filtered(lambda row: row._liwan_is_twilio()):
                channel._liwan_validate_provider_destination()
        return channels

    def write(self, vals):
        """Refuse a write that moves the destination or re-points it at another number or account."""
        if DESTINATION_FIELDS & set(vals):
            owners = self.owner_company_id
            if vals.get('owner_company_id'):
                owners |= self.env['res.company'].browse(vals['owner_company_id'])
            self._liwan_require_destination_writer(owners)
        if PRIMARY_DESTINATION_FIELDS & set(vals):
            if any(channel._liwan_is_twilio() for channel in self) or (
                vals.get('connection_id') and self.env['liwan.integration.connection'].browse(vals['connection_id']).provider == 'twilio'
            ):
                raise ValidationError(self.env._('The delivery destination of a Twilio channel cannot be changed.'))
        if not META_FIELDS & set(vals):
            return super().write(vals)
        with self.env.cr.savepoint():
            result = super().write({
                **vals, 'commerce_cart_enabled': False, 'commerce_catalog_visible': False,
                'commerce_settings_read_at': False, 'commerce_phone': False,
            })
            for channel in self.filtered('meta_connection_id'):
                channel._liwan_validate_provider_destination()
        return result

    def unlink(self):
        # Every row names a destination: its number, and the provider account it is served through.
        self._liwan_require_destination_writer(self.owner_company_id)
        if self.conversation_ids:
            raise LiwanAccessRule(
                INVALID, self.env._('A channel with conversations cannot be deleted; disable it instead.'),
                details={'reason': 'inbox_channel_has_conversations'},
            )
        self.env['liwan.entitlement.service']._liwan_claim_channels(-len(self))
        return super().unlink()

    # The module of a channel kind. Both answers follow the current policy, never the retained-read list: a module that was
    # switched off closes its channels in both directions, while a tenant that is only unpaid or expired still has it.

    @api.model
    def _liwan_open_kinds(self):
        """The channel kinds whose module the tenant has."""
        entitlement = self.env['liwan.entitlement.service']
        return [kind for kind, feature in CHANNEL_FEATURES.items() if entitlement._liwan_feature_included(feature)]

    @api.model
    def _liwan_require_kind(self, kind):
        """403 `feature_not_included` unless the tenant has the module of the channel `kind`."""
        self.env['liwan.entitlement.service'].require_read(CHANNEL_FEATURES[kind], retained=False)

    def _liwan_receiving_team(self):
        """The team a new conversation of the channel joins; none while the team module is off, when the inbox is one shared box."""
        self.ensure_one()
        included = self.env['liwan.entitlement.service']._liwan_feature_included(TEAM_FEATURE)
        return self.team_id if included else self.team_id.browse()

    def _liwan_is_twilio(self):
        self.ensure_one()
        return self.kind == 'whatsapp' and self.connection_id.provider == 'twilio'

    def _liwan_twilio_access(self):
        self.ensure_one()
        if not self._liwan_is_twilio() or self.connection_id.state == 'disabled':
            raise errors.ProviderError(self.env._('Connect the Twilio account before using this WhatsApp sender.'), False)
        access = self._liwan_connection_access(self.connection_id, TWILIO_USE)
        if not access.get('auth_token'):
            raise errors.ProviderError(self.env._('The Twilio connection has no auth token.'), False)
        return access

    def _liwan_connection_access(self, connection, use, closing=False):
        # The only source of provider credentials: every Meta, TikTok and Twilio call and media fetch starts here.
        # A `closing` call only stops what the provider does by itself, so it stays possible while the module is off.
        self.env['liwan.entitlement.service']._liwan_require_external_comms()
        if not closing:
            self._liwan_require_kind(self.kind)
        try:
            return connection._liwan_access(use, closing=closing)
        except integration_errors.ProviderError as error:
            raise errors.ProviderError(str(error), error.retryable, error.code) from error

    def _liwan_meta_connection(self):
        self.ensure_one()
        if self.kind != 'whatsapp':
            return self.env['liwan.integration.connection']
        return self.meta_connection_id if self._liwan_is_twilio() else self.connection_id

    def _liwan_has_meta(self):
        self.ensure_one()
        connection = self._liwan_meta_connection()
        return bool(connection and (
            connection.state == 'connected' if self._liwan_is_twilio() else connection.state != 'disabled'
        ))

    def _liwan_credentials(self):
        """Credentials for direct Meta or TikTok, or the verified Meta management link of a Twilio channel."""
        self.ensure_one()
        if self.kind == 'tiktok':
            return self._liwan_tiktok_credentials(self.connection_id)
        if self._liwan_is_twilio() and not self._liwan_has_meta():
            raise UserError(self.env._('This action needs a verified Meta management connection for the WhatsApp number.'))
        connection = self._liwan_meta_connection()
        access = self._liwan_connection_access(connection, CHANNEL_USES['whatsapp'])
        if not access.get('access_token'):
            raise UserError(self.env._('The connection has no access token.'))
        return Credentials(
            phone_number_id=self.meta_phone_number_id if self._liwan_is_twilio() else self.phone_number_id,
            business_account_id=access['external_id'], access_token=access['access_token'],
        )

    def _liwan_tiktok_credentials(self, connection, closing=False):
        access = self._liwan_connection_access(connection, CHANNEL_USES['tiktok'], closing)
        return tiktok.Credentials(access['external_id'], access['access_token'])

    def _liwan_twilio_sender(self, access, details=False):
        self.ensure_one()
        sender = twilio_sender.find_sender(access, self.phone_number_id)
        if not sender:
            raise errors.ProviderError(self.env._('This WhatsApp number is not a sender on the Twilio account.'), False)
        return twilio_sender.read_sender(access, sender) if details else sender

    def _liwan_validate_provider_destination(self):
        self.ensure_one()
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return  # A demo asks no provider and keeps the row: `create` and `write` must not fail.
        try:
            sender = self._liwan_twilio_sender(self._liwan_twilio_access())
            if self.meta_connection_id:
                credentials = self._liwan_credentials()
                config = sender.get('configuration')
                waba = config.get('waba_id') if isinstance(config, dict) else None
                if (waba and waba != credentials.business_account_id) or (
                    whatsapp.account_phone_number(credentials) != self.phone_number_id
                ):
                    raise ValidationError(self.env._('The Meta account and phone number must match the Twilio sender.'))
        except errors.ProviderError as error:
            raise ValidationError(str(error)) from error

    def _liwan_flush_routing(self):
        self.flush_model(['kind', 'state', 'phone_number_id', 'display_phone_number', 'connection_id'])
        self.env['liwan.integration.connection'].flush_model(['state', 'provider'])

    @api.model
    def _liwan_number_owners(self, numbers):
        """The channel that holds each confirmed WhatsApp number of `numbers` (digits only), keyed by the number.

        The only place the precedence lives. A candidate is a WhatsApp channel that is not disabled, on a connection
        that is not disabled. A usable one (`connected` or `error`: a failed health check is a reading, not a hand-off)
        comes before a draft; then a connected channel (at most one per number, by the unique index), then Twilio (it
        receives the customer's replies), then the lowest id. A draft holds its number only while no usable channel
        does: it takes the customer's messages but cannot send until it is connected. Plain SQL on the inbox's own
        table and the connection state, so the webhook identity reads it without a connection ACL.
        """
        numbers = tuple({number for number in numbers if number})
        if not numbers:
            return {}
        self._liwan_flush_routing()
        self.env.cr.execute(
            'SELECT DISTINCT ON (candidate.number) candidate.number, candidate.id '
            f'FROM (SELECT ({CONFIRMED_PHONE_SQL}) AS number, id, state, connection_id FROM liwan_inbox_channel '
            "      WHERE kind = 'whatsapp' AND state != 'disabled') candidate "
            'JOIN liwan_integration_connection connection ON connection.id = candidate.connection_id '
            "WHERE candidate.number IN %s AND connection.state != 'disabled' "
            'ORDER BY candidate.number, candidate.state IN %s DESC, candidate.state = %s DESC, '
            "connection.provider = 'twilio' DESC, candidate.id",
            [numbers, SENDING_STATES, 'connected'],
        )
        return {number: self.browse(channel_id) for number, channel_id in self.env.cr.fetchall()}

    def _liwan_route(self):
        """What this channel does with its number: send, take customer messages and status reports, run campaigns.

        WhatsApp follows `_liwan_number_owners`: the usable holder of the confirmed number sends (also in `error`: the
        send itself reports a real provider failure) and takes the customer's messages; a draft holder takes them too,
        to be answered once connected. A Meta channel takes its own deliveries; the webhook drops their customer
        messages when Twilio holds the signed number (`has_twilio_sender`). A Meta channel without a confirmed number
        yet cannot be ranked and sends alone. A status report settles an earlier send, so every channel takes its own
        unless it or its connection is disabled. Campaigns need the holder's last check passed on a connected account;
        they wait while it is in `error`. TikTok sends while its account is connected and its channel is connected or
        in `error`.
        """
        self.ensure_one()
        self._liwan_flush_routing()
        self.env.cr.execute(
            f"SELECT channel.state, connection.state, connection.provider = 'twilio', channel.number "
            f'FROM (SELECT ({CONFIRMED_PHONE_SQL}) AS number, state, connection_id FROM liwan_inbox_channel WHERE id = %s) channel '
            'JOIN liwan_integration_connection connection ON connection.id = channel.connection_id',
            [self.id],
        )
        state, connection_state, is_twilio, number = self.env.cr.fetchone()
        statuses = state != 'disabled' and connection_state != 'disabled'
        checked = state == 'connected' and connection_state == 'connected'
        if self.kind == 'tiktok':
            send = state in SENDING_STATES and connection_state == 'connected'
            return Route(send=send, messages=statuses, statuses=statuses, campaigns=send and checked)
        owner = self._liwan_number_owners([number]).get(number) if number else None
        usable = statuses and state in SENDING_STATES
        send = usable and (owner == self if number else True)
        # A Meta delivery's customer messages are dropped per signed number by the webhook's `has_twilio_sender`.
        messages = owner == self if is_twilio else statuses
        return Route(send=send, messages=messages, statuses=statuses, campaigns=send and checked)

    @api.model
    def _liwan_connected_domain(self):
        """The domain of the channels whose last health check passed and whose account is connected."""
        return [('state', '=', 'connected'), ('connection_id.state', '=', 'connected')]

    def _liwan_test_connection(self):
        """Test WhatsApp sender health or TikTok's business profile."""
        self.ensure_one()
        if self.kind == 'tiktok':
            self._liwan_tiktok_test_connection()
        else:
            if self._liwan_is_twilio():
                self._liwan_require_destination_writer(self.owner_company_id)
            self._liwan_refresh_health(register_webhook=self._liwan_is_twilio())

    # webhook identity: it holds no capability in any company, so the account lookups and the webhook secrets come from
    # the integrations service's elevated webhook accessors; the channels are read through the hook group's own rows.
    # The provider signature or the handshake token checked with these values is the webhook's authentication.

    @api.model
    def _liwan_hook_channels(self, kind, external_ids=(), phone_number_ids=()):
        """The active channels of `kind` whose account id or phone number id a delivery names.

        A channel matched by its phone number whose connection is disabled stays in the answer: its connection
        yields no app secret, so the signature check refuses it.
        """
        accounts = self.env['liwan.integration.connection']._liwan_webhook_accounts(USE_PROVIDERS[kind], external_ids)
        matches = [
            match for match in (
                ('connection_id', 'in', [account['id'] for account in accounts]) if accounts else None,
                ('phone_number_id', 'in', [phone for phone in phone_number_ids if PROVIDER_ID.fullmatch(phone)])
                if phone_number_ids else None,
            ) if match
        ]
        if not matches:
            return self.browse()
        return self.search([
            ('kind', '=', kind), ('state', '!=', 'disabled'),
            *['|'] * (len(matches) - 1), *matches,
        ], order='id')

    @api.model
    def _liwan_hook_twilio_channels(self, account_sid, phone_numbers, *, status=False):
        # Resolve both the account and number without granting the hook identity a connection ACL.
        # Each channel takes what its route accepts: a status report settles its own earlier send, a customer message goes
        # to the holder of the number (also while its health check is failing: a 4xx is never retried by Twilio, so the
        # message would be lost), the one whose number the Meta delivery has already dropped.
        accounts = self.env['liwan.integration.connection']._liwan_webhook_accounts('twilio', [account_sid])
        channels = self.search([
            ('kind', '=', 'whatsapp'), ('state', '!=', 'disabled'),
            ('connection_id', 'in', [account['id'] for account in accounts]), ('phone_number_id', 'in', list(phone_numbers)),
        ], order='id')
        decision = 'statuses' if status else 'messages'
        return channels.filtered(lambda channel: getattr(channel._liwan_route(), decision))

    def _liwan_hook_secret(self, name):
        """One decrypted secret of the channel's connection for a webhook check, or None when it is not set."""
        self.ensure_one()
        return self.env['liwan.integration.connection']._liwan_webhook_secret(self.connection_id.id, name)

    @api.model
    def _liwan_hook_verify_tokens(self):
        """The webhook handshake tokens of every active WhatsApp account; the caller compares in constant time."""
        return self.env['liwan.integration.connection']._liwan_webhook_secrets(USE_PROVIDERS['whatsapp'], 'verify_token')

    def _liwan_auto_message(self, purpose):
        """The welcome or away message of the channel (empty when none is set)."""
        self.ensure_one()
        return self.auto_message_ids.filtered(lambda message: message.purpose == purpose)

    def _liwan_set_auto_message(self, purpose, content):
        """Store the welcome or away content (model values; None removes it)."""
        self.ensure_one()
        Auto = self.env['liwan.inbox.auto.message']
        if self[f'{purpose}_enabled']:
            Auto._liwan_check_twilio_content(self, content)
        Auto._liwan_upsert(self._liwan_auto_message(purpose), {'purpose': purpose, 'channel_id': self.id}, content)

    def _liwan_fill_automation(self, welcome, away):
        """Set the welcome and away messages that the channel does not have yet (a sector preset); they stay as switched."""
        self.ensure_one()
        for purpose, content in (('welcome', welcome), ('away', away)):
            if content and not self._liwan_auto_message(purpose):
                self._liwan_set_auto_message(purpose, content)
