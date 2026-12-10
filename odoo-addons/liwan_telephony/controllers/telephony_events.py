# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The machine route: one event at a time, from the company's ``pbx-agent`` (design 4.5, D5).

It is not a user route. The caller proves it is the agent of *this* database with the derived key the design fixes in
12.6: ``hex(HMAC-SHA256(root, label + "\\n" + database))``. The root never reaches the agent; only the derived value
does.

The contract is the agent's, not a wrapper of ours: the body is the event itself, serialised with sorted keys and
non-ASCII characters kept, and the timestamp and signature travel in the two ``X-Liwan-Telephony-*`` headers. The
signature covers ``b"<timestamp>\\n<body>"`` over the exact bytes received, so nothing is re-serialised here.

The body carries a ``call``, or an ``agent`` the phone system put on a break by itself.

A call is stored under the company of the queue the event names, else of its line, else of the queue number or line
number it dials, else of its extension, the root company being only the fallback for a call that names none (decision
0.6). The events identity works in that company
through ``with_company``, unelevated. The one exception is a call whose branch the tenant archived while it was open:
Odoo admits no archived company into a company context, so ``_liwan_by_linkedid`` hands that call back elevated and
its last events are written through it.
"""
import hashlib
import hmac
import json
import re
from datetime import datetime, timedelta, timezone

from psycopg2 import IntegrityError

from odoo import fields, http
from odoo.exceptions import ConcurrencyError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_feature,
)
from odoo.addons.liwan_telephony.models.feature_registry import EVENTS_FEATURE
from odoo.addons.liwan_telephony.models.res_company import lookup_order
from odoo.addons.liwan_telephony.models.telephony_call import (
    DIRECTIONS,
    LINKEDID_PATTERN,
    QUEUE_OUTCOMES,
    RECORDING_READY,
    STATES,
    TIMESTAMP_FIELDS,
    parse_iso_timestamp,
)
from odoo.addons.liwan_telephony.models.telephony_extension import (
    AGENT_AUTO_REASONS,
    EXTENSION_NUMBER,
)

EVENTS_LABEL = 'liwan-telephony-events/v1'
CLOCK_WINDOW_SECONDS = 300
TIMESTAMP_HEADER = 'X-Liwan-Telephony-Timestamp'
SIGNATURE_HEADER = 'X-Liwan-Telephony-Signature'
KEY_ROOT_PARAMETER = 'liwan.telephony.events_key_root'
# A Unix timestamp in decimal digits, and the hex HMAC-SHA256 the signature header carries: nothing else is read.
TIMESTAMP_PATTERN = re.compile(r'^[0-9]{1,20}$')
SIGNATURE_PATTERN = re.compile(r'^[0-9a-fA-F]{64}$')
UNIQUE_VIOLATION = '23505'
# The keys of ``call`` that are a string or null; any other type is a malformed event.
TEXT_FIELDS = ('caller_number', 'connected_number', 'dialed_exten', *TIMESTAMP_FIELDS)
# The keys of ``call`` that are an integer or null, each with its lowest value; the highest is the column's.
INTEGER_FIELDS = (('line_id', 1), ('queue_id', 1), ('wait_seconds', 0))
MAX_INTEGER = 2 ** 31 - 1
KEY_NOT_CONFIGURED = 'The telephony events key is not configured.'
BAD_TIMESTAMP = 'A valid timestamp is required.'
OUTSIDE_WINDOW = 'The request is outside the accepted clock window.'
BAD_SIGNATURE = 'The signature does not match.'
BAD_RECORDING = 'call.recording must be ready or absent.'
BAD_LINKEDID = 'call.linkedid must be a call id: letters, digits, dot, underscore and dash.'
BAD_DATABASE = 'The event database does not match this tenant.'
BAD_AGENT = 'agent must name an extension number, the status break and a known auto_reason.'
ALREADY_APPLIED = {'applied': False, 'reason': 'already applied'}
# A competing transaction committed the call of this linkedid after this snapshot opened; Odoo replays the request.
LINKEDID_RACE = 'the call of this linkedid was created concurrently; retry in a fresh snapshot'


class _AlreadyApplied(Exception):
    """Sentinel raised inside a savepoint when a concurrent retry hits the event_id unique constraint."""


def derived_key(root_hex, database, label):
    """The key construction of design 12.6, shared with the agent and with the recording link."""
    return hmac.new(bytes.fromhex(root_hex), (label + '\n' + database).encode(), hashlib.sha256).hexdigest()


def _root():
    # System parameters are readable by base.group_system only and the route runs as the machine identity: the one
    # elevated read before the caller is verified.
    return request.env['ir.config_parameter'].sudo().get_param(KEY_ROOT_PARAMETER) or ''


def _verify(body, timestamp, signature):
    """Refuse with 403, and no traceback, whatever is wrong with the caller's proof.

    A missing, malformed or out-of-range header and a signature that does not match each answer their own fixed
    message, after the key and the timestamp are proven to be well-formed.
    """
    root = _root().strip()
    if not SIGNATURE_PATTERN.fullmatch(root):
        raise ApiError(403, 'forbidden', KEY_NOT_CONFIGURED)
    if not (isinstance(timestamp, str) and TIMESTAMP_PATTERN.fullmatch(timestamp)):
        raise ApiError(403, 'forbidden', BAD_TIMESTAMP)
    try:
        sent = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        raise ApiError(403, 'forbidden', BAD_TIMESTAMP) from None
    if abs(datetime.now(timezone.utc) - sent) > timedelta(seconds=CLOCK_WINDOW_SECONDS):
        raise ApiError(403, 'forbidden', OUTSIDE_WINDOW)
    if not (isinstance(signature, str) and SIGNATURE_PATTERN.fullmatch(signature)):
        raise ApiError(403, 'forbidden', BAD_SIGNATURE)
    key = derived_key(root, request.env.cr.dbname, EVENTS_LABEL)
    expected = hmac.new(
        bytes.fromhex(key), timestamp.encode('ascii') + b'\n' + body, hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature.lower()):
        raise ApiError(403, 'forbidden', BAD_SIGNATURE)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _event(raw):
    """The agent's envelope, or 422 ``invalid`` when the body is not one.

    An event carries an ``event_id``, its database and exactly one of ``call`` and ``agent``.
    """
    try:
        payload = json.loads(raw)
    except ValueError:
        raise ApiError(422, 'invalid', 'The body is not JSON.') from None
    well_formed = (
        isinstance(payload, dict) and _text(payload.get('event_id'))
        and ('call' in payload) != ('agent' in payload)
        and (payload.get('source') is None or isinstance(payload['source'], str))
    )
    if not well_formed:
        raise ApiError(422, 'invalid', 'An event with an event_id and either a call or an agent is required.')
    database = payload.get('database')
    if not _text(database):
        raise ApiError(422, 'invalid', 'database must be a non-empty string.', field='database')
    if database != request.env.cr.dbname:
        raise ApiError(403, 'forbidden', BAD_DATABASE)
    if 'call' in payload:
        _check_call(payload['call'])
    else:
        _check_agent(payload['agent'])
    return payload


def _check_call(call):
    """Refuse a ``call`` without a ``linkedid`` the agent's own call-id rule accepts, a known direction and state, a
    string or null for every party and time, and an in-range value or null for its line, queue and wait."""
    if not isinstance(call, dict) or not _text(call.get('linkedid')):
        raise ApiError(422, 'invalid', 'call.linkedid is required.', field='linkedid')
    # The agent's delete route refuses a whole request for one id outside its call-id rule, so a stored id
    # outside it could never have its recording deleted: the same rule is read here, before the call exists.
    if LINKEDID_PATTERN.fullmatch(call['linkedid']) is None:
        raise ApiError(422, 'invalid', BAD_LINKEDID, field='linkedid')
    if call.get('direction') not in dict(DIRECTIONS) or call.get('state') not in dict(STATES):
        raise ApiError(422, 'invalid', 'The event names an unknown direction or state.')
    for name in TEXT_FIELDS:
        if name not in call or (call[name] is not None and not isinstance(call[name], str)):
            raise ApiError(422, 'invalid', f'call.{name} must be a string or null.', field=name)
    for name in TIMESTAMP_FIELDS:
        if call[name] is not None:
            _check_timestamp(call[name], f'call.{name}', name)
    for name, minimum in INTEGER_FIELDS:
        value = call.get(name)
        if name not in call or not (value is None or (type(value) is int and minimum <= value <= MAX_INTEGER)):
            raise ApiError(422, 'invalid', f'call.{name} must be an integer of at least {minimum} or null.', field=name)
    if 'queue_outcome' not in call or call['queue_outcome'] not in (None, *QUEUE_OUTCOMES):
        raise ApiError(
            422, 'invalid', f'call.queue_outcome must be one of {", ".join(QUEUE_OUTCOMES)} or null.',
            field='queue_outcome',
        )
    # The recording flag is one literal: the agent sends it with the call's final event once the file exists.
    if 'recording' in call and call['recording'] != RECORDING_READY:
        raise ApiError(422, 'invalid', BAD_RECORDING, field='recording')


def _check_agent(agent):
    """Refuse an ``agent`` that does not name an extension number put on a break for a known automatic reason."""
    well_formed = (
        isinstance(agent, dict)
        and isinstance(agent.get('extension'), str) and re.fullmatch(EXTENSION_NUMBER, agent['extension'])
        and agent.get('status') == 'break'
        and agent.get('auto_reason') in tuple(dict(AGENT_AUTO_REASONS))
    )
    if not well_formed:
        raise ApiError(422, 'invalid', BAD_AGENT, field='agent')
    _check_timestamp(agent.get('changed_at'), 'agent.changed_at', 'changed_at')


def _check_timestamp(value, label, field):
    try:
        parse_iso_timestamp(value)
    except ValueError:
        raise ApiError(422, 'invalid', f'{label} must be an ISO-8601 datetime.', field=field) from None


def _in_any_company(Model, record_id):
    """The record the event names by id, archived or not, in whichever company of the tenant holds it, or none."""
    Model = Model.with_context(active_test=False)
    if record_id:
        for company_id in lookup_order(request.env.user):
            found = Model.with_company(company_id).search([('id', '=', record_id)], limit=1)
            if found:
                return found
    return Model.browse()


def _dialled_company(dialled):
    """The one company holding the queue number or the line number ``dialled``, or none.

    A queue number is unique across the tenant. A line number may sit on active lines of two companies, and then it
    names neither. The phone system may report a line number without its plus.
    """
    Queue = request.env['liwan.telephony.queue'].with_context(active_test=False)
    Number = request.env['liwan.telephony.line.number']
    line_number = f'+{dialled.removeprefix("+")}'
    companies = request.env['res.company']
    for company_id in lookup_order(request.env.user):
        companies |= Queue.with_company(company_id).search([('number', '=', dialled)]).company_id
        companies |= Number.with_company(company_id).search(
            [('number', '=', line_number), ('line_id.active', '=', True)],
        ).company_id
    return companies if len(companies) == 1 else companies.browse()


def _event_company(call, extension_number):
    """The company a new call belongs to: that of the queue the event names, else of its line, else of the number it
    dials, else of the extension it names, else the tenant's root company.

    A queue call names the dialled number, not an extension, until an agent answers it, and its first event can come
    before the phone system has chosen the queue and the line. An outgoing call dials the other party, so the number
    never places it.
    """
    named = (
        _in_any_company(request.env['liwan.telephony.queue'], call['queue_id'])
        or _in_any_company(request.env['liwan.telephony.line'], call['line_id'])
    )
    if named:
        return named.company_id
    unrouted = call['queue_id'] is None and call['line_id'] is None
    if unrouted and call['direction'] != 'out' and call['dialed_exten']:
        company = _dialled_company(call['dialed_exten'])
        if company:
            return company
    if extension_number:
        extension = request.env['liwan.telephony.extension']._liwan_by_number(extension_number)
        if extension:
            return extension.company_id
    return request.env.company.root_id


def _new_call(Call, company, linkedid, values):
    """The call this event creates under ``company``; a linkedid a concurrent event already took is a retry.

    Two events of one call can arrive at once, and the losing insert meets the tenant-wide ``unique(linkedid)``
    constraint, even when the two events chose different companies (one names a branch extension, one none).
    This transaction runs REPEATABLE READ, so the winner's row stays invisible to its snapshot and cannot be looked up
    here; the conflict is raised as retryable instead, and Odoo's request retry replays the event in a fresh snapshot,
    whose own pre-check finds the winner's row and applies the event to it.
    """
    try:
        with request.env.cr.savepoint():
            return Call.with_company(company).create({'linkedid': linkedid, **values})
    except IntegrityError as error:
        if error.pgcode != UNIQUE_VIOLATION:
            raise
        raise ConcurrencyError(LINKEDID_RACE) from None


def _apply_event(record, values, call):
    """Write one event onto an existing call: a recording-ready event never moves the call's state, so it never
    finishes the call either."""
    if call.get('recording') == RECORDING_READY:
        values.pop('state', None)
        values.pop('abandoned', None)
    record._liwan_apply(values)


def _is_applied(Event, event_id, company):
    return bool(Event.search_count([('event_id', '=', event_id), ('company_id', '=', company.id)]))


def _write_receipt(Event, values):
    """Write the receipt of an event; a concurrent retry that wrote it first raises ``_AlreadyApplied``."""
    try:
        with request.env.cr.savepoint():
            Event.create(values)
    except IntegrityError as error:
        if error.pgcode == UNIQUE_VIOLATION:
            raise _AlreadyApplied from None
        raise


def _receive_call(payload):
    """Apply a call event.

    The parties follow the call's direction, which its first event fixes. The call is found, or created under the
    company the event places it in, and the receipt is written in the same transaction, so a retry that finds the
    receipt changes nothing. An event that carries ``call.recording == 'ready'`` is applied like any other and then
    marks the recording available; it creates the call when the call is not known yet. Two events of one call
    arriving at once keep one row: the loser's insert is retried and applies to the call the winner created.
    """
    event_id, call = payload['event_id'], payload['call']
    linkedid = call['linkedid']
    env = request.env
    Call = env['liwan.telephony.call']
    record = Call._liwan_by_linkedid(linkedid)
    direction = record.direction if record else call['direction']
    company = record.company_id if record else _event_company(call, Call._liwan_parties(payload, direction)[1])
    # The receipt lives in the call's company, in the environment that reaches the call there: the replay check
    # reads it and the receipt is written through it.
    scoped = record or Call.with_company(company)
    Event = scoped.env['liwan.telephony.event']
    if _is_applied(Event, event_id, company):
        return ALREADY_APPLIED
    values = scoped._liwan_event_values(payload, company, direction)
    try:
        with env.cr.savepoint():
            if record:
                _apply_event(record, values, call)
            else:
                record = _new_call(Call, company, linkedid, values)
            record._liwan_link_participants()
            record.flush_recordset()
            _write_receipt(Event, {
                'event_id': event_id,
                'linkedid': linkedid,
                'source': payload.get('source'),
                'call_id': record.id,
                'company_id': company.id,
            })
    except _AlreadyApplied:
        return ALREADY_APPLIED
    return {'applied': True, 'callId': record.id}


def _receive_agent(payload):
    """Apply an agent event: the phone system put an agent on a break by itself.

    An extension the tenant does not have, and a change older than the status the extension already holds, change
    nothing and are answered as received, because a refused event is sent again.
    """
    event_id, agent = payload['event_id'], payload['agent']
    extension = request.env['liwan.telephony.extension']._liwan_by_number(agent['extension'])
    if not extension:
        return {'applied': False, 'reason': 'unknown extension'}
    company = extension.company_id
    Event = extension.env['liwan.telephony.event']
    if _is_applied(Event, event_id, company):
        return ALREADY_APPLIED
    changed_at = fields.Datetime.to_datetime(parse_iso_timestamp(agent['changed_at']))
    if extension.agent_status_changed_at and extension.agent_status_changed_at > changed_at:
        return {'applied': False, 'reason': 'superseded'}
    try:
        with request.env.cr.savepoint():
            extension._liwan_record_auto_break(agent['auto_reason'], changed_at)
            extension.flush_recordset()
            _write_receipt(Event, {'event_id': event_id, 'source': payload.get('source'), 'company_id': company.id})
    except _AlreadyApplied:
        return ALREADY_APPLIED
    return {'applied': True}


class TelephonyEventsController(http.Controller):

    @http.route(
        '/api/v1/telephony/events',
        type='json2',
        auth='telephony_events',
        methods=['POST'],
        save_session=False,
        csrf=False,
    )
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='write')
    def receive_event(self, **_):
        """Apply one event, once. The body is the agent's envelope (contracts/src/telephony/event.ts)."""
        raw = request.httprequest.get_data() or b'{}'
        headers = request.httprequest.headers
        _verify(raw, headers.get(TIMESTAMP_HEADER), headers.get(SIGNATURE_HEADER))
        payload = _event(raw)
        return _receive_call(payload) if 'call' in payload else _receive_agent(payload)
