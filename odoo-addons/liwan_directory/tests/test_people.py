# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import (
    PROBE_FEATURE,
    LiwanApiCase,
    register_probe_feature,
    set_probe_feature,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

PASSWORD = 'dir_admin_pass_123'


@tagged('post_install', '-at_install', 'liwan')
class TestPeopleDirectory(LiwanApiCase):
    """/api/v1/people without any application: the gate is a probe feature for one test."""

    def setUp(self):
        super().setUp()
        self.patch(type(self.env['liwan.directory']), '_liwan_directory_feature_keys', lambda model: (PROBE_FEATURE,))
        self.patch(type(self.env['liwan.directory']), '_liwan_directory_has_base_consumer', lambda model: False)
        register_probe_feature(self)
        set_probe_feature(self)

    def _user(self, login, groups='base.group_user', company=None, **values):
        company = company or self.env.company
        return new_test_user(
            self.env, login=login, name=values.pop('name', login), groups=groups,
            company_id=company.id, company_ids=[company.id], **values,
        )

    def test_the_directory_is_a_global_service(self):
        self.assertEqual(self.env['liwan.directory']._liwan_scope, 'global')

    def test_people_are_user_ids_even_when_an_employee_exists(self):
        if 'hr.employee' in self.env:
            self.env['hr.employee'].create({'name': 'Sara E', 'user_id': self.employee.id})
        self.authenticate('api_emp', 'api_emp_pass_123')
        items = self.api('GET', '/api/v1/people?q=sara').json()
        self.assertEqual(items, [{'id': self.employee.id, 'name': 'Sara', 'user_id': self.employee.id}])

    def test_bad_limit_is_422(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        response = self.api('GET', '/api/v1/people?limit=abc')
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()['field'], 'limit')

    def test_exact_user_lookup_finds_a_person_beyond_the_first_page_and_keeps_search(self):
        for index in range(51):
            self._user('dir_exact_%d' % index, name='Dir exact %02d' % index)
        target = self._user('dir_exact_last', name='Dir exact Z last')
        self.authenticate('api_emp', 'api_emp_pass_123')
        first_page = self.api('GET', '/api/v1/people?q=Dir%20exact&limit=50').json()
        self.assertEqual(len(first_page), 50)
        self.assertNotIn(target.id, [person['id'] for person in first_page])
        expected = [{'id': target.id, 'name': target.name, 'user_id': target.id}]
        self.assertEqual(self.api('GET', '/api/v1/people?user_id=%d' % target.id).json(), expected)
        self.assertEqual(self.api('GET', '/api/v1/people?user_id=%d&q=does-not-match' % target.id).json(), [])

    def test_bad_exact_user_id_is_422(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        for value in ('', '0', '-1', '1.5', 'abc', 'true', '%2B1', '%201', '2147483648', '9' * 5000):
            with self.subTest(user_id=value):
                response = self.api('GET', '/api/v1/people?user_id=%s' % value)
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json()['field'], 'user_id')

    def test_exact_user_lookup_silently_excludes_people_outside_the_search_population(self):
        inactive = self._user('dir_exact_inactive')
        inactive.active = False
        portal = self._user('dir_exact_portal', groups='base.group_portal')
        foreign = self._user('dir_exact_foreign', company=self.env['res.company'].create({'name': 'Dir exact company B'}))
        support = self._user('dir_exact_support', groups='liwan_core.group_vendor_support')
        self.authenticate('api_emp', 'api_emp_pass_123')
        for user_id in (inactive.id, portal.id, foreign.id, support.id, 2147483647):
            with self.subTest(user_id=user_id):
                response = self.api('GET', '/api/v1/people?user_id=%d' % user_id)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), [])

    def test_exact_user_lookup_keeps_the_callers_record_rules(self):
        target = self._user('dir_exact_hidden', name='Dir exact hidden')
        self.env['ir.rule'].create({
            'name': 'Directory exact hidden user',
            'model_id': self.env['ir.model']._get_id('res.users'),
            'domain_force': "[('id', '!=', %d)]" % target.id,
        })
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('GET', '/api/v1/people?user_id=%d' % target.id).json(), [])

    def test_exact_user_lookup_keeps_the_registered_feature_gate(self):
        set_probe_feature(self, enabled=False)
        self.authenticate('api_emp', 'api_emp_pass_123')
        response = self.api('GET', '/api/v1/people?user_id=%d' % self.employee.id)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'feature_not_included')

    def test_offset_skips_rows_and_a_bad_offset_is_422(self):
        for index in range(3):
            self._user('dir_page_%d' % index, name='Dir page %d' % index)
        self.authenticate('api_emp', 'api_emp_pass_123')
        everyone = self.api('GET', '/api/v1/people?q=Dir%20page&limit=50').json()
        self.assertEqual(len(everyone), 3)
        self.assertEqual(self.api('GET', '/api/v1/people?q=Dir%20page&limit=50&offset=2').json(), everyone[2:])
        self.assertEqual(self.api('GET', '/api/v1/people?q=Dir%20page&limit=2&offset=1').json(), everyone[1:])
        self.assertEqual(self.api('GET', '/api/v1/people?q=Dir%20page&offset=9').json(), [])
        response = self.api('GET', '/api/v1/people?offset=-1')
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()['field'], 'offset')

    def test_population_is_active_internal_users_of_the_current_company(self):
        kept = self._user('dir_kept', name='Dir kept')
        inactive = self._user('dir_inactive', name='Dir inactive')
        inactive.active = False
        portal = self._user('dir_portal', groups='base.group_portal', name='Dir portal')
        foreign = self._user('dir_foreign', company=self.env['res.company'].create({'name': 'Dir company B'}), name='Dir foreign')
        directory = self.env['liwan.directory']
        self.assertEqual(directory._liwan_people([kept.id, inactive.id, portal.id, foreign.id]), kept)
        self.assertEqual(directory._liwan_search_people('Dir ', limit=10), kept)
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(
            self.api('GET', '/api/v1/people?q=Dir%20').json(),
            [{'id': kept.id, 'name': 'Dir kept', 'user_id': kept.id}],
        )

    def test_no_search_offers_vendor_support_which_the_team_page_still_lists(self):
        kept = self._user('dir_member', name='Dir member')
        support = self._user('dir_support', groups='liwan_core.group_vendor_support', name='Dir support')
        tenant = self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        team = tenant._liwan_ensure_support_account('Dir team', 'dir_team@vendor.example')
        admin = self._user('dir_admin', groups='liwan_core.group_customer_admin', name='Dir admin', password=PASSWORD)
        self.assertEqual(self.env['liwan.directory']._liwan_search_people('Dir ', limit=10), admin + kept)
        offered = [{'id': user.id, 'name': user.name, 'user_id': user.id} for user in (admin, kept)]
        for login, password in (('api_emp', 'api_emp_pass_123'), ('dir_admin', PASSWORD)):
            with self.subTest(login=login):
                self.authenticate(login, password)
                self.assertEqual(self.api('GET', '/api/v1/people?q=Dir%20').json(), offered)
                self.assertEqual(self.api('GET', '/api/v1/people?q=Dir%20&limit=1&offset=1').json(), offered[1:])
        # The administrator, signed in last, sees both on the team administration page.
        listed = {item['id']: item['protected'] for item in self.api('GET', '/api/v1/admin/users?q=Dir%20').json()['items']}
        self.assertEqual(listed, {admin.id: False, kept.id: False, support.id: True, team.id: True})

    def test_an_id_a_record_already_holds_still_resolves_for_vendor_support(self):
        kept = self._user('dir_member', name='Dir member')
        support = self._user('dir_support', groups='liwan_core.group_vendor_support', name='Dir support')
        directory = self.env['liwan.directory'].with_user(self.employee)
        self.assertEqual(directory._liwan_people([kept.id, support.id]).ids, (kept + support).ids)

    def test_route_is_closed_without_a_registered_feature(self):
        self.patch(type(self.env['liwan.directory']), '_liwan_directory_feature_keys', lambda model: ())
        self.authenticate('api_emp', 'api_emp_pass_123')
        response = self.api('GET', '/api/v1/people')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'feature_not_included')
        self.assertEqual(response.json()['details'], {'reason': 'feature', 'feature': None})

    def test_route_follows_the_registered_feature(self):
        set_probe_feature(self, enabled=False)
        self.authenticate('api_emp', 'api_emp_pass_123')
        response = self.api('GET', '/api/v1/people')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['details'], {'reason': 'feature', 'feature': PROBE_FEATURE})

    def test_a_base_consumer_opens_the_route_without_the_feature(self):
        self.patch(type(self.env['liwan.directory']), '_liwan_directory_has_base_consumer', lambda model: True)
        set_probe_feature(self, enabled=False)
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('GET', '/api/v1/people').status_code, 200)

    def test_the_reported_key_does_not_follow_registration_order(self):
        second = 'zz_probe.enabled'
        register_probe_feature(self, second)
        # Write the new key first: every registered platform boolean must be present.
        set_probe_feature(self, second, enabled=False)
        set_probe_feature(self, enabled=False)
        self.authenticate('api_emp', 'api_emp_pass_123')
        directory = type(self.env['liwan.directory'])
        for order in ((PROBE_FEATURE, second), (second, PROBE_FEATURE)):
            self.patch(directory, '_liwan_directory_feature_keys', lambda model, order=order: order)
            response = self.api('GET', '/api/v1/people')
            self.assertEqual(response.status_code, 403, order)
            self.assertEqual(response.json()['details'], {'reason': 'feature', 'feature': second}, order)
