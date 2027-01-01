# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path

from odoo.tests import TransactionCase, tagged

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.7.0' / 'pre-take-over-turnstile-access.py'
PREVIOUS = '19.0.1.6.0'
SOURCE = 'liwan_crm'
TARGET = 'liwan_integrations_sa'
NAMES = (
    'access_liwan_integration_connection_integration_key',
    'access_liwan_integration_secret_integration_key',
    'rule_liwan_integration_connection_turnstile_integration_key',
    'rule_liwan_integration_secret_turnstile_integration_key',
)


@tagged('post_install', '-at_install', 'liwan')
class TestTurnstileHandoverMigration(TransactionCase):
    """The pre- script takes the Turnstile rows and rules of the integration key identity over from liwan_crm."""

    def setUp(self):
        super().setUp()
        spec = importlib.util.spec_from_file_location('pre_take_over_turnstile_access', MIGRATION)
        self.migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.migration)

    def held(self, module):
        """``{name: record id}`` of the four xml ids that ``module`` holds."""
        rows = self.env['ir.model.data'].search([('module', '=', module), ('name', 'in', NAMES)])
        return {row.name: row.res_id for row in rows}

    def old_layout(self):
        """The four xml ids as 19.0.1.6.0 left them: owned by liwan_crm. Returns the records they name."""
        records = self.held(TARGET)
        self.assertEqual(set(records), set(NAMES))
        self.env['ir.model.data'].search([('module', '=', TARGET), ('name', 'in', NAMES)]).write({'module': SOURCE})
        self.assertFalse(self.held(TARGET))
        return records

    def test_the_four_xml_ids_change_owner_and_keep_their_rows(self):
        records = self.old_layout()
        self.migration.migrate(self.env.cr, PREVIOUS)
        for name, res_id in records.items():
            with self.subTest(name=name):
                self.assertEqual(self.env.ref(f'{TARGET}.{name}').id, res_id)
        self.assertFalse(self.held(SOURCE))

    def test_running_it_again_changes_nothing(self):
        records = self.old_layout()
        self.migration.migrate(self.env.cr, PREVIOUS)
        self.migration.migrate(self.env.cr, PREVIOUS)
        self.assertEqual(self.held(TARGET), records)
        self.assertFalse(self.held(SOURCE))

    def test_nothing_to_take_over_is_not_an_error(self):
        records = self.held(TARGET)
        self.assertFalse(self.held(SOURCE))
        self.migration.migrate(self.env.cr, PREVIOUS)
        self.assertEqual(self.held(TARGET), records)

    def test_a_fresh_install_runs_nothing(self):
        records = self.old_layout()
        self.migration.migrate(self.env.cr, None)
        self.assertEqual(self.held(SOURCE), records)
        self.assertFalse(self.held(TARGET))
