# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import (
    PROBE_FEATURE,
    LiwanApiCase,
    register_probe_feature,
    set_probe_feature,
)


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

    def test_only_the_choice_of_a_decider_leaves_vendor_support_out(self):
        kept = self._user('dir_member', name='Dir member')
        support = self._user('dir_support', groups='liwan_core.group_vendor_support', name='Dir support')
        directory = self.env['liwan.directory']
        self.assertEqual(directory._liwan_search_people('Dir ', limit=10), kept + support)
        self.assertEqual(directory._liwan_search_people('Dir ', limit=10, deciders=True), kept)
        self.assertEqual(directory._liwan_people([kept.id, support.id]), kept + support)
        self.authenticate('api_emp', 'api_emp_pass_123')
        member, vendor = ({'id': user.id, 'name': user.name, 'user_id': user.id} for user in (kept, support))
        self.assertEqual(self.api('GET', '/api/v1/people?q=Dir%20').json(), [member, vendor])
        self.assertEqual(self.api('GET', '/api/v1/people?q=Dir%20&deciders=1').json(), [member])
        invalid = self.api('GET', '/api/v1/people?deciders=yes')
        self.assertEqual((invalid.status_code, invalid.json()['field']), (422, 'deciders'))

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
