# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanPmoCase
from odoo.addons.liwan_api.tests.support_settings import allow_support_approvals
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


@tagged('post_install', '-at_install', 'liwan')
class TestProjectFollowers(LiwanPmoCase):

    def test_followers_and_visibility(self):
        url = f'/api/v1/projects/{self.project.id}/followers'
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        self.api('PATCH', f'/api/v1/projects/{self.project.id}', {'privacy_visibility': 'followers'})
        before = {u['id'] for u in self.api('GET', url).json()}
        self.assertNotIn(self.employee.id, before)
        # employee (assigned to a task but not a follower) cannot open the project; a hidden project is not found,
        # so the refusal does not confirm that the id exists
        self.authenticate('api_emp', 'api_emp_pass_123')
        hidden = self.api('GET', f'/api/v1/projects/{self.project.id}')
        self.assertEqual((hidden.status_code, hidden.json()['code']), (404, 'not_found'))
        for path in ('/followers', '/milestones', '/register'):
            refused = self.api('GET', f'/api/v1/projects/{self.project.id}{path}')
            self.assertEqual((refused.status_code, refused.json()['code']), (404, 'not_found'), path)
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        res = self.api('POST', url, {'user_id': self.employee.id})
        self.assertEqual(res.status_code, 200)
        self.assertIn(self.employee.id, {u['id'] for u in res.json()})
        self.assertEqual(set(res.json()[0]), {'id', 'name'})
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('GET', f'/api/v1/projects/{self.project.id}').status_code, 200)
        self.assertEqual(self.api('POST', url, {'user_id': self.manager.id}).status_code, 403)
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        res = self.api('DELETE', f'{url}/{self.employee.id}')
        self.assertNotIn(self.employee.id, {u['id'] for u in res.json()})
        self.assertEqual(self.api('POST', url, {'user_id': 999999}).status_code, 422)

    def _support(self):
        self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write({
            'support_access_enabled': True,
        })
        return new_test_user(
            self.env, login='followers_support', password='followers_support_pass_123', groups='liwan_core.group_vendor_support',
        )

    def _as(self, user):
        self.authenticate(user.login, f'{user.login}_pass_123')

    def test_support_follows_no_project_it_creates_or_manages(self):
        support = self._support()
        self.env['liwan.pmo.settings'].set_values({'default_completion_approval': 'none'})
        self._as(support)
        created = self.api('POST', '/api/v1/projects', {'name': 'Set up by support'})
        self.assertEqual((created.status_code, created.json()['manager']['id']), (201, support.id), created.text)
        path = f"/api/v1/projects/{created.json()['id']}"
        project = self.env['project.project'].browse(created.json()['id'])
        self.assertNotIn(support.partner_id, project.message_partner_ids)
        added = self.api('POST', f'{path}/followers', {'user_id': self.employee.id})
        self.assertEqual([item['id'] for item in added.json()], [self.employee.id], added.text)
        self.assertEqual(self.api('GET', path).json()['followers_count'], 1)
        refused = self.api('POST', f'{path}/followers', {'user_id': support.id})
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'user_id'), refused.text)
        # Managing opens no followers-only project: a change that would hide it from its own caller is refused whole.
        hidden = self.api('PATCH', path, {'name': 'Hidden by support', 'privacy_visibility': 'followers'})
        self.assertEqual((hidden.status_code, hidden.json()['code']), (403, 'forbidden'), hidden.text)
        self.env.invalidate_all()
        self.assertEqual((project.name, project.privacy_visibility), ('Set up by support', 'employees'))
        self.assertEqual(self.api('GET', path).status_code, 200)

    def test_a_person_who_creates_or_manages_a_project_still_follows_it(self):
        project = self.env['project.project'].create({'name': 'Managed', 'user_id': self.employee.id})
        self.assertIn(self.employee.partner_id, project.message_partner_ids)
        project.user_id = self.manager
        self.assertEqual(project.message_partner_ids, self.employee.partner_id | self.manager.partner_id)

    def test_a_person_turns_the_project_they_manage_private_and_hands_it_over(self):
        project = self.env['project.project'].create({'name': 'Managed', 'user_id': self.employee.id})
        path = f'/api/v1/projects/{project.id}'
        self._as(self.employee)
        for change in ({'privacy_visibility': 'followers'}, {'user_id': self.manager.id}):
            changed = self.api('PATCH', path, change)
            self.assertEqual((changed.status_code, changed.json()['id']), (200, project.id), changed.text)
        self.assertEqual((project.privacy_visibility, project.user_id), ('followers', self.manager))
        self.assertEqual(self.api('GET', path).status_code, 200)

    def test_support_stops_reading_a_private_project_it_no_longer_manages(self):
        support = self._support()
        project = self.env['project.project'].create({'name': 'Private', 'user_id': support.id})
        tasks = self.env['project.task'].create([
            {'name': 'Open', 'project_id': project.id},
            {'name': 'Closed', 'project_id': project.id, 'state': '1_done'},
            {'name': 'Archived', 'project_id': project.id, 'active': False},
        ])
        project.privacy_visibility = 'followers'
        path = f'/api/v1/projects/{project.id}'
        self._as(support)
        self.assertEqual(self.api('GET', path).status_code, 404)
        # Following is the only thing that opens it.
        both = (support | self.manager).partner_id
        for records in (project, tasks):
            records.message_subscribe(partner_ids=both.ids)
        self.assertEqual(self.api('GET', path).status_code, 200)
        self.assertEqual(self.api('PATCH', path, {'user_id': support.id}).status_code, 200)
        # Handing it over would hide it from support itself: refused whole, like any change that does, also where the customer
        # lets support choose who manages.
        allow_support_approvals(self.env)
        handed = self.api('PATCH', path, {'user_id': self.manager.id})
        self.assertEqual((handed.status_code, handed.json()['code']), (403, 'forbidden'), handed.text)
        self.env.invalidate_all()
        self.assertEqual(project.user_id, support)
        for record in (project, *tasks):
            self.assertLessEqual(both, record.message_partner_ids, record)
        self._as(self.manager)
        taken = self.api('PATCH', path, {'user_id': self.manager.id})
        self.assertEqual(taken.status_code, 200, taken.text)
        self._as(support)
        self.assertEqual(self.api('GET', path).status_code, 404)
        for record in (project, *tasks):
            self.assertEqual(record.message_partner_ids, self.manager.partner_id, record)
            self.assertFalse(record.with_user(support).has_access('read'), record)

    def test_a_branch_administrator_takes_a_project_from_the_support_account_they_cannot_read(self):
        support = self._support()
        branch = self.env['res.company'].create({'name': 'Follower branch', 'parent_id': self.env.company.id})
        support.company_ids = [Command.link(branch.id)]
        admin = new_test_user(
            self.env, login='follower_branch', groups='liwan_core.group_employee,project.group_project_manager',
            company_id=branch.id, company_ids=[Command.set(branch.ids)],
        )
        manage = self.env['liwan.access.role'].with_company(branch).create({
            'name_ar': 'إدارة المشاريع', 'company_id': branch.id, 'permission_ids': [Command.set(
                self.env['liwan.access.permission'].search([('key', '=like', 'pmo.%')]).ids,
            )],
        })
        for role in (manage, self.env.ref('liwan_core.role_system_admin')):
            self.env['liwan.access.assignment'].create({'user_id': admin.id, 'role_id': role.id, 'company_id': branch.id})
        project = self.env['project.project'].with_company(branch).create({
            'name': 'Branch project', 'company_id': branch.id, 'user_id': support.id,
        })
        project.message_subscribe(partner_ids=support.partner_id.ids)
        self.env.flush_all()
        self.env.invalidate_all()
        self.env.registry.clear_cache()
        seen = project.with_user(admin).with_company(branch)
        self.assertFalse(support.with_env(seen.env).has_access('read'))
        seen._liwan_write_as_manager({'user_id': admin.id})
        self.assertNotIn(support.partner_id, project.message_partner_ids)
        self.assertIn(admin.partner_id, project.message_partner_ids)

    def test_support_follows_no_task_it_creates_or_is_given(self):
        support = self._support()
        Task = self.env['project.task']
        for assigned in ([Command.link(support.id), Command.link(self.employee.id)], [Command.set((support | self.employee).ids)]):
            task = Task.create({'name': 'Given', 'project_id': self.project.id, 'user_ids': assigned})
            self.assertEqual(task.user_ids, support | self.employee)
            self.assertNotIn(support.partner_id, task.message_partner_ids)
            self.assertIn(self.employee.partner_id, task.message_partner_ids)
        own = Task.with_user(support).create({'name': 'Own', 'project_id': self.project.id})
        self.assertNotIn(support.partner_id, own.sudo().message_partner_ids)
        own.message_post(body='Seen', message_type='comment', subtype_xmlid='mail.mt_comment')
        self.assertNotIn(support.partner_id, own.sudo().message_partner_ids)
        # A person creating a task, or posting on it, follows it as before.
        by_person = Task.with_user(self.manager).create({'name': 'By a person', 'project_id': self.project.id})
        self.assertIn(self.manager.partner_id, by_person.message_partner_ids)
        own.with_user(self.manager).message_post(body='Seen', message_type='comment', subtype_xmlid='mail.mt_comment')
        self.assertIn(self.manager.partner_id, own.sudo().message_partner_ids)

    def test_support_is_unsubscribed_from_a_task_that_is_no_longer_its_own(self):
        support = self._support()
        task = self.env['project.task'].create({
            'name': 'Handed over', 'project_id': self.project.id, 'user_ids': [Command.set((support | self.employee).ids)],
        })
        task.message_subscribe(partner_ids=support.partner_id.ids)
        task.write({'user_ids': [Command.link(self.manager.id)]})
        self.assertIn(support.partner_id, task.message_partner_ids)
        task.write({'user_ids': [Command.unlink(support.id), Command.unlink(self.employee.id)]})
        self.assertEqual(task.user_ids, self.manager)
        self.assertNotIn(support.partner_id, task.message_partner_ids)
        # Stock keeps a person who was assigned as a follower.
        self.assertIn(self.employee.partner_id, task.message_partner_ids)

    def test_a_sponsor_who_became_support_is_not_subscribed_when_the_project_turns_private(self):
        self.env['ir.config_parameter'].sudo().set_param(f'liwan_pmo.require_charter_approval.{self.env.company.id}', 'true')
        self.project.write({'user_id': self.manager.id, 'liwan_sponsor_id': self.employee.id})
        self.project.with_user(self.manager)._liwan_charter_submit()
        self.assertEqual(self.project.liwan_charter_state, 'submitted')
        self.project.message_unsubscribe(partner_ids=self.employee.partner_id.ids)
        self.employee.group_ids = [Command.link(self.env.ref('liwan_core.group_vendor_support').id)]
        self.project.privacy_visibility = 'followers'
        self.assertNotIn(self.employee.partner_id, self.project.message_partner_ids)
