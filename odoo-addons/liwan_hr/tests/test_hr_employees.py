# Part of Odoo. See LICENSE file for full copyright and licensing details.
import inspect
import json
from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from .common import LiwanHrCase, make_archivable, set_hr_feature
from odoo.addons.liwan_api.controllers.common import DEFAULT_PAGE_LIMIT
from odoo.addons.liwan_hr.controllers import hr_employees

EMP_KEYS = {
    'id', 'name', 'job_title', 'department', 'work_email', 'work_phone', 'user_id',
    'manager', 'active', 'access', 'contract', 'nationality', 'joined_on', 'employee_number',
}
NATIONAL_ID = '2123456789'


@tagged('post_install', '-at_install', 'liwan')
class TestHrEmployees(LiwanHrCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = new_test_user(
            cls.env, login='hr_emp_admin', password='hr_emp_admin_pass_123',
            name='Employee Admin', groups='liwan_core.group_employee',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.admin, [{
            'role_id': cls.env.ref('liwan_hr.role_hr_manager').id,
            'company_id': cls.env.company.id,
        }])
        cls.dept_a = cls.env['hr.department'].create({'name': 'Engineering'})
        cls.dept_b = cls.env['hr.department'].create({'name': 'Finance'})
        cls.hr_emp = cls.env['hr.employee'].search([('user_id', '=', cls.employee.id)], limit=1)
        # Independent sequences can assign the same id to user and employee; recreate on collision.
        while not cls.hr_emp or cls.hr_emp.id == cls.employee.id:
            if cls.hr_emp:
                cls.hr_emp.unlink()
            cls.hr_emp = cls.env['hr.employee'].create({
                'name': cls.employee.name,
                'user_id': cls.employee.id,
            })
        cls.hr_emp.write({
            'job_title': 'Engineer',
            'department_id': cls.dept_a.id,
            'work_email': 'sara@example.com',
            'work_phone': '+966500000000',
        })
        cls.hr_other = cls.env['hr.employee'].create({
            'name': 'Noura Finance',
            'job_title': 'Accountant',
            'department_id': cls.dept_b.id,
            'work_email': 'noura@example.com',
        })

    def test_employee_id_is_not_user_id(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        res = self.api('GET', f'/api/v1/hr/employees/{self.hr_emp.id}')
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(set(body), EMP_KEYS)
        self.assertEqual(body['id'], self.hr_emp.id)
        self.assertEqual(body['user_id'], self.employee.id)
        self.assertNotEqual(body['id'], body['user_id'])
        self.assertEqual(body['name'], self.hr_emp.name)
        self.assertEqual(body['job_title'], 'Engineer')
        self.assertEqual(body['department'], {'id': self.dept_a.id, 'name': 'Engineering'})
        self.assertEqual(body['work_email'], 'sara@example.com')
        self.assertEqual(body['work_phone'], '+966500000000')

    def test_self_service_profile_is_own_public_shape_even_for_hr_manager(self):
        for user, login, password in (
            (self.employee, 'api_emp', 'api_emp_pass_123'),
            (self.admin, 'hr_emp_admin', 'hr_emp_admin_pass_123'),
        ):
            employee = self.hr_emp if user == self.employee else self.env['hr.employee'].create({
                'name': 'HR manager own profile', 'user_id': user.id,
            })
            self.authenticate(login, password)
            result = self.api('GET', f'/api/v1/hr/me?employee_id={self.hr_other.id}')
            self.assertEqual(result.status_code, 200, result.text)
            data = result.json()
            self.assertEqual(set(data), EMP_KEYS)
            self.assertEqual((data['id'], data['user_id']), (employee.id, user.id))
            self.assertIsNone(data['access'])
            self.assertIsNone(data['contract'])

    def test_self_service_profile_uses_current_company_and_missing_link_is_null(self):
        other_company = self.env['res.company'].create({'name': 'Own profile foreign company'})
        self.employee.company_ids |= other_company
        self.env['hr.employee'].create({
            'name': 'Other company own profile', 'user_id': self.employee.id,
            'company_id': other_company.id,
        })
        self.authenticate('api_emp', 'api_emp_pass_123')
        result = self.api('GET', '/api/v1/hr/me')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['id'], self.hr_emp.id)
        self.hr_emp.write({'active': False})
        result = self.api('GET', '/api/v1/hr/me')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIsNone(result.json())
        self.authenticate('hr_emp_admin', 'hr_emp_admin_pass_123')
        result = self.api('GET', '/api/v1/hr/me')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIsNone(result.json())

    def test_self_service_profile_requires_feature_and_employee_read(self):
        denied = new_test_user(self.env, login='profile_denied', password='profile_denied_test_123', groups='base.group_user')
        self.authenticate(denied.login, 'profile_denied_test_123')
        self.assertEqual(self.api('GET', '/api/v1/hr/me').status_code, 403)
        self.authenticate('api_emp', 'api_emp_pass_123')
        set_hr_feature(self, 'hr.enabled', False)
        self.assertEqual(self.api('GET', '/api/v1/hr/me').status_code, 403)

    def test_list_by_department_id(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        body = self.api('GET', f'/api/v1/hr/employees?department_id={self.dept_b.id}').json()
        ids = [e['id'] for e in body['items']]
        self.assertIn(self.hr_other.id, ids)
        self.assertNotIn(self.hr_emp.id, ids)
        self.assertEqual(set(body['items'][0]), EMP_KEYS)

    def test_search_by_name(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        found = self.api('GET', '/api/v1/hr/employees?q=noura').json()
        self.assertGreaterEqual(found['total'], 1)
        self.assertTrue(any(e['id'] == self.hr_other.id for e in found['items']))
        missed = self.api('GET', '/api/v1/hr/employees?q=zzz-no-such').json()
        self.assertEqual(missed['total'], 0)

    def test_employee_pagination_keeps_server_total(self):
        for index in range(3):
            self.env['hr.employee'].create({
                'name': f'Pagination Employee {index}',
                'work_email': f'pagination.employee.{index}@example.com',
            })
        self.authenticate('api_emp', 'api_emp_pass_123')
        body = self.api('GET', '/api/v1/hr/employees?q=Pagination&limit=1&offset=1').json()
        self.assertEqual(len(body['items']), 1)
        self.assertEqual(body['total'], 3)

    def test_zero_limit_returns_the_default_page_not_every_employee(self):
        self.env['hr.employee'].create([
            {'name': f'Zero Limit Employee {index:03d}'}
            for index in range(DEFAULT_PAGE_LIMIT + 1)
        ])
        self.authenticate('api_emp', 'api_emp_pass_123')
        body = self.api('GET', '/api/v1/hr/employees?q=Zero%20Limit&limit=0').json()
        self.assertEqual(len(body['items']), DEFAULT_PAGE_LIMIT)
        self.assertEqual(body['total'], DEFAULT_PAGE_LIMIT + 1)
        missing = self.api('GET', '/api/v1/hr/employees?q=Zero%20Limit').json()
        self.assertEqual(len(missing['items']), DEFAULT_PAGE_LIMIT)

    def test_employee_ids_are_hr_ids_not_user_ids(self):
        # The HR directory keys rows by hr.employee id and carries the linked
        # res.users id separately; the PMO assignee picker (/api/v1/people, owned
        # by liwan_pmo) keys by user id. Assert the distinction from this pillar's
        # own payload: liwan_hr never calls another pillar's route.
        self.authenticate('api_emp', 'api_emp_pass_123')
        body = self.api('GET', '/api/v1/hr/employees?q=sara').json()
        self.assertTrue(body['items'])
        row = next(e for e in body['items'] if e['id'] == self.hr_emp.id)
        self.assertEqual(row['user_id'], self.employee.id)
        self.assertNotEqual(row['id'], self.employee.id)

    def test_get_unknown_is_404(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        res = self.api('GET', '/api/v1/hr/employees/999999')
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.json()['code'], 'not_found')

    def test_bad_pagination_is_422(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        res = self.api('GET', '/api/v1/hr/employees?limit=abc')
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()['code'], 'invalid')
        self.assertEqual(res.json()['field'], 'limit')

    def test_admin_can_create_patch_and_archive_employee(self):
        self.authenticate('hr_emp_admin', 'hr_emp_admin_pass_123')
        res = self.api('POST', '/api/v1/hr/employees', {
            'name': 'New HR Employee', 'work_email': 'new.hr@example.com',
            'job_title': 'Analyst', 'department_id': self.dept_a.id,
        })
        self.assertEqual(res.status_code, 201)
        body = res.json()
        self.assertEqual(set(body), EMP_KEYS)
        self.assertTrue(body['active'])
        self.assertIsNone(body['access'])
        employee_id = body['id']
        res = self.api('PATCH', f'/api/v1/hr/employees/{employee_id}', {
            'job_title': 'Senior Analyst', 'work_email': 'renamed@example.com',
        })
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['job_title'], 'Senior Analyst')
        make_archivable(self.env, self.env['hr.employee'].browse(employee_id))
        res = self.api('POST', f'/api/v1/hr/employees/{employee_id}/archive', {})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json()['active'])
        res = self.api('POST', f'/api/v1/hr/employees/{employee_id}/unarchive', {})
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()['active'])

    def test_archived_list_is_admin_only_and_cross_company_employee_is_hidden(self):
        archived = self.env['hr.employee'].create({'name': 'Archived API Employee', 'active': False})
        self.authenticate('api_emp', 'api_emp_pass_123')
        res = self.api('GET', '/api/v1/hr/employees?archived=1')
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()['code'], 'forbidden')

        self.authenticate('hr_emp_admin', 'hr_emp_admin_pass_123')
        res = self.api('GET', '/api/v1/hr/employees?archived=true')
        self.assertEqual(res.status_code, 200)
        self.assertIn(archived.id, [item['id'] for item in res.json()['items']])

        other_company = self.env['res.company'].create({'name': 'HR API Other Company'})
        self.admin.write({
            'company_ids': [(6, 0, [self.env.company.id, other_company.id])],
        })
        foreign = self.env['hr.employee'].create({'name': 'Foreign API Employee', 'company_id': other_company.id})
        listing = self.api('GET', '/api/v1/hr/employees?archived=true').json()
        self.assertNotIn(foreign.id, [item['id'] for item in listing['items']])
        res = self.api('GET', f'/api/v1/hr/employees/{foreign.id}')
        self.assertEqual((res.status_code, res.json()['code']), (404, 'not_found'))
        for method, path, body in (
            ('PATCH', f'/api/v1/hr/employees/{foreign.id}', {'name': 'Takeover'}),
            ('POST', f'/api/v1/hr/employees/{foreign.id}/archive', {}),
        ):
            result = self.api(method, path, body)
            self.assertEqual(
                (result.status_code, result.json()['code']),
                (404, 'not_found'),
            )

    def test_employee_write_checks_authorization_before_relation_lookup(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        cases = (
            ('POST', '/api/v1/hr/employees', {'name': 'Should Not Be Created', 'parent_id': 999999}),
            ('PATCH', '/api/v1/hr/employees/999999', {'name': 'Forbidden'}),
            ('POST', '/api/v1/hr/employees/999999/archive', {}),
            ('POST', '/api/v1/hr/employees/999999/unarchive', {}),
            ('POST', '/api/v1/hr/employees/999999/access', {'password': 'valid pass', 'role': 'employee'}),
            ('PATCH', '/api/v1/hr/employees/999999/access', {'role': 'employee'}),
            ('DELETE', '/api/v1/hr/employees/999999/access', None),
        )
        for method, path, body in cases[:4]:
            res = self.api(method, path, body)
            self.assertEqual(res.status_code, 403, (method, path, res.text))
            self.assertEqual(res.json()['code'], 'forbidden')
        for method, path, body in cases[4:]:
            res = self.api(method, path, body)
            self.assertEqual(res.status_code, 404, (method, path, res.text))

    def test_admin_relation_and_email_errors_are_field_specific(self):
        self.authenticate('hr_emp_admin', 'hr_emp_admin_pass_123')
        cases = [
            ({'name': 'Missing relation', 'department_id': 999999}, 'department_id'),
            ({'name': 'Boolean relation', 'parent_id': True}, 'parent_id'),
            ({'name': 'Float relation', 'parent_id': 1.9}, 'parent_id'),
            ({'name': 'Zero relation', 'department_id': 0}, 'department_id'),
            ({'name': 'Invalid email', 'work_email': 'not-an-email'}, 'work_email'),
            ({'name': 'Numeric email', 'work_email': 0}, 'work_email'),
            ({'name': 'Numeric title', 'job_title': 0}, 'job_title'),
        ]
        for payload, field in cases:
            res = self.api('POST', '/api/v1/hr/employees', payload)
            self.assertEqual(res.status_code, 422, (payload, res.text))
            self.assertEqual((res.json()['code'], res.json()['field']), ('invalid', field))

        other_company = self.env['res.company'].create({'name': 'Foreign Relation Company'})
        foreign_department = self.env['hr.department'].create({
            'name': 'Foreign Relation Department', 'company_id': other_company.id,
        })
        res = self.api('POST', '/api/v1/hr/employees', {
            'name': 'Foreign relation', 'department_id': foreign_department.id,
        })
        self.assertEqual(res.status_code, 422, res.text)
        self.assertEqual((res.json()['code'], res.json()['field']), ('invalid', 'department_id'))

    def test_archived_employee_is_not_readable_by_known_id_for_nonadmin(self):
        archived = self.env['hr.employee'].create({'name': 'Hidden Archived Employee', 'active': False})
        self.authenticate('api_emp', 'api_emp_pass_123')
        res = self.api('GET', f'/api/v1/hr/employees/{archived.id}')
        self.assertEqual((res.status_code, res.json()['code']), (404, 'not_found'))

    def test_employee_cannot_be_their_own_manager(self):
        self.authenticate('hr_emp_admin', 'hr_emp_admin_pass_123')
        res = self.api('PATCH', f'/api/v1/hr/employees/{self.hr_other.id}', {
            'parent_id': self.hr_other.id,
        })
        self.assertEqual(res.status_code, 422, res.text)
        self.assertEqual((res.json()['code'], res.json()['field']), ('invalid', 'parent_id'))

    def test_work_email_patch_does_not_create_or_mutate_an_account(self):
        employee = self.env['hr.employee'].create({
            'name': 'Login Stability', 'work_email': 'fixed.login@example.com',
        })
        self.authenticate('hr_emp_admin', 'hr_emp_admin_pass_123')
        res = self.api('PATCH', f'/api/v1/hr/employees/{employee.id}', {
            'work_email': 'changed.login@example.com',
        })
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.json()['user_id'])
        self.assertIsNone(res.json()['access'])

    def _number_subject(self):
        """Noura with an employee number, a national ID and a finished first contract."""
        self.hr_other.write({
            'barcode': 'E1001', 'identification_id': NATIONAL_ID,
            'contract_date_start': '2025-03-01', 'contract_date_end': '2025-08-31',
        })
        return self.hr_other

    def _listed(self, employee):
        res = self.api('GET', '/api/v1/hr/employees')
        self.assertEqual(res.status_code, 200, res.text)
        return next(item for item in res.json()['items'] if item['id'] == employee.id)

    def _private_keys(self, body):
        self.assertEqual(set(body), EMP_KEYS)
        return body['employee_number'], body['joined_on']

    def test_list_fills_number_and_joining_date_only_for_managers(self):
        employee = self._number_subject()
        self.authenticate('hr_emp_admin', 'hr_emp_admin_pass_123')
        self.assertEqual(self._private_keys(self._listed(employee)), ('E1001', '2025-03-01'))
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self._private_keys(self._listed(employee)), (None, None))

    def test_detail_and_own_profile_hide_them_without_manage(self):
        employee = self._number_subject()
        path = f'/api/v1/hr/employees/{employee.id}'
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self._private_keys(self.api('GET', path).json()), (None, None))
        self.env['hr.employee'].create({
            'name': 'HR manager own number', 'user_id': self.admin.id,
            'barcode': 'E2001', 'contract_date_start': '2025-01-01',
        })
        self.authenticate('hr_emp_admin', 'hr_emp_admin_pass_123')
        self.assertEqual(self._private_keys(self.api('GET', path).json()), ('E1001', '2025-03-01'))
        self.assertEqual(self._private_keys(self.api('GET', '/api/v1/hr/me').json()), (None, None))

    def test_joined_on_is_the_earliest_contract_start(self):
        employee = self._number_subject()
        later = employee.create_version({
            'date_version': '2026-09-01', 'contract_date_start': '2026-09-01', 'contract_date_end': False,
        })
        self.assertEqual(str(later.contract_date_start), '2026-09-01')
        self.authenticate('hr_emp_admin', 'hr_emp_admin_pass_123')
        joined_on = self._listed(employee)['joined_on']
        self.assertEqual(joined_on, '2025-03-01')
        # The stock rule is the source of the fact; the serializer reads it without a query per version.
        self.assertEqual(joined_on, str(employee._get_first_contract_date(no_gap=False)))
        self.assertIsNone(self._listed(self.hr_emp)['joined_on'])
        # An archived version is no contract, on the detail too, which reads archived records.
        employee.create_version({
            'date_version': '2024-01-01', 'contract_date_start': '2024-01-01', 'contract_date_end': '2024-06-30',
        }).active = False
        self.assertEqual(self._listed(employee)['joined_on'], '2025-03-01')
        self.assertEqual(self.api('GET', f'/api/v1/hr/employees/{employee.id}').json()['joined_on'], '2025-03-01')

    def test_list_item_never_carries_national_id(self):
        employee = self._number_subject()
        self.authenticate('hr_emp_admin', 'hr_emp_admin_pass_123')
        item = self._listed(employee)
        self.assertNotIn('identification_id', item)
        self.assertNotIn(NATIONAL_ID, json.dumps(item))

    def test_manager_sets_trims_clears_employee_number(self):
        employee = self._number_subject()
        path = f'/api/v1/hr/employees/{employee.id}'
        self.authenticate('hr_emp_admin', 'hr_emp_admin_pass_123')
        for value, stored in ((' E1002 ', 'E1002'), ('E1002', 'E1002'), (None, False), ('e1001', 'e1001'), ('', False)):
            with self.subTest(value=value):
                res = self.api('PATCH', path, {'employee_number': value})
                self.assertEqual(res.status_code, 200, res.text)
                self.assertEqual(res.json()['employee_number'], stored or None)
                self.assertEqual(employee.barcode, stored)
        # Stock compares numbers with their case.
        for value in ('E1001', ' e1001 '):
            res = self.api('POST', '/api/v1/hr/employees', {'name': 'Numbered', 'employee_number': value})
            self.assertEqual(res.status_code, 201, res.text)
            self.assertEqual(self.env['hr.employee'].browse(res.json()['id']).barcode, value.strip())

    def _assert_number_refused(self, method, path, payload):
        res = self.api(method, path, payload)
        self.assertEqual(res.status_code, 422, (payload, res.text))
        self.assertEqual((res.json()['code'], res.json()['field']), ('invalid', 'employee_number'))
        return res.json()['message']

    def test_employee_number_format_and_duplicates_are_422(self):
        other_company = self.env['res.company'].create({'name': 'Number Other Company'})
        holders = self.env['hr.employee'].create([
            {'name': 'Active Holder', 'barcode': 'E3001'},
            {'name': 'Archived Holder', 'barcode': 'E3002', 'active': False},
            {'name': 'Foreign Holder', 'barcode': 'E3003', 'company_id': other_company.id},
        ])
        path = f'/api/v1/hr/employees/{self._number_subject().id}'
        self.authenticate('hr_emp_admin', 'hr_emp_admin_pass_123')
        for value in ('ab-1', 'A' * 19, 123, True, 'E 1', '\u0661\u0662'):
            with self.subTest(value=value):
                self._assert_number_refused('PATCH', path, {'employee_number': value})
                self._assert_number_refused('POST', '/api/v1/hr/employees', {'name': 'Refused', 'employee_number': value})
        for holder in holders:
            with self.subTest(holder=holder.name), mute_logger('odoo.sql_db'):
                for method, target, payload in (
                    ('PATCH', path, {}), ('POST', '/api/v1/hr/employees', {'name': 'Refused'}),
                ):
                    message = self._assert_number_refused(method, target, {**payload, 'employee_number': holder.barcode})
                    self.assertNotIn(holder.name, message)
        self.assertEqual(self.hr_other.barcode, 'E1001')
        self.assertFalse(self.env['hr.employee'].search_count([('name', '=', 'Refused')]))

    def test_reader_cannot_write_employee_number(self):
        employee = self._number_subject()
        self.authenticate('api_emp', 'api_emp_pass_123')
        for method, path, payload in (
            ('PATCH', f'/api/v1/hr/employees/{employee.id}', {'employee_number': 'E9'}),
            ('POST', '/api/v1/hr/employees', {'name': 'Reader Created', 'employee_number': 'E9'}),
        ):
            res = self.api(method, path, payload)
            self.assertEqual((res.status_code, res.json()['code']), (403, 'forbidden'), res.text)
        self.assertEqual(employee.barcode, 'E1001')

    def test_managed_list_does_not_query_per_employee(self):
        # Two contracts each: a single version hides what ordering the versions costs.
        for employee in self.env['hr.employee'].create([{
            'name': f'Counted Employee {index:02d}', 'barcode': f'C{index:02d}',
            'contract_date_start': '2025-03-01', 'contract_date_end': '2025-08-31',
        } for index in range(50)]):
            employee.create_version({
                'date_version': '2026-09-01', 'contract_date_start': '2026-09-01', 'contract_date_end': False,
            })
        self.env.flush_all()
        env = self.env['hr.employee'].with_user(self.admin).with_context(allowed_company_ids=self.env.company.ids).env

        def page(limit):
            request = SimpleNamespace(
                env=env, httprequest=SimpleNamespace(args={'q': 'Counted Employee', 'limit': str(limit)}),
            )
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            # The department and manager names are one read per row of their own, apart from the keys counted here.
            with (
                patch.object(hr_employees, 'request', request), patch.object(hr_employees, '_require'),
                patch.object(
                    self.env.registry['hr.employee.public'], '_liwan_relation_refs',
                    lambda employee: {'department': None, 'manager': None},
                ),
            ):
                body = inspect.unwrap(hr_employees.HrEmployeeController.list_employees)(hr_employees.HrEmployeeController())
            return body['items'], self.env.cr.sql_log_count - before

        page(1)
        small, small_queries = page(5)
        large, large_queries = page(50)
        self.assertEqual((len(small), len(large)), (5, 50))
        self.assertEqual({(item['employee_number'][0], item['joined_on']) for item in large}, {('C', '2025-03-01')})
        self.assertEqual(large_queries, small_queries)
