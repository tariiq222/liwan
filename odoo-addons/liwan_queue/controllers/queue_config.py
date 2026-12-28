# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.exceptions import MissingError
from odoo.fields import Command
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_queue.models.access_service import BOARD_READ, SETTINGS_MANAGE
from odoo.addons.liwan_queue.serializers.queue_config import (
    dump_hours,
    dump_point,
    dump_priority,
    dump_service,
    parse_hours,
    parse_point,
    parse_priority,
    parse_service,
)

ACTIVE_DOMAINS = {'true': [('active', '=', True)], 'false': [('active', '=', False)], 'all': []}


def company_model(model):
    """``model`` with archived records visible."""
    return request.env[model].with_context(active_test=False)


def get_company_record(model, rec_id):
    """The record of the current company, archived included: any other company's, or none, is not found."""
    record = company_model(model).search([('id', '=', rec_id), ('company_id', '=', request.env.company.id)])
    if not record:
        raise MissingError(request.env._('Record does not exist'))
    return record


def _require_services(ids, field):
    """422 on ``field`` unless every id of ``ids`` is a service of the current company."""
    found = company_model('liwan.queue.queue').search_count(
        [('id', 'in', ids), ('company_id', '=', request.env.company.id)],
    )
    if found != len(ids):
        raise ApiError(422, 'invalid', 'unknown service for the current company', field=field)


def _require_free_prefix(values, queue):
    """422 on ``prefix`` when another service of the branch, archived included, holds it."""
    if 'prefix' in values and company_model('liwan.queue.queue').search_count([
        ('company_id', '=', request.env.company.id), ('prefix', '=', values['prefix']), ('id', 'not in', queue.ids),
    ]):
        raise ApiError(422, 'invalid', 'another service has this prefix', field='prefix')


def _point_values(values):
    if 'queue_ids' in values:
        _require_services(values['queue_ids'], 'queue_ids')
        values['queue_ids'] = [Command.set(values['queue_ids'])]
    return values


def _require_hours(values, hours):
    """The service is the current company's, and the interval (the saved row under the patch) ends after it starts."""
    if values.get('queue_id'):
        _require_services([values['queue_id']], 'queue_id')
    start = values.get('from_minute', hours.from_minute)
    if values.get('to_minute', hours.to_minute) <= start:
        raise ApiError(422, 'invalid', 'the interval must end after it starts', field='to_minute')


def _list(model, dump, domain=()):
    records = company_model(model).search([('company_id', '=', request.env.company.id), *domain])
    return {'items': [dump(record) for record in records], 'total': len(records)}


def _list_by_active(model, dump):
    flag = request.httprequest.args.get('active', 'true')
    if flag not in ACTIVE_DOMAINS:
        raise ApiError(422, 'invalid', 'must be true, false or all', field='active')
    return _list(model, dump, ACTIVE_DOMAINS[flag])


def _create(model, values):
    return request.env[model].create({**values, 'company_id': request.env.company.id})


class QueueConfigController(http.Controller):

    @http.route('/api/v1/queue/queues', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('queue.enabled', operation='read')
    @requires_capability(BOARD_READ)
    def list_services(self, **_):
        return _list_by_active('liwan.queue.queue', dump_service)

    @http.route('/api/v1/queue/queues', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def create_service(self, **payload):
        values = parse_service(payload, request.env['liwan.queue.queue'], create=True)
        _require_free_prefix(values, request.env['liwan.queue.queue'])
        return dump_service(_create('liwan.queue.queue', values))

    @http.route('/api/v1/queue/queues/<int:service_id>', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_service(self, service_id, **payload):
        queue = get_company_record('liwan.queue.queue', service_id)
        values = parse_service(payload, queue)
        _require_free_prefix(values, queue)
        queue.write(values)
        return dump_service(queue)

    @http.route('/api/v1/queue/points', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('queue.enabled', operation='read')
    @requires_capability(BOARD_READ)
    def list_points(self, **_):
        return _list_by_active('liwan.queue.point', dump_point)

    @http.route('/api/v1/queue/points', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def create_point(self, **payload):
        values = _point_values(parse_point(payload, create=True))
        return dump_point(_create('liwan.queue.point', values))

    @http.route('/api/v1/queue/points/<int:point_id>', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_point(self, point_id, **payload):
        point = get_company_record('liwan.queue.point', point_id)
        values = _point_values(parse_point(payload))
        # A user operates one point, archived ones included: an archived operated point would keep them out of every other.
        if values.get('active') is False and point.operator_id:
            raise ApiError(409, 'conflict', 'the service point is open; close it before archiving')
        point.write(values)
        return dump_point(point)

    @http.route('/api/v1/queue/priorities', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('queue.enabled', operation='read')
    @requires_capability(BOARD_READ)
    def list_priorities(self, **_):
        return _list_by_active('liwan.queue.priority', dump_priority)

    @http.route('/api/v1/queue/priorities', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def create_priority(self, **payload):
        return dump_priority(_create('liwan.queue.priority', parse_priority(payload, create=True)))

    @http.route('/api/v1/queue/priorities/<int:priority_id>', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_priority(self, priority_id, **payload):
        priority = get_company_record('liwan.queue.priority', priority_id)
        priority.write(parse_priority(payload))
        return dump_priority(priority)

    @http.route('/api/v1/queue/hours', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('queue.enabled', operation='read')
    @requires_capability(BOARD_READ)
    def list_hours(self, **_):
        return _list('liwan.queue.hours', dump_hours)

    @http.route('/api/v1/queue/hours', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def create_hours(self, **payload):
        values = parse_hours(payload, create=True)
        _require_hours(values, request.env['liwan.queue.hours'])
        return dump_hours(_create('liwan.queue.hours', values))

    @http.route('/api/v1/queue/hours/<int:hours_id>', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_hours(self, hours_id, **payload):
        hours = get_company_record('liwan.queue.hours', hours_id)
        values = parse_hours(payload)
        _require_hours(values, hours)
        hours.write(values)
        return dump_hours(hours)

    @http.route('/api/v1/queue/hours/<int:hours_id>', type='json2', auth='user', methods=['DELETE'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def delete_hours(self, hours_id, **_):
        get_company_record('liwan.queue.hours', hours_id).unlink()
        return {'deleted': True, 'id': hours_id}
