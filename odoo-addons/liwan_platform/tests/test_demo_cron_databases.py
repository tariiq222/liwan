# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib
from unittest.mock import patch

from odoo.tests import BaseCase, tagged


@tagged('post_install', '-at_install', 'liwan')
class TestCronDatabasesSkipDemos(BaseCase):
    """`liwan_shared_dbselect` is server-wide and not installable, so its cron list is tested from here."""

    def setUp(self):
        self.dbselect = importlib.import_module('odoo.addons.liwan_shared_dbselect')

    def test_a_demo_database_never_reaches_the_schema_gate_or_the_cron_list(self):
        listed = [
            'liwan_demo_0123456789ab',
            'liwan_demo_template_0123456789abcdef_0123456789abcdef',
            'liwan_tenant_a',
            'liwan_tenant_b',
        ]
        judged = []

        def gate(database):
            judged.append(database)
            return 'module_pending' if database == 'liwan_tenant_b' else None

        with patch.object(self.dbselect, 'list_connectable_dbs', return_value=listed), \
                patch.object(self.dbselect, 'database_schema_problem', side_effect=gate):
            cron = self.dbselect.list_cron_dbs()
        self.assertEqual(cron, ['liwan_tenant_a'])
        self.assertEqual(judged, ['liwan_tenant_a', 'liwan_tenant_b'])
