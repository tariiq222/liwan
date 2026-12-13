# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The company's call queues.

Every route needs telephony, the queues feature and the current company; ``telephony.use`` reads and
``telephony.manage`` writes. A write names the field it refuses. A saved queue is sent to ``pbx-agent`` once the
write is committed, and so are the lines that route to a queue whose ``active`` changed.
"""
from psycopg2 import IntegrityError

from odoo import Command, http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    get_visible_record,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_telephony.controllers.telephony_lines import (
    EXTENSION_NUMBER_PATTERN,
    UNIQUE_VIOLATION,
    _choice,
    _no_extra_keys,
    _range,
    _refuse,
    parse_destination,
)
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    IVR_FEATURE,
    QUEUES_FEATURE,
)
from odoo.addons.liwan_telephony.models.telephony_ivr import lock_ivr_reference
from odoo.addons.liwan_telephony.models.telephony_queue import (
    CALLBACK_DELAY_SECONDS_RANGE,
    DESTINATION_TYPES,
    HOLD_MUSIC,
    MAX_WAIT_SECONDS_RANGE,
    MAX_WAITING_CALLERS_RANGE,
    NO_ANSWER_RETRIES_RANGE,
    POSITION_ANNOUNCEMENT_SECONDS_RANGE,
    QUEUE_NAME_MAX_LENGTH,
    QUEUE_RECORDING,
    STRATEGIES,
)
from odoo.addons.liwan_telephony.serializers.telephony_queue import (
    dump_queue,
    dump_queues,
)

# API key to model field, with what each value is checked against.
QUEUE_CHOICES = {
    'strategy': ('strategy', STRATEGIES),
    'holdMusic': ('hold_music', HOLD_MUSIC),
    'recording': ('recording', QUEUE_RECORDING),
}
QUEUE_RANGES = {
    'callbackDelaySeconds': ('callback_delay_seconds', CALLBACK_DELAY_SECONDS_RANGE),
    'maxWaitSeconds': ('max_wait_seconds', MAX_WAIT_SECONDS_RANGE),
    'noAnswerRetries': ('no_answer_retries', NO_ANSWER_RETRIES_RANGE),
    'maxWaitingCallers': ('max_waiting_callers', MAX_WAITING_CALLERS_RANGE),
    'positionAnnouncementSeconds': ('position_announcement_seconds', POSITION_ANNOUNCEMENT_SECONDS_RANGE),
}
QUEUE_FLAGS = {
    'callbackEnabled': 'callback_enabled', 'active': 'active',
    'positionAnnouncement': 'position_announcement', 'waitTimeAnnouncement': 'wait_time_announcement',
}
QUEUE_KEYS = frozenset({'name', 'number', 'members', 'noAnswerDestination', 'callbackPromptId', *QUEUE_CHOICES, *QUEUE_RANGES, *QUEUE_FLAGS})
MEMBER_KEYS = frozenset({'extensionId', 'position'})
# The largest value the position column holds.
MAX_POSITION = 2**31 - 1
DUPLICATE_NUMBER = 'This number already belongs to a queue or an extension.'
TARGETED_QUEUE = 'A line number or another queue sends callers to this queue. Change it first.'


def _members(value):
    if not isinstance(value, list):
        _refuse('members', 'members must be a list')
    members = {}
    for item in value:
        if not isinstance(item, dict) or set(item) != MEMBER_KEYS:
            _refuse('members', 'every member carries extensionId and position')
        extension_id, position = item['extensionId'], item['position']
        if type(extension_id) is not int or extension_id <= 0:
            _refuse('members', 'extensionId must be a positive extension id')
        if extension_id in members:
            _refuse('members', 'an extension appears twice')
        members[extension_id] = _range(position, 1, MAX_POSITION, 'members')
    found = request.env['liwan.telephony.extension'].with_context(active_test=False).search_count([
        ('id', 'in', list(members)), ('company_id', '=', request.env.company.id),
    ])
    if found != len(members):
        _refuse('members', 'every member must be an extension of the current company')
    return [{'extension_id': extension_id, 'position': position} for extension_id, position in members.items()]


def parse_queue(payload, creating, queue=None):
    """The model values of a queue create or patch; an omitted key keeps its default or saved value."""
    _no_extra_keys(payload, QUEUE_KEYS)
    values = {}
    if creating or 'name' in payload:
        name = payload.get('name')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= QUEUE_NAME_MAX_LENGTH:
            _refuse('name', f'name must be 1 to {QUEUE_NAME_MAX_LENGTH} characters')
        values['name'] = name.strip()
    if creating or 'number' in payload:
        number = payload.get('number')
        if not isinstance(number, str) or not EXTENSION_NUMBER_PATTERN.fullmatch(number):
            _refuse('number', 'number must be 2 to 10 digits')
        if request.env['liwan.telephony.extension'].with_context(active_test=False).search_count(
            [('number', '=', number)],
        ):
            _refuse('number', DUPLICATE_NUMBER)
        values['number'] = number
    for key, (field, selection) in QUEUE_CHOICES.items():
        if key in payload:
            values[field] = _choice(payload[key], selection, key)
    for key, (field, bounds) in QUEUE_RANGES.items():
        if key in payload:
            values[field] = _range(payload[key], *bounds, field=key)
    for key, field in QUEUE_FLAGS.items():
        if key in payload:
            if type(payload[key]) is not bool:
                _refuse(key, f'{key} must be a boolean')
            values[field] = payload[key]
    if 'callbackPromptId' in payload:
        value = payload['callbackPromptId']
        if value is not None:
            if type(value) is not int or value <= 0:
                _refuse('callbackPromptId', 'callbackPromptId must be a positive recording id or null')
            prompt = request.env['liwan.telephony.prompt'].search([
                ('id', '=', value), ('company_id', '=', request.env.company.id),
            ], limit=1)
            if not prompt:
                _refuse('callbackPromptId', 'choose a recording from this company')
            lock_ivr_reference(prompt)
        values['callback_prompt_id'] = value or False
    enabled = values.get('callback_enabled', queue.callback_enabled if queue else False)
    if enabled and ({'callbackEnabled', 'callbackDelaySeconds', 'callbackPromptId', 'maxWaitSeconds'} & set(payload)):
        request.env['liwan.entitlement.service'].require(IVR_FEATURE)
        prompt = values.get('callback_prompt_id', queue.callback_prompt_id.id if queue else False)
        delay = values.get('callback_delay_seconds', queue.callback_delay_seconds if queue else 30)
        maximum = values.get('max_wait_seconds', queue.max_wait_seconds if queue else 300)
        if not prompt:
            _refuse('callbackPromptId', 'choose the callback consent recording')
        if delay >= maximum:
            _refuse('callbackDelaySeconds', 'offer callback before the maximum wait ends')
        if not request.env['liwan.telephony.line'].search_count([
            ('company_id', '=', request.env.company.id), ('active', '=', True),
            ('kind', '=', 'sip_trunk'), ('is_default_outbound', '=', True),
        ]):
            _refuse('callbackEnabled', 'callback requires an active default outbound SIP line in this company')
    if 'noAnswerDestination' in payload:
        kind, target = parse_destination(payload['noAnswerDestination'], DESTINATION_TYPES, 'noAnswerDestination')
        values.update({
            'no_answer_type': kind,
            'no_answer_extension_id': target if kind == 'extension' else False,
            'no_answer_queue_id': target if kind == 'queue' else False,
            'no_answer_announcement': target if kind == 'announcement' else False,
            'no_answer_number': target if kind == 'external' else False,
        })
    if 'members' in payload:
        values['member_ids'] = [
            Command.clear(),
            *[Command.create(member) for member in _members(payload['members'])],
        ]
    return values


def _save(operation):
    """Run a queue write, answering a number another company's queue holds as 422 naming ``number``."""
    try:
        with request.env.cr.savepoint():
            queue = operation()
            queue.flush_recordset()
    except IntegrityError as error:
        if error.pgcode == UNIQUE_VIOLATION:
            _refuse('number', DUPLICATE_NUMBER)
        raise
    return queue


