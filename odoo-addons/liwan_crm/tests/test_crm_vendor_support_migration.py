# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from datetime import datetime
from pathlib import Path

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanCrmCase

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.14.0' / 'post-vendor-support-records.py'
PREVIOUS = '19.0.1.13.0'
SETTINGS = '/api/v1/crm/settings'
DASHBOARD = '/api/v1/crm/dashboard'
NEXT_CALL = datetime(2026, 12, 30, 9, 0, 0)


@tagged('post_install', '-at_install', 'liwan')
class TestCrmVendorSupportMigration(LiwanCrmCase):
    """The 19.0.1.14.0 migration: a CRM that named vendor support names it no more, and keeps its own people."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = new_test_user(
            cls.env, login='crm_support_old', name='Old CRM support', groups='liwan_core.group_vendor_support',
            company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
        )
        cls.set_settings(
            distribution_mode='round_robin', distribution_user_ids=[Command.set([cls.agent.id, cls.support.id])],
        )
        cls.intake = cls.env['crm.lead.intake'].create({
            'name': 'Old intake', 'mode': 'server', 'source_id': cls.env['utm.source'].search([], limit=1).id,
            'company_id': cls.company.id, 'user_id': cls.support.id, 'active': False,
        })
        cls.open_lead = cls.make_lead(cls.support, contact_name='Open', liwan_next_call_at=NEXT_CALL)
        cls.won_lead = cls.make_lead(cls.support, contact_name='Won')
        cls.won_lead.action_set_won()
        cls.lost_lead = cls.make_lead(cls.support, contact_name='Lost')
        cls.lost_lead.action_set_lost()
        cls.agents_lead = cls.make_lead(cls.agent, contact_name='Of an agent')
        # What stock data stores at every installation, as a workspace of an earlier version holds it.
        cls.sales_team = cls.env.ref('sales_team.team_sales_department')
        cls.sales_team.user_id = cls.support
        cls.env['crm.team.member'].create([
            {'crm_team_id': cls.sales_team.id, 'user_id': user.id} for user in (cls.support, cls.agent)
        ])
        cls.archived_team = cls.env.ref('sales_team.salesteam_website_sales')
        cls.archived_team.user_id = cls.support
        cls.led_by_agent = cls.env['crm.team'].create({'name': 'Led by an agent', 'user_id': cls.agent2.id})
        for record in (cls.open_lead, cls.agents_lead, cls.sales_team):
            record.message_subscribe(partner_ids=(cls.support | cls.agent).partner_id.ids)
        cls.env.cr.precommit.run()

    def migrate(self, version=PREVIOUS):
        spec = importlib.util.spec_from_file_location('post_vendor_support_records', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, version)
        self.env.cr.precommit.run()
        self.env.invalidate_all()

    def memberships(self):
        return self.env['crm.team.member'].with_context(active_test=False).search([])

    def distribution_triggers(self):
        return self.env['ir.cron.trigger'].search([
            ('cron_id', '=', self.env.ref('liwan_crm.ir_cron_lead_distribution').id),
        ])

    def state(self):
        """Everything the script writes, with the log of the opportunities."""
        leads = self.open_lead | self.won_lead | self.lost_lead | self.agents_lead
        teams = self.sales_team | self.archived_team | self.led_by_agent
        return (
            [(lead.user_id, lead.company_id, lead.won_status, lead.liwan_awaiting_distribution) for lead in leads],
            self.settings().distribution_user_ids, self.settings().distribution_mode, self.intake.user_id, teams.mapped('user_id'), self.memberships(),
            [record.message_partner_ids for record in (*leads, *teams)],
            [lead.message_ids for lead in leads], self.distribution_triggers(),
        )

    def settings(self):
        return self.env['liwan.crm.settings'].search([('company_id', '=', self.company.id)])

    def dashboard_agents(self):
        return {row['user_id'] for row in self.api('GET', DASHBOARD).json()['manager']['agents']}

    def test_the_migration_leaves_no_lead_with_support(self):
        self.as_manager()
        self.assertIn(self.support.id, self.dashboard_agents())
        self.migrate()
        released = self.open_lead | self.won_lead | self.lost_lead
        self.assertFalse(released.user_id)
        self.assertEqual(released.company_id, self.company)
        self.assertEqual([lead.won_status for lead in released], ['pending', 'won', 'lost'])
        self.assertEqual(self.agents_lead.user_id, self.agent)
        for lead in released:
            self.assertIn(self.support.name, lead.message_ids.tracking_value_ids.mapped('old_value_char'), lead.name)
        self.assertEqual(self.dashboard_agents(), {self.agent.id})

    def test_the_migration_takes_support_out_of_the_pool(self):
        self.migrate()
        self.assertEqual(self.settings().distribution_user_ids, self.agent)
        self.assertFalse(self.intake.user_id)
        self.as_manager()
        saved = self.api('PATCH', SETTINGS, {
            'revision': self.settings().revision, 'values': {'distribution_user_ids': [self.agent.id, self.agent2.id]},
        })
        self.assertEqual(saved.status_code, 200, saved.text)
        refused = self.api('PATCH', SETTINGS, {
            'revision': self.settings().revision, 'values': {'distribution_user_ids': [self.agent.id, self.support.id]},
        })
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'distribution_user_ids'), refused.text)

    def test_the_migration_hands_the_open_leads_of_support_to_the_distribution(self):
        before = self.distribution_triggers()
        self.migrate()
        self.assertTrue(self.open_lead.liwan_awaiting_distribution)
        self.assertFalse((self.won_lead | self.lost_lead | self.agents_lead).filtered('liwan_awaiting_distribution'))
        self.assertEqual(len(self.distribution_triggers() - before), 1)
        # What the scheduled action does with each lead it claims.
        self.open_lead._liwan_distribute_new()
        self.assertEqual(self.open_lead.user_id, self.agent)
        self.assertFalse(self.open_lead.liwan_awaiting_distribution)
        self.assertEqual(self.open_lead.liwan_next_call_at, NEXT_CALL)
        self.assertEqual(len(self.bell_rows(self.agent, self.open_lead, 'crm.assigned')), 1)

    def test_the_migration_tells_the_managers_of_the_leads_nobody_distributes(self):
        for mode in ('manual', 'on_import'):
            with self.subTest(mode=mode):
                self.set_settings(distribution_mode=mode, distribution_user_ids=[Command.set([self.agent.id, self.support.id])])
                self.open_lead.user_id = self.support
                told, before = self.bell_rows(self.manager, self.open_lead, 'crm.needs_manager'), self.distribution_triggers()
                self.migrate()
                self.assertEqual((self.settings().distribution_mode, self.settings().distribution_user_ids), (mode, self.agent))
                self.assertFalse(self.open_lead.user_id or self.open_lead.liwan_awaiting_distribution)
                self.assertEqual(self.distribution_triggers(), before)
                self.assertEqual(len(self.bell_rows(self.manager, self.open_lead, 'crm.needs_manager') - told), 1)
        for lead in (self.won_lead, self.lost_lead, self.agents_lead):
            self.assertFalse(self.bell_rows(self.manager, lead, 'crm.needs_manager'))

    def branch(self):
        """A branch of the superuser's company with a CRM manager who works there alone."""
        company = self.env['res.company'].create({'name': 'CRM branch', 'parent_id': self.company.id})
        self.support.company_ids = [Command.link(company.id)]
        manager = new_test_user(
            self.env, login='crm_branch_manager', name='Branch manager', groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[Command.set(company.ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(manager, [{
            'role_id': self.env.ref('liwan_crm.role_crm_manager').id, 'company_id': company.id,
        }])
        return company, manager

    def test_the_migration_tells_the_managers_of_the_leads_own_company(self):
        branch, manager = self.branch()
        self.set_settings(branch, distribution_mode='manual')
        lead = self.make_lead(self.support, branch, contact_name='Of the branch')
        for mode in ('delegated', 'isolated'):
            with self.subTest(mode=mode):
                self.company.liwan_branch_access_mode = mode
                lead.write({'user_id': self.support.id, 'company_id': branch.id})
                told = self.bell_rows(manager, lead, 'crm.needs_manager')
                self.migrate()
                self.assertEqual((lead.user_id.ids, lead.company_id), ([], branch))
                self.assertEqual(len(self.bell_rows(manager, lead, 'crm.needs_manager') - told), 1)
                self.assertFalse(self.bell_rows(self.manager, lead, 'crm.needs_manager'))

    def test_the_migration_tells_the_administrators_of_leads_nobody_can_assign(self):
        """The other company has neither an agent nor a manager, so its leads are visible to nobody."""
        administrator = new_test_user(
            self.env, login='crm_support_admin', groups='liwan_core.group_employee', company_id=self.company.id,
        )
        self.env['liwan.access.service']._liwan_replace_assignments(administrator, [{
            'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.company.id,
        }])
        self.support.company_ids = [Command.link(self.other_company.id)]
        leads = self.env['crm.lead'].union(*(
            self.make_lead(self.support, self.other_company, contact_name=name) for name in ('First', 'Second')
        ))
        with self.assertLogs('post_vendor_support_records', 'WARNING') as logs:
            self.migrate()
        self.assertTrue(any(f'nobody can assign 2 leads vendor support held in {self.other_company.name}' in line for line in logs.output))
        self.assertFalse(leads.user_id or leads.filtered('liwan_awaiting_distribution'))
        self.assertEqual(leads.company_id, self.other_company)
        bells = [
            row for row in self.env['liwan.notify.service'].with_user(administrator)._liwan_list(50)['items']
            if row['kind'] == 'support.work_unowned'
        ]
        self.assertEqual(len(bells), 1)
        self.assertIn(self.other_company.name, bells[0]['title'])

    def move(self, record):
        """Give RECORD to another company behind the back of what names it, as a later change of it does."""
        self.env.flush_all()
        self.env.cr.execute(f'UPDATE {record._table} SET company_id = %s WHERE id = %s', [self.other_company.id, record.id])
        self.env.invalidate_all()

    def test_an_opportunity_whose_customer_and_team_moved_never_stops_the_migration(self):
        customer = self.env['res.partner'].create({'name': 'Moved customer'})
        team = self.env['crm.team'].create({'name': 'Moved team', 'company_id': self.company.id})
        lead = self.make_lead(self.support, contact_name='Two companies', partner_id=customer.id, team_id=team.id)
        # Its creation is over: what the migration changes is logged as a change.
        self.env.cr.precommit.run()
        self.move(customer)
        self.move(team)
        for _run in range(2):
            self.migrate()
            self.assertEqual((lead.user_id.ids, lead.company_id, lead.team_id, lead.partner_id), ([], self.company, team, customer))
        self.assertIn(self.support.name, lead.message_ids.tracking_value_ids.mapped('old_value_char'))

    def test_an_intake_whose_team_moved_never_stops_the_migration(self):
        team = self.env['crm.team'].create({'name': 'Moved team', 'company_id': self.company.id})
        self.intake.team_id = team
        self.move(team)
        for _run in range(2):
            self.migrate()
            self.assertEqual((self.intake.user_id.ids, self.intake.team_id), ([], team))

    def test_a_pool_that_named_support_alone_never_opens_to_every_agent(self):
        self.agent2.active = False
        for pool in (self.support, self.support | self.agent2):
            with self.subTest(pool=pool.mapped('login')):
                self.set_settings(distribution_mode='round_robin', distribution_user_ids=[Command.set(pool.ids)])
                self.open_lead.user_id = self.support
                told = self.bell_rows(self.manager, self.open_lead, 'crm.needs_manager')
                self.migrate()
                self.assertEqual((self.settings().distribution_mode, self.settings().distribution_user_ids.ids), ('manual', []))
                self.assertFalse(self.open_lead.user_id or self.open_lead.liwan_awaiting_distribution)
                self.assertEqual(len(self.bell_rows(self.manager, self.open_lead, 'crm.needs_manager') - told), 1)

    def test_a_pool_with_another_agent_keeps_its_round_robin(self):
        self.migrate()
        self.assertEqual(self.settings().distribution_mode, 'round_robin')
        self.assertFalse(self.bell_rows(self.manager, self.open_lead, 'crm.needs_manager'))

    def test_support_leads_and_joins_no_stock_sales_team(self):
        """The first half holds on this database as it was installed or upgraded, the second on the stored old state."""
        administrator = self.env.ref('base.user_admin')
        self.assertTrue(self.env['liwan.access.service']._liwan_is_vendor_support(administrator))
        self.assertNotIn(administrator, self.memberships().user_id)
        self.assertFalse(self.env['crm.team'].with_context(active_test=False).search([('user_id', '=', administrator.id)]))
        self.migrate()
        self.assertFalse((self.sales_team | self.archived_team).user_id)
        self.assertEqual((self.led_by_agent.user_id, self.sales_team.member_ids), (self.agent2, self.agent))
        self.assertNotIn(self.support, self.memberships().user_id)

    def test_the_migration_ends_what_support_follows(self):
        self.migrate()
        self.assertFalse(self.env['mail.followers'].search([
            ('partner_id', '=', self.support.partner_id.id), ('res_model', 'in', ('crm.lead', 'crm.team')),
        ]))
        for record in (self.open_lead, self.agents_lead, self.sales_team):
            self.assertIn(self.agent.partner_id, record.message_partner_ids)
        # A follower of the team would follow this one from its creation.
        lead = self.make_lead(self.agent, contact_name='New', team_id=self.sales_team.id)
        self.assertNotIn(self.support.partner_id, lead.message_partner_ids)

    def test_a_second_run_changes_nothing(self):
        self.migrate()
        first = self.state()
        self.migrate()
        self.assertEqual(self.state(), first)

    def test_a_fresh_install_migrates_nothing(self):
        before = self.state()
        self.migrate(version=None)
        self.assertEqual(self.state(), before)
