# Part of Odoo. See LICENSE file for full copyright and licensing details.
import io
import json
from unittest.mock import patch

import openpyxl

from odoo.tests import TransactionCase, tagged

from .test_tenant_export import HOOKS, ExportFixture
from odoo.addons.liwan_api.models import tenant_export as export_module
from odoo.addons.liwan_api.models import tenant_export_hooks as hooks_module
from odoo.addons.liwan_api.models.tenant_export_hooks import (
    REASON_CLINICAL,
    REASON_TEXTS,
    model_dataset,
)


@tagged('post_install', '-at_install', 'liwan')
class TestTenantExportClinicalReason(ExportFixture, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._fixture()

    def test_a_clinical_model_without_a_dataset_is_listed_with_its_reason_and_text(self):
        partner = self.env['res.partner'].create({'name': 'Export clinical owner'})
        self.env['res.partner.category'].create({'name': 'Export clinical record'})
        technical = {'res.partner.category': REASON_CLINICAL}
        with self.sample(partner), patch.object(type(self.env[HOOKS]), '_liwan_export_technical_models', lambda model: technical):
            job = self.build()
        self.assertEqual(job.state, 'done', job.failure)
        with self.archive(job) as zipped:
            manifest = json.loads(zipped.read('manifest.json'))
            workbook = openpyxl.load_workbook(io.BytesIO(zipped.read('manifest.xlsx')), read_only=True)
            cells = [value for sheet in workbook.worksheets for row in sheet.iter_rows(values_only=True) for value in row]
        flat = {item['model']: item for group in manifest['not_included'] for item in group['models']}
        item = flat['res.partner.category']
        self.assertEqual((item['reason'], item['text']), ('clinical', REASON_TEXTS[REASON_CLINICAL]))
        self.assertGreaterEqual(item['rows'], 1)
        self.assertIn(REASON_TEXTS[REASON_CLINICAL], cells)

    def test_a_dataset_that_covers_a_clinical_model_fails_the_build(self):
        env = self.env
        technical = {'res.partner.category': REASON_CLINICAL}

        def datasets(_model):
            return [model_dataset(env, 'sample', 'sample_categories', 'Sample categories', 'res.partner.category', fields=('id', 'name'))]

        hooks = type(env[HOOKS])
        with patch.object(hooks, '_liwan_export_datasets', datasets), \
                patch.object(hooks, '_liwan_export_technical_models', lambda model: technical), \
                self.assertLogs(export_module.__name__, 'ERROR') as logs:
            job = self.build()
        self.assertEqual((job.state, job.failure, job.archive_name), ('failed', 'build_failed', False))
        self.assertEqual(job.progress['rows'], {})
        self.assertEqual(
            str(logs.records[0].exc_info[1]),
            "tenant export dataset 'sample_categories': res.partner.category is never exported (clinical)",
        )

    def test_every_reason_code_has_a_text(self):
        codes = {value for name, value in vars(hooks_module).items() if name.startswith('REASON_') and name != 'REASON_TEXTS'}
        self.assertIn(REASON_CLINICAL, codes)
        self.assertEqual(set(REASON_TEXTS), codes)
        self.assertTrue(all(REASON_TEXTS.values()))