class TelephonyQueuesController(http.Controller):

    @http.route('/api/v1/telephony/queues', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='read')
    @requires_capability('telephony.use')
    def list_queues(self, **_):
        queues = request.env['liwan.telephony.queue'].with_context(active_test=False).search(
            [('company_id', '=', request.env.company.id)], order='number, id',
        )
        return {'items': dump_queues(queues), 'total': len(queues)}

    @http.route('/api/v1/telephony/queues/<int:queue_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='read')
    @requires_capability('telephony.use')
    def get_queue(self, queue_id, **_):
        return dump_queue(get_visible_record('liwan.telephony.queue', queue_id))

    @http.route('/api/v1/telephony/queues', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def create_queue(self, **payload):
        values = parse_queue(payload, creating=True)
        queue = _save(lambda: request.env['liwan.telephony.queue'].create(values))
        queue._liwan_queue_agent_push()
        return dump_queue(queue)

    @http.route('/api/v1/telephony/queues/<int:queue_id>', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def patch_queue(self, queue_id, **payload):
        queue = get_visible_record('liwan.telephony.queue', queue_id)
        values = parse_queue(payload, creating=False, queue=queue)
        was_active = queue.active

        def write():
            queue.write(values)
            return queue

        if values:
            _save(write)
        # A save is pushed even when it changed nothing: the agent may have missed an earlier push.
        queue._liwan_queue_agent_push()
        if queue.active != was_active:
            for line in request.env['liwan.telephony.line'].search([('number_ids.queue_id', '=', queue.id)]):
                line._liwan_queue_agent_push()
        return dump_queue(queue)

    @http.route('/api/v1/telephony/queues/<int:queue_id>', type='json2', auth='user', methods=['DELETE'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def delete_queue(self, queue_id, **_):
        queue = get_visible_record('liwan.telephony.queue', queue_id)
        deleted_id = queue.id
        if (
            request.env['liwan.telephony.line.number'].search_count([('queue_id', '=', deleted_id)])
            or request.env['liwan.telephony.business.hours'].search_count([('closed_queue_id', '=', deleted_id)])
            or request.env['liwan.telephony.queue'].with_context(active_test=False).search_count(
                [('no_answer_queue_id', '=', deleted_id)],
            )
        ):
            raise ApiError(422, 'invalid', TARGETED_QUEUE)
        queue.unlink()
        request.env['liwan.telephony.queue']._liwan_queue_agent_delete(deleted_id)
        return {'deleted': True, 'id': deleted_id}
