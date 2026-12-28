# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user, tagged

from .common import (
    ROLES,
    STRICTNESS_DEFAULTS,
    STRICTNESS_PATHS,
    HealthcareBranchFixture,
)
from odoo.addons.liwan_api.tests.common import LiwanApiCase, set_probe_feature

MANAGER_ROLE = 'liwan_healthcare.role_healthcare_manager'


@tagged('post_install', '-at_install', 'liwan')
class TestHealthcareBranchStrictnessRoutes(HealthcareBranchFixture, LiwanApiCase):
    """«Stricter than the general policy» over HTTP, one switch for the application and one for its clinical content."""

    def setUp(self):
        super().setUp()
        set_probe_feature(self, key='healthcare.enabled')

    def _sign_in(self, user):
        self.authenticate(user.login, f'{user.login}_pw')

    def _states(self):
        return {scope: self.service._liwan_branch_strict_state(scope)['enabled'] for scope in STRICTNESS_PATHS.values()}

    def _assert_all_refused(self):
        for path in STRICTNESS_PATHS:
            for method, payload in (('GET', None), ('PATCH', {'enabled': True}), ('PATCH', {'enabled': False})):
                response = self.api(method, path, json=payload)
                self.assertEqual((response.status_code, response.json().get('code')), (403, 'forbidden'), f'{method} {path}')
                self.assertNotIn('enabled', response.json())

    def test_a_company_that_never_chose_reads_the_defaults(self):
        self._sign_in(self.manager)
        for path, scope in STRICTNESS_PATHS.items():
            with self.subTest(scope):
                response = self.api('GET', path)
                self.assertEqual((response.status_code, response.json()),
                                 (200, {'scope': scope, 'enabled': STRICTNESS_DEFAULTS[scope]}))
        self.assertFalse(self.env['liwan.access.branch.strict'].search([('scope', 'in', list(STRICTNESS_DEFAULTS))]))

    def test_the_manager_reads_and_switches_each_scope_alone(self):
        self._sign_in(self.manager)
        for path, scope in STRICTNESS_PATHS.items():
            with self.subTest(scope):
                for enabled in (True, False, STRICTNESS_DEFAULTS[scope]):
                    expected = {'scope': scope, 'enabled': enabled}
                    response = self.api('PATCH', path, json={'enabled': enabled})
                    self.assertEqual((response.status_code, response.json()), (200, expected))
                    response = self.api('GET', path)
                    self.assertEqual((response.status_code, response.json()), (200, expected))
                    self.assertEqual(self._states(), {**STRICTNESS_DEFAULTS, scope: enabled})

    def test_nobody_without_the_settings_capability_reads_or_switches(self):
        users = {key: self._member(f'{key}_route', self.env.ref(f'liwan_healthcare.role_{key}'))
                 for key in ROLES if key != 'healthcare_manager'}
        self.assertEqual(len(users), 5)
        users['system admin'] = self.admin
        users['employee role'] = self._member('hc_route_employee', self.env.ref('liwan_core.role_employee'))
        users['vendor support'] = new_test_user(
            self.env, login='hc_route_support', password='hc_route_support_pw', groups='liwan_core.group_vendor_support',
        )
        for label, user in users.items():
            with self.subTest(label):
                self._sign_in(user)
                self._assert_all_refused()
        self.assertEqual(self._states(), STRICTNESS_DEFAULTS)

    def test_a_branch_only_manager_reaches_neither_switch_of_the_parent(self):
        self._sign_in(self.manager)
        for path in STRICTNESS_PATHS:
            self.assertEqual(self.api('PATCH', path, json={'enabled': True}).status_code, 200, path)
        switched_on = dict.fromkeys(STRICTNESS_PATHS.values(), True)
        self.assertEqual(self._states(), switched_on)
        version = self.service._liwan_branch_policy_version()
        self._sign_in(self._member('hc_branch_manager', self.env.ref(MANAGER_ROLE), granted_in=self.branch))
        self._assert_all_refused()
        self.assertEqual(self._states(), switched_on)
        self.assertEqual(self.service._liwan_branch_policy_version(), version)

    def test_an_invalid_payload_is_a_422_and_changes_nothing(self):
        self._sign_in(self.manager)
        for path in STRICTNESS_PATHS:
            for payload in ({}, {'enabled': 'yes'}, {'enabled': 1}, {'enabled': None}, {'enabled': True, 'scope': 'hr'}):
                with self.subTest(path=path, payload=payload):
                    response = self.api('PATCH', path, json=payload)
                    self.assertEqual((response.status_code, response.json().get('code')), (422, 'invalid'), response.text)
        self.assertEqual(self._states(), STRICTNESS_DEFAULTS)

    def test_switching_off_never_gives_the_caller_a_capability_in_the_branch(self):
        """The clinician would inherit both roles in the branch again, so the self-grant policy refuses, as for HR."""
        expected = {
            'healthcare': (['healthcare_manager', 'healthcare_prescriber'], [
                'healthcare.audit.read', 'healthcare.encounters.manage', 'healthcare.patients.read', 'healthcare.settings.manage',
            ]),
            'healthcare_records': (['healthcare_prescriber'], [
                'healthcare.prescriptions.sign', 'healthcare.records.break_glass', 'healthcare.records.confidential',
                'healthcare.records.read', 'healthcare.records.write',
            ]),
        }
        self._sign_in(self.clinician)
        for path, scope in STRICTNESS_PATHS.items():
            with self.subTest(scope):
                self.assertEqual(self.api('PATCH', path, json={'enabled': True}).json(), {'scope': scope, 'enabled': True})
                response = self.api('PATCH', path, json={'enabled': False})
                body = response.json()
                self.assertEqual(
                    (response.status_code, body['code'], body['field']), (403, 'self_grant_restricted', 'assignments'),
                )
                roles, permissions = expected[scope]
                self.assertEqual(body['details'], {
                    'roles': roles, 'permissions': permissions, 'branch': {'id': self.branch.id, 'name': self.branch.name},
                })
                self.assertEqual(self.api('GET', path).json(), {'scope': scope, 'enabled': True})
