# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The company's lines and extensions (design sections 5, 8).

Every route needs the feature, the current company and ``telephony.manage`` to write, and ``telephony.use`` to read
(except ``/lines/host-info``, which is a manager setup aid). A write names the field it refuses: an unknown key, a wrong
type and an out-of-range value each answer 422 ``invalid``. No provider or gateway password is stored in Odoo:
``authPassword`` is write-only, forwarded straight to ``pbx-agent`` on sync, and never persisted or returned. A number
routed to a queue also needs the queues feature.
"""
import logging
import re

from psycopg2 import IntegrityError

from odoo import Command, fields, http
from odoo.exceptions import MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    get_visible_record,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_telephony.models.agent_client import AGENT_BAD_ANSWER
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    IVR_FEATURE,
    QUEUES_FEATURE,
)
from odoo.addons.liwan_telephony.models.telephony_extension import EXTENSION_NUMBER
from odoo.addons.liwan_telephony.models.telephony_line import (
    AUTH_METHODS,
    CONCURRENT_MAX,
    CONCURRENT_MIN,
    DIAL_PREFIX_MAX_DIGITS,
    DID_DESTINATION_TYPES,
    E164,
    HOST_MAX_LENGTH,
    KINDS,
    NAME_MAX_LENGTH,
    PASSWORD_MAX_LENGTH,
    PORT_MAX,
    PORT_MIN,
    PROVIDER_HOST,
    STATE_DETAIL_MAX_LENGTH,
    USERNAME_MAX_LENGTH,
)
from odoo.addons.liwan_telephony.models.telephony_queue import ANNOUNCEMENTS
from odoo.addons.liwan_telephony.serializers.telephony_extension import (
    dump_extension,
    dump_extensions,
)
from odoo.addons.liwan_telephony.serializers.telephony_line import (
    dump_line,
    dump_line_write,
    dump_lines,
)

_logger = logging.getLogger(__name__)

LINE_KEYS = frozenset({
    'name', 'kind', 'authMethod', 'providerHost', 'providerPort', 'authUsername', 'authPassword',
    'numbers', 'outboundFormat', 'callerId', 'maxConcurrent', 'isDefaultOutbound',
})
LINE_NUMBER_KEYS = frozenset({'number', 'destination', 'followBusinessHours'})
# The member of a destination write that names the target of each type; a hang-up has none.
DESTINATION_MEMBERS = {
    'extension': 'extensionId',
    'queue': 'queueId',
    'announcement': 'announcement',
    'external': 'number',
    'hangup': None,
}
# The model each record target of a destination is looked up in.
DESTINATION_MODELS = {'extension': 'liwan.telephony.extension', 'queue': 'liwan.telephony.queue'}
TEST_RESULT_STATES = frozenset({'connected', 'unregistered', 'failed'})
USERNAME_FORBIDDEN = frozenset(';\'"@:/')
EXTENSION_KEYS = frozenset({'number', 'userId'})
EXTENSION_PATCH_KEYS = frozenset({'userId', 'active'})
EXTENSION_NUMBER_PATTERN = re.compile(EXTENSION_NUMBER)
E164_EXAMPLE = 'for example +966501234567'
UNIQUE_VIOLATION = '23505'
DUPLICATE_EXTENSION = 'An extension with this number already exists.'


def _refuse(field, message):
    raise ApiError(422, 'invalid', message, field=field)


def _no_extra_keys(payload, keys):
    extra = sorted(set(payload) - keys)
    if extra:
        _refuse(extra[0], 'field %r is not writable' % extra[0])


def _choice(value, selection, field):
    if not isinstance(value, str) or value not in dict(selection):
        _refuse(field, f'{field} must be one of {", ".join(dict(selection))}')
    return value


def _range(value, low, high, field):
    if type(value) is not int or not low <= value <= high:
        _refuse(field, f'{field} must be between {low} and {high}')
    return value


def _host(value):
    if not isinstance(value, str) or len(value) > HOST_MAX_LENGTH or not PROVIDER_HOST.fullmatch(value):
        _refuse('providerHost', 'providerHost must be a host name or an IPv4 address')
    return value


def _username(value):
    if not isinstance(value, str):
        _refuse('authUsername', f'authUsername must be a string up to {USERNAME_MAX_LENGTH} characters')
    cleaned = value.strip()
    if not cleaned:
        return False
    if (
        len(cleaned) > USERNAME_MAX_LENGTH
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 or ch in USERNAME_FORBIDDEN for ch in cleaned)
    ):
        _refuse(
            'authUsername',
            f'authUsername must be at most {USERNAME_MAX_LENGTH} characters without spaces or SIP punctuation',
        )
    return cleaned


def _dial_prefix(value):
    if (
        not isinstance(value, str) or len(value) > DIAL_PREFIX_MAX_DIGITS
        or (value and not (value.isascii() and value.isdecimal()))
    ):
        _refuse('outboundFormat', f'outboundFormat must be at most {DIAL_PREFIX_MAX_DIGITS} digits')
    return value


def _e164(field):
    def check(value):
        if not isinstance(value, str) or not E164.fullmatch(value):
            _refuse(field, f'{field} must be in E.164, {E164_EXAMPLE}')
        return value
    return check


def parse_destination(value, types, field):
    """``(type, target)`` of a destination write whose type is one of ``types``, or 422 naming ``field``.

    The write carries ``type`` and exactly the member that type names. A record target is an extension or a queue of
    the current company, archived or not; the target of a hang-up is None.
    """
    if not isinstance(value, dict):
        _refuse(field, f'{field} must be a destination')
    kind = _choice(value.get('type'), types, field)
    member = DESTINATION_MEMBERS[kind]
    if set(value) != {'type', member} - {None}:
        _refuse(field, f'a {kind} destination carries type' + (f' and {member}' if member else ' alone'))
    if kind == 'queue':
        request.env['liwan.entitlement.service'].require(QUEUES_FEATURE)
    if member is None:
        return kind, None
    target = value[member]
    if kind in DESTINATION_MODELS:
        if type(target) is not int or target <= 0 or not request.env[DESTINATION_MODELS[kind]].with_context(
            active_test=False,
        ).search_count([('id', '=', target), ('company_id', '=', request.env.company.id)]):
            _refuse(field, f'{member} must name a record of the current company')
    elif kind == 'announcement':
        _choice(target, ANNOUNCEMENTS, field)
    elif not isinstance(target, str) or not E164.fullmatch(target):
        _refuse(field, f'{member} must be in E.164, {E164_EXAMPLE}')
    return kind, target


def _numbers(value, following):
    """The number entries of a write; ``following`` is the numbers of the line that already follow the business hours.

    Turning the opt-in on needs the IVR feature; keeping or clearing it does not, so a line stays editable once the
    feature is withdrawn.
    """
    if not isinstance(value, list):
        _refuse('numbers', f'numbers must be a list of number entries, each in E.164, {E164_EXAMPLE}')
    seen = set()
    entries = []
    for item in value:
        if not isinstance(item, dict) or not set(item).issubset(LINE_NUMBER_KEYS):
            _refuse('numbers', 'every number entry must carry number and destination')
        number = item.get('number')
        if not isinstance(number, str) or not E164.fullmatch(number):
            _refuse('numbers', f'every number must be in E.164, {E164_EXAMPLE}')
        if number in seen:
            _refuse('numbers', 'a number appears twice')
        seen.add(number)
        follows = item.get('followBusinessHours', False)
        if type(follows) is not bool:
            _refuse('numbers', request.env._('followBusinessHours must be a boolean'))
        if follows and number not in following:
            request.env['liwan.entitlement.service'].require(IVR_FEATURE)
        destination = item.get('destination')
        kind, target = (
            (False, None) if destination is None
            else parse_destination(destination, DID_DESTINATION_TYPES, 'numbers')
        )
        entries.append({
            'number': number,
            'follow_business_hours': follows,
            'destination_type': kind,
            'extension_id': target if kind == 'extension' else False,
            'queue_id': target if kind == 'queue' else False,
        })
    return entries


def _nullable(payload, key, check):
    """``null`` clears the field; any other value goes through ``check``."""
    return False if payload[key] is None else check(payload[key])


def _parse_host_info(answer):
    static_address = answer.get('static_address')
    sip_host = answer.get('sip_host')
    sip_port = answer.get('sip_port')
    return {
        'agentConfigured': True,
        'staticAddress': static_address.strip() or None if isinstance(static_address, str) else None,
        'sipHost': sip_host.strip() or None if isinstance(sip_host, str) else None,
        'sipPort': sip_port if type(sip_port) is int and PORT_MIN <= sip_port <= PORT_MAX else None,
    }


def parse_line(payload, creating, line=None):
    """Return ``(values, auth_password, set_default)`` for a line create or patch.

    On create the name is required and ``isDefaultOutbound: True`` is refused (a line must pass a connection test first).
    On patch, changing any connection field resets ``state`` to ``untested`` and clears ``is_default_outbound``.
    ``authPassword`` is accepted only for SIP trunks using credentials authentication and is never placed in ``values``.
    """
    _no_extra_keys(payload, LINE_KEYS)
    values = {}
    if creating or 'name' in payload:
        if creating and 'name' not in payload:
            _refuse('name', 'A line needs a name.')
        name = payload['name']
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > NAME_MAX_LENGTH:
            _refuse('name', f'name must be 1 to {NAME_MAX_LENGTH} characters')
        values['name'] = name.strip()
    if 'kind' in payload:
        values['kind'] = _choice(payload['kind'], KINDS, 'kind')
        if not creating:
            new_mode = 'a' if values['kind'] == 'sip_trunk' else 'b'
            if new_mode != line.mode:
                _refuse('kind', 'Create a new line to switch between a SIP trunk and a gateway.')
    if 'authMethod' in payload:
        values['auth_method'] = _choice(payload['authMethod'], AUTH_METHODS, 'authMethod')
    if 'providerHost' in payload:
        values['provider_host'] = _nullable(payload, 'providerHost', _host)
    if 'providerPort' in payload:
        values['provider_port'] = _range(payload['providerPort'], PORT_MIN, PORT_MAX, 'providerPort')
    if 'authUsername' in payload:
        values['auth_username'] = _nullable(payload, 'authUsername', _username)
    if 'numbers' in payload:
        following = frozenset(line.number_ids.filtered('follow_business_hours').mapped('number')) if line else frozenset()
        entries = _numbers(payload['numbers'], following)
        existing = {row.number: row for row in line.number_ids} if line else {}
        retained = {entry['number'] for entry in entries}
        values['number_ids'] = [
            *[Command.delete(row.id) for number, row in existing.items() if number not in retained],
            *[Command.update(existing[entry['number']].id, entry) if entry['number'] in existing else Command.create(entry) for entry in entries],
        ]
    if 'outboundFormat' in payload:
        values['outbound_format'] = _nullable(payload, 'outboundFormat', _dial_prefix) or False
    if 'callerId' in payload:
        values['caller_id'] = _nullable(payload, 'callerId', _e164('callerId'))
    if 'maxConcurrent' in payload:
        values['max_concurrent'] = _range(payload['maxConcurrent'], CONCURRENT_MIN, CONCURRENT_MAX, 'maxConcurrent')

    effective_kind = values.get('kind', 'sip_trunk' if creating else line.kind)
    effective_auth = values.get('auth_method', 'credentials' if creating else line.auth_method)
    auth_password = None
    if 'authPassword' in payload and payload['authPassword'] is not None:
        if effective_kind != 'sip_trunk' or effective_auth != 'credentials':
            _refuse('authPassword', 'authPassword is only accepted for SIP trunks with credentials authentication')
        raw_password = payload['authPassword']
        if (
            not isinstance(raw_password, str)
            or not raw_password.strip()
            or len(raw_password) > PASSWORD_MAX_LENGTH
            or '\r' in raw_password
            or '\n' in raw_password
        ):
            _refuse('authPassword', f'authPassword must be 1 to {PASSWORD_MAX_LENGTH} single-line characters')
        auth_password = raw_password

    if 'isDefaultOutbound' in payload and type(payload['isDefaultOutbound']) is not bool:
        _refuse('isDefaultOutbound', 'isDefaultOutbound must be a boolean')

    set_default = False
    if creating:
        if payload.get('isDefaultOutbound') is True:
            _refuse('isDefaultOutbound', 'A new line must pass a connection test before becoming the default outbound line.')
        if 'isDefaultOutbound' in payload:
            values['is_default_outbound'] = False
    else:
        connection_changed = (
            auth_password is not None
            or ('kind' in values and values['kind'] != line.kind)
            or ('auth_method' in values and values['auth_method'] != line.auth_method)
            or ('provider_host' in values and (values['provider_host'] or False) != (line.provider_host or False))
            or ('provider_port' in values and values['provider_port'] != line.provider_port)
            or ('auth_username' in values and (values['auth_username'] or False) != (line.auth_username or False))
        )
        effective_state = 'untested' if connection_changed else line.state
        if 'isDefaultOutbound' in payload:
            if payload['isDefaultOutbound'] is True:
                if effective_state != 'connected':
                    _refuse('isDefaultOutbound', 'A line must be connected before it can be the default outbound line.')
                set_default = True
            else:
                values['is_default_outbound'] = False
        if connection_changed:
            values['state'] = 'untested'
            values['state_detail'] = False
            values['is_default_outbound'] = False

    return values, auth_password, set_default


def _extension_user(user_id):
    """The active internal user of the current company that ``userId`` names, or 422 naming ``userId``.

    Vendor support answers like an outsider: it administers the phones and answers none.
    """
    if type(user_id) is not int or user_id <= 0:
        _refuse('userId', 'userId must be a user id')
    user = request.env['res.users'].search([
        ('id', '=', user_id), ('active', '=', True), ('share', '=', False),
        ('company_ids', 'in', request.env.company.ids),
    ], limit=1)
    if not user or request.env['liwan.access.service']._liwan_is_vendor_support(user):
        raise ApiError(
            422, 'invalid', 'The user is not an active internal user of the current company.', field='userId',
            details={'reason': 'telephony_user_not_eligible'},
        )
    return user


class TelephonyLinesController(http.Controller):

    @http.route('/api/v1/telephony/lines', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='read')
    @requires_capability('telephony.use')
    def list_lines(self, **_):
        lines = request.env['liwan.telephony.line'].search([])
        return {'items': dump_lines(lines), 'total': len(lines)}

    @http.route('/api/v1/telephony/lines/host-info', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='read')
    @requires_capability('telephony.manage')
    def line_host_info(self, **_):
        agent = request.env['liwan.telephony.agent']
        if not agent._liwan_is_configured():
            return {'agentConfigured': False, 'staticAddress': None, 'sipHost': None, 'sipPort': None}
        try:
            answer = agent._liwan_request('GET', '/lines/info')
        except ApiError as error:
            _logger.warning(
                'liwan_telephony: could not fetch line host info for database %s: %s',
                request.env.cr.dbname, error.message,
            )
            return {'agentConfigured': True, 'staticAddress': None, 'sipHost': None, 'sipPort': None}
        return _parse_host_info(answer)

    @http.route('/api/v1/telephony/lines/<int:line_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='read')
    @requires_capability('telephony.use')
    def get_line(self, line_id, **_):
        return dump_line(get_visible_record('liwan.telephony.line', line_id))

    @http.route('/api/v1/telephony/lines', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def create_line(self, **payload):
        values, auth_password, _set_default = parse_line(payload, creating=True)
        line = request.env['liwan.telephony.line'].create(values)
        line.flush_recordset()
        provisioning = None
        agent = request.env['liwan.telephony.agent']
        if auth_password is not None:
            line._liwan_push_routing_dependencies(after_commit=False)
            agent._liwan_request(
                'PUT', f'/lines/{line.id}', line._liwan_agent_payload(auth_password=auth_password),
            )
        elif agent._liwan_is_configured():
            if line.mode == 'b':
                try:
                    line._liwan_push_routing_dependencies(after_commit=False)
                    answer = agent._liwan_request(
                        'PUT', f'/lines/{line.id}', line._liwan_agent_payload(generate_credentials=True),
                    )
                except ApiError as error:
                    _logger.warning(
                        'liwan_telephony: could not provision gateway line %s of database %s: %s',
                        line.id, request.env.cr.dbname, error.message,
                    )
                else:
                    provisioning = line._liwan_extract_provisioning(answer)
                    if provisioning:
                        line.write({'auth_username': provisioning['deviceUsername']})
                        line._liwan_record_support_credentials(reset=False)
            else:
                line._liwan_queue_agent_push()
        return dump_line_write(line, provisioning)

    @http.route('/api/v1/telephony/lines/<int:line_id>', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def patch_line(self, line_id, **payload):
        """A line of the current company; another company's line answers like a missing one."""
        line = get_visible_record('liwan.telephony.line', line_id)
        values, auth_password, set_default = parse_line(payload, creating=False, line=line)
        if values:
            line.write(values)
        if set_default:
            line._liwan_set_default_outbound()
        if values or set_default:
            line.flush_recordset()
        agent = request.env['liwan.telephony.agent']
        if auth_password is not None:
            line._liwan_push_routing_dependencies(after_commit=False)
            agent._liwan_request(
                'PUT', f'/lines/{line.id}', line._liwan_agent_payload(auth_password=auth_password),
            )
        elif agent._liwan_is_configured():
            line._liwan_queue_agent_push()
        return dump_line_write(line, None)

    @http.route('/api/v1/telephony/lines/<int:line_id>', type='json2', auth='user', methods=['DELETE'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def delete_line(self, line_id, **_):
        line = get_visible_record('liwan.telephony.line', line_id)
        deleted_id = line.id
        line._liwan_queue_agent_delete(deleted_id)
        line.unlink()
        return {'deleted': True, 'id': deleted_id}

    @http.route('/api/v1/telephony/lines/<int:line_id>/test', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def test_line(self, line_id, **_):
        """Sync the line to ``pbx-agent``, run a connectivity test, and record its result."""
        line = get_visible_record('liwan.telephony.line', line_id)
        agent = request.env['liwan.telephony.agent']
        line._liwan_push_routing_dependencies(after_commit=False)
        synced = agent._liwan_request('PUT', f'/lines/{line.id}', {**line._liwan_agent_payload(), 'reload_gateway': True})
        if synced.get('gateway_reload_pending') is True:
            # The trunk is still being reloaded: FreeSWITCH may not have the gateway yet, or still hold the old one, so a
            # test now would report a state that is not this line's. Not registered yet is the honest answer.
            state = 'unregistered'
            detail = request.env._('The trunk is still being reloaded. Test the line again in a few moments.')
        else:
            answer = agent._liwan_request('POST', f'/lines/{line.id}/test', {'database': request.env.cr.dbname})
            state = answer.get('state')
            if state not in TEST_RESULT_STATES:
                raise ApiError(502, 'bad_gateway', AGENT_BAD_ANSWER)
            detail = answer.get('detail')
            if detail is not None and not isinstance(detail, str):
                raise ApiError(502, 'bad_gateway', AGENT_BAD_ANSWER)
        line.write({
            'state': state,
            'state_detail': detail[:STATE_DETAIL_MAX_LENGTH] if detail else False,
            'last_tested_at': fields.Datetime.now(),
        })
        default_changed = False
        if state == 'connected' and line.active:
            has_default = request.env['liwan.telephony.line'].search_count([
                ('company_id', '=', request.env.company.id),
                ('is_default_outbound', '=', True),
            ])
            if not has_default:
                line._liwan_set_default_outbound()
                default_changed = True
        elif line.is_default_outbound:
            line.write({'is_default_outbound': False})
            default_changed = True
        if default_changed:
            line._liwan_push_routing_dependencies(after_commit=False)
            agent._liwan_request('PUT', f'/lines/{line.id}', line._liwan_agent_payload())
        return dump_line(line)

    @http.route('/api/v1/telephony/lines/<int:line_id>/rotate-credentials', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def rotate_line_credentials(self, line_id, **_):
        """Generate fresh gateway credentials on ``pbx-agent`` and return them once."""
        line = get_visible_record('liwan.telephony.line', line_id)
        if line.mode != 'b':
            _refuse('mode', 'Only gateway lines use generated device credentials.')
        line.write({'state': 'untested', 'state_detail': False, 'is_default_outbound': False})
        line.flush_recordset()
        agent = request.env['liwan.telephony.agent']
        line._liwan_push_routing_dependencies(after_commit=False)
        answer = agent._liwan_request(
            'PUT', f'/lines/{line.id}', line._liwan_agent_payload(generate_credentials=True),
        )
        provisioning = line._liwan_extract_provisioning(answer)
        if not provisioning:
            raise ApiError(502, 'bad_gateway', AGENT_BAD_ANSWER)
        line.write({'auth_username': provisioning['deviceUsername']})
        line._liwan_record_support_credentials(reset=True)
        return dump_line_write(line, provisioning)

    @http.route('/api/v1/telephony/extensions', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='read')
    @requires_capability('telephony.use')
    def list_extensions(self, **_):
        extensions = request.env['liwan.telephony.extension'].with_context(active_test=False).search(
            [], order='number, id',
        )
        return {'items': dump_extensions(extensions), 'total': len(extensions)}

    @http.route('/api/v1/telephony/extensions', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def create_extension(self, **payload):
        """A new extension of the current company, within the tenant's extension limit."""
        _no_extra_keys(payload, EXTENSION_KEYS)
        number = payload.get('number')
        if not isinstance(number, str) or not EXTENSION_NUMBER_PATTERN.fullmatch(number):
            _refuse('number', 'number must be 2 to 10 digits')
        Extension = request.env['liwan.telephony.extension']
        if Extension.with_context(active_test=False).search_count([('number', '=', number)]):
            _refuse('number', DUPLICATE_EXTENSION)
        values = {'number': number}
        if payload.get('userId') is not None:
            values['user_id'] = _extension_user(payload['userId']).id
        # The limit is claimed under the tenant profile lock before the row exists.
        request.env['liwan.entitlement.service']._liwan_claim_extensions(1)
        try:
            with request.env.cr.savepoint():
                extension = Extension.create(values)
                extension.flush_recordset()
        except IntegrityError as error:
            if error.pgcode == UNIQUE_VIOLATION:
                _refuse('number', DUPLICATE_EXTENSION)
            raise
        agent = request.env['liwan.telephony.agent']
        if agent._liwan_is_configured():
            agent._liwan_request('PUT', f'/extensions/{extension.number}', {
                'database': request.env.cr.dbname,
                'company_id': extension.company_id.id,
                'active': True,
            })
        return dump_extension(extension)

    @http.route('/api/v1/telephony/extensions/<int:extension_id>', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def patch_extension(self, extension_id, **payload):
        """Update an extension's user or active flag in the current company, keeping the agent in sync."""
        extension = request.env['liwan.telephony.extension'].with_context(active_test=False).search(
            [('id', '=', extension_id), ('company_id', '=', request.env.company.id)], limit=1,
        )
        if not extension:
            raise MissingError(request.env._('Record does not exist'))
        _no_extra_keys(payload, EXTENSION_PATCH_KEYS)
        values = {}
        if 'userId' in payload:
            values['user_id'] = False if payload['userId'] is None else _extension_user(payload['userId']).id
        if 'active' in payload:
            if type(payload['active']) is not bool:
                _refuse('active', 'active must be a boolean')
            values['active'] = payload['active']
        was_active = bool(extension.active)
        next_active = values.get('active', was_active)
        old_user_id = extension.user_id.id or False
        next_user_id = values.get('user_id', old_user_id)
        if not was_active and next_active:
            request.env['liwan.entitlement.service']._liwan_claim_extensions(1)
        if values:
            # Write and flush in Odoo before notifying Asterisk so read-only / ORM refusals never touch Asterisk,
            # while an agent error rolls back this request's savepoint cleanly.
            extension.write(values)
            extension.flush_recordset()
        agent = request.env['liwan.telephony.agent']
        if agent._liwan_is_configured():
            if was_active and not next_active:
                agent._liwan_request('DELETE', f'/extensions/{extension.number}')
            elif not was_active and next_active and not int(extension.routing_revision):
                # Configured seats were provisioned and reset atomically by the model before this handoff.
                agent._liwan_request('PUT', f'/extensions/{extension.number}', {
                    'database': request.env.cr.dbname,
                    'company_id': extension.company_id.id,
                    'active': True,
                })
            elif was_active and next_active and old_user_id and next_user_id != old_user_id:
                agent._liwan_request('DELETE', f'/registration/{extension.number}')
            if was_active != next_active:
                routed_lines = request.env['liwan.telephony.line'].search([
                    ('company_id', '=', request.env.company.id),
                    ('number_ids.extension_id', '=', extension.id),
                ])
                for line in routed_lines:
                    line._liwan_queue_agent_push()
                member_queues = request.env['liwan.telephony.queue'].with_context(active_test=False).search([
                    ('company_id', '=', request.env.company.id),
                    ('member_ids.extension_id', '=', extension.id),
                ])
                for queue in member_queues:
                    queue._liwan_queue_agent_push()
        return dump_extension(extension)
