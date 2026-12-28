# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import LiwanApiCase

READ = 'finance.invoices.read'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceBranchStrictness(LiwanApiCase):
    """«Stricter than the general policy» for finance: explicit delegation only."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parent = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Strict finance branch', 'parent_id': cls.parent.id})
        cls.role = cls.env.ref('liwan_finance.role_finance_manager')
        cls.manager = new_test_user(
            cls.env, login='strict_finance_manager', password='strict_finance_manager_pw', groups='base.group_user',
            company_id=cls.parent.id, company_ids=[Command.set((cls.parent | cls.branch).ids)])
        # The branch policy itself is edited by an access administrator; its role is not inherited below.
        cls.policy_admin = new_test_user(
            cls.env, login='strict_policy_admin', groups='base.group_user',
            company_id=cls.parent.id, company_ids=[Command.set((cls.parent | cls.branch).ids)])
        cls.root_manager = new_test_user(
            cls.env, login='strict_root_manager', password='strict_root_manager_pw', groups='base.group_user',
            company_id=cls.parent.id, company_ids=[Command.set(cls.parent.ids)])
        admin_role = cls.env.ref('liwan_core.role_system_admin')
        for user, roles in ((cls.manager, (cls.role, admin_role)),
                            (cls.root_manager, (cls.role, admin_role)),
                            (cls.policy_admin, (admin_role,))):
            for role in roles:
                cls.env['liwan.access.assignment'].create({
                    'user_id': user.id, 'company_id': cls.parent.id, 'role_id': role.id})
        cls.service = cls.env['liwan.access.service'].with_user(cls.manager).with_context(
            allowed_company_ids=[cls.parent.id, cls.branch.id])
        cls.root_service = cls.env['liwan.access.service'].with_user(cls.root_manager).with_context(
            allowed_company_ids=[cls.parent.id])
        policy_service = cls.env['liwan.access.service'].with_user(cls.policy_admin).with_context(
            allowed_company_ids=[cls.parent.id, cls.branch.id])
        policy = policy_service._liwan_branch_policy()
        policy_service._liwan_update_branch_policy(policy['version'], 'inherited', [
            {'id': cls.branch.id, 'inherit': True, 'role_ids': [cls.role.id]}])

    def scoped_companies(self):
        """The companies a finance list, export or document route reads, as its capability gate scopes them."""
        return self.service._liwan_capability_company_ids((READ,))

    def test_off_the_branch_is_inherited(self):
        self.assertIn(self.branch.id, self.scoped_companies())

    def test_on_keeps_finance_out_of_the_branch_and_off_restores_it(self):
        self.service._liwan_set_branch_strict('finance', True)
        self.assertEqual(self.scoped_companies(), [self.parent.id])
        self.assertFalse(self.service._liwan_has_capability(self.manager, 'finance.setup.manage', company=self.branch))
        self.assertTrue(self.service._liwan_has_capability(self.manager, 'finance.setup.manage'))
        self.root_service._liwan_set_branch_strict('finance', False)
        self.assertIn(self.branch.id, self.scoped_companies())

    def test_explicit_delegation_opens_the_branch(self):
        self.service._liwan_set_branch_strict('finance', True)
        self.env['liwan.access.assignment'].create({
            'user_id': self.manager.id, 'company_id': self.branch.id, 'role_id': self.role.id})
        self.assertIn(self.branch.id, self.scoped_companies())

    def test_route_reads_and_writes_the_switch_with_its_own_capability(self):
        path = '/api/v1/finance/branch-strictness'
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('GET', path).status_code, 403)
        self.assertEqual(self.api('PATCH', path, json={'enabled': True}).status_code, 403)
        self.authenticate('strict_finance_manager', 'strict_finance_manager_pw')
        self.assertEqual(self.api('GET', path).json(), {'scope': 'finance', 'enabled': False})
        self.assertEqual(self.api('PATCH', path, json={'enabled': True}).json(), {'scope': 'finance', 'enabled': True})
        self.assertEqual(self.api('PATCH', path, json={'enabled': 1}).status_code, 422)
        self.authenticate('strict_root_manager', 'strict_root_manager_pw')
        self.assertEqual(self.api('PATCH', path, json={'enabled': False}).json(), {'scope': 'finance', 'enabled': False})

    def branch_only_member(self, login, role):
        """A member of both companies whose only grant is in the branch."""
        user = new_test_user(
            self.env, login=login, password=f'{login}_pw', groups='base.group_user',
            company_id=self.parent.id, company_ids=[Command.set((self.parent | self.branch).ids)])
        self.env['liwan.access.assignment'].create({
            'user_id': user.id, 'company_id': self.branch.id, 'role_id': role.id})

    def test_a_branch_only_manager_cannot_disable_the_parent_finance_scope(self):
        self.branch_only_member('strict_finance_branch_only', self.role)
        self.service._liwan_set_branch_strict('finance', True)
        version = self.service._liwan_branch_policy_version()
        self.assertEqual(self.scoped_companies(), [self.parent.id])
        self.authenticate('strict_finance_branch_only', 'strict_finance_branch_only_pw')
        response = self.api('PATCH', '/api/v1/finance/branch-strictness', json={'enabled': False})
        self.assertEqual((response.status_code, response.json().get('code')), (403, 'forbidden'), response.text)
        self.assertTrue(self.env['liwan.access.branch.strict'].search_count([
            ('company_id', '=', self.parent.id), ('scope', '=', 'finance'), ('enabled', '=', True)]))
        self.assertEqual(version, self.service._liwan_branch_policy_version())
        self.assertEqual(self.scoped_companies(), [self.parent.id])

    def test_a_branch_only_reader_cannot_read_the_parent_finance_scope(self):
        self.branch_only_member('strict_finance_branch_reader', self.env.ref('liwan_finance.role_finance_auditor'))
        self.service._liwan_set_branch_strict('finance', True)
        self.authenticate('strict_finance_branch_reader', 'strict_finance_branch_reader_pw')
        response = self.api('GET', '/api/v1/finance/branch-strictness')
        self.assertEqual((response.status_code, response.json().get('code')), (403, 'forbidden'), response.text)
        self.assertNotIn('enabled', response.json())

    def test_restricted_member_cannot_restore_inherited_finance_to_self(self):
        self.service._liwan_set_branch_strict('finance', True)
        self.assertEqual(self.parent.liwan_self_grant_policy, 'restricted')
        self.assertNotIn(self.branch.id, self.scoped_companies())
        self.authenticate('strict_finance_manager', 'strict_finance_manager_pw')
        response = self.api('PATCH', '/api/v1/finance/branch-strictness', json={'enabled': False})
        self.assertEqual(response.status_code, 403)
        body = response.json()
        self.assertEqual((body['code'], body['field']), ('self_grant_restricted', 'assignments'))
        self.assertEqual(body['details']['roles'], sorted(body['details']['roles']))
        self.assertEqual(body['details']['permissions'], sorted(body['details']['permissions']))
        self.assertIn(READ, body['details']['permissions'])
        self.assertEqual(body['details']['branch'], {'id': self.branch.id, 'name': self.branch.name})
        self.assertTrue(self.env['liwan.access.branch.strict'].search_count([
            ('company_id', '=', self.parent.id), ('scope', '=', 'finance'), ('enabled', '=', True)]))

    def test_restricted_member_can_enable_finance_strictness(self):
        self.assertIn(self.branch.id, self.scoped_companies())
        self.authenticate('strict_finance_manager', 'strict_finance_manager_pw')
        response = self.api('PATCH', '/api/v1/finance/branch-strictness', json={'enabled': True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'scope': 'finance', 'enabled': True})

    def test_restricted_nonmember_can_disable_finance_strictness(self):
        self.service._liwan_set_branch_strict('finance', True)
        self.assertNotIn(self.branch, self.root_manager.company_ids)
        self.authenticate('strict_root_manager', 'strict_root_manager_pw')
        response = self.api('PATCH', '/api/v1/finance/branch-strictness', json={'enabled': False})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'scope': 'finance', 'enabled': False})

    def test_allowed_member_can_disable_finance_strictness(self):
        self.service._liwan_set_branch_strict('finance', True)
        policy = self.service._liwan_access_policy()
        self.service._liwan_set_self_grant_policy(policy['version'], 'allowed')
        self.authenticate('strict_finance_manager', 'strict_finance_manager_pw')
        response = self.api('PATCH', '/api/v1/finance/branch-strictness', json={'enabled': False})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'scope': 'finance', 'enabled': False})
        self.assertIn(self.branch.id, self.scoped_companies())
