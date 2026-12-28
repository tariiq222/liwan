# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanHrCase

READ, PAYROLL = 'hr.employees.read', 'hr.payroll.read'
PAYROLL_CONFIG = 'hr.payroll.config'


@tagged('post_install', '-at_install', 'liwan')
class TestHrBranchStrictness(LiwanHrCase):
    """«Stricter than the general policy» for HR and payroll: explicit delegation only."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parent = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Strict HR branch', 'parent_id': cls.parent.id})
        cls.hr_role = cls.env.ref('liwan_hr.role_hr_manager')
        cls.payroll_role = cls.env.ref('liwan_hr.role_payroll_manager')
        cls.manager = new_test_user(
            cls.env, login='strict_hr_manager', password='strict_hr_manager_pw', groups='base.group_user',
            company_id=cls.parent.id, company_ids=[Command.set((cls.parent | cls.branch).ids)])
        # The branch policy itself is edited by an access administrator; its role is not inherited below.
        for role in (cls.hr_role, cls.payroll_role, cls.env.ref('liwan_core.role_system_admin')):
            cls.env['liwan.access.assignment'].create({
                'user_id': cls.manager.id, 'company_id': cls.parent.id, 'role_id': role.id})
        cls.other_admin = new_test_user(
            cls.env, login='strict_branch_admin', groups='base.group_user', company_id=cls.parent.id,
            company_ids=[Command.set((cls.parent | cls.branch).ids)])
        cls.env['liwan.access.assignment'].create({
            'user_id': cls.other_admin.id, 'company_id': cls.parent.id,
            'role_id': cls.env.ref('liwan_core.role_system_admin').id})
        cls.root_manager = new_test_user(
            cls.env, login='strict_root_manager', password='strict_root_manager_pw', groups='base.group_user',
            company_id=cls.parent.id, company_ids=[Command.set(cls.parent.ids)])
        for role in (cls.hr_role, cls.payroll_role):
            cls.env['liwan.access.assignment'].create({
                'user_id': cls.root_manager.id, 'company_id': cls.parent.id, 'role_id': role.id})
        cls.service = cls.env['liwan.access.service'].with_user(cls.manager).with_context(
            allowed_company_ids=[cls.parent.id, cls.branch.id])
        setup = cls.service.with_user(cls.other_admin)
        policy = setup._liwan_branch_policy()
        setup._liwan_update_branch_policy(policy['version'], 'inherited', [
            {'id': cls.branch.id, 'inherit': True, 'role_ids': [cls.hr_role.id, cls.payroll_role.id]}])
        cls.employee_record = cls.env['hr.employee'].create({'name': 'Branch person', 'company_id': cls.branch.id})
        cls.attachment = cls.env['ir.attachment'].create({
            'name': 'Branch file', 'raw': b'branch contract', 'type': 'binary', 'res_model': 'hr.version',
            'res_id': cls.employee_record.version_id.id, 'company_id': cls.branch.id})

    def has(self, key):
        return self.service._liwan_has_capability(self.manager, key, company=self.branch)

    def branch_read_access(self):
        """Read, listing and attachment access of the branch record, as the list and file routes scope it."""
        version = self.employee_record.version_id.with_user(self.manager).with_context(
            allowed_company_ids=[self.parent.id, self.branch.id],
            liwan_capability_scope=(((READ,), 'all'),))
        file = self.attachment.with_env(version.env)
        return (version.has_access('read'), bool(version._filtered_access('read')), file.has_access('read'),
                self.branch.id in self.service._liwan_capability_company_ids((READ,)))

    def test_off_both_apps_inherit_into_the_branch(self):
        self.assertTrue(self.has(READ))
        self.assertTrue(self.has(PAYROLL))
        self.assertEqual(self.branch_read_access(), (True, True, True, True))

    def test_hr_scope_keeps_hr_out_but_payroll_still_inherits(self):
        self.service._liwan_set_branch_strict('hr', True)
        self.assertFalse(self.has(READ))
        self.assertTrue(self.has(PAYROLL), 'payroll has its own switch')
        self.assertEqual(self.branch_read_access(), (False, False, False, False))
        self.service.with_user(self.root_manager).with_context(
            allowed_company_ids=[self.parent.id])._liwan_set_branch_strict('hr', False)
        self.assertEqual(self.branch_read_access(), (True, True, True, True))

    def test_payroll_scope_keeps_payroll_out_but_hr_still_inherits(self):
        self.service._liwan_set_branch_strict('payroll', True)
        self.assertFalse(self.has(PAYROLL))
        self.assertFalse(self.has('hr.payroll.config'))
        self.assertTrue(self.has(READ))
        self.assertEqual(self.branch_read_access(), (True, True, True, True))

    def test_explicit_delegation_opens_the_branch_despite_the_switch(self):
        self.service._liwan_set_branch_strict('hr', True)
        self.service._liwan_set_branch_strict('payroll', True)
        self.assertEqual(self.branch_read_access(), (False, False, False, False))
        self.env['liwan.access.assignment'].create({
            'user_id': self.manager.id, 'company_id': self.branch.id, 'role_id': self.hr_role.id})
        self.assertTrue(self.has(READ))
        self.assertFalse(self.has(PAYROLL), 'the delegation names HR only')

    def test_routes_read_and_write_the_switches_with_their_own_capability(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        for path in ('/api/v1/hr/branch-strictness', '/api/v1/hr/payroll/branch-strictness'):
            self.assertEqual(self.api('GET', path).status_code, 403, path)
            self.assertEqual(self.api('PATCH', path, json={'enabled': True}).status_code, 403, path)
        self.authenticate('strict_hr_manager', 'strict_hr_manager_pw')
        for scope, path in (('hr', '/api/v1/hr/branch-strictness'), ('payroll', '/api/v1/hr/payroll/branch-strictness')):
            self.assertEqual(self.api('GET', path).json(), {'scope': scope, 'enabled': False})
            self.assertEqual(self.api('PATCH', path, json={'enabled': True}).json(), {'scope': scope, 'enabled': True})
            self.assertEqual(self.api('GET', path).json(), {'scope': scope, 'enabled': True})
            self.assertEqual(self.api('PATCH', path, json={'enabled': 'yes'}).status_code, 422)
            self.assertEqual(self.api('PATCH', path, json={'enabled': True, 'scope': 'x'}).status_code, 422)
            self.assertEqual(self.api('PATCH', path, json={}).status_code, 422)
            self.authenticate('strict_root_manager', 'strict_root_manager_pw')
            self.assertEqual(self.api('PATCH', path, json={'enabled': False}).json(), {'scope': scope, 'enabled': False})
            self.authenticate('strict_hr_manager', 'strict_hr_manager_pw')

    def branch_only_member(self, login, *roles):
        """A member of both companies whose only grants are in the branch."""
        user = new_test_user(
            self.env, login=login, password=f'{login}_pw', groups='base.group_user',
            company_id=self.parent.id, company_ids=[Command.set((self.parent | self.branch).ids)])
        for role in roles:
            self.env['liwan.access.assignment'].create({
                'user_id': user.id, 'company_id': self.branch.id, 'role_id': role.id})
        return user

    def assert_refused_in_the_parent(self, method, path, **payload):
        response = self.api(method, path, json=payload or None)
        self.assertEqual((response.status_code, response.json().get('code')), (403, 'forbidden'), response.text)
        self.assertNotIn('enabled', response.json())

    def test_a_branch_only_hr_manager_cannot_disable_the_parent_hr_scope(self):
        self.branch_only_member('strict_hr_branch_only', self.hr_role, self.payroll_role)
        self.service._liwan_set_branch_strict('hr', True)
        version = self.service._liwan_branch_policy_version()
        self.assertFalse(self.has(READ))
        self.authenticate('strict_hr_branch_only', 'strict_hr_branch_only_pw')
        self.assert_refused_in_the_parent('PATCH', '/api/v1/hr/branch-strictness', enabled=False)
        self.assertTrue(self.env['liwan.access.branch.strict'].search_count([
            ('company_id', '=', self.parent.id), ('scope', '=', 'hr'), ('enabled', '=', True)]))
        self.assertEqual(version, self.service._liwan_branch_policy_version())
        self.assertFalse(self.has(READ))

    def test_a_branch_only_hr_manager_cannot_read_the_parent_hr_scope(self):
        self.branch_only_member('strict_hr_branch_reader', self.hr_role)
        self.service._liwan_set_branch_strict('hr', True)
        self.authenticate('strict_hr_branch_reader', 'strict_hr_branch_reader_pw')
        self.assert_refused_in_the_parent('GET', '/api/v1/hr/branch-strictness')

    def test_a_branch_only_payroll_manager_cannot_disable_the_parent_payroll_scope(self):
        self.branch_only_member('strict_payroll_branch_only', self.hr_role, self.payroll_role)
        self.service._liwan_set_branch_strict('payroll', True)
        version = self.service._liwan_branch_policy_version()
        self.assertFalse(self.has(PAYROLL))
        self.authenticate('strict_payroll_branch_only', 'strict_payroll_branch_only_pw')
        self.assert_refused_in_the_parent('PATCH', '/api/v1/hr/payroll/branch-strictness', enabled=False)
        self.assertTrue(self.env['liwan.access.branch.strict'].search_count([
            ('company_id', '=', self.parent.id), ('scope', '=', 'payroll'), ('enabled', '=', True)]))
        self.assertEqual(version, self.service._liwan_branch_policy_version())
        self.assertFalse(self.has(PAYROLL))

    def test_a_branch_only_payroll_reader_cannot_read_the_parent_payroll_scope(self):
        self.branch_only_member('strict_payroll_reader', self.env.ref('liwan_hr.role_payroll_offboarding_officer'))
        self.service._liwan_set_branch_strict('payroll', True)
        self.authenticate('strict_payroll_reader', 'strict_payroll_reader_pw')
        self.assert_refused_in_the_parent('GET', '/api/v1/hr/payroll/branch-strictness')

    def test_a_branch_only_holder_cannot_switch_the_scope_in_the_policy_company(self):
        """The writer itself checks the scope's owning write capability in the policy company, not only the route."""
        holder = self.branch_only_member('strict_payroll_branch_holder', self.payroll_role)
        self.service._liwan_set_branch_strict('payroll', True)
        version = self.service._liwan_branch_policy_version()
        service = self.env['liwan.access.service'].with_user(holder).with_context(
            allowed_company_ids=[self.parent.id, self.branch.id])
        self.assertTrue(service._liwan_has_capability(holder, PAYROLL_CONFIG, company=self.branch))
        self.assertFalse(service._liwan_has_capability(holder, PAYROLL_CONFIG), 'the session works in the parent')
        with self.assertRaises(AccessError) as caught:
            service._liwan_set_branch_strict('payroll', False)
        # A plain AccessError reaches the client as 403 forbidden; a LiwanAccessRule must carry that
        # code, so an invalid payload or a self-grant refusal fails here.
        self.assertEqual(getattr(caught.exception, 'code', 'forbidden'), 'forbidden')
        self.assertTrue(self.env['liwan.access.branch.strict'].search_count([
            ('company_id', '=', self.parent.id), ('scope', '=', 'payroll'), ('enabled', '=', True)]))
        self.assertEqual(version, service._liwan_branch_policy_version())

    def assert_strict_disable_refused(self, scope, path, role):
        self.service._liwan_set_branch_strict(scope, True)
        self.assertFalse(self.has(PAYROLL if scope == 'payroll' else READ))
        self.authenticate('strict_hr_manager', 'strict_hr_manager_pw')
        response = self.api('PATCH', path, json={'enabled': False})
        self.assertEqual(response.status_code, 403, response.text)
        body = response.json()
        self.assertEqual((body['code'], body['field']), ('self_grant_restricted', 'assignments'))
        definitions = self.service._liwan_branch_strict_definitions()
        covered, left = definitions[scope]
        grants = self.service._liwan_builtin_role_grants()
        baseline = grants['liwan_core.role_system_admin'] | grants['liwan_core.role_employee']
        permissions = sorted(key for key in role.permission_ids.mapped('key')
                             if key.startswith(covered) and not key.startswith(left) and key not in baseline)
        self.assertEqual(body['details'], {
            'roles': [role.key],
            'permissions': permissions,
            'branch': {'id': self.branch.id, 'name': self.branch.name},
        })
        self.assertEqual(self.api('GET', path).json(), {'scope': scope, 'enabled': True})
        self.assertTrue(self.env['liwan.access.branch.strict'].search([
            ('company_id', '=', self.parent.id), ('scope', '=', scope), ('enabled', '=', True)]))

    def test_hr_route_refuses_restoring_manager_inheritance(self):
        self.assert_strict_disable_refused('hr', '/api/v1/hr/branch-strictness', self.hr_role)

    def test_payroll_route_refuses_restoring_payroll_inheritance(self):
        self.assert_strict_disable_refused('payroll', '/api/v1/hr/payroll/branch-strictness', self.payroll_role)

    def test_strict_routes_allow_enabling_and_nonmember_disabling(self):
        for scope, path in (('hr', '/api/v1/hr/branch-strictness'),
                            ('payroll', '/api/v1/hr/payroll/branch-strictness')):
            self.authenticate('strict_hr_manager', 'strict_hr_manager_pw')
            response = self.api('PATCH', path, json={'enabled': True})
            self.assertEqual((response.status_code, response.json()), (200, {'scope': scope, 'enabled': True}))
            self.authenticate('strict_root_manager', 'strict_root_manager_pw')
            response = self.api('PATCH', path, json={'enabled': False})
            self.assertEqual((response.status_code, response.json()), (200, {'scope': scope, 'enabled': False}))

    def test_preset_refuses_real_payroll_self_grant(self):
        setup = self.service.with_user(self.other_admin)
        state = setup._liwan_branch_policy()
        setup._liwan_update_branch_policy(state['version'], 'delegated', [])
        self.authenticate('strict_hr_manager', 'strict_hr_manager_pw')
        before = self.api('GET', '/api/v1/admin/access/branches').json()
        response = self.api('PATCH', '/api/v1/admin/access/branches/preset', json={
            'expected_version': before['version'], 'preset': 'central_branches'})
        self.assertEqual(response.status_code, 403, response.text)
        body = response.json()
        self.assertEqual((body['code'], body['field']), ('self_grant_restricted', 'assignments'))
        grants = self.service._liwan_builtin_role_grants()
        baseline = grants['liwan_core.role_system_admin'] | grants['liwan_core.role_employee']
        permissions = sorted(set((self.hr_role | self.payroll_role).permission_ids.mapped('key')) - baseline)
        self.assertEqual(body['details'], {
            'roles': sorted([self.hr_role.key, self.payroll_role.key]),
            'permissions': permissions,
            'branch': {'id': self.branch.id, 'name': self.branch.name},
        })
        self.assertEqual(self.api('GET', '/api/v1/admin/access/branches').json(), before)

    def test_an_application_manager_without_access_roles_switches_and_is_audited(self):
        owner = new_test_user(
            self.env, login='strict_hr_only', password='strict_hr_only_pw', groups='base.group_user',
            company_id=self.parent.id, company_ids=[Command.set((self.parent | self.branch).ids)])
        for role in (self.hr_role, self.payroll_role):
            self.env['liwan.access.assignment'].create({
                'user_id': owner.id, 'company_id': self.parent.id, 'role_id': role.id})
        self.authenticate('strict_hr_only', 'strict_hr_only_pw')
        for scope, path in (('hr', '/api/v1/hr/branch-strictness'), ('payroll', '/api/v1/hr/payroll/branch-strictness')):
            res = self.api('PATCH', path, json={'enabled': True})
            self.assertEqual((res.status_code, res.json()), (200, {'scope': scope, 'enabled': True}), res.text)
        audit = self.env['liwan.access.audit'].sudo().search(
            [('action', '=', 'branch.policy_changed'), ('actor_id', '=', owner.id)])
        self.assertEqual(len(audit), 2)
