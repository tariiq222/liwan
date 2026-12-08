# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
import json
from pathlib import Path

from odoo.tests import TransactionCase, tagged

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.16.0' / 'pre-settings-company-fields.py'
BEFORE = '19.0.1.15.0'
CREATORS_PARAM = 'liwan_pmo.project_creators'
STAGES_PARAM = 'liwan_pmo.default_stages'
STAGES = [{'name': 'Draft', 'fold': False}, {'name': 'Done', 'fold': True}]


def load_migration():
    spec = importlib.util.spec_from_file_location('pre_settings_company_fields', MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install', 'liwan')
class TestPmoSettingsMigration(TransactionCase):
    """The global creators/stages parameters move onto every company, then the parameters are deleted."""

    def setUp(self):
        super().setUp()
        self.params = self.env['ir.config_parameter'].sudo()
        self.company_a = self.env.company
        self.company_b = self.env['res.company'].create({'name': 'PMO settings migration B'})
        # The old flag column is gone from the model; the script reads it from the table, so recreate it here.
        self.env.cr.execute(
            'ALTER TABLE res_company ADD COLUMN IF NOT EXISTS liwan_pmo_settings_initialized boolean',
        )

    def _mark_initialized(self, company, creators, stages):
        self.env.cr.execute(
            'UPDATE res_company SET liwan_pmo_settings_initialized = TRUE, '
            'liwan_pmo_project_creators = %s, liwan_pmo_default_stages = %s WHERE id = %s',
            [creators, stages, company.id],
        )

    def _stored(self, company):
        company.invalidate_recordset(['liwan_pmo_project_creators', 'liwan_pmo_default_stages'])
        return company.liwan_pmo_project_creators, company.liwan_pmo_default_stages

    def test_non_default_values_carry_to_unsaved_companies_only(self):
        self.params.set_param(CREATORS_PARAM, 'employees')
        self.params.set_param(STAGES_PARAM, json.dumps(STAGES))
        own_stages = json.dumps([{'name': 'Own', 'fold': False}])
        self._mark_initialized(self.company_a, 'managers', own_stages)

        load_migration().migrate(self.env.cr, BEFORE)

        self.assertEqual(self._stored(self.company_a), ('managers', own_stages))
        creators, stages = self._stored(self.company_b)
        self.assertEqual(creators, 'employees')
        self.assertEqual(json.loads(stages), STAGES)
        self.assertEqual(self.env['liwan.pmo.settings'].with_company(self.company_b).get()['project_creators'], 'employees')
        self.assertFalse(self.params.get_param(CREATORS_PARAM))
        self.assertFalse(self.params.get_param(STAGES_PARAM))

    def test_malformed_values_leave_field_defaults_and_rerun_is_a_noop(self):
        self.params.set_param(CREATORS_PARAM, 'anyone')
        self.params.set_param(STAGES_PARAM, '[{"fold": true}]')

        load_migration().migrate(self.env.cr, BEFORE)
        load_migration().migrate(self.env.cr, BEFORE)

        self.assertEqual(self._stored(self.company_b), ('managers', False))
        self.assertFalse(self.params.get_param(CREATORS_PARAM))
        self.assertFalse(self.params.get_param(STAGES_PARAM))

    def test_fresh_install_does_nothing(self):
        self.params.set_param(CREATORS_PARAM, 'employees')
        self.assertIsNone(load_migration().migrate(self.env.cr, False))
        self.assertEqual(self.params.get_param(CREATORS_PARAM), 'employees')
