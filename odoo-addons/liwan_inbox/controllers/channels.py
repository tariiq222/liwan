# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    error_response,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_inbox.controllers.helpers import (
    check_fields,
    find_one,
    get_channel,
    no_content,
    not_found,
    parse_provider_id,
    parse_text,
    reject,
    require_in_working_company,
    require_team_module,
    unique_as_invalid,
)
from odoo.addons.liwan_inbox.models.access_service import (
    CATALOG_MANAGE,
    MANAGE_AUTOMATION,
    MANAGE_CHANNELS,
    MANAGE_FLOWS,
    MANAGE_TEMPLATES,
    READ,
)
from odoo.addons.liwan_inbox.models.channel_tiktok import TikTokStopRefused
from odoo.addons.liwan_inbox.models.constants import (
    AUTOMATION_FEATURE,
    CATALOG_FEATURE,
    CHANNEL_FEATURES,
    CHANNEL_USES,
    FLOWS_FEATURE,
    INBOX_FEATURE,
    TWILIO_PHONE,
    TWILIO_USE,
    WHATSAPP_FEATURE,
)
from odoo.addons.liwan_inbox.models.integration_registry import CHANNEL_PROVIDERS
from odoo.addons.liwan_inbox.serializers.settings import (
    dump_channel,
    dump_channel_work,
    dump_connection,
    dump_event,
)

# The channels a page may pick from, by the capability and feature that give a user work on them (reading conversations included).
WORK_SCOPES = (
    (READ, INBOX_FEATURE), (MANAGE_TEMPLATES, WHATSAPP_FEATURE), (MANAGE_FLOWS, FLOWS_FEATURE), (MANAGE_AUTOMATION, AUTOMATION_FEATURE), (CATALOG_MANAGE, CATALOG_FEATURE),
)
META_FIELDS = {'meta_connection_id', 'meta_phone_number_id'}
CREATE_FIELDS = {'name', 'kind', 'team_id', 'connection_id', 'phone_number_id'} | META_FIELDS
PATCH_FIELDS = {'name', 'team_id', 'state'} | META_FIELDS
KINDS = tuple(CHANNEL_PROVIDERS)


def parse_connection(payload, field, providers, company):
    """The connected account of a supported provider held by this company."""
    connection = find_one('liwan.integration.connection', payload[field], field, company)
    if connection.provider not in providers or connection.state != 'connected':
        reject(f'{field} must name a connected {" or ".join(providers)} account of the current company', field)
    return connection


def parse_meta_management(payload, is_twilio, company):
    supplied = META_FIELDS & payload.keys()
    if not supplied:
        return {}
    if not is_twilio:
        reject('Meta management settings are available for Twilio channels', sorted(supplied)[0])
    if supplied != META_FIELDS:
        reject('Supply both Meta management fields together', next(iter(META_FIELDS - supplied)))
    if payload['meta_connection_id'] is None and payload['meta_phone_number_id'] is None:
        return dict.fromkeys(META_FIELDS, False)
    return {
        'meta_connection_id': parse_connection(payload, 'meta_connection_id', ('meta',), company).id,
        'meta_phone_number_id': parse_provider_id(payload, 'meta_phone_number_id'),
    }


def parse_create(payload):
    """The values of a new channel; 422 on any bad field."""
    check_fields(payload, CREATE_FIELDS, required=('name', 'kind', 'connection_id'))
    kind = payload['kind']
    if kind not in KINDS:
        reject(f'kind must be one of {", ".join(KINDS)}', 'kind')
    if (kind == 'whatsapp') != ('phone_number_id' in payload):
        reject('phone_number_id is required for a whatsapp channel and refused for a tiktok one', 'phone_number_id')
    company = request.env.company
    connection = parse_connection(payload, 'connection_id', CHANNEL_PROVIDERS[kind], company)
    is_twilio = connection.provider == 'twilio'
    values = {
        'name': parse_text(payload, 'name', 128), 'kind': kind, 'connection_id': connection.id,
        **parse_team(payload, company), **parse_meta_management(payload, is_twilio, company),
    }
    if is_twilio:
        phone = payload['phone_number_id']
        if not isinstance(phone, str) or not TWILIO_PHONE.fullmatch(phone):
            reject('phone_number_id must be a Twilio number in E.164 format', 'phone_number_id')
        values['phone_number_id'] = phone
    elif kind == 'whatsapp':
        values['phone_number_id'] = parse_provider_id(payload, 'phone_number_id')
    else:
        # A TikTok channel is its account: the connected account is the channel's state from the start.
        values['state'] = 'connected'
    return values


