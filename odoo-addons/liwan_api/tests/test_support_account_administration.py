# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_core.models.access_service import (
    ACCOUNT_ADMINISTRATION_PERMISSIONS,
    SUPPORT_ROLE,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SUPPORT_PASSWORD = 'support_accounts_pass_123'
USERS = '/api/v1/admin/users'
ROLES = '/api/v1/admin/roles'
MEMBERSHIPS = '/api/v1/admin/memberships'
BRANCH_POLICY = '/api/v1/admin/access/branches'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportAccountAdministrationApi(LiwanApiCase):
    """A vendor support session reads users, roles and the access log, and is refused every change of them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': True})
        cls.service = cls.env['liwan.access.service']
        cls.support = new_test_user(
            cls.env, login='support_accounts', password=SUPPORT_PASSWORD, groups='liwan_core.group_vendor_support',
        )
        cls.employee_role = cls.env.ref('liwan_core.role_employee')
        cls.target, cls.stopped, cls.pending = (
            new_test_user(cls.env, login=f'support.{name}@example.com', name=name, groups='liwan_core.group_employee')
            for name in ('target', 'stopped', 'pending')
        )
        for user in (cls.target, cls.stopped, cls.pending):
            cls.service._liwan_replace_assignments(
                user, [{'role_id': cls.employee_role.id, 'company_id': cls.env.company.id}],
            )
        # Two accounts homed in a branch: one could join the company, the other is a member already.
        company = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Support branch', 'parent_id': company.id})
        (cls.support | cls.target).write({'company_ids': [Command.link(cls.branch.id)]})
        cls.newcomer, cls.member = (
            new_test_user(
                cls.env, login=f'support.{name}@example.com', name=name, groups='liwan_core.group_employee',
                company_id=cls.branch.id, company_ids=[Command.set(companies.ids)],
            ) for name, companies in (('newcomer', cls.branch), ('member', cls.branch | company))
        )
        for user in (cls.newcomer, cls.member):
            cls.service._liwan_replace_assignments(user, [{'role_id': cls.employee_role.id, 'company_id': cls.branch.id}])
        cls.stopped.active = False
        cls.service._liwan_tokens()._liwan_issue(cls.pending, 'invite')
        cls.role, cls.disabled_role = cls.env['liwan.access.role'].create([
            {'name_ar': 'دور قائم', 'company_id': cls.env.company.id},
            {'name_ar': 'دور موقوف', 'company_id': cls.env.company.id, 'active': False},
        ])

    def setUp(self):
        super().setUp()
        self.authenticate(self.support.login, SUPPORT_PASSWORD)

    def _operations(self):
        """Every route that adds a person or changes an account, a role or a membership, with a body that changes something."""
        def version(user):
            return {'expected_version': self.service._liwan_user_version(user)}

        def role_version(role):
            return {'expected_version': self.service._liwan_role_version(role)}
        assignments = [{'role_id': self.employee_role.id, 'scope': {'kind': 'company', 'id': self.env.company.id}}]
        target, pending = f'{USERS}/{self.target.id}', f'{USERS}/{self.pending.id}'
        role = f'{ROLES}/{self.role.id}'
        policy = {'expected_version': self.service._liwan_branch_policy_version()}
        return [
            ('POST', USERS, {'name': 'Invitee', 'login': 'support.invitee@example.com', 'assignments': assignments}),
            ('POST', f'{pending}/invitation/resend', version(self.pending)),
            ('PATCH', f'{pending}/invitation', {'login': 'support.moved@example.com', **version(self.pending)}),
            ('POST', f'{pending}/invitation/cancel', version(self.pending)),
            ('PATCH', f'{target}/access', {'assignments': [{**assignments[0], 'role_id': self.role.id}], **version(self.target)}),
            ('PATCH', f'{target}/seat', {'read_only': True, **version(self.target)}),
            ('POST', f'{target}/reset-link', version(self.target)),
            ('POST', f'{target}/second-step/reset', version(self.target)),
            ('POST', f'{target}/disable', version(self.target)),
            ('POST', f'{USERS}/{self.stopped.id}/reactivate', version(self.stopped)),
            ('PATCH', f'{target}/branches', {
                'branches': [{'id': self.branch.id, 'role_ids': [self.employee_role.id]}],
                'expected_version': self.service._liwan_user_branch_version(self.target),
            }),
            ('POST', ROLES, {'name': {'ar': 'دور جديد', 'en': None}, 'description': '', 'permissions': []}),
            ('PATCH', role, {'description': 'Changed', **role_version(self.role)}),
            ('POST', f'{role}/clone', {'name': {'ar': 'نسخة من الدور', 'en': None}}),
            ('POST', f'{role}/disable', role_version(self.role)),
            ('POST', f'{ROLES}/{self.disabled_role.id}/enable', role_version(self.disabled_role)),
            ('DELETE', f"{role}?expected_version={role_version(self.role)['expected_version']}", None),
            ('POST', MEMBERSHIPS, {'login': self.newcomer.login, 'assignments': []}),
            ('PATCH', f'{MEMBERSHIPS}/{self.member.id}', {
                'expected_version': self.service._liwan_membership_version(self.member, self.env.company),
                'assignments': assignments,
            }),
            ('DELETE', f'{MEMBERSHIPS}/{self.member.id}', None),
            ('PATCH', BRANCH_POLICY, {'mode': 'isolated', 'branches': [], **policy}),
            ('PATCH', f'{BRANCH_POLICY}/preset', {'preset': 'group_of_companies', **policy}),
            ('PATCH', '/api/v1/admin/access/policy', {
                'self_grant': 'allowed', 'expected_version': self.service._liwan_access_policy_version(),
            }),
            ('PATCH', '/api/v1/admin/support-access', {
                'approval_settings': True, 'expected_version': self.service._liwan_access_policy_version(),
            }),
        ]

    def _state(self):
        self.env.invalidate_all()
        users = self.env['res.users'].with_context(active_test=False).search([], order='id')
        roles = self.env['liwan.access.role'].with_context(active_test=False).search([], order='id')
        assignments = self.env['liwan.access.assignment'].search([], order='id')
        return (
            [(user.id, user.login, user.active, user.liwan_read_only, user.liwan_access_version, user.company_ids.ids) for user in users],
            [(role.id, role.name_ar, role.description, role.active, role.version) for role in roles],
            [(item.user_id.id, item.role_id.id, item.company_id.id) for item in assignments],
            (
                self.env.company.liwan_branch_access_mode, self.env.company.liwan_self_grant_policy,
                self.env.company.liwan_support_approval_settings,
            ),
            self.env['liwan.access.audit'].search_count([]),
        )

    def _refuse_all(self):
        before = self._state()
        for method, path, payload in self._operations():
            with self.subTest(method=method, path=path):
                response = self.api(method, path, payload)
                self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)
        self.assertEqual(self._state(), before)

    def test_support_is_refused_every_account_and_role_change(self):
        self._refuse_all()

    def test_every_route_refuses_support_that_still_carries_the_capabilities(self):
        service_model = type(self.service)
        original = service_model._liwan_builtin_role_grants

        def carried(service):
            grants = original(service)
            grants[SUPPORT_ROLE] = grants[SUPPORT_ROLE] | ACCOUNT_ADMINISTRATION_PERMISSIONS
            return grants
        self.patch(service_model, '_liwan_builtin_role_grants', carried)
        self.service._liwan_clear_branch_cache()
        self.assertLessEqual(ACCOUNT_ADMINISTRATION_PERMISSIONS, self.service._liwan_capability_keys(self.support))
        self._refuse_all()

    def test_a_branch_seat_is_changed_by_the_administrator_and_never_by_support(self):
        company = self.env.company
        profile = self.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True})
        profile.write({'features': {**profile.features, 'branches.extra_limit': 1}})
        profile._liwan_apply_branches('op-support', 'rev-1', [{'branch_id': 'support-b1', 'name': 'Support B1'}])
        branch = self.env['liwan.tenant.branch'].search([('branch_uid', '=', 'support-b1')])
        admin = new_test_user(
            self.env, login='support_seat_admin', password='support_seat_admin_pass_123', groups='base.group_user',
            company_id=company.id, company_ids=[Command.set((company | branch.company_id).ids)],
        )
        self.env['liwan.access.assignment'].create({
            'user_id': admin.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': company.id,
        })
        path = f'/api/v1/admin/branches/{branch.company_id.id}/seat'
        before = (branch.read_only, branch.seat_choice, branch.restore_priority)
        # The route's own capability is carried, so the fence is what refuses.
        self.assertIn('settings.company.manage', self.service._liwan_capability_keys(self.support))
        refused = self.api('PATCH', path, {'read_only': True, 'priority': 1})
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'), refused.text)
        branch.invalidate_recordset()
        self.assertEqual((branch.read_only, branch.seat_choice, branch.restore_priority), before)
        self.authenticate(admin.login, 'support_seat_admin_pass_123')
        changed = self.api('PATCH', path, {'read_only': True, 'priority': 1})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual((changed.json()['read_only'], changed.json()['restore_priority']), (True, 1))

    def test_support_still_reads_users_roles_permissions_and_the_access_log(self):
        listed = self.api('GET', f'{USERS}?q=support.target')
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual([item['id'] for item in listed.json()['items']], [self.target.id])
        for user in (self.target, self.stopped, self.pending):
            detail = self.api('GET', f'{USERS}/{user.id}')
            self.assertEqual(detail.status_code, 200, detail.text)
            self.assertEqual(detail.json()['allowed_actions'], ['read'], user.login)
            self.assertEqual([item['role']['id'] for item in detail.json()['assignments']], [self.employee_role.id])
        role = self.api('GET', f'{ROLES}/{self.role.id}')
        self.assertEqual(role.status_code, 200, role.text)
        self.assertEqual(role.json()['allowed_actions'], ['read'])
        event = self.env['liwan.access.audit']._liwan_log('user.password_reset', self.target)
        for path in (ROLES, '/api/v1/admin/permissions', '/api/v1/admin/access-log', f'/api/v1/admin/access-log/{event.id}'):
            answer = self.api('GET', path)
            self.assertEqual(answer.status_code, 200, f'{path}: {answer.text}')
        capabilities = set(self.api('GET', '/api/v1/me').json()['capabilities'])
        self.assertFalse(capabilities & ACCOUNT_ADMINISTRATION_PERMISSIONS)
        self.assertLessEqual({'access.users.read', 'access.roles.read', 'access.audit.read'}, capabilities)
