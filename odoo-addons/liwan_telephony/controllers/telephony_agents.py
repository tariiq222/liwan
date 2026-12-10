# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Queue agents: their status, and the break reasons they choose from.

Every route needs telephony, the queues feature and the current company. An agent reads and changes their own status
with ``telephony.use``; a supervisor lists and changes anyone's with ``telephony.supervise``. Which side may change a
status is the tenant's policy, enforced by the one model method both routes call. The break reasons are one list for
the whole database, so only a manager of the root company writes them.
"""
import logging

from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    get_visible_record,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_telephony.controllers.telephony_lines import (
    _choice,
    _no_extra_keys,
    _range,
    _refuse,
)
from odoo.addons.liwan_telephony.controllers.telephony_session import _user_extension
from odoo.addons.liwan_telephony.controllers.telephony_settings import (
    require_root_manager,
)
from odoo.addons.liwan_telephony.models.agent_client import LINK_TIMEOUT_SECONDS
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    QUEUES_FEATURE,
)
from odoo.addons.liwan_telephony.models.telephony_break_reason import (
    BREAK_REASON_NAME_MAX_LENGTH,
)
from odoo.addons.liwan_telephony.models.telephony_extension import AGENT_STATUSES
from odoo.addons.liwan_telephony.serializers.telephony_agent import (
    dump_agent,
    dump_agents,
    dump_break_reason,
    dump_break_reasons,
)

_logger = logging.getLogger(__name__)

AGENT_STATE_PATH = '/agents/state'
STATUS_KEYS = frozenset({'status', 'breakReasonId'})
BREAK_REASON_KEYS = frozenset({'name', 'active', 'sequence'})
# What the sequence column holds.
SEQUENCE_RANGE = (-2**31, 2**31 - 1)
NO_EXTENSION = 'This user has no extension in the current company.'


def device_registrations():
    """``{extension number: registered}`` as the phone system reports it now, or nothing when it cannot be asked.

    A status page stays readable without the phone system: every device is then unknown, never unregistered.
    """
    agent = request.env['liwan.telephony.agent']
    if not agent._liwan_is_configured():
        return {}
    try:
        # A person is waiting on the page, so the short timeout.
        answer = agent._liwan_request('GET', AGENT_STATE_PATH, timeout=LINK_TIMEOUT_SECONDS)
    except ApiError as error:
        _logger.warning(
            'liwan_telephony: could not read the device states of database %s: %s', request.env.cr.dbname,
            error.message,
        )
        return {}
    rows = answer.get('agents')
    if not isinstance(rows, list):
        _logger.warning(
            'liwan_telephony: the agent answered unexpected device states for database %s', request.env.cr.dbname,
        )
        return {}
    return {
        row['extension']: row['device_registered']
        for row in rows
        if isinstance(row, dict) and isinstance(row.get('extension'), str)
        and isinstance(row.get('device_registered'), bool)
    }


def parse_status(payload):
    """``(status, break reason record or None)`` of a status write."""
    _no_extra_keys(payload, STATUS_KEYS)
    status = _choice(payload.get('status'), AGENT_STATUSES, 'status')
    if 'breakReasonId' not in payload:
        return status, None
    reason_id = payload['breakReasonId']
    reason = None
    if type(reason_id) is int and reason_id > 0:
        reason = request.env['liwan.telephony.break.reason'].with_context(active_test=False).search(
            [('id', '=', reason_id)],
        )
    if not reason:
        _refuse('breakReasonId', 'breakReasonId must name a break reason')
    return status, reason


def parse_break_reason(payload, creating):
    """The model values of a break reason create or patch."""
    _no_extra_keys(payload, BREAK_REASON_KEYS)
    values = {}
    if creating or 'name' in payload:
        name = payload.get('name')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= BREAK_REASON_NAME_MAX_LENGTH:
            _refuse('name', f'name must be 1 to {BREAK_REASON_NAME_MAX_LENGTH} characters')
        values['name'] = name.strip()
    if 'active' in payload:
        if type(payload['active']) is not bool:
            _refuse('active', 'active must be a boolean')
        values['active'] = payload['active']
    if 'sequence' in payload:
        values['sequence'] = _range(payload['sequence'], *SEQUENCE_RANGE, field='sequence')
    return values


def _own_extension():
    extension = _user_extension()
    if not extension:
        raise ApiError(404, 'not_found', NO_EXTENSION)
    return extension


class TelephonyAgentsController(http.Controller):

    @http.route('/api/v1/telephony/agent-status', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='read')
    @requires_capability('telephony.use')
    def get_own_status(self, **_):
        """Null for a user without an extension in the current company."""
        extension = _user_extension()
        return dump_agent(extension, device_registrations()) if extension else None

    @http.route('/api/v1/telephony/agent-status', type='json2', auth='user', methods=['PUT'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='write')
    @requires_capability('telephony.use')
    def put_own_status(self, **payload):
        status, reason = parse_status(payload)
        extension = _own_extension()
        extension._liwan_set_agent_status(status, reason, by_supervisor=False)
        return dump_agent(extension, device_registrations())

    @http.route('/api/v1/telephony/agents', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='read')
    @requires_capability('telephony.supervise')
    def list_agents(self, **_):
        extensions = request.env['liwan.telephony.extension'].search(
            [('company_id', '=', request.env.company.id)], order='number, id',
        )
        return {'items': dump_agents(extensions, device_registrations()), 'total': len(extensions)}

    @http.route('/api/v1/telephony/agents/<int:extension_id>/status', type='json2', auth='user', methods=['PUT'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='write')
    @requires_capability('telephony.supervise')
    def put_agent_status(self, extension_id, **payload):
        """An active extension of the current company; any other id answers like a missing one."""
        extension = request.env['liwan.telephony.extension'].search(
            [('id', '=', extension_id), ('company_id', '=', request.env.company.id)], limit=1,
        )
        if not extension:
            raise MissingError(request.env._('Record does not exist'))
        status, reason = parse_status(payload)
        extension._liwan_set_agent_status(status, reason, by_supervisor=True)
        return dump_agent(extension, device_registrations())

    @http.route('/api/v1/telephony/break-reasons', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='read')
    @requires_capability('telephony.use')
    def list_break_reasons(self, **_):
        reasons = request.env['liwan.telephony.break.reason'].with_context(active_test=False).search([])
        return {'items': dump_break_reasons(reasons), 'total': len(reasons)}

    @http.route('/api/v1/telephony/break-reasons', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def create_break_reason(self, **payload):
        require_root_manager()
        values = parse_break_reason(payload, creating=True)
        return dump_break_reason(request.env['liwan.telephony.break.reason'].create(values))

    @http.route('/api/v1/telephony/break-reasons/<int:reason_id>', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def patch_break_reason(self, reason_id, **payload):
        require_root_manager()
        reason = get_visible_record('liwan.telephony.break.reason', reason_id)
        values = parse_break_reason(payload, creating=False)
        if values:
            reason.write(values)
        return dump_break_reason(reason)

    @http.route('/api/v1/telephony/break-reasons/<int:reason_id>', type='json2', auth='user', methods=['DELETE'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def delete_break_reason(self, reason_id, **_):
        """An agent on a break for this reason stays on the break, with no reason."""
        require_root_manager()
        reason = get_visible_record('liwan.telephony.break.reason', reason_id)
        deleted_id = reason.id
        reason.unlink()
        return {'deleted': True, 'id': deleted_id}
