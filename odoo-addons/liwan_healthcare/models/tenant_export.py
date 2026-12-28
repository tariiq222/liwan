# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The healthcare contribution to the general tenant export: the two settings models and nothing else. Every other model of
the application is mapped to the clinical reason, which also refuses a dataset another addon would declare over one."""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import (
    REASON_CLINICAL,
    model_dataset,
)

APP = 'healthcare'
MODEL_PREFIX = 'liwan.healthcare.'
SETTINGS_MODEL = 'liwan.healthcare.settings'
TENANT_SETTINGS_MODEL = 'liwan.healthcare.tenant.settings'
# Settings are an explicit allowlist: a new field is not exported until someone decides it belongs in the export.
SETTINGS_FIELDS = (
    'id',
    'company_id',
    'file_number_prefix',
    'identity_required',
    'record_visibility',
    'break_glass',
    'confidential_presence',
    'walk_in_encounters',
    'finish_requires_signed_note',
    'finish_requires_diagnosis',
    'unsigned_note_reminder_hours',
    'visiting_note_policy',
    'expired_license_policy',
    'prescription_valid_days',
    'clinical_retention_years',
    'revision',
    'create_date',
    'write_date',
)
TENANT_SETTINGS_FIELDS = ('id', 'patient_sharing', 'create_date', 'write_date')


class LiwanHealthcareTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            model_dataset(self.env, APP, 'healthcare_settings', 'Settings', SETTINGS_MODEL, fields=SETTINGS_FIELDS),
            model_dataset(
                self.env, APP, 'healthcare_tenant_settings', 'Tenant settings', TENANT_SETTINGS_MODEL,
                fields=TENANT_SETTINGS_FIELDS,
            ),
        ]

    @api.model
    def _liwan_export_technical_models(self):
        # Read from the registry, so a model added later cannot be forgotten.
        clinical = {name for name in self.env.registry if name.startswith(MODEL_PREFIX)} - {SETTINGS_MODEL, TENANT_SETTINGS_MODEL}
        return {**super()._liwan_export_technical_models(), **dict.fromkeys(clinical, REASON_CLINICAL)}
