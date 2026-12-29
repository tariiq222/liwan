# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from freezegun import freeze_time

from odoo import fields
from odoo.tests import new_test_user, tagged

from .common import HealthcareRouteCase
from odoo.addons.liwan_api.tests.common import set_probe_feature

PRACTITIONERS = '/api/v1/healthcare/practitioners'
MODEL = 'liwan.healthcare.practitioner'
FEATURE = 'healthcare.enabled'
MISSING_ID = 999999999


@tagged('post_install', '-at_install', 'liwan')
class TestHealthcarePractitioners(HealthcareRouteCase):
    """The practitioners of one company over HTTP."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.account = cls._account('hc_pr_account', 'Dr. Account')
        cls.specialty = cls._specialty('Psychology')
        cls.grade = cls.env['liwan.healthcare.practitioner.grade'].create({'name': 'Consultant'})

    def setUp(self):
        super().setUp()
        self._sign_in(self.manager)

    @classmethod
    def _account(cls, login, name, company=None, groups='base.group_user'):
        company = company or cls.parent
        return new_test_user(
            cls.env, login=login, name=name, groups=groups, company_id=company.id, company_ids=[(6, 0, company.ids)],
        )

    @classmethod
    def _specialty(cls, name, company=None):
        return cls.env['liwan.healthcare.specialty'].create({'name': name, 'company_id': (company or cls.parent).id})

    def _practitioner(self, company=None, **values):
        return self.env[MODEL].create({'company_id': (company or self.parent).id, 'kind': 'therapist', **values})

    def _url(self, practitioner_id, action=''):
        return f'{PRACTITIONERS}/{practitioner_id}{action}'

    def _requests(self, practitioner_id):
        """Every request that names one practitioner, the read first."""
        return (
            ('GET', self._url(practitioner_id), None),
            ('PATCH', self._url(practitioner_id), {'license_number': 'X'}),
            ('POST', self._url(practitioner_id, '/archive'), {}),
            ('POST', self._url(practitioner_id, '/unarchive'), {}),
        )

    def _listed(self, query=''):
        response = self.api('GET', PRACTITIONERS + query)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        return [item['name'] for item in body['items']], body['total']

    def _stored(self, practitioner_id):
        practitioner = self.env[MODEL].browse(practitioner_id)
        practitioner.invalidate_recordset()
        return practitioner.user_id, practitioner.name

    def test_create_read_update_and_archive_answer_the_full_shape(self):
        senior = self._create(PRACTITIONERS, name='  Senior  ', kind='physician')
        self.assertEqual(senior, {
            'id': senior['id'], 'name': 'Senior', 'user': None, 'kind': 'physician', 'specialty': None, 'grade': None,
            'supervisor': None, 'license_number': None, 'license_expires_on': None, 'license_expired': False, 'active': True,
        })
        created = self._create(
            PRACTITIONERS, user_id=self.account.id, name=None, kind='psychologist', specialty_id=self.specialty.id,
            grade_id=self.grade.id, supervisor_id=senior['id'], license_number=' L-1 ', license_expires_on='2000-01-31',
        )
        self.assertEqual(created, {
            'id': created['id'], 'name': 'Dr. Account',
            'user': {'id': self.account.id, 'name': 'Dr. Account', 'user_id': self.account.id}, 'kind': 'psychologist',
            'specialty': {'id': self.specialty.id, 'name': 'Psychology', 'active': True},
            'grade': {'id': self.grade.id, 'name': 'Consultant', 'active': True},
            'supervisor': {'id': senior['id'], 'name': 'Senior', 'active': True},
            'license_number': 'L-1', 'license_expires_on': '2000-01-31', 'license_expired': True, 'active': True,
        })
        self.assertEqual(self.env[MODEL].browse(created['id']).company_id, self.parent)
        self.assertEqual(self.api('GET', self._url(created['id'])).json(), created)
        self.assertEqual(self.api('GET', PRACTITIONERS).json(), {'items': [senior, created], 'total': 2})
        cleared = {
            'specialty_id': None, 'grade_id': None, 'supervisor_id': None, 'license_number': None, 'license_expires_on': None,
        }
        changed = self.api('PATCH', self._url(created['id']), json={'kind': 'nurse', **cleared}).json()
        self.assertEqual(changed, {
            **created, 'kind': 'nurse', 'specialty': None, 'grade': None, 'supervisor': None, 'license_number': None,
            'license_expires_on': None, 'license_expired': False,
        })
        archived = self.api('POST', self._url(created['id'], '/archive'), json={}).json()
        self.assertEqual(archived, {**changed, 'active': False})
        self.assertEqual(self.api('GET', self._url(created['id'])).json(), archived)
        self.assertEqual(self.api('POST', self._url(created['id'], '/unarchive'), json={}).json(), changed)

    def test_both_or_neither_of_account_and_name_is_a_422_on_the_account(self):
        for values in ({'user_id': self.account.id, 'name': 'Visitor'}, {}, {'user_id': None}, {'name': None}):
            with self.subTest(values=values):
                self._assert_refused(self.api('POST', PRACTITIONERS, json={'kind': 'nurse', **values}), 422, 'invalid', 'user_id')
        self.assertFalse(self.env[MODEL].search_count([]))

    def test_an_account_outside_the_people_of_the_company_is_a_422(self):
        inactive = self._account('hc_pr_inactive', 'Inactive')
        inactive.active = False
        portal = self._account('hc_pr_portal', 'Portal', groups='base.group_portal')
        elsewhere = self._account('hc_pr_elsewhere', 'Elsewhere', company=self.branch)
        support = self._account('hc_pr_support', 'Support', groups='liwan_core.group_vendor_support')
        visitor = self._practitioner(name='Visitor')
        for user_id in (inactive.id, portal.id, elsewhere.id, support.id, MISSING_ID, 0, True, 'x', [self.account.id]):
            with self.subTest(user_id=user_id):
                for method, url in (('POST', PRACTITIONERS), ('PATCH', self._url(visitor.id))):
                    payload = {'kind': 'nurse', 'user_id': user_id, 'name': None}
                    self._assert_refused(self.api(method, url, json=payload), 422, 'invalid', 'user_id')
        self.assertEqual(self.env[MODEL].search([]), visitor)
        self.assertEqual(self._stored(visitor.id), (self.env['res.users'], 'Visitor'))

    def test_a_second_practitioner_for_an_account_names_the_existing_one(self):
        existing = self._practitioner(user_id=self.account.id)
        visitor = self._practitioner(name='Visitor')
        for active in (True, False):
            existing.active = active
            for method, url in (('POST', PRACTITIONERS), ('PATCH', self._url(visitor.id))):
                with self.subTest(active=active, method=method):
                    response = self.api(method, url, json={'kind': 'nurse', 'user_id': self.account.id, 'name': None})
                    self._assert_refused(response, 409, 'conflict', 'user_id')
                    self.assertEqual(
                        response.json()['details'],
                        {'practitioner': {'id': existing.id, 'name': 'Dr. Account', 'active': active}},
                    )
        self.assertEqual(self._stored(visitor.id), (self.env['res.users'], 'Visitor'))

    def test_the_account_and_the_name_switch_in_one_update_only(self):
        visitor = self._practitioner(name='Visitor').id
        self._assert_refused(self.api('PATCH', self._url(visitor), json={'user_id': self.account.id}), 422, 'invalid', 'user_id')
        self._assert_refused(self.api('PATCH', self._url(visitor), json={'name': None, 'kind': 'nurse'}), 422, 'invalid', 'user_id')
        self.assertEqual(self._stored(visitor), (self.env['res.users'], 'Visitor'))
        self.assertEqual(self.env[MODEL].browse(visitor).kind, 'therapist')
        switched = self.api('PATCH', self._url(visitor), json={'user_id': self.account.id, 'name': None}).json()
        self.assertEqual((switched['name'], switched['user']['id']), ('Dr. Account', self.account.id))
        self.assertEqual(self._stored(visitor), (self.account, False))
        for payload in ({'name': 'Visitor'}, {'user_id': None}):
            with self.subTest(payload=payload):
                self._assert_refused(self.api('PATCH', self._url(visitor), json=payload), 422, 'invalid', 'user_id')
        self.assertEqual(self._stored(visitor), (self.account, False))
        back = self.api('PATCH', self._url(visitor), json={'user_id': None, 'name': 'Visitor'}).json()
        self.assertEqual((back['name'], back['user']), ('Visitor', None))

    def test_an_archived_link_is_refused_on_pick_and_still_shown(self):
        senior = self._practitioner(name='Senior')
        links = {'specialty_id': self.specialty, 'grade_id': self.grade, 'supervisor_id': senior}
        holder = self._practitioner(name='Holder', **{field: record.id for field, record in links.items()}).id
        other = self._practitioner(name='Other').id
        for field, record in links.items():
            record.active = False
            with self.subTest(field=field):
                self._assert_refused(
                    self.api('POST', PRACTITIONERS, json={'kind': 'nurse', 'name': 'New', field: record.id}), 422, 'invalid', field)
                self._assert_refused(self.api('PATCH', self._url(other), json={field: record.id}), 422, 'invalid', field)
                # A form that sends the stored value back picks nothing.
                kept = self.api('PATCH', self._url(holder), json={field: record.id, 'license_number': 'L-2'})
                self.assertEqual(kept.status_code, 200, kept.text)
                self.assertEqual(
                    kept.json()[field.removesuffix('_id')], {'id': record.id, 'name': record.display_name, 'active': False})

    def test_a_link_of_another_company_or_to_itself_is_refused(self):
        own = self._practitioner(name='Own').id
        foreign = {
            'specialty_id': self._specialty('Elsewhere', self.branch).id,
            'supervisor_id': self._practitioner(self.branch, name='Elsewhere').id,
        }
        for field, value in (*foreign.items(), *((field, MISSING_ID) for field in (*foreign, 'grade_id')), ('supervisor_id', own)):
            with self.subTest(field=field, value=value):
                self._assert_refused(self.api('PATCH', self._url(own), json={field: value}), 422, 'invalid', field)

    def test_an_account_that_left_the_company_stays_on_its_practitioner(self):
        practitioner = self._practitioner(user_id=self.account.id)
        self.account.write({'company_ids': [(6, 0, self.branch.ids)], 'company_id': self.branch.id})
        senior = self._practitioner(name='Senior')
        for field, value in (('kind', 'nurse'), ('specialty_id', self.specialty.id), ('supervisor_id', senior.id)):
            for account in ({}, {'user_id': self.account.id}):
                with self.subTest(field=field, account=account):
                    practitioner.write({'kind': 'therapist', 'specialty_id': False, 'supervisor_id': False})
                    response = self.api('PATCH', self._url(practitioner.id), json={**account, field: value})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(practitioner.read([field], load='')[0][field], value)
        self.assertEqual(self._stored(practitioner.id), (self.account, False))

    def test_an_archived_practitioner_whose_account_is_gone_changes_it_before_it_returns(self):
        practitioner = self._practitioner(user_id=self.account.id, active=False)
        self.account.write({'company_ids': [(6, 0, self.branch.ids)], 'company_id': self.branch.id})
        url = self._url(practitioner.id)
        self._assert_refused(self.api('POST', f'{url}/unarchive', json={}), 422, 'invalid', 'user_id')
        self.assertEqual((practitioner.active, practitioner.user_id), (False, self.account))
        self.assertEqual(self.api('POST', f'{url}/archive', json={}).status_code, 200)
        replacement = self._account('hc_pr_replacement', 'Replacement')
        for change in ({'user_id': replacement.id}, {'user_id': None, 'name': 'Visitor'}):
            with self.subTest(change=change):
                practitioner.active = False
                changed = self.api('PATCH', url, json=change)
                self.assertEqual((changed.status_code, changed.json().get('active')), (200, False), changed.text)
                restored = self.api('POST', f'{url}/unarchive', json={})
                self.assertEqual((restored.status_code, restored.json().get('active')), (200, True), restored.text)

    def _sign_in_access_reader(self):
        """A manager who also holds ``access.users.read`` sees only the users homed in the working company; the account is a
        member of it, homed in the branch."""
        self.account.write({'company_ids': [(4, self.branch.id)], 'company_id': self.branch.id})
        self._sign_in(self._member('hc_pr_both', self.manager_role | self.env.ref('liwan_core.role_system_admin')))

    def test_an_access_reader_does_not_pick_an_account_homed_in_another_company(self):
        self._sign_in_access_reader()
        # Follows what the people directory shows a holder of ``access.users.read``, and changes when the directory does.
        self._assert_refused(
            self.api('POST', PRACTITIONERS, json={'kind': 'nurse', 'user_id': self.account.id}), 422, 'invalid', 'user_id')

    def test_an_access_reader_lists_an_account_homed_in_another_company(self):
        self._practitioner(user_id=self.account.id)
        self._sign_in_access_reader()
        for query in ('', '?q=account'):
            # The requests of a test share its cache, where the name would be found without a read.
            self.env.invalidate_all()
            with self.subTest(query=query):
                self.assertEqual(self._listed(query), (['Dr. Account'], 1))

    def test_an_invalid_body_is_a_422_on_the_field_and_changes_nothing(self):
        visitor = self._practitioner(name='Visitor', license_number='L-1').id
        invalid = [('name', value) for value in ('', '   ', 'x' * 121, 1)]
        invalid += [('kind', value) for value in (None, '', 'surgeon', 1, ['nurse'])]
        invalid += [('license_number', value) for value in ('x' * 65, 1)]
        invalid += [('license_expires_on', value) for value in ('', '2026-13-01', '01/02/2026', 20260101)]
        invalid += [(field, value) for field in ('specialty_id', 'grade_id', 'supervisor_id') for value in (0, 'x', True, [1])]
        invalid += [('active', False), ('company_id', self.parent.id), ('employee_id', 1)]
        for field, value in invalid:
            for method, url in (('POST', PRACTITIONERS), ('PATCH', self._url(visitor))):
                with self.subTest(method=method, field=field, value=value):
                    payload = {'name': 'Changed', 'kind': 'nurse', field: value}
                    self._assert_refused(self.api(method, url, json=payload), 422, 'invalid', field)
        self._assert_refused(self.api('POST', PRACTITIONERS, json={'name': 'New'}), 422, 'invalid', 'kind')
        self.assertEqual(self.env[MODEL].search([]).ids, [visitor])
        self.assertEqual(self._stored(visitor), (self.env['res.users'], 'Visitor'))
        longest = {'name': 'x' * 120, 'license_number': 'x' * 64}
        self.assertEqual(self.api('PATCH', self._url(visitor), json=longest).json().items() & longest.items(), longest.items())

    def test_the_list_searches_filters_and_pages(self):
        self._practitioner(user_id=self.account.id, kind='psychologist', grade_id=self.grade.id, specialty_id=self.specialty.id)
        self._practitioner(name='Visitor', kind='nurse')
        self._practitioner(name='Gone', active=False)
        everyone = ['Dr. Account', 'Visitor']
        for query, names in (
            ('', everyone), ('?q=account', ['Dr. Account']), ('?q=%20visit%20', ['Visitor']), ('?q=%20', everyone),
            ('?q=none', []), ('?kind=nurse', ['Visitor']), ('?kind=dentist', []),
            (f'?grade_id={self.grade.id}', ['Dr. Account']), ('?grade_id=none', ['Visitor']),
            (f'?specialty_id={self.specialty.id}', ['Dr. Account']), (f'?specialty_id={MISSING_ID}', []),
            ('?kind=nurse&grade_id=none&q=visitor', ['Visitor']), ('?archived=false', everyone), ('?archived=true', ['Gone']),
        ):
            with self.subTest(query=query):
                self.assertEqual(self._listed(query), (names, len(names)))
        self.assertEqual(self._listed('?limit=1&offset=1'), (['Visitor'], 2))
        for query, field in (
            ('kind=surgeon', 'kind'), ('grade_id=x', 'grade_id'), ('grade_id=0', 'grade_id'), ('specialty_id=none', 'specialty_id'),
            ('archived=yes', 'archived'), ('limit=-1', 'limit'),
        ):
            with self.subTest(query=query):
                self._assert_refused(self.api('GET', f'{PRACTITIONERS}?{query}'), 422, 'invalid', field)

    def test_a_search_by_account_name_stays_in_the_company(self):
        elsewhere = self._account('hc_pr_elsewhere', 'Elsewhere', company=self.branch)
        self._practitioner(self.branch, user_id=elsewhere.id)
        self.assertEqual(self._listed('?q=elsewhere'), ([], 0))
        self._sign_in(self.branch_manager, self.branch)
        self.assertEqual(self._listed('?q=elsewhere'), (['Elsewhere'], 1))

    def test_a_practitioner_of_another_company_is_not_found(self):
        """The manager also works in the branch, whose own manager holds nothing in the parent."""
        own, foreign = self._practitioner(name='Own'), self._practitioner(self.branch, name='Elsewhere')
        for user, company, visible, hidden in (
            (self.manager, self.parent, own, foreign), (self.branch_manager, self.branch, foreign, own),
        ):
            self._sign_in(user, company)
            self.assertEqual(self._listed(), ([visible.name], 1))
            for practitioner_id in (hidden.id, MISSING_ID):
                for method, url, payload in self._requests(practitioner_id):
                    with self.subTest(user=user.login, method=method, url=url):
                        self._assert_refused(self.api(method, url, json=payload), 404, 'not_found')
        self.assertEqual([(row.active, row.license_number) for row in own | foreign], [(True, False)] * 2)

    def test_reception_reads_and_only_a_manager_writes(self):
        practitioner = self._practitioner(user_id=self.account.id, license_expires_on='2000-01-31')
        shown = self.api('GET', self._url(practitioner.id)).json()
        for user in (self.reception, self.two_roles):
            self._sign_in(user)
            self.assertEqual(self.api('GET', PRACTITIONERS).json(), {'items': [shown], 'total': 1})
            self.assertEqual(self.api('GET', self._url(practitioner.id)).json(), shown)
        new = {'name': 'New', 'kind': 'nurse'}
        writes = (
            ('POST', PRACTITIONERS, new), ('POST', PRACTITIONERS, {**new, 'specialty_id': self.specialty.id}),
            *self._requests(practitioner.id)[1:],
            # An invalid body is refused for the missing right first.
            ('POST', PRACTITIONERS, {}), ('PATCH', self._url(practitioner.id), {'unknown': 1}),
        )
        reads = (('GET', PRACTITIONERS, None), *self._requests(practitioner.id)[:1])
        # The system administrator holds no healthcare capability, and the management of the branch gives none in the parent.
        for user, refused in (
            (self.reception, writes), (self.two_roles, writes), (self.admin, writes + reads), (self.branch_manager, writes + reads),
        ):
            self._sign_in(user)
            for method, url, payload in refused:
                with self.subTest(user=user.login, method=method, url=url, payload=payload):
                    self._assert_refused(self.api(method, url, json=payload), 403, 'forbidden')
        self.assertEqual(self.env[MODEL].search([]), practitioner)
        self.assertEqual((practitioner.active, practitioner.license_number), (True, False))

    def test_a_closed_feature_refuses_the_manager(self):
        practitioner = self._practitioner(name='Visitor')
        set_probe_feature(self, key=FEATURE, enabled=False)
        collection = (('GET', PRACTITIONERS, None), ('POST', PRACTITIONERS, {'name': 'New', 'kind': 'nurse'}))
        for method, url, payload in (*collection, *self._requests(practitioner.id)):
            with self.subTest(method=method, url=url):
                self._assert_refused(self.api(method, url, json=payload), 403, 'feature_not_included')
        self.assertEqual(self.env[MODEL].search([]), practitioner)
        self.assertEqual((practitioner.active, practitioner.license_number), (True, False))

    def test_a_license_expires_on_the_day_of_the_company(self):
        day = fields.Date.today()
        practitioner = self._practitioner(name='Visitor')
        # 22:30 UTC is the next day in Riyadh and the same day in Honolulu.
        for zone, today in (('Asia/Riyadh', day + timedelta(days=1)), ('Pacific/Honolulu', day)):
            self.parent.partner_id.tz = zone
            for expires_on, expired in ((today - timedelta(days=1), True), (today, False)):
                practitioner.license_expires_on = expires_on
                self.env.flush_all()
                with self.subTest(zone=zone, expires_on=expires_on), freeze_time(f'{day} 22:30:00'):
                    self.assertEqual(self.api('GET', self._url(practitioner.id)).json()['license_expired'], expired)
                    self.assertEqual(self.api('GET', PRACTITIONERS).json()['items'][0]['license_expired'], expired)

    def test_the_people_picker_opens_with_only_the_healthcare_feature(self):
        directory = self.env['liwan.directory']
        self.patch(type(directory), '_liwan_directory_has_base_consumer', lambda model: False)
        keys = set(directory._liwan_directory_feature_keys())
        self.assertIn(FEATURE, keys)
        for key in keys - {FEATURE}:
            set_probe_feature(self, key=key, enabled=False)
        for enabled, status in ((True, 200), (False, 403)):
            set_probe_feature(self, key=FEATURE, enabled=enabled)
            with self.subTest(enabled=enabled):
                self.assertEqual(self.api('GET', '/api/v1/people?q=account').status_code, status)
