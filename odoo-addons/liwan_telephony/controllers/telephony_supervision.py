# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Read-only current-company queue supervision; no live call control or audio surface."""
import logging
import time

from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_nonneg_int,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_telephony.models.agent_client import LINK_TIMEOUT_SECONDS
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    QUEUES_FEATURE,
)
from odoo.addons.liwan_telephony.serializers.telephony_supervision import (
    dump_supervision,
    unknown_supervision,
)

_logger = logging.getLogger(__name__)


class TelephonySupervisionController(http.Controller):
    @http.route('/api/v1/telephony/supervision', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='read')
    @requires_capability('telephony.supervise')
    def supervision(self, **_):
        env = request.env
        args = request.httprequest.args
        limit, offset = parse_page(args, default=20, maximum=50)
        domain = [('company_id', '=', env.company.id), ('active', '=', True)]
        if args.get('queueId') is not None:
            queue_id = parse_nonneg_int(args['queueId'], 'queueId')
            if not env['liwan.telephony.queue'].with_context(active_test=False).search(
                [('id', '=', queue_id), ('company_id', '=', env.company.id)], limit=1,
            ):
                raise ApiError(404, 'not_found', env._('Record does not exist'))
            domain.append(('id', '=', queue_id))
        Queue = env['liwan.telephony.queue']
        queues = Queue.search(domain, limit=limit, offset=offset, order='number, id')
        total = Queue.search_count(domain)
        agent = env['liwan.telephony.agent']
        items = unknown_supervision(queues)
        cell = 'unknown'
        if queues and agent._liwan_is_configured():
            try:
                answer = agent._liwan_request(
                    'POST', '/queues/status', {'database': env.cr.dbname, 'queue_ids': queues.ids},
                    timeout=LINK_TIMEOUT_SECONDS,
                )
                # Read through the caller's ordinary record rules and current-company fence.
                extensions = env['liwan.telephony.extension'].search([('company_id', '=', env.company.id)])
                items = dump_supervision(queues, {extension.number: extension for extension in extensions}, answer, now=time.time())
                cell = answer['cell_state']
                if cell == 'ready' and not all(item['state'] == 'ready' for item in items):
                    cell = 'unknown'
            except (ApiError, ValueError, OverflowError):
                _logger.warning('liwan_telephony: queue snapshot unavailable for database %s', env.cr.dbname)
                items, cell = unknown_supervision(queues), 'unavailable'
        return {'items': items, 'total': total, 'cellState': cell}
