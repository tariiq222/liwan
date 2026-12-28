# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import HealthcareBranchFixture
from odoo.addons.liwan_api.tests.common import LiwanApiCase, set_probe_feature

SPECIALTIES = '/api/v1/healthcare/specialties'
GRADES = '/api/v1/healthcare/practitioner-grades'
MODELS = {SPECIALTIES: 'liwan.healthcare.specialty', GRADES: 'liwan.healthcare.practitioner.grade'}
MANAGER_ROLE = 'liwan_healthcare.role_healthcare_manager'


@tagged('post_install', '-at_install', 'liwan')
class TestHealthcarePractitionerLists(HealthcareBranchFixture, LiwanApiCase):
    """The specialties of one company and the grades of the tenant over HTTP."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        manager_role = cls.env.ref(MANAGER_ROLE)
        cls.manager = cls._member('hc_lists_manager', manager_role)
        cls.branch_manager = cls._member('hc_lists_branch', manager_role, granted_in=cls.branch)
        cls.reception = cls._member('hc_lists_reception', cls.env.ref('liwan_healthcare.role_healthcare_reception'))

    def setUp(self):
        super().setUp()
        set_probe_feature(self, key='healthcare.enabled')

    def _sign_in(self, user, company=None):
        """Open a session of USER that works in COMPANY, the parent by default."""
        user.company_id = company or self.parent
        self.authenticate(user.login, f'{user.login}_pw')

    def _create(self, path, **values):
        response = self.api('POST', path, json=values)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _listed(self, path, query=''):
        response = self.api('GET', path + query)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        return [item['name'] for item in body['items']], body['total']

    def _writes(self, path, record_id):
        """Every write of PATH, on the entry RECORD_ID where it names one."""
        return (
            ('POST', path, {'name': 'New'}),
            ('PATCH', f'{path}/{record_id}', {'name': 'Changed'}),
            ('POST', f'{path}/{record_id}/archive', {}),
            ('POST', f'{path}/{record_id}/unarchive', {}),
        )

    def _assert_refused(self, response, status, code, field=None):
        body = response.json()
        self.assertEqual((response.status_code, body.get('code'), body.get('field')), (status, code, field), response.text)

    def _assert_writes_refused(self, path, record_id, status, code):
        for method, url, payload in self._writes(path, record_id):
            with self.subTest(method=method, url=url):
                response = self.api(method, url, json=payload)
                self.assertEqual((response.status_code, response.json()['code']), (status, code), response.text)

    def _rows(self, path):
        records = self.env[MODELS[path]].with_context(active_test=False).search([])
        return [(record.name, record.sequence, record.active) for record in records]

    def test_the_list_envelope_pages_searches_and_filters_archived(self):
        self._sign_in(self.manager)
        for path in MODELS:
            with self.subTest(path=path):
                second = self._create(path, name='Beta', sequence=2)
                first = self._create(path, name='  Alpha  ', sequence=1)
                self.assertEqual(second, {'id': second['id'], 'name': 'Beta', 'sequence': 2, 'active': True})
                self.assertEqual(first['name'], 'Alpha')
                self.assertEqual(self.api('GET', path).json(), {'items': [first, second], 'total': 2})
                self.assertEqual(self._listed(path, '?limit=1&offset=1'), (['Beta'], 2))
                self.assertEqual(self._listed(path, '?q=lph'), (['Alpha'], 1))
                self.assertEqual(self.api('POST', f'{path}/{second["id"]}/archive', json={}).status_code, 200)
                self.assertEqual(self._listed(path), (['Alpha'], 1))
                self.assertEqual(self._listed(path, '?archived=false'), (['Alpha'], 1))
                self.assertEqual(self._listed(path, '?archived=true'), (['Beta'], 1))
                for query, field in (('?archived=yes', 'archived'), ('?limit=-1', 'limit'), ('?offset=x', 'offset')):
                    self._assert_refused(self.api('GET', path + query), 422, 'invalid', field)

    def test_update_then_archive_and_unarchive_round_trip(self):
        self._sign_in(self.manager)
        for path in MODELS:
            with self.subTest(path=path):
                created = self._create(path, name='Entry')
                self.assertEqual(created['sequence'], 10)
                url = f'{path}/{created["id"]}'
                changed = self.api('PATCH', url, json={'name': 'x' * 80, 'sequence': 9999}).json()
                self.assertEqual(changed, {**created, 'name': 'x' * 80, 'sequence': 9999})
                self.assertEqual(self.api('PATCH', url, json={'sequence': 0}).json(), {**changed, 'sequence': 0})
                archived = self.api('POST', f'{url}/archive', json={}).json()
                self.assertEqual(archived, {**changed, 'sequence': 0, 'active': False})
                restored = self.api('POST', f'{url}/unarchive', json={}).json()
                self.assertEqual(restored, {**archived, 'active': True})
                self.assertEqual(self.api('GET', path).json(), {'items': [restored], 'total': 1})

    def test_an_invalid_body_is_a_422_on_the_field_and_changes_nothing(self):
        self._sign_in(self.manager)
        invalid = [('name', value) for value in ('', '   ', 'x' * 81, None, 1)]
        invalid += [('sequence', value) for value in (-1, 10000, '1', 1.5, True, None)]
        invalid += [('active', False), ('company_id', self.parent.id), ('unknown', 1)]
        for path in MODELS:
            url = f'{path}/{self._create(path, name="Entry")["id"]}'
            for field, value in invalid:
                with self.subTest(path=path, field=field, value=value):
                    for method, target in (('POST', path), ('PATCH', url)):
                        payload = {'name': 'Changed', field: value}
                        self._assert_refused(self.api(method, target, json=payload), 422, 'invalid', field)
            self._assert_refused(self.api('POST', path, json={'sequence': 1}), 422, 'invalid', 'name')
            self.assertEqual(self._rows(path), [('Entry', 10, True)])

    def test_reception_reads_and_cannot_write(self):
        self._sign_in(self.manager)
        entries = {path: self._create(path, name='Entry') for path in MODELS}
        self._sign_in(self.reception)
        for path, entry in entries.items():
            with self.subTest(path=path):
                self.assertEqual(self.api('GET', path).json(), {'items': [entry], 'total': 1})
                self._assert_writes_refused(path, entry['id'], 403, 'forbidden')
                self.assertEqual(self._rows(path), [('Entry', 10, True)])

    def test_the_system_administrator_neither_reads_nor_writes(self):
        self._sign_in(self.manager)
        entries = {path: self._create(path, name='Entry') for path in MODELS}
        self._sign_in(self.admin)
        for path, entry in entries.items():
            with self.subTest(path=path):
                self._assert_refused(self.api('GET', path), 403, 'forbidden')
                self._assert_writes_refused(path, entry['id'], 403, 'forbidden')
                self.assertEqual(self._rows(path), [('Entry', 10, True)])

    def test_a_closed_feature_refuses_the_application_manager(self):
        self._sign_in(self.manager)
        entries = {path: self._create(path, name='Entry') for path in MODELS}
        set_probe_feature(self, key='healthcare.enabled', enabled=False)
        for path, entry in entries.items():
            with self.subTest(path=path):
                self._assert_refused(self.api('GET', path), 403, 'feature_not_included')
                self._assert_writes_refused(path, entry['id'], 403, 'feature_not_included')
                self.assertEqual(self._rows(path), [('Entry', 10, True)])

    def test_a_branch_session_reads_the_grades_and_cannot_write_them(self):
        self._sign_in(self.manager)
        grade = self._create(GRADES, name='Consultant')
        both = self._member('hc_lists_both', self.env.ref(MANAGER_ROLE))
        self.env['liwan.access.assignment'].create({
            'user_id': both.id, 'company_id': self.branch.id, 'role_id': self.env.ref(MANAGER_ROLE).id,
        })
        for user in (self.branch_manager, both):
            with self.subTest(user.login):
                self._sign_in(user, self.branch)
                self.assertEqual(self.api('GET', GRADES).json(), {'items': [grade], 'total': 1})
                self._assert_writes_refused(GRADES, grade['id'], 403, 'forbidden')
        self.assertEqual(self._rows(GRADES), [('Consultant', 10, True)])

    def test_a_specialty_of_another_company_is_not_found(self):
        self._sign_in(self.branch_manager, self.branch)
        foreign = self._create(SPECIALTIES, name='Elsewhere')
        self.assertEqual(self._listed(SPECIALTIES), (['Elsewhere'], 1))
        self._sign_in(self.manager)
        self.assertEqual(self._listed(SPECIALTIES), ([], 0))
        for record_id in (foreign['id'], 999999999):
            for method, url, payload in self._writes(SPECIALTIES, record_id)[1:]:
                with self.subTest(method=method, url=url):
                    self._assert_refused(self.api(method, url, json=payload), 404, 'not_found')
        self.assertEqual(self._rows(SPECIALTIES), [('Elsewhere', 10, True)])

    def test_a_branch_only_manager_reaches_nothing_of_the_parent(self):
        self._sign_in(self.manager)
        entries = {path: self._create(path, name='Entry') for path in MODELS}
        self._sign_in(self.branch_manager)
        for path, entry in entries.items():
            with self.subTest(path=path):
                self._assert_refused(self.api('GET', path), 403, 'forbidden')
                self._assert_writes_refused(path, entry['id'], 403, 'forbidden')
                self.assertEqual(self._rows(path), [('Entry', 10, True)])
