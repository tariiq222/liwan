# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The follow-up tasks of one ticket, and the personal-task rule that keeps them private."""
import importlib.util
from pathlib import Path

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_helpdesk.tests.common import (
    LiwanHelpdeskCase,
    authenticate_user,
    company_values,
    seed_team,
    set_feature,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


# After install: liwan_tasks_pmo lets the link field through PMO's create whitelist and loads after this bridge.
@tagged('post_install', '-at_install', 'liwan')
class TicketTasksTest(LiwanHelpdeskCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The bridge route needs both applications' capabilities: an agent who also holds the employee role,
        # which carries the personal tasks. That is how a tenant grants it, so the fixture states it too.
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.agent, [{
            'role_id': cls.env.ref('liwan_helpdesk.role_helpdesk_agent').id,
            'company_id': cls.company.id,
        }, {
            'role_id': cls.env.ref('liwan_core.role_employee').id,
            'company_id': cls.company.id,
        }])

    def task(self, ticket_id, **values):
        payload = {'name': 'Call the vendor', 'date_deadline': '2026-12-01', **values}
        return self.api('POST', f'/api/v1/helpdesk/tickets/{ticket_id}/tasks', json=payload)

    def test_an_agent_creates_a_follow_up_task_on_the_ticket(self):
        self.as_user(self.agent)
        ticket = self.ticket_body()
        created = self.task(ticket['id'])
        self.assertEqual(created.status_code, 200, created.text)
        body = created.json()
        self.assertEqual(body['name'], 'Call the vendor')
        listing = self.api('GET', f'/api/v1/helpdesk/tickets/{ticket["id"]}/tasks').json()
        self.assertEqual(listing['total'], 1)
        self.assertEqual(listing['items'][0]['id'], body['id'])
        task = self.env['project.task'].browse(body['id'])
        self.assertEqual(task.liwan_helpdesk_ticket_id.id, ticket['id'])
        # The task's assignee defaults to the ticket's agent, who is the caller here.
        self.assertIn(self.agent, task.user_ids)

    @classmethod
    def make_support(cls):
        """The vendor support account, while the tenant keeps support access on."""
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': True})
        return new_test_user(
            cls.env, login='ticket_task_support', password='ticket_task_support_pass_123', name='Support', groups='liwan_core.group_vendor_support',
            company_id=cls.env.company.id, company_ids=[Command.set(cls.env.company.ids)],
        )

    def test_a_ticket_stored_on_support_gives_its_task_to_the_caller(self):
        support = self.make_support()
        self.as_user(self.agent)
        ticket = self.env['helpdesk.ticket'].browse(self.ticket_body()['id'])
        ticket.user_id = support
        created = self.task(ticket.id)
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(self.env['project.task'].browse(created.json()['id']).user_ids, self.agent)

    def test_support_is_no_assignee_of_a_ticket_task_and_creates_none(self):
        support = self.make_support()
        self.as_user(self.agent)
        ticket_id = self.ticket_body()['id']
        for named in ([self.agent.id, support.id], str(support.id), [str(support.id)]):
            refused = self.task(ticket_id, assignees=named)
            self.assertEqual((refused.status_code, refused.json()['field']), (422, 'assignees'), refused.text)
        self.assertEqual(self.as_user(support).task(ticket_id).status_code, 403)
        self.assertFalse(self.env['project.task'].search([('liwan_helpdesk_ticket_id', '=', ticket_id)]))

    def migrate(self):
        path = Path(__file__).parents[1] / 'migrations' / '19.0.1.0.1' / 'post-vendor-support-assignees.py'
        spec = importlib.util.spec_from_file_location('post_vendor_support_assignees', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, '19.0.1.0.0')
        self.env.invalidate_all()

    def test_the_migration_takes_support_off_the_tasks_of_a_ticket(self):
        support = self.make_support()
        self.as_user(self.agent)
        ticket_id = self.ticket_body()['id']
        shared, alone = (self.env['project.task'].browse(self.task(ticket_id).json()['id']) for _index in range(2))
        shared.user_ids = self.agent | support
        alone.user_ids = support
        for _run in range(2):
            self.migrate()
            self.assertEqual((shared.user_ids, alone.user_ids.ids), (self.agent, []))
            self.assertNotIn(support.partner_id, (shared | alone).message_partner_ids)
        self.assertEqual(self.api('GET', f'/api/v1/helpdesk/tickets/{ticket_id}/tasks').json()['total'], 2)

    def test_a_closed_ticket_and_a_foreign_ticket_take_no_task(self):
        self.as_user(self.agent)
        ticket = self.ticket_body()
        closed = self.env['helpdesk.ticket'].browse(ticket['id'])
        closed.write({'stage_id': self.team._get_applicable_stages().filtered(lambda stage: stage.closed)[:1].id})
        refused = self.task(ticket['id'])
        self.assertEqual((refused.status_code, refused.json().get('field')), (422, 'ticket_id'))
        foreign = self.env['helpdesk.ticket'].create({
            'name': 'Other tenant', 'description': '<p>Other</p>', 'company_id': self.other_company.id,
            'team_id': self.other_team.id, 'stage_id': self.other_team._get_applicable_stages()[:1].id,
        })
        self.assertEqual(self.task(foreign.id).status_code, 404)

    def test_the_body_is_validated_and_the_due_date_is_required(self):
        self.as_user(self.agent)
        ticket = self.ticket_body()
        missing = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket["id"]}/tasks', json={'name': 'x'})
        self.assertEqual(missing.status_code, 422, missing.text)
        self.assertEqual(missing.json().get('field'), 'date_deadline')
        extra = self.task(ticket['id'], parent_id=1)
        self.assertEqual((extra.status_code, extra.json()['code']), (422, 'invalid'))

    def test_the_feature_and_the_capability_gate_the_routes(self):
        self.as_user(self.requester)
        own = self.ticket_body(subject='Mine', description='Only mine.')
        # A requester reads their own ticket; a follow-up task is the agent's job.
        self.assertEqual(self.task(own['id']).status_code, 403)


