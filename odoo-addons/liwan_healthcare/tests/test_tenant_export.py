# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.models.tenant_export_archive import run_step
from odoo.addons.liwan_api.models.tenant_export_hooks import (
    REASON_CLINICAL,
    REASONS_NEVER_EXPORTED,
    model_dataset,
)
from odoo.addons.liwan_api.tests.tenant_export_support import datasets_by_key

PREFIX = 'liwan.healthcare.'
PROBE = 'liwan.healthcare.probe'


@tagged('post_install', '-at_install', 'liwan')
class TestHealthcareTenantExport(TransactionCase):
    """No healthcare model leaves through the general export, today's or a later one."""

    def _clinical(self):
        reasons = self.env['liwan.tenant.export.hooks']._liwan_export_technical_models()
        return {name for name, reason in reasons.items() if reason == REASON_CLINICAL}

    def _registry_models(self):
        return {name for name in self.env.registry if name.startswith(PREFIX)}

    def _with_probe_model(self):
        """A registry that holds one more healthcare model, as a later part of the application adds it."""
        return patch.dict(self.env.registry.models, {PROBE: self.env.registry['res.partner.category']})

    def test_every_healthcare_model_is_mapped_to_the_clinical_reason(self):
        self.assertIn(REASON_CLINICAL, REASONS_NEVER_EXPORTED)
        self.assertEqual(self._registry_models() - self._clinical(), set())

    def test_a_model_added_later_is_mapped_without_a_change(self):
        self.assertNotIn(PROBE, self._clinical())
        with self._with_probe_model():
            self.assertIn(PROBE, self._registry_models())
            self.assertIn(PROBE, self._clinical())
            self.assertEqual(self._registry_models() - self._clinical(), set())

    def test_every_model_of_the_addon_carries_the_prefix_the_mapping_reads(self):
        own = {name for name, model in self.env.registry.items() if getattr(model, '_original_module', None) == 'liwan_healthcare'}
        self.assertEqual({name for name in own if not name.startswith(PREFIX)}, set())

    def test_no_dataset_of_an_installed_addon_names_a_healthcare_model(self):
        datasets = datasets_by_key(self.env)
        self.assertTrue(datasets)
        naming = {key: name for key, dataset in datasets.items() for name in dataset['models'] if name.startswith(PREFIX)}
        self.assertEqual(naming, {})
        self.assertEqual([key for key, dataset in datasets.items() if dataset['app'] == 'healthcare'], [])

    def test_a_dataset_over_a_healthcare_model_fails_the_build(self):
        with self._with_probe_model():
            dataset = model_dataset(self.env, 'sample', 'sample_probe', 'Probe', PROBE, fields=('id', 'name'))
            with self.assertRaisesRegex(ValueError, f'{PROBE} is never exported'):
                run_step(self.env, None, {'plan': [], 'index': 0}, {'sample_probe': dataset})
