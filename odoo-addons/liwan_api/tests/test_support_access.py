# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

PATH = '/api/v1/admin/support-access'
PASSWORD = 'support_access_pass_123'
FIELD = 'liwan_support_approval_settings'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportAccess(LiwanApiCase):
    """The customer's switch that lets the vendor support account change approval settings."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        cls.tenant_profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({'support_access_enabled': True})
        cls.system_role = cls.env.ref('liwan_core.role_system_admin')
        cls.admin = cls._administrator('support_access_admin', cls.company)
        cls.support = new_test_user(
            cls.env, login='support_access_vendor', password=PASSWORD, groups='liwan_core.group_vendor_support',
        )

    @classmethod
    def _administrator(cls, login, company):
        user = new_test_user(
            cls.env, login=login, password=PASSWORD, groups='base.group_user',
            company_id=company.id, company_ids=[Command.set(company.ids)],
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(
            user, [{'role_id': cls.system_role.id, 'company_id': company.id}],
        )
        return user

    def _sign_in(self, user):
        self.authenticate(user.login, PASSWORD)

    def _state(self):
        response = self.api('GET', PATH)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _switch(self, value, version=None):
        return self.api('PATCH', PATH, {
            'support_access_enabled': True, 'approval_settings': value, 'expected_version': version or self._state()['version'],
        })

    def _stored(self):
        self.env.invalidate_all()
        return self.company[FIELD]

    def test_the_administrator_turns_the_switch_on_and_off_with_an_audit_row(self):
        self._sign_in(self.admin)
        state = self._state()
        self.assertEqual(set(state), {'support_access_enabled', 'approval_settings', 'version'})
        self.assertIs(state['approval_settings'], False)
        for value in (True, False):
            with self.subTest(value=value):
                response = self._switch(value)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), self._state())
                self.assertIs(response.json()['approval_settings'], value)
                self.assertIs(self._stored(), value)
                entry = self.env['liwan.access.audit'].search([('action', '=', 'access.policy_changed')], limit=1)
                self.assertEqual((entry.actor_id, entry.company_id), (self.admin, self.company))
                self.assertEqual(entry.before, {'support_approval_settings': not value})
                self.assertEqual(entry.after, {'support_approval_settings': value})

    def test_the_value_already_set_writes_nothing(self):
        self._sign_in(self.admin)
        state = self._state()
        response = self._switch(False)
        self.assertEqual((response.status_code, response.json()), (200, state))
        self.assertFalse(self.env['liwan.access.audit'].search([('action', '=', 'access.policy_changed')]))

    def test_support_never_changes_the_switch_even_while_it_is_on(self):
        self._sign_in(self.support)
        for current in (False, True):
            self.company[FIELD] = current
            self.env.flush_all()
            self.assertIs(self._state()['approval_settings'], current)
            response = self._switch(not current)
            self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)
            company = self.company.with_user(self.support)
            for label, call in (
                ('orm', lambda: company.write({FIELD: not current})),
                ('sudo', lambda: company.sudo().write({FIELD: not current})),
                ('create', lambda: company.create({'name': 'Carries the switch', FIELD: True})),
                ('create under sudo', lambda: company.sudo().create({
                    'name': 'Branch with the switch', 'parent_id': self.company.id, FIELD: True,
                })),
            ):
                with self.subTest(path=label, current=current), self.assertRaises(AccessError) as caught:
                    call()
                if label != 'orm':  # the guard of res.company answers an unmarked write before the fence
                    self.assertIsInstance(caught.exception, LiwanAccessRule)
            self.assertIs(self._stored(), current)

    def test_a_branch_administrator_does_not_change_it(self):
        branch = self.env['res.company'].create({'name': 'Support access branch', 'parent_id': self.company.id})
        self._sign_in(self._administrator('support_access_branch', branch))
        self.assertIs(self._state()['approval_settings'], False)
        response = self._switch(True)
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)
        self.assertIs(self._stored(), False)
        self.assertIs(branch[FIELD], False)

    def test_an_ordinary_user_neither_reads_nor_changes_it(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('GET', PATH).status_code, 403)
        self.assertEqual(self._switch(True, version='x').status_code, 403)

    def test_a_stale_version_is_a_conflict(self):
        self._sign_in(self.admin)
        version = self._state()['version']
        # One version covers the whole access policy of the root, the self-grant setting included.
        self.api('PATCH', '/api/v1/admin/access/policy', {'self_grant': 'allowed', 'expected_version': self.api('GET', '/api/v1/admin/access/policy').json()['version']})
        response = self._switch(True, version=version)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'conflict'), response.text)
        self.assertEqual(response.json()['details']['current_version'], self._state()['version'])
        self.assertIs(self._stored(), False)

    def test_a_malformed_body_is_invalid(self):
        self._sign_in(self.admin)
        version = self._state()['version']
        for body in (
            {'support_access_enabled': False, 'approval_settings': 'yes', 'expected_version': version},
            {'support_access_enabled': True, 'approval_settings': 1, 'expected_version': version},
            {'support_access_enabled': True, 'approval_settings': None, 'expected_version': version},
            {'support_access_enabled': True, 'approval_settings': True},
            {'expected_version': version},
            {'support_access_enabled': True, 'approval_settings': True, 'expected_version': version, 'extra': 1},
        ):
            with self.subTest(body=body):
                response = self.api('PATCH', PATH, body)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
        self.assertIs(self._stored(), False)

        self.tenant_profile.invalidate_recordset()
        self.assertIs(self.tenant_profile.support_access_enabled, True)

    def test_me_says_who_may_change_approval_settings(self):
        for allowed in (False, True):
            self.company[FIELD] = allowed
            self.env.flush_all()
            for user, expected in ((self.admin, True), (self.support, allowed)):
                with self.subTest(user=user.login, allowed=allowed):
                    self._sign_in(user)
                    self.assertIs(self.api('GET', '/api/v1/me').json()['can_change_approval_settings'], expected)

    def _classify_workspace(self, mode, source, demo=False):
        # Fixture-only classification: the ORM refuses to change it, as it must in production.
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, is_demo=%s, valid_until=NULL, '
            'commercial_valid_until=NULL WHERE id=%s', [mode, source, demo, self.tenant_profile.id],
        )
        self.tenant_profile.invalidate_recordset()

    def test_the_switch_works_the_same_in_every_mode(self):
        """Both ordinary hosting modes retain the same administrator and vendor-support authority."""
        for mode, source, demo in (
            ('saas', 'control_plane', False), ('non_saas', 'local_policy', False),
        ):
            with self.subTest(mode=mode, demo=demo):
                self._classify_workspace(mode, source, demo)
                self._sign_in(self.admin)
                for value in (True, False):
                    response = self._switch(value)
                    self.assertEqual((response.status_code, response.json()['approval_settings']), (200, value))
                self._sign_in(self.support)
                self.assertIs(self._state()['approval_settings'], False)
                self.assertEqual(self._switch(True).status_code, 403)

    def test_demo_refuses_support_authorization_changes_without_mutating_authority(self):
        self._classify_workspace('saas', 'control_plane')
        self.tenant_profile.with_context(**{OPERATOR_CONTEXT: True}).write({
            'is_demo': True, 'support_access_enabled': False,
        })
        before = (self._stored(), self.tenant_profile.support_access_enabled, self.tenant_profile.policy_revision)
        assignments = self.env['liwan.access.assignment'].search([('user_id', 'in', (self.admin | self.support).ids)]).ids
        self._sign_in(self.admin)
        audits = self.env['liwan.access.audit'].search_count([])
        self.assertEqual(self.api('GET', PATH).status_code, 403)
        for enabled in (True, False):
            response = self.api('PATCH', PATH, {
                'support_access_enabled': True, 'approval_settings': enabled, 'expected_version': 'unused',
            })
            self.assertEqual((response.status_code, response.json()['code']), (403, 'demo_operation_disabled'))
        for actor in (self.admin, self.support):
            with self.assertRaises(LiwanAccessRule), self.cr.savepoint():
                self.env['liwan.access.service'].with_user(actor).sudo()._liwan_set_support_access('unused', True, True)
        self.assertEqual((self._stored(), self.tenant_profile.support_access_enabled, self.tenant_profile.policy_revision), before)
        self.assertEqual(self.env['liwan.access.assignment'].search([('user_id', 'in', (self.admin | self.support).ids)]).ids, assignments)
        self.assertEqual(self.env['liwan.access.audit'].search_count([]), audits)

    def test_general_access_switch_is_tenant_wide_and_separate_from_approval_settings(self):
        self._sign_in(self.admin)
        before = self._state()
        self.assertIs(before['support_access_enabled'], True)
        for enabled in (False, True):
            response = self.api('PATCH', PATH, {
                'support_access_enabled': enabled, 'approval_settings': False,
                'expected_version': self._state()['version'],
            })
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIs(response.json()['support_access_enabled'], enabled)
            self.assertIs(response.json()['approval_settings'], False)
            self.tenant_profile.invalidate_recordset()
            self.assertIs(self.tenant_profile.support_access_enabled, enabled)
            entry = self.env['liwan.access.audit'].search([
                ('action', '=', 'access.policy_changed'),
            ], order='id desc', limit=1)
            self.assertEqual(entry.actor_id, self.admin)
            self.assertEqual(entry.before, {'support_access_enabled': not enabled})
            self.assertEqual(entry.after, {'support_access_enabled': enabled})

    def test_general_switch_rejects_an_operator_revision_that_changed_after_read(self):
        self._sign_in(self.admin)
        version = self._state()['version']
        self.tenant_profile.with_context(**{OPERATOR_CONTEXT: True}).write({'support_access_enabled': False})
        response = self.api('PATCH', PATH, {
            'support_access_enabled': True, 'approval_settings': True, 'expected_version': version,
        })
        self.assertEqual((response.status_code, response.json()['code']), (409, 'conflict'), response.text)
        state = self._state()
        self.assertEqual(response.json()['details']['current_version'], state['version'])
        self.assertIs(state['support_access_enabled'], False)
        self.assertIs(state['approval_settings'], False)

    def test_support_cannot_enable_its_general_access_even_with_carried_capabilities(self):
        service = self.env['liwan.access.service'].with_user(self.support)
        with self.assertRaises(AccessError):
            service.sudo()._liwan_set_support_access(self._version(), True, False)
        self._sign_in(self.support)
        response = self.api('PATCH', PATH, {
            'support_access_enabled': False, 'approval_settings': False, 'expected_version': self._state()['version'],
        })
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)

    def _version(self):
        return self.env['liwan.access.service']._liwan_support_access()['version']

    def test_general_switch_requires_a_boolean_and_both_fields_before_writing(self):
        self._sign_in(self.admin)
        for value in ('yes', 1, None):
            response = self.api('PATCH', PATH, {
                'support_access_enabled': value, 'approval_settings': True, 'expected_version': self._state()['version'],
            })
            self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
        self.assertIs(self._state()['approval_settings'], False)

    def test_disabling_support_blocks_each_surface_of_an_existing_session(self):
        for method, path, body in (
            ('GET', '/api/v1/admin/users', None),
            ('PATCH', '/api/v1/me/appearance', {'mode': 'dark'}),
            ('GET', '/api/v1/admin/tenant-export/1/download', None),
        ):
            with self.subTest(surface=path):
                profile = self.tenant_profile.with_context(**{OPERATOR_CONTEXT: True})
                profile.write({'support_access_enabled': True})
                self._sign_in(self.support)
                self.assertEqual(self.api('GET', '/api/v1/me').status_code, 200)
                profile.write({'support_access_enabled': False})
                response = self.api(method, path, body)
                self.assertEqual((response.status_code, response.json()['code']), (403, 'tenant_suspended'), response.text)
                # The rejected request also logs the old session out.
                self.assertEqual(self.api('GET', '/api/v1/me').status_code, 401)
