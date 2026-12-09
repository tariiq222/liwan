# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Telephony datasets of the tenant export: lines (metadata only), line numbers, extensions, call logs and settings.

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
    'extension_id',
    'company_id',
    'create_date',
    'write_date',
)
EXTENSION_FIELDS = (
    'id',
    'number',
    'user_id',
    'active',
    'company_id',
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
    'company_id',
    'create_date',
    'write_date',
)
SETTINGS_FIELDS = (
    'id',
    'recording_policy',
    'recording_announcement',
    'recording_retention_days',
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
                self.env, APP, 'telephony_calls', 'Call logs', 'liwan.telephony.call',
                fields=CALL_FIELDS,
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
            'liwan.telephony.recording.access': REASON_LOG,
        }
