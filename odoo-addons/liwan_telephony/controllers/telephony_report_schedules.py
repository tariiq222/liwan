# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Company and owner scoped schedules for internal authorized report recipients."""
from odoo import Command, http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    QUEUES_FEATURE,
)
from odoo.addons.liwan_telephony.serializers.telephony_report_schedule import (
    dump_schedule,
)

KEYS = frozenset({'name', 'frequency', 'time', 'timezone', 'queueId', 'recipientIds', 'active'})


def _invalid(field):
    raise ApiError(422, 'invalid', request.env._('Choose a valid report schedule value.'), field=field)


def _parse(payload):
    if set(payload) != KEYS:
        _invalid(next((key for key in payload if key not in KEYS), next((key for key in sorted(KEYS) if key not in payload), 'name')))
    # Types and keys only; the model validates the values (name length, clock, timezone) once, for every writer.
    for key in ('name', 'time', 'timezone'):
        if not isinstance(payload[key], str):
            _invalid(key)
    if payload['frequency'] not in ('daily', 'weekly', 'monthly'):
        _invalid('frequency')
    if type(payload['active']) is not bool:
        _invalid('active')
    queue = payload['queueId']
    if queue is not None and (type(queue) is not int or queue <= 0):
        _invalid('queueId')
    recipients = payload['recipientIds']
    if (not isinstance(recipients, list) or not 1 <= len(recipients) <= 20
            or any(type(value) is not int or value <= 0 for value in recipients)
            or len(set(recipients)) != len(recipients)):
        _invalid('recipientIds')
    return {
        'name': payload['name'].strip(), 'frequency': payload['frequency'], 'time': payload['time'], 'timezone': payload['timezone'],
        'queue_id': queue or False, 'recipient_ids': [Command.set(recipients)], 'active': payload['active'],
    }


def _model():
    request.env['liwan.telephony.report.service']._liwan_check_access(retained=False)
    return request.env['liwan.telephony.report.schedule'].with_context(active_test=False)


def _get(schedule_id):
    row = _model().search([('id', '=', schedule_id), ('company_id', '=', request.env.company.id), ('owner_id', '=', request.env.uid)], limit=1)
    if not row:
        raise ApiError(404, 'not_found', request.env._('Record does not exist'))
    return row


class TelephonyReportSchedulesController(http.Controller):
    @http.route('/api/v1/telephony/report-schedules', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='read')
    @requires_capability('telephony.supervise', 'telephony.use')
    def schedules(self, **_):
        limit, offset = parse_page(request.httprequest.args)
        domain = [('owner_id', '=', request.env.uid), ('company_id', '=', request.env.company.id)]
        rows = _model().search(domain, limit=limit, offset=offset)
        return {'items': [dump_schedule(row) for row in rows], 'total': _model().search_count(domain)}

    @http.route('/api/v1/telephony/report-schedules/recipients', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='read')
    @requires_capability('telephony.supervise', 'telephony.use')
    def recipients(self, **_):
        _model()
        query = (request.httprequest.args.get('q') or '').strip()[:80]
        # Cheap pre-filter by the capability groups; the precise per-user check below runs on the reduced set only.
        users = request.env['res.users'].search([
            ('active', '=', True), ('share', '=', False), ('company_ids', 'in', [request.env.company.id]),
            ('name', 'ilike', query),
            ('all_group_ids', 'in', [request.env.ref('liwan_telephony.group_cap_telephony_supervise').id]),
            ('all_group_ids', 'in', [request.env.ref('liwan_telephony.group_cap_telephony_use').id]),
        ])
        service = request.env['liwan.telephony.report.service']
        visible = users.filtered(lambda user: service._liwan_recipient_allowed(user, request.env.company))
        limit, offset = parse_page(request.httprequest.args)
        return {'items': [{'id': user.id, 'name': user.name} for user in visible[offset:offset + limit]], 'total': len(visible)}

    @http.route('/api/v1/telephony/report-schedules', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='write')
    @requires_capability('telephony.supervise', 'telephony.use')
    def create(self, **payload):
        return dump_schedule(_model().create(_parse(payload)))

    @http.route('/api/v1/telephony/report-schedules/<int:schedule_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='write')
    @requires_capability('telephony.supervise', 'telephony.use')
    def update(self, schedule_id, **payload):
        row = _get(schedule_id)
        row.write(_parse(payload))
        return dump_schedule(row)

    @http.route('/api/v1/telephony/report-schedules/<int:schedule_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='write')
    @requires_capability('telephony.supervise', 'telephony.use')
    def delete(self, schedule_id, **_):
        _get(schedule_id).unlink()
        return {'id': schedule_id, 'deleted': True}
