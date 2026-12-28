# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_queue.controllers.queue_config import get_company_record
from odoo.addons.liwan_queue.controllers.queue_tickets import caller_capabilities
from odoo.addons.liwan_queue.models.access_service import SETTINGS_MANAGE, TICKETS_CALL
from odoo.addons.liwan_queue.serializers.queue_config import dump_point
from odoo.addons.liwan_queue.serializers.queue_ticket import dump_ticket, parse_next


class QueuePointActionsController(http.Controller):

    @http.route('/api/v1/queue/points/<int:point_id>/open', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(TICKETS_CALL)
    def open_point(self, point_id, **_):
        point = get_company_record('liwan.queue.point', point_id)
        return dump_point(request.env['liwan.queue.service']._liwan_open_point(point))

    @http.route('/api/v1/queue/points/<int:point_id>/close', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(TICKETS_CALL, SETTINGS_MANAGE, match='any')
    def close_point(self, point_id, **_):
        point = get_company_record('liwan.queue.point', point_id)
        return dump_point(request.env['liwan.queue.service']._liwan_close_point(point))

    @http.route('/api/v1/queue/points/<int:point_id>/next', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(TICKETS_CALL)
    def call_next(self, point_id, **payload):
        point = get_company_record('liwan.queue.point', point_id)
        pick = parse_next(payload)
        # An archived service stays linked to the point, and no ticket waits for it.
        queues = point.with_context(active_test=True).queue_ids
        step = request.env['liwan.queue.service']._liwan_call_next(queues, point=point, pick=pick)
        return {'ticket': dump_ticket(step.ticket_id, caller_capabilities()) if step else None}
