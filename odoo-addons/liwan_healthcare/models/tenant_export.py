# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The healthcare contribution to the general tenant export: the settings models and the lists behind the practitioners, and
nothing else. Every other model of the application is mapped to the clinical reason, which also refuses a dataset another
addon would declare over one."""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import (
    REASON_CLINICAL,
    model_dataset,
)

APP = 'healthcare'
MODEL_PREFIX = 'liwan.healthcare.'
# Every dataset is an explicit allowlist: a new field is not exported until someone decides it belongs in the export.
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
PRACTITIONER_GRADE_FIELDS = ('id', 'name', 'sequence', 'active', 'create_date', 'write_date')
SPECIALTY_FIELDS = ('id', 'company_id', 'name', 'sequence', 'active', 'create_date', 'write_date')
PRACTITIONER_FIELDS = (
    'id',
    'company_id',
    'user_id',
    'name',
    'kind',
    'specialty_id',
    'license_number',
    'license_expires_on',
    'supervisor_id',
    'grade_id',
    'active',
    'create_date',
    'write_date',
)
# Key, title, model and columns of every dataset; a model listed here leaves the clinical set.
DATASETS = (
    ('healthcare_settings', 'Settings', 'liwan.healthcare.settings', SETTINGS_FIELDS),
    ('healthcare_tenant_settings', 'Tenant settings', 'liwan.healthcare.tenant.settings', TENANT_SETTINGS_FIELDS),
    ('healthcare_practitioner_grades', 'Practitioner grades', 'liwan.healthcare.practitioner.grade', PRACTITIONER_GRADE_FIELDS),
    ('healthcare_specialties', 'Specialties', 'liwan.healthcare.specialty', SPECIALTY_FIELDS),
    ('healthcare_practitioners', 'Practitioners', 'liwan.healthcare.practitioner', PRACTITIONER_FIELDS),
)
EXPORTED_MODELS = {model for _key, _title, model, _columns in DATASETS}


class LiwanHealthcareTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            *(model_dataset(self.env, APP, key, title, model, fields=columns) for key, title, model, columns in DATASETS),
        ]

    @api.model
    def _liwan_export_technical_models(self):
        # Read from the registry, so a model added later cannot be forgotten.
        clinical = {name for name in self.env.registry if name.startswith(MODEL_PREFIX)} - EXPORTED_MODELS
        return {**super()._liwan_export_technical_models(), **dict.fromkeys(clinical, REASON_CLINICAL)}