@tagged('post_install', '-at_install', 'liwan')
class TicketTasksCompanyTest(LiwanApiCase):
    """The ticket's follow-up task is created and listed in the ticket's company, never in the session's.

    The fixture is a fresh chart-less company and one branch of it, the shape the desk's own branch cases use:
    creating a company schedules the load of its parent's chart template, so a branch of the tenant's charted root
    fails the class setup. The agent is homed in that parent, which is the session's working company, and holds
    the desk and personal-task roles in the branch alone, which is where the ticket lives.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_feature(cls)
        cls.ticket_root = cls.env['res.company'].create(company_values(cls.env, 'Task root company'))
        cls.ticket_company = cls.env['res.company'].create(
            company_values(cls.env, 'Task branch company', parent_id=cls.ticket_root.id))
        cls.team = seed_team(cls.env, cls.ticket_company, 'Task branch support')
        cls.stage = cls.team._get_applicable_stages().sorted('sequence').filtered(
            lambda stage: not stage.closed)[:1]
        roles = ('liwan_helpdesk.role_helpdesk_agent', 'liwan_core.role_employee')
        cls.agent = cls._granted('task_branch_agent', cls.ticket_root, [cls.ticket_root, cls.ticket_company], {
            cls.ticket_root: roles, cls.ticket_company: roles,
        })
        cls.team.write({'user_ids': [(4, cls.agent.id)]})

    @classmethod
    def _granted(cls, login, home, companies, roles):
        """A member of ``companies``, homed in ``home``, holding one assignment per company and role xmlid."""
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=home.id, company_ids=[Command.set([company.id for company in companies])],
        )
        for company, role_xmlids in roles.items():
            for role_xmlid in role_xmlids:
                cls.env['liwan.access.assignment'].create({
                    'user_id': user.id, 'company_id': company.id, 'role_id': cls.env.ref(role_xmlid).id,
                })
        return user

    def ticket(self):
        """A ticket of the branch, as the engine holds it before any route touches it."""
        return self.env['helpdesk.ticket'].with_company(self.ticket_company).create({
            'name': 'Branch printer is down', 'description': '<p>It does not print.</p>',
            'company_id': self.ticket_company.id, 'team_id': self.team.id, 'stage_id': self.stage.id,
            'user_id': self.agent.id,
        })

    def task(self, ticket_id, **values):
        payload = {'name': 'Call the vendor', 'date_deadline': '2026-12-01', **values}
        return self.api('POST', f'/api/v1/helpdesk/tickets/{ticket_id}/tasks', json=payload)

    def tasks_of(self, ticket_id):
        response = self.api('GET', f'/api/v1/helpdesk/tickets/{ticket_id}/tasks')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_a_follow_up_task_is_created_in_the_tickets_company(self):
        ticket = self.ticket()
        authenticate_user(self, self.agent)
        created = self.task(ticket.id)
        self.assertEqual(created.status_code, 200, created.text)
        task = self.env['project.task'].browse(created.json()['id'])
        self.assertEqual(task.company_id, self.ticket_company)
        self.assertEqual(task.liwan_helpdesk_ticket_id, ticket)
        self.assertEqual([row['id'] for row in self.tasks_of(ticket.id)['items']], [task.id])

    def test_the_list_reads_the_tickets_company(self):
        ticket = self.ticket()
        task = self.env['project.task'].with_company(self.ticket_company).with_context(
            mail_auto_subscribe_no_notify=True).create({
            'name': 'Branch follow-up', 'company_id': self.ticket_company.id,
            'liwan_helpdesk_ticket_id': ticket.id, 'user_ids': [(4, self.agent.id)],
        })
        authenticate_user(self, self.agent)
        listing = self.tasks_of(ticket.id)
        self.assertEqual(([row['id'] for row in listing['items']], listing['total']), ([task.id], 1))

    def test_a_link_to_another_companys_ticket_is_refused(self):
        ticket = self.ticket()
        task = self.env['project.task'].with_context(mail_auto_subscribe_no_notify=True).create({
            'name': 'Working company follow-up', 'company_id': self.ticket_root.id,
            'user_ids': [(4, self.agent.id)],
        })
        with self.assertRaises(UserError):
            task.write({'liwan_helpdesk_ticket_id': ticket.id})
        self.assertFalse(task.liwan_helpdesk_ticket_id)
