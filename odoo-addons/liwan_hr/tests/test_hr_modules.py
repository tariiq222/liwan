# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""HR is a base plus modules: each module's routes follow its own key, and the base answers whatever modules are held."""
from datetime import date

from odoo.tests import new_test_user, tagged

from .common import set_hr_feature
from .payroll_common import PayrollCase
from odoo.addons.liwan_api.tests.common import route_owner_module

HR = '/api/v1/hr'
ROOT = 'hr.enabled'
# One read and one write route of each module.
MODULE_ROUTES = {
    'hr.payroll': (f'{HR}/payroll/runs', ('PATCH', f'{HR}/payroll/settings')),
    'hr.shifts': (f'{HR}/shifts/schedules', ('PATCH', f'{HR}/shifts/settings')),
    'hr.warnings': (f'{HR}/warning-types', ('PATCH', f'{HR}/warnings/settings')),
    'hr.expenses': (f'{HR}/expenses/categories', ('PATCH', f'{HR}/expenses/settings')),
    'hr.assets': (f'{HR}/assets/categories', ('POST', f'{HR}/assets/categories')),
    'hr.recruitment': (f'{HR}/recruitment/jobs', ('POST', f'{HR}/recruitment/jobs')),
    'hr.onboarding': (f'{HR}/onboarding/plans', ('POST', f'{HR}/onboarding/plans')),
    'hr.offboarding': (f'{HR}/offboarding/plans', ('POST', f'{HR}/offboarding/plans')),
    'hr.insurance': (f'{HR}/insurance/providers', ('POST', f'{HR}/insurance/providers')),
}
# Path prefix of each module's routes, the longer prefix first; every other route of the addon is the base.
MODULE_PREFIXES = (
    (f'{HR}/expenses', 'hr.expenses'),
    (f'{HR}/payroll', 'hr.payroll'),
    (f'{HR}/shifts', 'hr.shifts'),
    (f'{HR}/warning', 'hr.warnings'),
    (f'{HR}/assets', 'hr.assets'),
    (f'{HR}/recruitment', 'hr.recruitment'),
    (f'{HR}/self/onboarding-steps', 'hr.onboarding'),
    (f'{HR}/onboarding', 'hr.onboarding'),
    (f'{HR}/offboarding', 'hr.offboarding'),
    (f'{HR}/insurance', 'hr.insurance'),
)
BASE_READS = (
    f'{HR}/employees', f'{HR}/departments', f'{HR}/countries', f'{HR}/expiring', f'{HR}/saudization', f'{HR}/branch-strictness',
)
LEAVE_READS = (
    f'{HR}/leave/types', f'{HR}/leave/balances', f'{HR}/leave/requests', f'{HR}/leave/allocations', f'{HR}/leave/settings',
    f'{HR}/leave/approval-process',
)
LEAVE_WRITES = (
    ('POST', f'{HR}/leave/requests'), ('POST', f'{HR}/leave/requests/1/approve'), ('POST', f'{HR}/leave/requests/1/cancel'),
    ('POST', f'{HR}/leave/allocations'), ('PATCH', f'{HR}/leave/settings'), ('POST', f'{HR}/leave/approval-process/default'),
)


def declared_features(endpoint):
    """The feature keys a route declares, under whatever decorators wrap it."""
    while endpoint is not None:
        keys = getattr(endpoint, '_liwan_feature_keys', None)
        if keys:
            return keys
        endpoint = getattr(endpoint, '__wrapped__', None)
    return ()


