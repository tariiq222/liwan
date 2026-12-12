# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Telephony datasets of the tenant export: lines (metadata only), line numbers, extensions, queues and their members,
break reasons, call logs and settings.

SIP credentials, trunk usernames, passwords, webhook secrets and auth tokens are strictly excluded from this export.
"""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import (
    REASON_LOG,
    REASON_RUNTIME,
    model_dataset,
)

APP = 'telephony'

# Explicit metadata allowlist: never auth_username, provider/device passwords, webhook secrets or diagnostics.
LINE_FIELDS = (
    'id',
    'name',
    'kind',
    'mode',
    'auth_method',
    'provider_host',
    'provider_port',
    'outbound_format',
    'caller_id',
    'max_concurrent',
    'state',
    'last_tested_at',
    'is_default_outbound',
    'active',
    'company_id',
    'create_date',
    'write_date',
)
LINE_NUMBER_FIELDS = (
    'id',
    'line_id',
    'number',
    'destination_type',
    'extension_id',
    'queue_id',
    'company_id',
    'create_date',
    'write_date',
)
EXTENSION_FIELDS = (
    'id',
    'number',
    'user_id',
    'active',
    'agent_status',
    'break_reason_id',
    'agent_status_changed_at',
    'agent_auto_reason',
    'company_id',
    'create_date',
    'write_date',
)
QUEUE_FIELDS = (
    'id',
    'name',
    'number',
    'active',
    'strategy',
    'max_wait_seconds',
    'no_answer_retries',
    'max_waiting_callers',
    'hold_music',
    'position_announcement',
    'position_announcement_seconds',
    'recording',
    'no_answer_type',
    'no_answer_extension_id',
    'no_answer_queue_id',
    'no_answer_announcement',
    'no_answer_number',
    'company_id',
    'create_date',
    'write_date',
)
QUEUE_MEMBER_FIELDS = (
    'id',
    'queue_id',
    'extension_id',
    'position',
    'company_id',
    'create_date',
    'write_date',
)
BREAK_REASON_FIELDS = (
    'id',
    'name',
    'active',
    'sequence',
    'create_date',
    'write_date',
)
CALL_FIELDS = (
    'id',
    'linkedid',
    'direction',
    'state',
    'remote_number',
    'extension_number',
    'partner_id',
    'user_id',
    'extension_id',
    'started_at',
    'answered_at',
    'ended_at',
    'recording_state',
    'anonymised_at',
    'line_id',
    'queue_id',
    'wait_seconds',
    'abandoned',
    'company_id',
    'create_date',
    'write_date',
)
SETTINGS_FIELDS = (
    'id',
    'recording_policy',
    'recording_announcement',
    'recording_retention_days',
    'queue_default_strategy',
    'queue_default_max_waiting_callers',
    'queue_default_hold_music',
    'queue_ring_seconds',
    'queue_wrap_up_seconds',
    'abandoned_threshold_seconds',
    'agent_status_policy',
    'agent_auto_unavailable_missed_calls',
    'create_date',
    'write_date',
)


class LiwanTelephonyTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            model_dataset(self.env, APP, 'telephony_lines', 'Lines', 'liwan.telephony.line', fields=LINE_FIELDS),
            model_dataset(
                self.env, APP, 'telephony_line_numbers', 'Line numbers', 'liwan.telephony.line.number',
                fields=LINE_NUMBER_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'telephony_extensions', 'Extensions', 'liwan.telephony.extension',
                fields=EXTENSION_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'telephony_queues', 'Queues', 'liwan.telephony.queue', fields=QUEUE_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'telephony_queue_members', 'Queue members', 'liwan.telephony.queue.member',
                fields=QUEUE_MEMBER_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'telephony_break_reasons', 'Break reasons', 'liwan.telephony.break.reason',
                fields=BREAK_REASON_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'telephony_calls', 'Call logs', 'liwan.telephony.call',
                fields=CALL_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'telephony_report_schedules', 'Report schedules', 'liwan.telephony.report.schedule',
                fields=('id', 'name', 'company_id', 'owner_id', 'frequency', 'time', 'timezone', 'queue_id', 'recipient_ids', 'active', 'create_date', 'write_date'),
            ),
            model_dataset(
                self.env, APP, 'telephony_settings', 'Settings', 'liwan.telephony.settings',
                fields=SETTINGS_FIELDS,
            ),
        ]

    @api.model
    def _liwan_export_technical_models(self):
        return {
            **super()._liwan_export_technical_models(),
            'liwan.telephony.event': REASON_RUNTIME,
            'liwan.telephony.report.attempt': REASON_LOG,
            'liwan.telephony.recording.access': REASON_LOG,
        }