def parse_team(payload, company, current_id=False):
    """The team values of a payload: a team of `company`, the channel's own company.

    `current_id` is the team the channel has; naming another one needs the team module.
    """
    if 'team_id' not in payload:
        return {}
    if payload['team_id'] is None:
        return {'team_id': False}
    team_id = find_one('liwan.inbox.team', payload['team_id'], 'team_id', company).id
    require_team_module(team_id, current_id)
    return {'team_id': team_id}


def parse_patch(channel, payload):
    """The values of a channel patch; 422 on any bad field."""
    check_fields(payload, PATCH_FIELDS)
    if META_FIELDS & payload.keys():
        channel._liwan_require_destination_writer(channel.owner_company_id)
    values = {
        **parse_team(payload, channel.owner_company_id, channel.team_id.id),
        **parse_meta_management(payload, channel._liwan_is_twilio(), channel.owner_company_id),
    }
    if 'name' in payload:
        values['name'] = parse_text(payload, 'name', 128)
    if 'state' in payload:
        if payload['state'] != 'disabled':
            reject('state can only be set to disabled; a passing connection test connects the channel', 'state')
        values['state'] = payload['state']
    return values


class ChannelController(http.Controller):

    @http.route('/api/v1/inbox/channels', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', operation='read')
    @requires_capability(MANAGE_CHANNELS)
    def list_channels(self, **_):
        limit, offset = parse_page(request.httprequest.args)
        Channel = request.env['liwan.inbox.channel']
        companies = request.env['liwan.access.service']._liwan_capability_company_ids((MANAGE_CHANNELS,))
        domain = [('owner_company_id', 'in', companies)]
        return {
            'items': [dump_channel(c) for c in Channel.search(domain, limit=limit, offset=offset)],
            'total': Channel.search_count(domain),
        }

    @http.route('/api/v1/inbox/channels/accounts', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', operation='read')
    @requires_capability(MANAGE_CHANNELS)
    def list_accounts(self, **_):
        """The provider accounts of the current company a new channel of `kind` may serve (no integrations capability needed)."""
        kind = request.httprequest.args.get('kind')
        if kind not in KINDS:
            reject(f'kind must be one of {", ".join(KINDS)}', 'kind')
        require_in_working_company(MANAGE_CHANNELS)
        request.env['liwan.entitlement.service'].require_read(CHANNEL_FEATURES[kind])
        Connection = request.env['liwan.integration.connection']
        accounts = Connection._liwan_for_use(CHANNEL_USES[kind])
        if kind == 'whatsapp':
            accounts |= Connection._liwan_for_use(TWILIO_USE)
        return {'items': [dump_connection(account) for account in accounts], 'total': len(accounts)}

    @http.route('/api/v1/inbox/channels/work', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', operation='read')
    @requires_capability(READ, MANAGE_TEMPLATES, MANAGE_FLOWS, MANAGE_AUTOMATION, CATALOG_MANAGE, match='any')
    def list_work_channels(self, **_):
        """The channels the caller works on (conversations, templates, forms, automation or the catalog), as minimal references.

        The channel list itself needs the channels capability; this one names only what a conversation filter or a template, form,
        automation or catalog page needs to pick a channel, for the companies where the caller holds that work's capability
        and the matching sub-feature is readable.
        """
        limit, offset = parse_page(request.httprequest.args)
        entitlement = request.env['liwan.entitlement.service']
        companies = {
            company_id
            for capability, feature in WORK_SCOPES
            if entitlement._liwan_feature_read(feature)
            for company_id in request.env['liwan.access.service']._liwan_capability_company_ids((capability,))
        }
        domain = [('owner_company_id', 'in', sorted(companies))]
        Channel = request.env['liwan.inbox.channel']
        return {
            'items': [dump_channel_work(c) for c in Channel.search(domain, limit=limit, offset=offset)],
            'total': Channel.search_count(domain),
        }

    @http.route('/api/v1/inbox/channels/<int:channel_id>/events', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', operation='read')
    @requires_capability(MANAGE_CHANNELS)
    def list_channel_events(self, channel_id, **_):
        """The channel's deliveries in one state, failed ones by default: what an operator may re-run."""
        channel = get_channel(channel_id, MANAGE_CHANNELS)
        state = request.httprequest.args.get('state') or 'failed'
        if state not in ('pending', 'done', 'failed'):
            reject('state must be pending, done or failed', 'state')
        limit, offset = parse_page(request.httprequest.args)
        Event = request.env['liwan.inbox.event']
        domain = [('channel_id', '=', channel.id), ('state', '=', state)]
        return {
            'items': [dump_event(e) for e in Event.search(domain, order='create_date desc, id desc', limit=limit, offset=offset)],
            'total': Event.search_count(domain),
        }

    @http.route('/api/v1/inbox/events/<int:event_id>/retry', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_CHANNELS)
    def retry_event(self, event_id, **_):
        """Give a failed delivery a fresh set of attempts; a stored message is skipped by its provider id."""
        event = request.env['liwan.inbox.event'].search([('id', '=', event_id)], limit=1)
        if not event:
            raise not_found()
        get_channel(event.channel_id.id, MANAGE_CHANNELS)
        if event.state != 'failed':
            raise ApiError(422, 'invalid', 'only a failed delivery can be retried')
        event._liwan_reprocess()
        return dump_event(event)

    @http.route('/api/v1/inbox/channels', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_CHANNELS)
    def create_channel(self, **payload):
        require_in_working_company(MANAGE_CHANNELS)
        values = parse_create(payload)
        taken = ('connection_id', 'this TikTok account already has a channel', None) if values['kind'] == 'tiktok' else (
            'phone_number_id', 'this phone number id is already connected', 'inbox_phone_number_taken',
        )
        with unique_as_invalid(*taken):
            channel = request.env['liwan.inbox.channel'].create(values)
        if channel.kind == 'tiktok':
            # A shared-SaaS tenant registers the account with the relay so deliveries reach it (D13); the cron retries
            # an unreachable relay, and a direct-webhook tenant makes no relay call at all. The account then imports
            # its history (D11).
            channel._liwan_tiktok_bind()
            channel._liwan_tiktok_queue_first_sync()
        return dump_channel(channel)

    @http.route('/api/v1/inbox/channels/<int:channel_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', operation='read')
    @requires_capability(MANAGE_CHANNELS)
    def read_channel(self, channel_id, **_):
        return dump_channel(get_channel(channel_id, MANAGE_CHANNELS))

    @http.route('/api/v1/inbox/channels/<int:channel_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_CHANNELS)
    def patch_channel(self, channel_id, **payload):
        channel = get_channel(channel_id, MANAGE_CHANNELS)
        channel.write(parse_patch(channel, payload))
        return dump_channel(channel)

    @http.route('/api/v1/inbox/channels/<int:channel_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_CHANNELS)
    def delete_channel(self, channel_id, **_):
        channel = get_channel(channel_id, MANAGE_CHANNELS)
        try:
            with request.env.cr.savepoint():
                channel.unlink()
        except TikTokStopRefused as refusal:
            # Returned, not raised: what TikTok switched off before it refused is stored, and the cron restores it.
            request.env['liwan.inbox.tiktok.pause']._liwan_replace(refusal.pauses)
            return error_response(refusal.status, refusal.code, refusal.message, refusal.field, refusal.details)
        return no_content()

    @http.route('/api/v1/inbox/channels/<int:channel_id>/test', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_CHANNELS)
    def test_channel(self, channel_id, **_):
        channel = get_channel(channel_id, MANAGE_CHANNELS)
        channel._liwan_test_connection()
        return dump_channel(channel)
