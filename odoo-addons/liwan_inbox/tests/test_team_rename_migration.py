# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 19.0.1.37.0 migration: the inbox department becomes a team, with its rows, links and stored policy value."""
import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import SQL

SCRIPT = Path(__file__).parents[1] / 'migrations' / '19.0.1.37.0' / 'pre-rename-department-to-team.py'
PREVIOUS = '19.0.1.36.0'
LINKED_TABLES = (
    'liwan_inbox_conversation', 'liwan_inbox_conversation_cycle', 'liwan_inbox_channel', 'liwan_inbox_rule',
    'liwan_inbox_hours_range', 'liwan_inbox_hours_holiday', 'liwan_inbox_report_day',
)
CONSTRAINTS = SQL("""
    SELECT t.relname, c.conname
      FROM pg_constraint c
      JOIN pg_class t ON t.oid = c.conrelid
     WHERE t.relnamespace = current_schema::regnamespace AND t.relname ~ '^liwan_inbox_'
     ORDER BY 1, 2
""")
RELATIONS = SQL("""
    SELECT relname, relkind::text
      FROM pg_class
     WHERE relnamespace = current_schema::regnamespace AND relname ~ '^liwan_inbox_'
     ORDER BY 1
""")
COLUMNS = SQL("""
    SELECT table_name, column_name
      FROM information_schema.columns
     WHERE table_schema = current_schema AND table_name ~ '^liwan_inbox_'
     ORDER BY 1, 2
""")


def load_migration():
    spec = importlib.util.spec_from_file_location('rename_department_to_team', SCRIPT)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


@tagged('post_install', '-at_install', 'liwan')
class TestTeamRenameMigration(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.migration = load_migration()
        company = cls.env.company
        # A WhatsApp channel is created under the full first policy.
        cls.env['liwan.tenant.profile']._liwan_initialize_legacy_policy(
            cls.env['liwan.feature.registry']._liwan_installed_module_ids(),
        )
        cls.member = new_test_user(cls.env, login='inbox_rename_member', groups='base.group_user')
        cls.team = cls.env['liwan.inbox.team'].create({'name': 'Rename team', 'member_ids': [Command.set(cls.member.ids)]})
        connection = cls.env['liwan.integration.connection'].create({'provider': 'meta', 'external_id': '200000000037'})
        cls.channel = cls.env['liwan.inbox.channel'].create({
            'name': 'Rename line', 'phone_number_id': '100000000037', 'connection_id': connection.id, 'team_id': cls.team.id,
        })
        contact = cls.env['liwan.inbox.contact'].create({'name': 'Customer', 'phone': '+966500000037'})
        identity = cls.env['liwan.inbox.contact.identity'].create({
            'contact_id': contact.id, 'channel_kind': 'whatsapp', 'address': '966500000037', 'company_id': company.id,
        })
        cls.conversation = cls.env['liwan.inbox.conversation'].create({
            'channel_id': cls.channel.id, 'contact_id': contact.id, 'identity_id': identity.id, 'team_id': cls.team.id,
        })
        cls.settings = cls.env['liwan.inbox.settings']._get_for_company()

    def setUp(self):
        super().setUp()
        self.env.flush_all()
        self.current_schema = self.schema()
        self.restore_old_names()
        self.env.cr.execute(
            "UPDATE liwan_inbox_settings SET visibility_policy = 'department' WHERE id = %s", [self.settings.id],
        )
        self.env.invalidate_all()

    def schema(self):
        return [self.env.execute_query(query) for query in (RELATIONS, COLUMNS, CONSTRAINTS)]

    def restore_old_names(self):
        """Give the schema the names of 19.0.1.36.0: tables, columns, then the constraints, indexes and sequence."""
        cr = self.env.cr
        cr.execute('ALTER TABLE liwan_inbox_team RENAME TO liwan_inbox_department')
        cr.execute('ALTER TABLE liwan_inbox_team_user_rel RENAME TO liwan_inbox_department_user_rel')
        for table in (*LINKED_TABLES, 'liwan_inbox_department_user_rel'):
            cr.execute(SQL('ALTER TABLE %s RENAME COLUMN team_id TO department_id', SQL.identifier(table)))
        for table, name in self.env.execute_query(CONSTRAINTS):
            if 'team' in name:
                cr.execute(SQL(
                    'ALTER TABLE %s RENAME CONSTRAINT %s TO %s',
                    SQL.identifier(table), SQL.identifier(name), SQL.identifier(name.replace('team', 'department')),
                ))
        for name, kind in self.env.execute_query(RELATIONS):
            if 'team' in name:
                cr.execute(SQL(
                    'ALTER %s %s RENAME TO %s', SQL({'i': 'INDEX', 'S': 'SEQUENCE'}[kind]),
                    SQL.identifier(name), SQL.identifier(name.replace('team', 'department')),
                ))

    def migrate(self, version=PREVIOUS):
        self.migration.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def test_rows_and_links_survive_the_rename(self):
        self.migrate()
        team = self.env['liwan.inbox.team'].search([('name', '=', 'Rename team')])
        self.assertEqual(team, self.team)
        self.assertEqual(team.member_ids, self.member)
        self.assertEqual(self.conversation.team_id, team)
        self.assertEqual(self.channel.team_id, team)
        # The renamed sequence still numbers the renamed table.
        self.assertGreater(self.env['liwan.inbox.team'].create({'name': 'Next team'}).id, team.id)

    def test_no_name_of_the_old_model_is_left(self):
        old_names = [row for rows in self.schema() for row in rows if 'department' in ' '.join(row)]
        self.assertIn(('liwan_inbox_department_id_seq', 'S'), old_names)
        self.assertIn(('liwan_inbox_conversation', 'liwan_inbox_conversation_department_id_fkey'), old_names)
        self.migrate()
        self.assertEqual([row for rows in self.schema() for row in rows if 'department' in ' '.join(row)], [])
        # Every object has exactly the name a fresh install gives it.
        self.assertEqual(self.schema(), self.current_schema)

    def test_the_visibility_policy_value_is_carried(self):
        self.migrate()
        self.assertEqual(self.settings.visibility_policy, 'team')

    def test_a_second_run_and_a_fresh_install_change_nothing(self):
        cr = MagicMock()
        self.migration.migrate(cr, False)
        self.assertEqual(cr.mock_calls, [])
        self.migrate()
        self.settings.visibility_policy = 'all'
        self.env.flush_all()
        schema = self.schema()
        self.migrate()
        self.assertEqual(self.schema(), schema)
        self.assertEqual(self.settings.visibility_policy, 'all')
        self.assertEqual((self.conversation.team_id, self.team.member_ids), (self.team, self.member))

    def test_both_tables_stop_the_upgrade(self):
        self.env.cr.execute('CREATE TABLE liwan_inbox_team (id serial PRIMARY KEY)')
        with self.assertRaisesRegex(UserError, 'liwan_inbox_department.*liwan_inbox_team'):
            self.migration.migrate(self.env.cr, PREVIOUS)
