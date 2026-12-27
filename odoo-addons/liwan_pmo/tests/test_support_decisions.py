# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from .common import LiwanPmoCase
from odoo.addons.liwan_api.tests.support_settings import (
    SupportApprovalAsserts,
    allow_support_approvals,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SUPPORT_CODE = 'support_cannot_decide'
SETTINGS = '/api/v1/settings/projects'


@tagged('post_install', '-at_install', 'liwan')
class TestPmoSupportDecisions(SupportApprovalAsserts, LiwanPmoCase):
    """Vendor support administers projects, holds every PMO capability and decides none of the approvals."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write({
            'support_access_enabled': True,
        })
        cls.support = new_test_user(
            cls.env, login='pmo_support_dec', password='pmo_support_dec_pass_123', groups='liwan_core.group_vendor_support',
        )
        cls.sponsor = new_test_user(
            cls.env, login='pmo_sponsor_dec', password='pmo_sponsor_dec_pass_123', groups='liwan_core.group_employee',
        )
        cls.project.write({'user_id': cls.manager.id, 'liwan_sponsor_id': cls.sponsor.id})

    def assert_support_refused(self, response):
        self.assertEqual((response.status_code, response.json()['code']), (403, SUPPORT_CODE), response.text)

    def as_support(self):
        self.authenticate('pmo_support_dec', 'pmo_support_dec_pass_123')

    def test_a_submitted_charter_is_decided_by_the_sponsor_only(self):
        self.env['ir.config_parameter'].sudo().set_param(f'liwan_pmo.require_charter_approval.{self.env.company.id}', 'true')
        self.project.with_user(self.manager)._liwan_charter_submit()
        path = f'/api/v1/projects/{self.project.id}'
        self.as_support()
        seen = self.api('GET', path).json()
        self.assertEqual((seen['charter']['state'], seen['charter']['can_review']), ('submitted', False))
        token = {'expected_updated_at': seen['updated_at']}
        self.assert_support_refused(self.api('POST', f'{path}/charter/approve', token))
        self.assert_support_refused(self.api('POST', f'{path}/charter/return', {**token, 'note': 'Again'}))
        self.assertEqual(self.project.liwan_charter_state, 'submitted')
        self.authenticate('pmo_sponsor_dec', 'pmo_sponsor_dec_pass_123')
        approved = self.api('POST', f'{path}/charter/approve', token)
        self.assertEqual(approved.status_code, 200, approved.text)

    def test_a_charter_that_needs_no_approval_is_still_submitted_by_support(self):
        """The company's policy settles it, not a person: submitting it is administration."""
        self.env['ir.config_parameter'].sudo().set_param(f'liwan_pmo.require_charter_approval.{self.env.company.id}', 'false')
        self.project.with_user(self.support)._liwan_charter_submit()
        self.assertEqual(self.project.liwan_charter_state, 'approved')

    def test_the_approval_states_of_a_task_are_not_offered_to_support_and_are_refused(self):
        path = f'/api/v1/tasks/{self.task_other.id}'
        self.as_support()
        seen = self.api('GET', path).json()
        self.assertFalse(seen['can_approve'])
        self.assertNotIn('approve', seen['allowed_actions'])
        self.assertIn('write', seen['allowed_actions'])
        self.assertFalse({'approved', 'changes_requested'} & set(seen['allowed_transitions']))
        self.assertIn('waiting', seen['allowed_transitions'])
        for state in ('approved', 'changes_requested'):
            self.assert_support_refused(self.api('POST', f'{path}/transition', {'state': state}))
        self.assertEqual(self.task_other.state, '01_in_progress')
        corrected = self.api('PATCH', path, {'allocated_hours': 4})
        self.assertEqual((corrected.status_code, corrected.json()['allocated_hours']), (200, 4), corrected.text)
        moved = self.api('POST', f'{path}/transition', {'state': 'done'})
        self.assertEqual((moved.status_code, moved.json()['state']), (200, 'done'), moved.text)
        reopened = self.api('POST', f'{path}/transition', {'state': 'in_progress'})
        self.assertEqual(reopened.status_code, 200, reopened.text)
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        approved = self.api('POST', f'{path}/transition', {'state': 'approved'})
        self.assertEqual((approved.status_code, approved.json()['state']), (200, 'approved'), approved.text)

    def test_support_neither_creates_nor_writes_a_task_in_an_approval_state(self):
        tasks = self.env['project.task'].with_user(self.support)
        for decide in (
            lambda: tasks.create({'name': 'Pre-approved', 'project_id': self.project.id, 'state': '03_approved'}),
            lambda: self.task_other.with_user(self.support).write({'state': '02_changes_requested'}),
        ):
            with self.assertRaises(LiwanAccessRule) as caught:
                decide()
            self.assertEqual((caught.exception.code, caught.exception.status), (SUPPORT_CODE, 403))

    def test_a_completion_request_is_decided_by_its_reviewer_only(self):
        project = self.env['project.project'].create({
            'name': 'Support completion', 'user_id': self.manager.id, 'liwan_completion_approval': 'project_manager',
        })
        task = self.env['project.task'].create({
            'name': 'Needs review', 'project_id': project.id, 'user_ids': [(4, self.employee.id)],
        })
        task.with_user(self.employee)._liwan_request_completion()
        path = f'/api/v1/tasks/{task.id}'
        self.as_support()
        seen = self.api('GET', path).json()
        self.assertTrue(seen['completion_pending'])
        self.assertFalse({'accept_completion', 'return_completion'} & set(seen['allowed_actions']))
        body = {'revision': seen['completion_revision']}
        self.assert_support_refused(self.api('POST', f'{path}/completion/accept', body))
        self.assert_support_refused(self.api('POST', f'{path}/completion/return', {**body, 'note': 'Again'}))
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        accepted = self.api('POST', f'{path}/completion/accept', body)
        self.assertEqual((accepted.status_code, accepted.json()['state']), (200, 'done'), accepted.text)

    # --- the manager of a project whose manager decides completion ----------------------------------------

    def set_completion_default(self, mode):
        self.env['liwan.pmo.settings'].set_values({
            'default_completion_approval': mode, 'require_manager_on_create': True, 'require_end_date_on_create': False,
        })

    def copied_manager(self, name):
        response = self.api('POST', f'/api/v1/projects/{self.project.id}/copy', {'name': name, 'start_date': '2030-03-01'})
        self.assertEqual(response.status_code, 201, response.text)
        copied = self.env['project.task'].search([('project_id', '=', response.json()['id'])])
        self.assertEqual(sorted(copied.mapped('name')), ['Done task', 'Overdue task', 'Someone else'])
        return response.json()['manager']

    def test_a_copy_by_support_names_nobody(self):
        self.set_completion_default('project_manager')
        self.as_support()
        self.assertIsNone(self.copied_manager('Nobody named'))
        self.set_completion_default('none')
        self.assertEqual(self.copied_manager('Its own copy')['id'], self.support.id)
        self.assertFalse(self.support_entries())

    def test_a_copy_takes_the_completion_mode_of_the_company(self):
        """Left open to support on purpose: the copy is a new project under the company's policy, and its source keeps its own."""
        self.as_support()
        for company_mode, source_mode in (('none', 'project_manager'), ('project_manager', 'none')):
            with self.subTest(company=company_mode, source=source_mode):
                self.set_completion_default(company_mode)
                self.project.liwan_completion_approval = source_mode
                self.copied_manager(f'Copy under {company_mode}')
                self.env.invalidate_all()
                copy = self.env['project.project'].search([('name', '=', f'Copy under {company_mode}')])
                self.assertEqual(copy.liwan_completion_approval, company_mode)
                self.assertEqual(self.project.liwan_completion_approval, source_mode)
        self.assertFalse(self.support_entries())

    def test_a_copy_by_support_keeps_a_manager_who_may_decide(self):
        allow_support_approvals(self.env)
        self.set_completion_default('project_manager')
        self.as_support()
        self.assertEqual(self.copied_manager('Kept manager')['id'], self.manager.id)
        copy = self.env['project.project'].search([('name', '=', 'Kept manager')])
        self.assertEqual((copy.user_id, copy.liwan_completion_approval), (self.manager, 'project_manager'))
        self.project.user_id = self.support
        self.assertIsNone(self.copied_manager('Managed by support'))
        archived = new_test_user(self.env, login='pmo_left_dec', groups='liwan_core.group_employee')
        self.project.user_id = archived
        archived.active = False
        self.assertIsNone(self.copied_manager('Managed by a leaver'))
        self.project.user_id = self.manager
        self.set_completion_default('none')
        self.assertEqual(self.copied_manager('No decision')['id'], self.support.id)

    def test_a_copy_by_support_drops_a_manager_who_can_no_longer_see_the_project(self):
        allow_support_approvals(self.env)
        self.set_completion_default('project_manager')
        outsider = new_test_user(self.env, login='pmo_outsider_dec', groups='liwan_core.group_employee')
        self.project.write({'privacy_visibility': 'followers', 'user_id': outsider.id})
        self.project.message_subscribe(partner_ids=(self.support | outsider).partner_id.ids)
        self.as_support()
        self.assertEqual(self.copied_manager('Still following')['id'], outsider.id)
        self.project.message_unsubscribe(partner_ids=outsider.partner_id.ids)
        self.assertIsNone(self.copied_manager('Lost sight'))

    def test_a_copy_by_a_customer_is_managed_by_its_author(self):
        self.set_completion_default('project_manager')
        self.project.user_id = self.sponsor
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        self.assertEqual(self.copied_manager('Customer copy')['id'], self.manager.id)

    def test_support_creates_a_project_without_naming_a_manager(self):
        self.set_completion_default('project_manager')
        self.as_support()
        # url_open, not api: the recorded contract sample of this route is the ordinary manager's answer.
        self.assertIsNone(self.url_open('/api/v1/settings/projects/create-defaults').json()['default_manager_id'])
        created = self.api('POST', '/api/v1/projects', {'name': 'Open manager'})
        self.assertEqual((created.status_code, created.json().get('manager')), (201, None), created.text)
        self.assertEqual(created.json()['completion_approval'], 'project_manager')
        # An explicit "no manager" still meets the company's requirement.
        emptied = self.api('POST', '/api/v1/projects', {'name': 'Emptied', 'user_id': None})
        self.assertEqual((emptied.status_code, emptied.json()['field']), (422, 'user_id'), emptied.text)
        named = self.api('POST', '/api/v1/projects', {'name': 'Named support', 'user_id': self.support.id})
        self.assertEqual((named.status_code, named.json()['code']), (422, 'invalid'), named.text)
        self.assertIn('Vendor support cannot be the project manager', named.json()['message'])
        allow_support_approvals(self.env)
        given = self.api('POST', '/api/v1/projects', {'name': 'Given', 'user_id': self.manager.id})
        self.assertEqual((given.status_code, given.json()['manager']['id']), (201, self.manager.id), given.text)
        allow_support_approvals(self.env, False)
        self.set_completion_default('none')
        self.assertEqual(
            self.api('GET', '/api/v1/settings/projects/create-defaults').json()['default_manager_id'], self.support.id,
        )
        own = self.api('POST', '/api/v1/projects', {'name': 'Support manages'})
        self.assertEqual((own.status_code, own.json()['manager']['id']), (201, self.support.id), own.text)

    # --- who approves in a project belongs to the customer -------------------------------------------------

    def test_support_changes_no_approval_policy_of_projects(self):
        self.as_support()
        protected = {
            'project_creators': 'employees', 'default_completion_approval': 'project_manager',
            'change_control_mode': 'required', 'finance_readers': 'members',
        }
        before = self.env['liwan.pmo.settings']._core_values()
        for name, value in protected.items():
            self.assertNotEqual(before[name], value)
            with self.subTest(setting=name):
                self.assert_approval_refused(self.api('PATCH', SETTINGS, {
                    name: value, 'governance_tool_policy': 'enabled', 'deadline_reminders_days_before': 3,
                }))
        with self.subTest(setting='require_charter_approval'):
            self.assert_approval_refused(self.api('PATCH', SETTINGS, {
                'require_charter_approval': True, 'governance_tool_policy': 'enabled',
            }))
        params = self.env['ir.config_parameter'].with_user(self.support).sudo()
        key = f'liwan_pmo.finance_readers.{self.env.company.id}'
        self.assert_approval_refused_in_orm(lambda: params.set_param(key, 'members'))
        self.env['ir.config_parameter'].set_param(key, 'members')
        self.assert_approval_refused_in_orm(lambda: params.set_param(key, False))
        stored = params.search([('key', '=', key)])
        self.assert_approval_refused_in_orm(lambda: stored.write({'key': 'liwan_pmo.unread'}))
        self.env['ir.config_parameter'].set_param(key, False)
        self.env.invalidate_all()
        self.assertEqual(self.env['liwan.pmo.settings']._core_values(), before)
        self.assertFalse(self.support_entries())
        params.set_param('liwan_pmo.support_probe', 'free')
        allow_support_approvals(self.env)
        saved = self.api('PATCH', SETTINGS, {'finance_readers': 'members', 'project_creators': 'employees'})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual({entry.after['model'] for entry in self.support_entries()}, {'ir.config_parameter', 'res.company'})

    def test_the_access_log_names_the_project_policy_support_changed(self):
        """Changing a stored parameter writes its value alone; the entry still says which policy it is."""
        key = f'liwan_pmo.finance_readers.{self.env.company.id}'
        self.env['ir.config_parameter'].set_param(key, 'managers')
        allow_support_approvals(self.env)
        self.as_support()
        saved = self.api('PATCH', SETTINGS, {'finance_readers': 'members'})
        self.assertEqual(saved.status_code, 200, saved.text)
        entry = self.support_entries()
        self.assertEqual(
            (entry.before['values'], entry.after['values']),
            ({'key': key, 'value': 'managers'}, {'key': key, 'value': 'members'}),
        )

    def test_the_access_log_holds_no_value_of_another_parameter(self):
        """A parameter renamed to or from a policy is logged by its keys: the other parameter may hold a secret."""
        policy, other = f'liwan_pmo.finance_readers.{self.env.company.id}', 'liwan_pmo.support_probe_secret'
        params = self.env['ir.config_parameter'].with_user(self.support).sudo()
        allow_support_approvals(self.env)
        for before, after in ((other, policy), (policy, other)):
            with self.subTest(renamed_from=before):
                known = self.support_entries()
                self.env['ir.config_parameter'].search([('key', 'in', (policy, other))]).unlink()
                stored = self.env['ir.config_parameter'].create({'key': before, 'value': 'old-secret'})
                params.browse(stored.id).write({'key': after, 'value': 'new-secret'})
                entry = self.support_entries() - known
                self.assertEqual((entry.before['values'], entry.after['values']), ({'key': before}, {'key': after}))
        known = self.support_entries()
        params.set_param(other, 'newer-secret')
        self.assertFalse(self.support_entries() - known)

    def test_support_resends_unchanged_project_settings(self):
        """The form sends every setting back: a policy nobody ever chose is not chosen by that."""
        parameters = self.env['ir.config_parameter'].search([('key', '=like', f'liwan_pmo.%.{self.env.company.id}')])
        self.as_support()
        current = self.env['liwan.pmo.settings']._core_values()
        saved = self.api('PATCH', SETTINGS, {**current, 'deadline_reminders_days_before': 5})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.env.invalidate_all()
        self.assertEqual(self.env['liwan.pmo.settings']._core_values(), {**current, 'deadline_reminders_days_before': 5})
        added = self.env['ir.config_parameter'].search([
            ('key', '=like', f'liwan_pmo.%.{self.env.company.id}'), ('id', 'not in', parameters.ids),
        ])
        self.assertLessEqual(set(added.mapped('key')), {f'liwan_pmo.deadline_reminders_days_before.{self.env.company.id}'})
        self.assertFalse(self.support_entries())

    def test_support_names_no_manager_sponsor_or_approver(self):
        path = f'/api/v1/projects/{self.project.id}'
        self.as_support()
        token = self.api('GET', path).json()['updated_at']
        for label, body in (
            ('manager', {'user_id': self.employee.id}),
            ('no manager', {'user_id': None}),
            ('completion mode', {'liwan_completion_approval': 'project_manager'}),
            ('approver', {'liwan_completion_approval': 'specific_user', 'liwan_completion_approver_id': self.manager.id}),
            ('sponsor', {'charter': {'sponsor_id': self.manager.id}, 'expected_updated_at': token}),
        ):
            with self.subTest(refused=label):
                self.assert_approval_refused(self.api('PATCH', path, body), label)
        self.assert_approval_refused(self.api('POST', '/api/v1/projects', {'name': 'Given', 'user_id': self.manager.id}))
        # The create route takes no completion mode; the policy create under it does.
        projects = self.env['project.project'].with_user(self.support)
        self.assert_approval_refused_in_orm(lambda: projects._liwan_create_from_policy(
            'Another mode', {'liwan_completion_approval': 'project_manager', 'user_id': False},
        ))
        self.env.invalidate_all()
        self.assertEqual((self.project.user_id, self.project.liwan_sponsor_id), (self.manager, self.sponsor))
        self.assertFalse(self.support_entries())
        edited = self.api('PATCH', path, {'name': 'Renamed by support', 'user_id': self.manager.id})
        self.assertEqual((edited.status_code, edited.json()['name']), (200, 'Renamed by support'), edited.text)

    def test_support_names_itself_as_nobody_who_decides_in_a_project(self):
        project = self.env['project.project'].create({'name': 'Without a sponsor', 'user_id': self.manager.id})
        self.assertFalse(project.liwan_sponsor_id)
        for su in (False, True):
            as_support = project.with_env(self.env(user=self.support.id, su=su))
            with self.subTest(named='sponsor', sudo=su):
                self.assert_approval_refused_in_orm(lambda: as_support.write({'liwan_sponsor_id': self.support.id}))
        # The route refuses it too (``test_support_creates_a_project_without_naming_a_manager``).
        self.set_completion_default('project_manager')
        with self.assertRaisesRegex(UserError, 'Vendor support cannot be the project manager'):
            self.env['project.project'].with_user(self.support).sudo().create({
                'name': 'Decided by support', 'user_id': self.support.id, 'liwan_completion_approval': 'project_manager',
            })
        self.assertFalse(self.support_entries())

    def test_support_moves_no_project_to_another_company_and_archives_one(self):
        other = self.env['res.company'].create({'name': 'Takes the project'})
        as_support = self.project.with_user(self.support).sudo()
        self.assert_approval_refused_in_orm(lambda: as_support.write({'company_id': other.id}))
        as_support.write({'active': False})
        self.assertFalse(self.project.active)
        self.assertEqual((self.project.user_id, self.project.liwan_sponsor_id), (self.manager, self.sponsor))
        self.assertFalse(self.support_entries())

    def test_support_moves_no_project_through_its_analytic_account(self):
        """Stock gives a project the company of its account without a write of the project."""
        home = self.env.company
        other = self.env['res.company'].create({'name': 'Takes the account'})
        plan = self.env['account.analytic.plan'].create({'name': 'Support plan'})
        account, neighbour, foreign = self.env['account.analytic.account'].create([
            {'name': name, 'plan_id': plan.id, 'company_id': company.id}
            for name, company in (('Linked', home), ('Same company', home), ('Elsewhere', other))
        ])
        project = self.env['project.project'].create({
            'name': 'Stays here', 'company_id': home.id, 'user_id': self.manager.id, 'account_id': account.id,
        })
        self.env.flush_all()
        support = self.env(user=self.support.id, su=True)
        for label, call in (
            ('company of the account', lambda: account.with_env(support).write({'company_id': other.id})),
            ('another account', lambda: project.with_env(support).write({'account_id': foreign.id})),
        ):
            with self.subTest(refused=label):
                self.assert_approval_refused_in_orm(call, label)
        self.env.invalidate_all()
        self.assertEqual((project.company_id, project.account_id), (home, account))
        # What moves no project stays open.
        account.with_env(support).write({'name': 'Renamed'})
        foreign.with_env(support).write({'company_id': home.id})
        project.with_env(support).write({'account_id': neighbour.id})
        self.env.flush_all()
        self.assertEqual(project.company_id, home)
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        neighbour.with_env(support).write({'company_id': other.id})
        self.env.flush_all()
        self.assertEqual(project.company_id, other)
        logged, entry = {'model': 'project.project', 'record_id': project.id}, self.support_entries()
        self.assertEqual(
            (entry.before, entry.after),
            ({**logged, 'values': {'company_id': home.id}}, {**logged, 'values': {'company_id': other.id}}),
        )

    def test_support_places_no_project_without_a_company_through_its_customer(self):
        other = self.env['res.company'].create({'name': 'Company of the customer'})
        customer, placed = self.env['res.partner'].create([
            {'name': 'Of no company'}, {'name': 'Of the other company', 'company_id': other.id},
        ])
        project, settled = self.env['project.project'].create([
            {'name': 'Of no company', 'company_id': False, 'user_id': self.manager.id, 'partner_id': customer.id},
            {'name': 'Of its own company', 'company_id': self.env.company.id, 'user_id': self.manager.id},
        ])
        self.env.flush_all()
        self.assertFalse(project.company_id)
        support = self.env(user=self.support.id, su=True)
        self.assert_approval_refused_in_orm(lambda: customer.with_env(support).write({'company_id': other.id}))
        self.assert_approval_refused_in_orm(lambda: project.with_env(support).write({'partner_id': placed.id}))
        self.env.invalidate_all()
        self.assertFalse(project.company_id)
        # A project that has a company keeps it, whoever its customer is.
        settled.with_env(support).write({'partner_id': placed.id})
        self.env.flush_all()
        self.assertEqual(settled.company_id, self.env.company)
        self.assertFalse(self.support_entries())

    def test_support_creates_a_project_under_a_company_approval_default(self):
        """The create fills the company's own mode, which the customer chose: that is no choice of support."""
        self.set_completion_default('project_manager')
        self.as_support()
        created = self.api('POST', '/api/v1/projects', {'name': 'Under the policy'})
        self.assertEqual((created.status_code, created.json()['completion_approval']), (201, 'project_manager'), created.text)
        projects = self.env['project.project'].with_user(self.support)
        self.assert_approval_refused_in_orm(lambda: projects._liwan_create_from_policy(
            'Around the policy', {'liwan_completion_approval': 'none', 'user_id': self.support.id},
        ))
        self.assertFalse(self.support_entries())
