# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanHelpdeskCase

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.5.0' / 'post-vendor-support-records.py'
PREVIOUS = '19.0.1.4.0'
TEAMS = '/api/v1/helpdesk/settings/teams'
REPORTS = '/api/v1/helpdesk/reports'


@tagged('post_install', '-at_install', 'liwan')
class TestHelpdeskVendorSupportMigration(LiwanHelpdeskCase):
    """The 19.0.1.5.0 migration: a desk that named vendor support names it no more, and keeps its own people."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = new_test_user(
            cls.env, login='helpdesk_support_old', name='Old desk support', groups='liwan_core.group_vendor_support',
            company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
        )
        cls.people = cls.team.user_ids
        cls.team.write({'user_ids': [Command.link(cls.support.id)], 'user_id': cls.support.id})
        cls.archived_team = cls._team(cls.company, 'Archived team')
        cls.archived_team.write({'user_ids': [Command.link(cls.support.id)], 'user_id': cls.support.id, 'active': False})
        cls.led_by_agent = cls._team(cls.company, 'Led by an agent')
        cls.led_by_agent.write({'user_ids': [Command.set([cls.agent.id, cls.support.id])], 'user_id': cls.agent.id})
        closed_stage = cls.env['helpdesk.ticket.stage'].search([
            ('closed', '=', True), ('team_ids', 'in', cls.team.id),
        ], limit=1)
        cls.open_ticket = cls._ticket('Open', cls.support)
        cls.closed_ticket = cls._ticket('Closed', cls.support)
        cls.closed_ticket.stage_id = closed_stage
        cls.archived_ticket = cls._ticket('Archived', cls.support)
        cls.archived_ticket.active = False
        cls.agents_ticket = cls._ticket('Of an agent', cls.agent)
        for record in (cls.open_ticket, cls.agents_ticket, cls.team):
            record.message_subscribe(partner_ids=(cls.support | cls.agent).partner_id.ids)
        cls.env.cr.precommit.run()

    @classmethod
    def _ticket(cls, name, user):
        return cls.env['helpdesk.ticket'].create({
            'name': name, 'description': name, 'team_id': cls.team.id, 'company_id': cls.company.id, 'user_id': user.id,
        })

    def migrate(self, version=PREVIOUS):
        spec = importlib.util.spec_from_file_location('post_vendor_support_records', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, version)
        self.env.cr.precommit.run()
        self.env.invalidate_all()

    def state(self):
        """Everything the script writes, with the log of the tickets."""
        teams = self.team | self.archived_team | self.led_by_agent
        tickets = self.open_ticket | self.closed_ticket | self.archived_ticket | self.agents_ticket
        return (
            [(team.user_id, team.user_ids) for team in teams],
            [(ticket.user_id, ticket.stage_id, ticket.closed_date, ticket.liwan_last_activity_at) for ticket in tickets],
            [record.message_partner_ids for record in (*teams, *tickets)],
            [ticket.message_ids for ticket in tickets],
        )

    def test_the_migration_takes_support_out_of_the_teams(self):
        self.migrate()
        self.assertEqual((self.team.user_ids, self.team.user_id.ids), (self.people, []))
        self.assertEqual((self.archived_team.user_ids.ids, self.archived_team.user_id.ids), ([], []))
        self.assertFalse(self.archived_team.active)
        self.assertEqual((self.led_by_agent.user_ids, self.led_by_agent.user_id), (self.agent, self.agent))
        # What the settings form sends on a rename: the members and the leader it was given.
        self.as_user(self.manager)
        renamed = self.api('POST', TEAMS, {
            'id': self.team.id, 'name': 'Renamed', 'member_ids': self.team.user_ids.ids, 'leader_id': None,
        })
        self.assertEqual((renamed.status_code, self.team.name), (200, 'Renamed'), renamed.text)
        again = self.api('POST', TEAMS, {
            'id': self.team.id, 'name': 'Renamed', 'member_ids': [*self.team.user_ids.ids, self.support.id],
        })
        self.assertEqual((again.status_code, again.json()['field']), (422, 'member_ids'), again.text)

    def test_the_migration_unassigns_the_tickets_of_support(self):
        facts = [(ticket.stage_id, ticket.closed_date, ticket.liwan_last_activity_at)
                 for ticket in (self.open_ticket, self.closed_ticket, self.archived_ticket)]
        self.as_user(self.manager)
        self.assertIn(self.support.name, [row['name'] for row in self.api('GET', REPORTS).json()['agents']])
        self.migrate()
        released = self.open_ticket | self.closed_ticket | self.archived_ticket
        self.assertFalse(released.user_id)
        self.assertEqual(self.agents_ticket.user_id, self.agent)
        self.assertEqual(
            [(ticket.stage_id, ticket.closed_date, ticket.liwan_last_activity_at) for ticket in released], facts,
        )
        for ticket in released:
            self.assertIn(self.support.name, ticket.message_ids.tracking_value_ids.mapped('old_value_char'), ticket.name)
        report = self.api('GET', REPORTS).json()
        self.assertNotIn(self.support.name, [row['name'] for row in report['agents']])
        self.assertIn(self.agent.name, [row['name'] for row in report['agents']])

    def test_the_migration_ends_what_support_follows(self):
        self.migrate()
        self.assertFalse(self.env['mail.followers'].search([
            ('partner_id', '=', self.support.partner_id.id),
            ('res_model', 'in', ('helpdesk.ticket', 'helpdesk.ticket.team')),
        ]))
        for record in (self.open_ticket, self.agents_ticket, self.team):
            self.assertIn(self.agent.partner_id, record.message_partner_ids)
        # A follower of the team would follow this one from its creation.
        self.assertNotIn(self.support.partner_id, self._ticket('New', self.agent).message_partner_ids)

    def test_a_second_run_changes_nothing(self):
        self.migrate()
        first = self.state()
        self.migrate()
        self.assertEqual(self.state(), first)

    def test_a_fresh_install_migrates_nothing(self):
        before = self.state()
        self.migrate(version=None)
        self.assertEqual(self.state(), before)
