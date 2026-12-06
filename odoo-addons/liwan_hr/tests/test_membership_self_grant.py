# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import tagged

from odoo.addons.liwan_api.tests.common import MembershipCase


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestMembershipSelfGrant(MembershipCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.role = cls.env.ref('liwan_hr.role_hr_manager')
        cls.payroll_role = cls.env.ref('liwan_hr.role_payroll_manager')
        cls.setup_user = cls._member(
            'membership_policy_setup@example.test', cls.root_company, [cls.root_company, cls.fresh_branch],
            {cls.root_company: cls.admin_role},
        )
        cls.env['liwan.access.assignment'].create({
            'user_id': cls.root_admin.id, 'company_id': cls.root_company.id, 'role_id': cls.role.id,
        })

    def configure(self, mode='inherited', role=None):
        role = role or self.role
        self.assertEqual((role.type, bool(role.company_id), role.assignable, role.active),
                         ('built_in', False, True, True))
        setup = self.env['liwan.access.service'].with_user(self.setup_user).with_context(
            allowed_company_ids=[self.root_company.id, self.fresh_branch.id])
        policy = setup._liwan_branch_policy()
        setup._liwan_update_branch_policy(policy['version'], mode, [
            {'id': self.fresh_branch.id, 'inherit': True, 'role_ids': [role.id]},
        ])
        return setup

    def snapshot(self, user):
        self.env.invalidate_all()
        assignments = self.env['liwan.access.assignment'].search([
            ('user_id', '=', user.id), ('company_id', '=', self.fresh_branch.id),
        ])
        return (set(user.company_ids.ids), assignments.ids,
                self.env['liwan.access.audit'].search_count([]),
                self.root_company.liwan_access_policy_version, self.fresh_branch.liwan_access_policy_version)

    def post(self, user):
        self.sign_in('wc_root_admin')
        return self.add(user.login, self.fresh_branch, company_id=self.fresh_branch)

    def assert_added(self, user, before, response):
        self.assertEqual(response.status_code, 201, response.text)
        self.env.invalidate_all()
        self.assertIn(self.fresh_branch, user.company_ids)
        self.assertGreater(self.env['liwan.access.audit'].search_count([
            ('action', '=', 'user.membership_added'), ('target_id', '=', user.id),
        ]), before)

    def membership_audits(self, user):
        return self.env['liwan.access.audit'].search_count([
            ('action', '=', 'user.membership_added'), ('target_id', '=', user.id),
        ])

    def assert_refused(self, response):
        self.assertEqual(response.status_code, 403, response.text)
        service = self.env['liwan.access.service']
        baseline = service._liwan_self_grant_baseline()
        permissions = sorted(set(self.role.permission_ids.mapped('key')) - baseline)
        self.assertIn('hr.employees.manage', permissions)
        body = response.json()
        self.assertEqual((body['code'], body['field']), ('self_grant_restricted', 'assignments'))
        self.assertEqual(body['details'], {
            'roles': [self.role.key], 'permissions': permissions,
            'branch': {'id': self.fresh_branch.id, 'name': self.fresh_branch.name},
        })

    def test_inherited_branch_refuses_own_membership_without_assignments(self):
        self.configure()
        before = self.snapshot(self.root_admin)
        self.assertNotIn(self.fresh_branch.id, before[0])
        self.assertFalse(before[1])
        self.assert_refused(self.post(self.root_admin))
        self.assertEqual(self.snapshot(self.root_admin), before)

    def test_delegated_branch_rule_grants_nothing_and_allows_own_membership(self):
        self.configure('delegated')
        before = self.membership_audits(self.root_admin)
        self.assert_added(self.root_admin, before, self.post(self.root_admin))

    def test_isolated_branch_refuses_own_membership_with_an_elevating_role(self):
        self.configure('isolated')
        self.assertEqual(self.root_company.liwan_self_grant_policy, 'restricted')
        before = self.snapshot(self.root_admin)
        self.assertNotIn(self.fresh_branch.id, before[0])
        self.assertFalse(before[1])
        self.sign_in('wc_root_admin')
        response = self.add('wc_root_admin', self.fresh_branch, self.role, company_id=self.fresh_branch)
        self.assert_refused(response)
        self.assertEqual(self.snapshot(self.root_admin), before)

    def test_isolated_branch_allows_own_membership(self):
        self.configure('isolated')
        before = self.membership_audits(self.root_admin)
        self.assert_added(self.root_admin, before, self.post(self.root_admin))

    def test_allowed_policy_and_superuser_allow_own_membership(self):
        self.configure()
        service = self.env['liwan.access.service']
        service._liwan_set_self_grant_policy(service._liwan_access_policy_version(), 'allowed')
        before = self.membership_audits(self.root_admin)
        self.assert_added(self.root_admin, before, self.post(self.root_admin))

        other_branch = self.env['res.company'].create({'name': 'Superuser membership branch', 'parent_id': self.root_company.id})
        self.setup_user.write({'company_ids': [Command.link(other_branch.id)]})
        setup = service.with_user(self.setup_user).with_context(allowed_company_ids=[self.root_company.id, other_branch.id])
        policy = setup._liwan_branch_policy()
        setup._liwan_update_branch_policy(policy['version'], 'inherited', [
            {'id': other_branch.id, 'inherit': True, 'role_ids': [self.role.id]},
        ])
        service._liwan_set_self_grant_policy(service._liwan_access_policy_version(), 'restricted')
        elevated = service.with_env(self.env(user=self.root_admin.id, su=True))
        elevated._liwan_add_membership(self.root_admin.login, [], other_branch.id)
        self.env.invalidate_all()
        self.assertIn(other_branch, self.root_admin.company_ids)
        self.assertTrue(self.env['liwan.access.audit'].search([
            ('action', '=', 'user.membership_added'), ('target_id', '=', self.root_admin.id),
            ('company_id', '=', other_branch.id),
        ]))

    def test_nothing_new_allows_own_membership(self):
        self.configure(role=self.payroll_role)
        before = self.membership_audits(self.root_admin)
        self.assert_added(self.root_admin, before, self.post(self.root_admin))

    def test_strict_scope_that_filters_the_gain_allows_own_membership(self):
        self.env['liwan.access.assignment'].create({
            'user_id': self.root_admin.id, 'company_id': self.root_company.id, 'role_id': self.payroll_role.id,
        })
        self.configure(role=self.payroll_role)
        # The payroll switch belongs to a holder of its own configuring capability in the policy company.
        self.env['liwan.access.service'].with_user(self.root_admin)._liwan_set_branch_strict('payroll', True)
        before = self.membership_audits(self.root_admin)
        self.assert_added(self.root_admin, before, self.post(self.root_admin))
        actor = self.env['liwan.access.service'].with_user(self.root_admin)
        keys = actor._liwan_capability_keys(self.root_admin, company=self.fresh_branch)
        self.assertFalse(set(self.payroll_role.permission_ids.mapped('key')) & set(keys))

    def test_adding_another_user_is_not_affected(self):
        self.configure()
        before = self.membership_audits(self.root_plain)
        self.assert_added(self.root_plain, before, self.post(self.root_plain))
