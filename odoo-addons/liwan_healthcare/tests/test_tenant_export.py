# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.models.tenant_export_archive import run_step
from odoo.addons.liwan_api.models.tenant_export_hooks import (
    REASON_CLINICAL,
    REASONS_NEVER_EXPORTED,
    model_dataset,
)
from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    datasets_by_key,
    rows_of,
)

PREFIX = 'liwan.healthcare.'
PROBE = 'liwan.healthcare.probe'
# The only healthcare datasets, and the one model each covers.
SETTINGS = {
    'healthcare_settings': 'liwan.healthcare.settings',
    'healthcare_tenant_settings': 'liwan.healthcare.tenant.settings',
}
PRACTITIONER_LISTS = {
    'healthcare_practitioner_grades': 'liwan.healthcare.practitioner.grade',
    'healthcare_specialties': 'liwan.healthcare.specialty',
    'healthcare_practitioners': 'liwan.healthcare.practitioner',
}
DATASETS = {**SETTINGS, **PRACTITIONER_LISTS}


@tagged('post_install', '-at_install', 'liwan')
class TestHealthcareTenantExport(TransactionCase):
    """Of the healthcare models only the settings and the practitioner lists leave through the general export, today and later."""

    def _clinical(self):
        reasons = self.env['liwan.tenant.export.hooks']._liwan_export_technical_models()
        return {name for name, reason in reasons.items() if reason == REASON_CLINICAL}

    def _registry_models(self):
        return {name for name in self.env.registry if name.startswith(PREFIX)}

    def _with_probe_model(self):
        """A registry that holds one more healthcare model, as a later part of the application adds it."""
        return patch.dict(self.env.registry.models, {PROBE: self.env.registry['res.partner.category']})

    def test_every_healthcare_model_without_a_dataset_is_mapped_to_the_clinical_reason(self):
        self.assertIn(REASON_CLINICAL, REASONS_NEVER_EXPORTED)
        self.assertEqual(self._registry_models() - self._clinical(), set(DATASETS.values()))
        self.assertFalse(set(DATASETS.values()) & set(self.env['liwan.tenant.export.hooks']._liwan_export_technical_models()))

    def test_a_model_added_later_is_mapped_without_a_change(self):
        self.assertNotIn(PROBE, self._clinical())
        with self._with_probe_model():
            self.assertIn(PROBE, self._registry_models())
            self.assertIn(PROBE, self._clinical())
            self.assertEqual(self._registry_models() - self._clinical(), set(DATASETS.values()))

    def test_every_model_of_the_addon_carries_the_prefix_the_mapping_reads(self):
        own = {name for name, model in self.env.registry.items() if getattr(model, '_original_module', None) == 'liwan_healthcare'}
        self.assertEqual({name for name in own if not name.startswith(PREFIX)}, set())

    def test_no_dataset_of_an_installed_addon_names_another_healthcare_model(self):
        datasets = datasets_by_key(self.env)
        naming = {key: name for key, dataset in datasets.items() for name in dataset['models'] if name.startswith(PREFIX)}
        self.assertEqual(naming, DATASETS)
        self.assertEqual({key for key, dataset in datasets.items() if dataset['app'] == 'healthcare'}, set(DATASETS))

    def test_the_settings_of_every_company_and_of_the_tenant_are_exported(self):
        branch = self.env['res.company'].create({'name': 'Export branch', 'parent_id': self.env.company.id})
        Settings = self.env['liwan.healthcare.settings']
        for company, years in ((self.env.company, 20), (branch, 5)):
            Settings.create({'company_id': company.id, 'clinical_retention_years': years})
        self.env.ref('liwan_healthcare.tenant_settings').patient_sharing = 'branch'
        datasets = assert_contribution(self, SETTINGS)
        settings, tenant = datasets['healthcare_settings'], datasets['healthcare_tenant_settings']
        rows = rows_of(settings)
        self.assertEqual(
            dict(zip(column(settings, rows, 'company_id'), column(settings, rows, 'clinical_retention_years'), strict=True)),
            {self.env.company.id: 20, branch.id: 5},
        )
        self.assertEqual(column(tenant, rows_of(tenant), 'patient_sharing'), ['branch'])

    def test_practitioner_lists_are_exported_as_datasets(self):
        branch = self.env['res.company'].create({'name': 'Export branch', 'parent_id': self.env.company.id})
        grade = self.env['liwan.healthcare.practitioner.grade'].create({'name': 'Consultant', 'active': False})
        for company in (self.env.company, branch):
            specialty = self.env['liwan.healthcare.specialty'].create({'company_id': company.id, 'name': 'Psychology'})
            self.env['liwan.healthcare.practitioner'].create({
                'company_id': company.id, 'name': 'Visitor', 'kind': 'psychologist', 'specialty_id': specialty.id,
                'grade_id': grade.id, 'license_number': 'L-1',
            })
        datasets = assert_contribution(self, PRACTITIONER_LISTS)
        self.assertFalse(set(PRACTITIONER_LISTS.values()) & self._clinical())
        # Archived rows and the rows of every company are exported.
        grades, specialties, practitioners = (datasets[key] for key in PRACTITIONER_LISTS)
        self.assertEqual(column(grades, rows_of(grades), 'name'), ['Consultant'])
        self.assertEqual(column(specialties, rows_of(specialties), 'company_id'), [self.env.company.id, branch.id])
        rows = rows_of(practitioners)
        self.assertEqual(column(practitioners, rows, 'company_id'), [self.env.company.id, branch.id])
        self.assertEqual(column(practitioners, rows, 'license_number'), ['L-1', 'L-1'])

    def test_every_stored_field_is_a_column(self):
        """A field added later fails here until someone decides whether it belongs in the export."""
        datasets = datasets_by_key(self.env)
        for key, model in DATASETS.items():
            with self.subTest(key):
                stored = {name for name, field in self.env[model]._fields.items() if field.store}
                self.assertEqual(stored - set(datasets[key]['header']), {'create_uid', 'write_uid'})

    def test_a_dataset_over_a_healthcare_model_fails_the_build(self):
        with self._with_probe_model():
            dataset = model_dataset(self.env, 'sample', 'sample_probe', 'Probe', PROBE, fields=('id', 'name'))
            with self.assertRaisesRegex(ValueError, f'{PROBE} is never exported'):
                run_step(self.env, None, {'plan': [], 'index': 0}, {'sample_probe': dataset})
