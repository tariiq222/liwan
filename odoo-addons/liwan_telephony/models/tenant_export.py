# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Telephony datasets of the tenant export: lines (metadata only), line numbers, remote extension ranges,
extensions, queues and their members, missed queue offers, break reasons, call logs, settings, IVR voice prompts
(metadata) and IVR menus.

SIP credentials, trunk usernames, passwords, webhook secrets and auth tokens are strictly excluded from this export.
The audio of a voice prompt is a binary field, which the export framework never copies (it is listed under
``also_not_included``); only the prompt's name and duration are exported. The IVR revision, cell revision, dependency
cursor and repair flag, and the queue callback revision and sync flags, are synchronisation bookkeeping of the routing
engine and are not exported.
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
LINE_REMOTE_RANGE_FIELDS = (
    'id',
    'line_id',
    'first',
    'last',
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
    'routing_dnd',
    'routing_ring_seconds',
    'routing_dnd_extension_id',
    'routing_dnd_queue_id',
    'routing_no_answer_extension_id',
    'routing_no_answer_queue_id',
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
    'wait_time_announcement',
    'position_announcement_seconds',
    'recording',
    'callback_enabled',
    'callback_delay_seconds',
    'callback_prompt_id',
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
# The report's missed and offered counts come from these rows alone.
QUEUE_OFFER_FIELDS = (
    'id',
    'queue_id',
    'extension_id',
    'user_id',
    'occurred_at',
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
    'report_handle_time_mode',
    'report_export_policy',
    'monitor_agent_notice',
    'create_date',
    'write_date',
)
PROMPT_FIELDS = (
    'id',
    'name',
    'duration_ms',
    'company_id',
    'create_date',
    'write_date',
)
IVR_FIELDS = (
    'id',
    'company_id',
    'draft_id',
    'active_id',
    'pending_id',
    'create_date',
    'write_date',
)
IVR_SNAPSHOT_FIELDS = (
    'id',
    'ivr_id',
    'company_id',
    'closed_prompt_id',
    'unconfirmed',
    'create_date',
    'write_date',
)
IVR_MENU_FIELDS = (
    'id',
    'snapshot_id',
    'company_id',
    'key',
    'name',
    'prompt_id',
    'timeout_seconds',
    'attempts',
    'destination_type',
    'extension_id',
    'queue_id',
    'create_date',
    'write_date',
)
IVR_OPTION_FIELDS = (
    'id',
    'menu_id',
    'company_id',
    'digit',
    'destination_type',
    'extension_id',
    'queue_id',
    'target_menu_id',
    'create_date',
    'write_date',
)
IVR_BINDING_FIELDS = (
    'id',
    'snapshot_id',
    'company_id',
    'number_id',
    'menu_key',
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
                self.env, APP, 'telephony_line_remote_ranges', 'Line remote ranges',
                'liwan.telephony.line.remote.range', fields=LINE_REMOTE_RANGE_FIELDS,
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
                self.env, APP, 'telephony_queue_offers', 'Missed queue offers', 'liwan.telephony.queue.offer',
                fields=QUEUE_OFFER_FIELDS,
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
            model_dataset(
                self.env, APP, 'telephony_prompts', 'IVR voice prompts', 'liwan.telephony.prompt',
                fields=PROMPT_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'telephony_ivrs', 'IVR publications', 'liwan.telephony.ivr', fields=IVR_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'telephony_ivr_snapshots', 'IVR configurations', 'liwan.telephony.ivr.snapshot',
                fields=IVR_SNAPSHOT_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'telephony_ivr_menus', 'IVR menus', 'liwan.telephony.ivr.menu',
                fields=IVR_MENU_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'telephony_ivr_options', 'IVR menu options', 'liwan.telephony.ivr.option',
                fields=IVR_OPTION_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'telephony_ivr_bindings', 'IVR number bindings', 'liwan.telephony.ivr.binding',
                fields=IVR_BINDING_FIELDS,
            ),
        ]

    @api.model
    def _liwan_export_technical_models(self):
        return {
            **super()._liwan_export_technical_models(),
            'liwan.telephony.routing.fence': REASON_RUNTIME,
            'liwan.telephony.event': REASON_RUNTIME,
            'liwan.telephony.report.attempt': REASON_LOG,
            'liwan.telephony.recording.access': REASON_LOG,
            'liwan.telephony.call.monitor': REASON_LOG,
        }
