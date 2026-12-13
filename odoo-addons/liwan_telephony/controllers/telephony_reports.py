# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Queue performance over completed calls visible to the supervising reader."""
import re

from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_telephony.controllers.telephony_calls import _id_arg
from odoo.addons.liwan_telephony.controllers.telephony_dates import date_range
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    QUEUES_FEATURE,
)
from odoo.addons.liwan_telephony.models.telephony_report_service import MAX_REPORT_CALLS

# Protected links share the browser's canonical, safe positive integer representation.
COMPANY_LINK_ID = re.compile(r'[1-9][0-9]*')
MAX_COMPANY_LINK_ID = 2**53 - 1


class TelephonyReportsController(http.Controller):

    @http.route('/api/v1/telephony/queue-report', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, QUEUES_FEATURE, operation='read')
    @requires_capability('telephony.supervise', 'telephony.use')
    def queue_report(self, **_):
        """All metrics use the caller's normal call-read rules, scoped to the current company.

        The range is mandatory (at most 92 local calendar days). Wait denominator includes only observed waits,
        including measured zero waits; an unobserved wait contributes neither seconds nor a measurement. Talk denominator is the answered calls with a valid answer-to-end span.
        Anonymised calls retain anonymous counts but never identify an agent or count an accessible recording.
        """
        company_ids = request.httprequest.args.getlist('companyId')
        if company_ids:
            if (len(company_ids) != 1 or len(company_ids[0]) > 16
                    or not COMPANY_LINK_ID.fullmatch(company_ids[0])):
                raise ApiError(422, 'invalid', request.env._('Choose one current company.'), field='companyId')
            company_id = int(company_ids[0])
            if company_id > MAX_COMPANY_LINK_ID:
                raise ApiError(422, 'invalid', request.env._('Choose one current company.'), field='companyId')
            if company_id != request.env.company.id:
                raise ApiError(403, 'forbidden', request.env._('This report belongs to another company.'), field='companyId')
        _domain, start, end, zone_name = date_range(required=True)
        return request.env['liwan.telephony.report.service']._liwan_report(
            start, end, zone_name, _id_arg('queueId'), _id_arg('user_id'), max_calls=MAX_REPORT_CALLS,
        )
