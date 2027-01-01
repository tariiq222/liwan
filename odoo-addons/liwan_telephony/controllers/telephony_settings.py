# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The telephony settings of the database (design 4.4, 8): recording, queues, agent status, report and monitoring.

Any phone user reads them, whichever company they work in; only a ``telephony.manage`` holder who works in the root
company and holds the capability there writes them, because the pbx reads one policy for the whole database. A write
that names a queue, agent or report setting also needs the queues feature, and one that names the monitoring notice needs
the monitoring feature. A write names the field it refuses: an unknown key, a wrong type and an out-of-range value each
answer 422 ``invalid``. A save tells the agent the new policy once the write is committed, so the pbx may lag Odoo by one
save and never lead it; a failed push is logged warning naming the database and does not undo the write.
"""
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_telephony.controllers.telephony_lines import (
    _choice,
    _no_extra_keys,
    _range,
    _refuse,
)
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    MONITORING_FEATURE,
    QUEUES_FEATURE,
)
from odoo.addons.liwan_telephony.models.telephony_extension import MANAGE_CAPABILITY
from odoo.addons.liwan_telephony.models.telephony_queue import (
    HOLD_MUSIC,
    MAX_WAITING_CALLERS_RANGE,
    STRATEGIES,
)
from odoo.addons.liwan_telephony.models.telephony_settings import (
    ABANDONED_THRESHOLD_SECONDS_RANGE,
    AGENT_STATUS_POLICIES,
    MISSED_CALLS_RANGE,
    MONITOR_AGENT_NOTICES,
    RECORDING_POLICIES,
    REPORT_EXPORT_POLICIES,
    REPORT_HANDLE_TIME_MODES,
    RETENTION_DAYS_RANGE,
    RING_SECONDS_RANGE,
    WRAP_UP_SECONDS_RANGE,
)
from odoo.addons.liwan_telephony.serializers.telephony_settings import (
    dump_telephony_options,
    dump_telephony_settings,
)

SETTINGS = '/api/v1/telephony/settings'
RECORDING_KEYS = frozenset({'recordingPolicy', 'recordingAnnouncement', 'recordingRetentionDays'})
# The queue and agent settings: API key to model field, with what each value is checked against.
QUEUE_CHOICES = {
    'queueDefaultStrategy': ('queue_default_strategy', STRATEGIES),
    'queueDefaultHoldMusic': ('queue_default_hold_music', HOLD_MUSIC),
    'agentStatusPolicy': ('agent_status_policy', AGENT_STATUS_POLICIES),
}
QUEUE_RANGES = {
    'queueRingSeconds': ('queue_ring_seconds', RING_SECONDS_RANGE),
    'queueWrapUpSeconds': ('queue_wrap_up_seconds', WRAP_UP_SECONDS_RANGE),
    'queueDefaultMaxWaitingCallers': ('queue_default_max_waiting_callers', MAX_WAITING_CALLERS_RANGE),
    'abandonedThresholdSeconds': ('abandoned_threshold_seconds', ABANDONED_THRESHOLD_SECONDS_RANGE),
    'agentAutoUnavailableMissedCalls': ('agent_auto_unavailable_missed_calls', MISSED_CALLS_RANGE),
}
QUEUE_KEYS = frozenset({*QUEUE_CHOICES, *QUEUE_RANGES})
# The report and monitoring settings, in the same shape. The agent's queue configuration holds none of them, so they stay
# out of ``QUEUE_KEYS``.
REPORT_CHOICES = {
    'reportHandleTimeMode': ('report_handle_time_mode', REPORT_HANDLE_TIME_MODES),
    'reportExportPolicy': ('report_export_policy', REPORT_EXPORT_POLICIES),
}
MONITOR_CHOICES = {
    'monitorAgentNotice': ('monitor_agent_notice', MONITOR_AGENT_NOTICES),
}
SETTINGS_KEYS = frozenset({*RECORDING_KEYS, *QUEUE_KEYS, *REPORT_CHOICES, *MONITOR_CHOICES})
MISSING_SETTINGS = 'The telephony settings are not installed.'


def parse_settings(payload):
    """The model values of a settings write; an omitted key keeps its saved value."""
    _no_extra_keys(payload, SETTINGS_KEYS)
    values = {}
    if 'recordingPolicy' in payload:
        values['recording_policy'] = _choice(payload['recordingPolicy'], RECORDING_POLICIES, 'recordingPolicy')
    if 'recordingAnnouncement' in payload:
        if type(payload['recordingAnnouncement']) is not bool:
            _refuse('recordingAnnouncement', 'recordingAnnouncement must be a boolean')
        values['recording_announcement'] = payload['recordingAnnouncement']
    if 'recordingRetentionDays' in payload:
        values['recording_retention_days'] = _range(
            payload['recordingRetentionDays'], *RETENTION_DAYS_RANGE, field='recordingRetentionDays',
        )
    for key, (field, selection) in {**QUEUE_CHOICES, **REPORT_CHOICES, **MONITOR_CHOICES}.items():
        if key in payload:
            values[field] = _choice(payload[key], selection, key)
    for key, (field, bounds) in QUEUE_RANGES.items():
        if key in payload:
            values[field] = _range(payload[key], *bounds, field=key)
    return values


def current_settings():
    """The database's one settings row, or 404 ``not_found`` when the installed record is missing."""
    settings = request.env['liwan.telephony.settings']._liwan_current()
    if not settings:
        raise ApiError(404, 'not_found', MISSING_SETTINGS)
    return settings


def require_root_manager():
    """403 ``forbidden`` unless the session works in the root company and holds ``telephony.manage`` there.

    What it guards binds every company of the database, so a grant held in one branch is not enough: the route's
    ``requires_capability`` gate accepts a capability held in any company of the current company's branch scope,
    which is why the root grant is checked here, in the root company itself.
    """
    root = request.env['liwan.entitlement.service']._liwan_profile().root_company_id
    service = request.env['liwan.access.service']
    if request.env.company != root or not service._liwan_has_capability(
        request.env.user, MANAGE_CAPABILITY, company=root,
    ):
        raise ApiError(403, 'forbidden', 'these telephony settings belong to the managers of the root company')


class TelephonySettingsController(http.Controller):

    @http.route(SETTINGS, type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='read')
    @requires_capability('telephony.use')
    def get_settings(self, **_):
        """The database's telephony settings: the values in effect for every company."""
        return dump_telephony_settings(current_settings())

    @http.route('/api/v1/telephony/settings/options', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='read')
    @requires_capability('telephony.use')
    def get_settings_options(self, **_):
        return dump_telephony_options()

    @http.route(SETTINGS, type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def patch_settings(self, **payload):
        require_root_manager()
        queue_change = bool(QUEUE_KEYS & set(payload))
        entitlements = request.env['liwan.entitlement.service']
        if queue_change or set(REPORT_CHOICES) & set(payload):
            entitlements.require(QUEUES_FEATURE)
        if set(MONITOR_CHOICES) & set(payload):
            entitlements.require(MONITORING_FEATURE)
        values = parse_settings(payload)
        settings = current_settings()
        if values:
            settings.write(values)
        # A save is pushed even when it changed nothing: the agent may have missed an earlier push.
        settings._liwan_queue_agent_push()
        if queue_change:
            settings._liwan_queue_agent_config_push()
        return dump_telephony_settings(settings)