@tagged('post_install', '-at_install', 'liwan')
class TestHrModules(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.registry_model = cls.env['liwan.feature.registry']
        cls.officer = cls.payroll_user(cls, 'mod_officer', [])
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.officer, [{
            'role_id': cls.env.ref('liwan_hr.role_hr_manager').id, 'company_id': cls.env.company.id,
        }])
        cls.make_employee(cls, 'Module Officer', user=cls.officer)
        cls.payroll_reader = cls.payroll_user(cls, 'mod_payroll', ['hr.payroll.read', 'hr.employees.read'])
        cls.payroll_configurer = cls.payroll_user(cls, 'mod_payroll_config', [
            'hr.payroll.read', 'hr.payroll.config', 'hr.employees.read',
        ])
        cls.colleague = cls.make_employee(cls, 'Module Colleague', start=date(2023, 12, 1))
        cls.set_compensation(cls, cls.colleague, 8000, 2000)

    def setUp(self):
        super().setUp()
        for key in MODULE_ROUTES:
            set_hr_feature(self, key)

    def _login(self, user):
        self.authenticate(user.login, f'{user.login}_pass_123')

    def _assert_locked(self, method, path):
        response = self.api(method, path, json=None if method == 'GET' else {})
        self.assertEqual((response.status_code, response.json()['code']), (403, 'feature_not_included'), f'{method} {path}')

    def _assert_reads(self, path):
        response = self.api('GET', path)
        self.assertEqual(response.status_code, 200, f'{path}: {response.text[:200]}')
        return response.json()

    # --- the registry -------------------------------------------------------------------------------------

    def test_the_modules_and_their_presets_load(self):
        modules = self.registry_model._liwan_feature_children(ROOT)
        self.assertEqual(set(modules), set(MODULE_ROUTES))
        for key in modules:
            self.assertEqual(self.registry_model._liwan_feature_requires(key), (), key)
        presets = {preset['id']: set(preset['features']) for preset in self.registry_model._liwan_feature_presets(ROOT)}
        self.assertEqual(list(presets), ['small', 'medium', 'large'])
        self.assertEqual(presets['small'], {'hr.payroll'})
        self.assertEqual(presets['medium'], {'hr.payroll', 'hr.shifts', 'hr.warnings', 'hr.expenses', 'hr.assets'})
        self.assertEqual(presets['large'], set(modules))
        for preset, features in presets.items():
            for key in features:
                self.assertLessEqual(set(self.registry_model._liwan_feature_requires(key)), features, f'{preset} {key}')

    def test_every_route_declares_the_key_of_its_own_module(self):
        checked = set()
        for rule in self.env['ir.http'].routing_map().iter_rules():
            if not route_owner_module(rule).startswith('odoo.addons.liwan_hr.'):
                continue
            keys = set(declared_features(rule.endpoint))
            module = next((module for prefix, module in MODULE_PREFIXES if rule.rule.startswith(prefix)), None)
            if module is None:
                self.assertEqual(keys, {ROOT}, rule.rule)
                continue
            checked.add(module)
            self.assertEqual(keys, {ROOT, module}, rule.rule)
        self.assertEqual(checked, set(MODULE_ROUTES))

    # --- the lock of each module --------------------------------------------------------------------------

    def test_a_module_that_is_off_closes_its_routes_and_leaves_the_base(self):
        self._login(self.officer)
        for key, (read, (method, write)) in MODULE_ROUTES.items():
            set_hr_feature(self, key, False)
            with self.subTest(module=key):
                self._assert_locked('GET', read)
                self._assert_locked(method, write)
                self._assert_reads(f'{HR}/employees')
            set_hr_feature(self, key)

    def test_every_module_works_alone(self):
        for key, (read, (method, write)) in MODULE_ROUTES.items():
            for other in MODULE_ROUTES:
                set_hr_feature(self, other, False)
            set_hr_feature(self, key)
            self._login(self.officer)
            with self.subTest(module=key):
                entitlement = self.env['liwan.entitlement.service']
                self.assertTrue(entitlement._liwan_feature_write(key), key)
                self.assertEqual(
                    {other for other in MODULE_ROUTES if entitlement._liwan_feature_read(other)}, {key},
                )
                payload = {}
                if key == 'hr.payroll':
                    # HR management never grants sensitive payroll access, even when payroll is the only module.
                    for denied_method, path in (('GET', read), (method, write)):
                        refused = self.api(denied_method, path, json=None if denied_method == 'GET' else {})
                        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'), refused.text)
                    self._login(self.payroll_configurer)
                    settings = self._assert_reads(write)
                    payload = {'day_divisor': 29, 'revision': settings['revision']}
                self._assert_reads(read)
                response = self.api(method, write, json=payload)
                if key == 'hr.payroll':
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()['day_divisor'], 29)
                    self._login(self.officer)
                else:
                    self.assertIn(response.status_code, (200, 201, 204, 422), f'{method} {write}: {response.text[:200]}')
                self._assert_reads(f'{HR}/leave/types')

    def test_the_base_works_with_every_module_off(self):
        for key in MODULE_ROUTES:
            set_hr_feature(self, key, False)
        self._login(self.officer)
        for path in (*BASE_READS, *LEAVE_READS):
            with self.subTest(path=path):
                self._assert_reads(path)
        policy = self._assert_reads(f'{HR}/leave/settings')
        saved = self.api('PATCH', f'{HR}/leave/settings', json={
            'cancellation_policy': 'direct_employee', 'revision': policy['revision'],
        })
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()['cancellation_policy'], 'direct_employee')
        created = self.api('POST', f'{HR}/employees', json={'name': 'Base Only'})
        self.assertEqual(created.status_code, 201, created.text)
        self._assert_reads(f"{HR}/employees/{created.json()['id']}")
        employee_id = created.json()['id']
        archive_path = f'{HR}/employees/{employee_id}/archive'
        refused = self.api('POST', archive_path, json={})
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'departure_missing'), refused.text)
        self.assertTrue(self._assert_reads(f'{HR}/employees/{employee_id}')['active'])
        reasons = self._assert_reads(f'{HR}/departure-reasons')
        departure = self.api('POST', f'{HR}/employees/{employee_id}/departure', json={
            'departure_date': date.today().isoformat(), 'departure_reason_id': reasons['items'][0]['id'],
        })
        self.assertEqual(departure.status_code, 201, departure.text)
        self.assertTrue(departure.json()['active'])
        archived = self.api('POST', archive_path, json={})
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertFalse(archived.json()['active'])

    def test_employee_documents_and_accounts_work_with_every_module_off(self):
        for key in MODULE_ROUTES:
            set_hr_feature(self, key, False)
        self._login(self.officer)
        for path in ('/api/v1/documents/employee/me', f'/api/v1/document-contexts/employee/{self.colleague.id}'):
            with self.subTest(path=path):
                self._assert_reads(path)
        admin = new_test_user(
            self.env, login='mod_access', password='mod_access_pass_123',
            groups='liwan_core.group_access_admin,liwan_core.group_employee',
        )
        self._login(admin)
        self._assert_reads('/api/v1/admin/employee-accounts/candidates')

    # --- retained reads -----------------------------------------------------------------------------------

    def test_retained_hr_keeps_base_leave_read_and_never_written(self):
        set_hr_feature(self, ROOT, False, retained=True)
        self._login(self.officer)
        for path in LEAVE_READS:
            with self.subTest(path=path):
                self._assert_reads(path)
        for method, path in LEAVE_WRITES:
            with self.subTest(route=f'{method} {path}'):
                self._assert_locked(method, path)

    def test_every_other_retained_module_is_read_and_never_written(self):
        for key, (read, (method, write)) in MODULE_ROUTES.items():
            if key == 'hr.payroll':
                continue
            for module in MODULE_ROUTES:
                set_hr_feature(self, module)
            self._login(self.officer)
            with self.subTest(module=key):
                # With the module on, the same write gets past the capability check, so the 403 below is the lock.
                opened = self.api(method, write, json={})
                self.assertIn(opened.status_code, (200, 201, 204, 422), f'{method} {write}: {opened.text[:200]}')
                set_hr_feature(self, key, False, retained=True)
                self._assert_reads(read)
                self._assert_locked(method, write)

    def test_retained_payroll_is_read_with_every_other_module_off(self):
        paths = (
            f'{HR}/payroll/settings', f'{HR}/payroll/runs', f'{HR}/payroll/structures', f'{HR}/payroll/eos-cases',
            f'{HR}/payroll/eos/{self.colleague.id}/estimate?date=2026-11-30&case=resignation',
        )
        self._login(self.payroll_reader)
        before = [self._assert_reads(path) for path in paths]
        set_hr_feature(self, 'hr.payroll', False, retained=True)
        for key in MODULE_ROUTES:
            if key != 'hr.payroll':
                set_hr_feature(self, key, False)
        self._login(self.officer)
        self._assert_reads(f'{HR}/leave/types')
        self._login(self.payroll_reader)
        self.assertEqual([self._assert_reads(path) for path in paths], before)
        self._assert_locked('PATCH', f'{HR}/payroll/settings')
