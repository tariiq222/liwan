# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_telephony.models.telephony_queue import (
    ANNOUNCEMENTS,
    CALLBACK_DELAY_SECONDS_RANGE,
    DEFAULT_CALLBACK_DELAY_SECONDS,
    DEFAULT_MAX_WAIT_SECONDS,
    DEFAULT_NO_ANSWER_RETRIES,
    DEFAULT_POSITION_ANNOUNCEMENT,
    DEFAULT_POSITION_ANNOUNCEMENT_SECONDS,
    DEFAULT_QUEUE_RECORDING,
    DESTINATION_TYPES,
    HOLD_MUSIC,
    MAX_WAIT_SECONDS_RANGE,
    MAX_WAITING_CALLERS_RANGE,
    NO_ANSWER_RETRIES_RANGE,
    POSITION_ANNOUNCEMENT_SECONDS_RANGE,
    QUEUE_RECORDING,
    STRATEGIES,
)
from odoo.addons.liwan_telephony.models.telephony_settings import (
    ABANDONED_THRESHOLD_SECONDS_RANGE,
    AGENT_STATUS_POLICIES,
    DEFAULT_ABANDONED_THRESHOLD_SECONDS,
    DEFAULT_AGENT_STATUS_POLICY,
    DEFAULT_HOLD_MUSIC,
    DEFAULT_MAX_WAITING_CALLERS,
    DEFAULT_MISSED_CALLS,
    DEFAULT_MONITOR_AGENT_NOTICE,
    DEFAULT_QUEUE_STRATEGY,
    DEFAULT_RECORDING_ANNOUNCEMENT,
    DEFAULT_RECORDING_POLICY,
    DEFAULT_REPORT_EXPORT_POLICY,
    DEFAULT_REPORT_HANDLE_TIME_MODE,
    DEFAULT_RETENTION_DAYS,
    DEFAULT_RING_SECONDS,
    DEFAULT_WRAP_UP_SECONDS,
    MISSED_CALLS_RANGE,
    MONITOR_AGENT_NOTICES,
    REPORT_EXPORT_POLICIES,
    REPORT_HANDLE_TIME_MODES,
    RETENTION_DAYS_RANGE,
    RING_SECONDS_RANGE,
    WRAP_UP_SECONDS_RANGE,
)


def dump_telephony_settings(settings):
    """The one wire shape of the database's telephony settings (packages/contracts/src/telephony/settings.ts)."""
    return {
        'recordingPolicy': settings.recording_policy,
        'recordingAnnouncement': settings.recording_announcement,
        'recordingRetentionDays': settings.recording_retention_days,
        'queueDefaultStrategy': settings.queue_default_strategy,
        'queueRingSeconds': settings.queue_ring_seconds,
        'queueWrapUpSeconds': settings.queue_wrap_up_seconds,
        'queueDefaultMaxWaitingCallers': settings.queue_default_max_waiting_callers,
        'queueDefaultHoldMusic': settings.queue_default_hold_music,
        'abandonedThresholdSeconds': settings.abandoned_threshold_seconds,
        'agentStatusPolicy': settings.agent_status_policy,
        'agentAutoUnavailableMissedCalls': settings.agent_auto_unavailable_missed_calls,
        'reportHandleTimeMode': settings.report_handle_time_mode,
        'reportExportPolicy': settings.report_export_policy,
        'monitorAgentNotice': settings.monitor_agent_notice,
    }


def dump_telephony_options():
    """The choices, declared defaults and numeric bounds of the settings and queue forms.

    A new queue's strategy, hold music and waiting limit come from the saved settings, so they have no declared queue
    default here.
    """
    enums = {
        'strategy': STRATEGIES,
        'holdMusic': HOLD_MUSIC,
        'agentStatusPolicy': AGENT_STATUS_POLICIES,
        'recording': QUEUE_RECORDING,
        'destinationType': DESTINATION_TYPES,
        'announcement': ANNOUNCEMENTS,
        'reportHandleTimeMode': REPORT_HANDLE_TIME_MODES,
        'reportExportPolicy': REPORT_EXPORT_POLICIES,
        'monitorAgentNotice': MONITOR_AGENT_NOTICES,
    }
    return {
        'enums': {name: list(dict(selection)) for name, selection in enums.items()},
        'defaults': {
            'recordingPolicy': DEFAULT_RECORDING_POLICY,
            'recordingAnnouncement': DEFAULT_RECORDING_ANNOUNCEMENT,
            'recordingRetentionDays': DEFAULT_RETENTION_DAYS,
            'queueDefaultStrategy': DEFAULT_QUEUE_STRATEGY,
            'queueRingSeconds': DEFAULT_RING_SECONDS,
            'queueWrapUpSeconds': DEFAULT_WRAP_UP_SECONDS,
            'queueDefaultMaxWaitingCallers': DEFAULT_MAX_WAITING_CALLERS,
            'queueDefaultHoldMusic': DEFAULT_HOLD_MUSIC,
            'abandonedThresholdSeconds': DEFAULT_ABANDONED_THRESHOLD_SECONDS,
            'agentStatusPolicy': DEFAULT_AGENT_STATUS_POLICY,
            'agentAutoUnavailableMissedCalls': DEFAULT_MISSED_CALLS,
            'reportHandleTimeMode': DEFAULT_REPORT_HANDLE_TIME_MODE,
            'reportExportPolicy': DEFAULT_REPORT_EXPORT_POLICY,
            'monitorAgentNotice': DEFAULT_MONITOR_AGENT_NOTICE,
            'maxWaitSeconds': DEFAULT_MAX_WAIT_SECONDS,
            'noAnswerRetries': DEFAULT_NO_ANSWER_RETRIES,
            'positionAnnouncement': DEFAULT_POSITION_ANNOUNCEMENT,
            'waitTimeAnnouncement': False,
            'positionAnnouncementSeconds': DEFAULT_POSITION_ANNOUNCEMENT_SECONDS,
            'recording': DEFAULT_QUEUE_RECORDING,
            'callbackEnabled': False,
            'callbackDelaySeconds': DEFAULT_CALLBACK_DELAY_SECONDS,
        },
        'ranges': {
            key: list(bounds) for key, bounds in {
                'recordingRetentionDays': RETENTION_DAYS_RANGE,
                'queueRingSeconds': RING_SECONDS_RANGE,
                'queueWrapUpSeconds': WRAP_UP_SECONDS_RANGE,
                'queueDefaultMaxWaitingCallers': MAX_WAITING_CALLERS_RANGE,
                'abandonedThresholdSeconds': ABANDONED_THRESHOLD_SECONDS_RANGE,
                'agentAutoUnavailableMissedCalls': MISSED_CALLS_RANGE,
                'maxWaitSeconds': MAX_WAIT_SECONDS_RANGE,
                'callbackDelaySeconds': CALLBACK_DELAY_SECONDS_RANGE,
                'noAnswerRetries': NO_ANSWER_RETRIES_RANGE,
                'maxWaitingCallers': MAX_WAITING_CALLERS_RANGE,
                'positionAnnouncementSeconds': POSITION_ANNOUNCEMENT_SECONDS_RANGE,
            }.items()
        },
    }
