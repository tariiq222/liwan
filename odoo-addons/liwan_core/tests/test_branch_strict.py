# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest import mock

from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

SCOPE = 'probe'
KEY = 'access.roles.read'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestBranchStrict(TransactionCase):
    """The core mechanism; each application registers its own scope definitions."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parent = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Strict branch', 'parent_id': cls.parent.id})
        cls.admin_role = cls.env.ref('liwan_core.role_system_admin')
        cls.user = new_test_user(
            cls.env, login='strict_parent_user', groups='base.group_user', company_id=cls.parent.id,
            company_ids=[Command.set((cls.parent | cls.branch).ids)])
        cls.env['liwan.access.assignment'].create({
            'user_id': cls.user.id, 'company_id': cls.parent.id, 'role_id': cls.admin_role.id})
        cls.service = cls.env['liwan.access.service'].with_user(cls.user).with_context(
            allowed_company_ids=[cls.parent.id, cls.branch.id])

    def setUp(self):
        super().setUp()
        definitions = type(self.service)._liwan_branch_strict_definitions
        patcher = mock.patch.object(
            type(self.service), '_liwan_branch_strict_definitions',
            lambda model: {**definitions(model), SCOPE: ('access.roles.', ()), 'sensitive_probe': ('strict_probe.', ())})
        patcher.start()
        self.addCleanup(patcher.stop)
        policy = self.service._liwan_branch_policy()
        self.service._liwan_update_branch_policy(policy['version'], 'inherited', [
            {'id': self.branch.id, 'inherit': True, 'role_ids': [self.admin_role.id]}])

    def setup_sensitive_inheritance(self):
        group = self.env['res.groups'].create({'name': 'Strict sensitive probe'})
        self.env['ir.model.data'].create({'module': 'liwan_core', 'name': f'strict_probe_{group.id}',
                                          'model': 'res.groups', 'res_id': group.id})
        permission = self.env['liwan.access.permission'].create({
            'key': 'strict_probe.items.read', 'name_ar': 'Probe', 'name_en': 'Probe', 'domain': 'strict_probe',
            'group_xmlid': f'liwan_core.strict_probe_{group.id}', 'custom_role_allowed': True,
            'resource': 'items', 'action': 'read', 'description_ar': 'Probe',
        })
        role = self.env['liwan.access.role'].create({
            'key': 'strict_probe_reader', 'type': 'built_in', 'name_ar': 'Probe',
            'permission_ids': [Command.set(permission.ids)],
        })
        self.env['liwan.access.assignment'].create({
            'user_id': self.user.id, 'company_id': self.parent.id, 'role_id': role.id,
        })
        second = new_test_user(self.env, login='strict_probe_second_admin', groups='base.group_user',
                               company_id=self.parent.id, company_ids=[Command.set((self.parent | self.branch).ids)])
        self.env['liwan.access.assignment'].create({
            'user_id': second.id, 'company_id': self.parent.id, 'role_id': self.admin_role.id,
        })
        setup = self.service.with_user(second)
        setup._liwan_set_branch_strict('sensitive_probe', True)
        policy = setup._liwan_branch_policy()
        setup._liwan_update_branch_policy(policy['version'], 'inherited', [
            {'id': self.branch.id, 'inherit': True, 'role_ids': [self.admin_role.id, role.id]},
        ])
        return role

    def test_removing_strict_scope_refuses_restored_self_grant_without_writes(self):
        self.setup_sensitive_inheritance()
        strict = self.env['liwan.access.branch.strict'].search([('scope', '=', 'sensitive_probe')])
        self.assertEqual([(row.id, row.company_id.id, row.scope) for row in strict],
                         [(strict.id, self.parent.id, 'sensitive_probe')])
        before = (self.service._liwan_branch_policy_version(),
                  [(row.id, row.company_id.id, row.scope) for row in strict],
                  self.env['liwan.access.audit'].search_count([]))
        self.assertFalse(self.service._liwan_has_capability(self.user, 'strict_probe.items.read', company=self.branch))
        with self.assertRaises(LiwanAccessRule) as caught:
            self.service._liwan_set_branch_strict('sensitive_probe', False)
        self.assertEqual(caught.exception.code, 'self_grant_restricted')
        self.assertEqual(caught.exception.details['branch'], {'id': self.branch.id, 'name': self.branch.name})
        remaining = self.env['liwan.access.branch.strict'].search([('scope', '=', 'sensitive_probe')])
        self.assertEqual(before, (self.service._liwan_branch_policy_version(),
                                  [(row.id, row.company_id.id, row.scope) for row in remaining],
                                  self.env['liwan.access.audit'].search_count([])))

    def test_adding_strict_scope_is_allowed(self):
        self.assertEqual(self.service._liwan_set_branch_strict('sensitive_probe', True),
                         {'scope': 'sensitive_probe', 'enabled': True})

    def test_removing_strict_scope_is_allowed_by_root_policy(self):
        self.setup_sensitive_inheritance()
        setup = self.env['liwan.access.service']
        setup._liwan_set_self_grant_policy(setup._liwan_access_policy_version(), 'allowed')
        self.assertEqual(self.service._liwan_set_branch_strict('sensitive_probe', False),
                         {'scope': 'sensitive_probe', 'enabled': False})

    def test_removing_strict_scope_is_allowed_when_key_already_effective(self):
        role = self.setup_sensitive_inheritance()
        self.env['liwan.access.assignment'].create({
            'user_id': self.user.id, 'company_id': self.branch.id, 'role_id': role.id,
        })
        self.assertTrue(self.service._liwan_has_capability(self.user, 'strict_probe.items.read', company=self.branch))
        self.assertEqual(self.service._liwan_set_branch_strict('sensitive_probe', False),
                         {'scope': 'sensitive_probe', 'enabled': False})

    def sees_branch(self):
        return self.service._liwan_has_capability(self.user, KEY, company=self.branch)

    def test_off_by_default_so_inheritance_is_unchanged(self):
        self.assertTrue(self.sees_branch())
        self.assertEqual(self.service._liwan_branch_policy()['strict_scopes'], [])

    def test_on_keeps_the_scope_out_of_inheritance_and_off_restores_it(self):
        state = self.service._liwan_set_branch_strict(SCOPE, True)
        self.assertEqual(state, {'scope': SCOPE, 'enabled': True})
        self.assertFalse(self.sees_branch())
        self.assertEqual(self.service._liwan_branch_policy()['strict_scopes'], [SCOPE])
        self.assertTrue(self.service._liwan_has_capability(self.user, KEY), 'the parent keeps its own grant')
        self.assertTrue(self.service._liwan_has_capability(self.user, 'settings.company.read', company=self.branch),
                        'other scopes keep inheriting')
        self.service._liwan_set_branch_strict(SCOPE, False)
        self.assertTrue(self.sees_branch())

    def test_explicit_delegation_still_opens_the_branch(self):
        self.service._liwan_set_branch_strict(SCOPE, True)
        self.assertFalse(self.sees_branch())
        assignment = self.env['liwan.access.assignment'].create({
            'user_id': self.user.id, 'company_id': self.branch.id, 'role_id': self.admin_role.id})
        self.assertTrue(self.sees_branch())
        assignment.unlink()
        self.assertFalse(self.sees_branch())

    def test_the_switch_is_a_protected_operation_that_bumps_the_policy_version_and_audits(self):
        before = self.service._liwan_branch_policy_version()
        self.service._liwan_set_branch_strict(SCOPE, True)
        self.assertNotEqual(before, self.service._liwan_branch_policy_version())
        self.service._liwan_set_branch_strict(SCOPE, True)
        self.assertEqual(self.env['liwan.access.branch.strict'].search_count([('scope', '=', SCOPE)]), 1)
        with self.assertRaises(AccessError):
            self.env['liwan.access.branch.strict'].with_user(self.user).create({
                'company_id': self.parent.id, 'scope': SCOPE})
        self.assertTrue(self.env['liwan.access.audit'].search([('action', '=', 'branch.policy_changed')]))

    def test_unknown_scope_and_non_boolean_values_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, 'invalid'):
            self.service._liwan_set_branch_strict('missing', True)
        with self.assertRaisesRegex(ValidationError, 'invalid'):
            self.service._liwan_set_branch_strict(SCOPE, 'yes')
