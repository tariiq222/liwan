# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_queue.models.access_service import REPORTS_READ
from odoo.addons.liwan_queue.serializers.queue_report import (
    dump_report,
    parse_report_range,
)


class QueueReportsController(http.Controller):

    @http.route('/api/v1/queue/reports', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('queue.enabled', operation='read')
    @requires_capability(REPORTS_READ)
    def get_report(self, **_):
        # The capability must be held in the working company, whose tickets are counted, not only in a branch of it.
        request.env['liwan.access.service']._liwan_require_capability(REPORTS_READ)
        company = request.env.company
        today = request.env['liwan.queue.settings']._liwan_today(company)
        first_day, last_day = parse_report_range(request.httprequest.args, today)
        report = request.env['liwan.queue.report']._liwan_report(company, first_day, last_day)
        return dump_report(report, request.env.user.lang)
