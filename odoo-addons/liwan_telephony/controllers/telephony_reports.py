# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Queue performance over completed calls visible to the supervising reader."""
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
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
        _domain, start, end, zone_name = date_range(required=True)
        return request.env['liwan.telephony.report.service']._liwan_report(
            start, end, zone_name, _id_arg('queueId'), _id_arg('user_id'), max_calls=MAX_REPORT_CALLS,
        )
