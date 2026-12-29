# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo.tests import tagged

from .common import set_hr_feature
from .payroll_common import PayrollCase

DEPARTURE = '/api/v1/hr/employees/{}/departure'
REASONS = '/api/v1/hr/departure-reasons'
DEPARTURE_KEYS = {'employee', 'active', 'departure_date', 'reason', 'description'}


@tagged('post_install', '-at_install', 'liwan')
class TestHrDeparture(PayrollCase):
    """Departure is base HR data; clearance and payroll remain independent modules."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.payroll_user(cls, 'departure_manager', ['hr.employees.read', 'hr.employees.manage'])
        cls.reader = cls.payroll_user(cls, 'departure_reader', ['hr.employees.read'])
        cls.payroll_reader = cls.payroll_user(cls, 'departure_payroll', ['hr.employees.read', 'hr.payroll.read'])
        cls.offboarding_reader = cls.payroll_user(cls, 'departure_offboarding', ['hr.employees.read', 'hr.offboarding.read'])
        cls.employee = cls.make_employee(cls, 'Base Departure Employee')
        cls.reason = cls.env.ref('hr.departure_resigned')

    def _login(self, user):
        self.authenticate(user.login, f'{user.login}_pass_123')

    def _register(self, **extra):
        return self.api('POST', DEPARTURE.format(self.employee.id), json={
            'departure_date': '2026-11-30', 'departure_reason_id': self.reason.id,
            'description': 'معلومات خاصة', **extra,
        })

    def test_base_departure_works_without_offboarding(self):
        set_hr_feature(self, 'hr.offboarding', False)
        self._login(self.manager)
        reasons = self.api('GET', REASONS)
        self.assertEqual(reasons.status_code, 200, reasons.text)
        self.assertIn(self.reason.id, {reason['id'] for reason in reasons.json()['items']})
        created = self._register()
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(set(created.json()), DEPARTURE_KEYS)
        self.assertEqual(created.json()['description'], 'معلومات خاصة')
        self.assertEqual(created.json()['departure_date'], '2026-11-30')
        self.assertEqual(created.json()['reason']['id'], self.reason.id)
        self.assertTrue(created.json()['active'])
        self.assertEqual(str(self.employee.contract_date_end), '2026-11-30')
        self.assertFalse(self.env['liwan.hr.plan.run'].search([('employee_id', '=', self.employee.id)]))
        updated = self.api('PATCH', DEPARTURE.format(self.employee.id), json={'departure_date': '2026-12-15'})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()['departure_date'], '2026-12-15')
        self.assertEqual(str(self.employee.contract_date_end), '2026-12-15')

    def _future_leave(self):
        leave_type = self.env['hr.leave.type'].create({
            'name': 'Departure visibility leave', 'requires_allocation': False,
        })
        return self.env['hr.leave'].create({
            'employee_id': self.employee.id, 'holiday_status_id': leave_type.id,
            'request_date_from': '2027-02-01', 'request_date_to': '2027-02-02',
        })

    def _departure_allocation(self, start):
        return self.env['hr.leave.allocation'].create({
            'employee_id': self.employee.id,
            'holiday_status_id': self.env.ref('hr_holidays.leave_type_paid_time_off').id,
            'date_from': start, 'number_of_days': 5,
        })

    def _assert_visibility_refusal(self, response):
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)
        self.assertNotIn('details', response.json())
        self.employee.invalidate_recordset()
        self.assertFalse(self.employee.departure_date)
        self.assertFalse(self.employee.contract_date_end)

    def test_employee_manager_cannot_skip_hidden_future_leave(self):
        leave = self._future_leave()
        before = (leave.state, leave.date_from, leave.date_to)
        self.assertFalse(self.env['hr.leave'].with_user(self.manager).search([('id', '=', leave.id)]))
        self._login(self.manager)
        self._assert_visibility_refusal(self._register())
        leave.invalidate_recordset()
        self.assertTrue(leave.exists())
        self.assertEqual((leave.state, leave.date_from, leave.date_to), before)

    def _assert_hidden_allocation_blocks_departure(self, start):
        allocations = self._departure_allocation(start)
        before = [(row.id, row.date_from, row.date_to, row.state) for row in allocations]
        self.assertFalse(self.env['hr.leave.allocation'].with_user(self.manager).search([('id', 'in', allocations.ids)]))
        self._login(self.manager)
        self._assert_visibility_refusal(self._register())
        allocations.invalidate_recordset()
        self.assertEqual([(row.id, row.date_from, row.date_to, row.state) for row in allocations.exists()], before)

    def test_employee_manager_cannot_skip_hidden_future_allocations(self):
        self._assert_hidden_allocation_blocks_departure('2027-01-01')

    def test_employee_manager_cannot_skip_hidden_open_allocations(self):
        self._assert_hidden_allocation_blocks_departure('2026-01-01')

    def test_date_correction_cannot_skip_hidden_affected_leave_and_allocations(self):
        self._login(self.manager)
        self.assertEqual(self._register().status_code, 201)
        leave = self._future_leave()
        allocation = self._departure_allocation('2027-01-01')
        response = self.api('PATCH', DEPARTURE.format(self.employee.id), json={'departure_date': '2026-11-15'})
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)
        self.employee.invalidate_recordset()
        self.assertEqual(self.employee.departure_date, date(2026, 11, 30))
        self.assertEqual(self.employee.contract_date_end, date(2026, 11, 30))
        self.assertTrue(leave.exists())
        self.assertTrue(allocation.exists())

    def test_employee_without_departure_has_a_nullable_detail(self):
        self._login(self.manager)
        response = self.api('GET', DEPARTURE.format(self.employee.id))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {
            'employee': {'id': self.employee.id, 'name': 'Base Departure Employee'}, 'active': True,
            'departure_date': None, 'reason': None, 'description': None,
        })

    def test_employee_reader_is_refused_on_every_base_departure_route(self):
        self._login(self.reader)
        for method, path, payload in (
            ('GET', REASONS, None), ('GET', DEPARTURE.format(self.employee.id), None),
            ('POST', DEPARTURE.format(self.employee.id), {}),
            ('PATCH', DEPARTURE.format(self.employee.id), {'description': 'private'}),
        ):
            with self.subTest(method=method, path=path):
                response = self.api(method, path, **({'json': payload} if payload is not None else {}))
                self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)

    def test_payroll_reader_sees_date_and_reason_but_never_description(self):
        self._login(self.manager)
        self.assertEqual(self._register().status_code, 201)
        self._login(self.payroll_reader)
        response = self.api('GET', DEPARTURE.format(self.employee.id))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['departure_date'], '2026-11-30')
        self.assertEqual(response.json()['reason']['id'], self.reason.id)
        self.assertIsNone(response.json()['description'])
        self.assertEqual(self.api('GET', REASONS).status_code, 200)
        denied = self.api('PATCH', DEPARTURE.format(self.employee.id), json={'description': 'changed'})
        self.assertEqual((denied.status_code, denied.json()['code']), (403, 'forbidden'))

    def test_offboarding_reader_can_read_the_base_detail_and_register(self):
        self._login(self.manager)
        self.assertEqual(self._register().status_code, 201)
        self._login(self.offboarding_reader)
        detail = self.api('GET', DEPARTURE.format(self.employee.id))
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()['description'], 'معلومات خاصة')
        listing = self.api('GET', '/api/v1/hr/offboarding/departures')
        self.assertEqual(listing.status_code, 200, listing.text)
        item = next(row for row in listing.json()['items'] if row['employee']['id'] == self.employee.id)
        self.assertEqual(item['departure_date'], '2026-11-30')
        self.assertEqual(item['clearance'], {'run_id': None, 'done': 0, 'total': 0})

    def test_base_departure_rejects_plan_in_the_payload(self):
        self._login(self.manager)
        response = self._register(plan_id=self.env.ref('hr.offboarding_plan').id)
        self.assertEqual((response.status_code, response.json()['field']), (422, 'plan_id'), response.text)
        self.assertFalse(self.employee.departure_date)

    def test_body_employee_id_is_rejected_on_create_and_patch_without_mutation(self):
        other = self.make_employee('Departure body target')
        self._login(self.manager)
        for employee_id in (self.employee.id, other.id):
            with self.subTest(method='POST', employee_id=employee_id):
                response = self._register(employee_id=employee_id)
                self.assertEqual((response.status_code, response.json().get('code'), response.json().get('field')),
                                 (422, 'invalid', 'employee_id'), response.text)
                (self.employee | other).invalidate_recordset()
                self.assertFalse(self.employee.departure_date)
                self.assertFalse(other.departure_date)
                self.assertFalse(self.employee.contract_date_end)
                self.assertFalse(other.contract_date_end)
        self.assertEqual(self._register().status_code, 201)
        for employee_id in (self.employee.id, other.id):
            with self.subTest(method='PATCH', employee_id=employee_id):
                response = self.api('PATCH', DEPARTURE.format(self.employee.id), json={
                    'employee_id': employee_id, 'departure_date': '2026-12-15', 'description': 'Must not be saved',
                })
                self.assertEqual((response.status_code, response.json().get('code'), response.json().get('field')),
                                 (422, 'invalid', 'employee_id'), response.text)
                (self.employee | other).invalidate_recordset()
                self.assertEqual(self.employee.departure_date, date(2026, 11, 30))
                self.assertEqual(self.employee.contract_date_end, date(2026, 11, 30))
                self.assertNotIn('Must not be saved', self.employee.departure_description)
                self.assertFalse(other.departure_date)
                self.assertFalse(other.contract_date_end)

    def test_departure_description_accepts_only_text_when_present(self):
        self._login(self.manager)
        for description in (None, False, 0, [], {}):
            with self.subTest(method='POST', description=description):
                response = self._register(description=description)
                self.assertEqual((response.status_code, response.json()['field']), (422, 'description'), response.text)
        self.assertEqual(self._register().status_code, 201)
        for description in (None, False, 0, [], {}):
            with self.subTest(method='PATCH', description=description):
                response = self.api('PATCH', DEPARTURE.format(self.employee.id), json={'description': description})
                self.assertEqual((response.status_code, response.json()['field']), (422, 'description'), response.text)

    def test_base_departure_hides_a_branch_even_when_its_capabilities_are_pinned(self):
        branch = self.env['res.company'].create({'name': 'Departure branch', 'parent_id': self.env.company.id})
        foreign = self.env['hr.employee'].create({
            'name': 'Branch departure', 'company_id': branch.id, 'contract_date_start': '2024-01-01',
            'departure_date': '2026-11-30', 'departure_reason_id': self.reason.id,
            'departure_description': 'Branch private text',
        })
        assignment = self.env['liwan.access.assignment']
        self.offboarding_reader.company_ids = [(4, branch.id)]
        payroll_role = self.env['liwan.access.role'].with_company(branch).create({
            'key': 'departure_branch_payroll', 'name_ar': 'Branch payroll reader',
            'type': 'custom', 'assignable': True, 'company_id': branch.id,
            'permission_ids': [(6, 0, self.env['liwan.access.permission'].search([
                ('key', 'in', ['hr.employees.read', 'hr.payroll.read']),
            ]).ids)],
        })
        assignment.create({'user_id': self.offboarding_reader.id, 'role_id': payroll_role.id, 'company_id': branch.id})
        self._login(self.offboarding_reader)
        response = self.api('GET', DEPARTURE.format(foreign.id))
        self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'), response.text)
        self.assertNotIn('Branch private text', response.text)
        self.manager.company_ids = [(4, branch.id)]
        manager_role = self.env['liwan.access.role'].with_company(branch).create({
            'key': 'departure_branch_manager', 'name_ar': 'Branch employee manager',
            'type': 'custom', 'assignable': True, 'company_id': branch.id,
            'permission_ids': [(6, 0, self.env['liwan.access.permission'].search([
                ('key', 'in', ['hr.employees.read', 'hr.employees.manage']),
            ]).ids)],
        })
        assignment.create({'user_id': self.manager.id, 'role_id': manager_role.id, 'company_id': branch.id})
        self._login(self.manager)
        for method, payload in (('POST', {'departure_date': '2026-11-30', 'departure_reason_id': self.reason.id}),
                                ('PATCH', {'description': 'Must stay private'})):
            with self.subTest(method=method):
                response = self.api(method, DEPARTURE.format(foreign.id), json=payload)
                self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'), response.text)

    def test_base_departure_respects_the_hr_feature_gate(self):
        self._login(self.manager)
        set_hr_feature(self, 'hr.enabled', False)
        for method, path in (('GET', REASONS), ('GET', DEPARTURE.format(self.employee.id)),
                             ('POST', DEPARTURE.format(self.employee.id)), ('PATCH', DEPARTURE.format(self.employee.id))):
            with self.subTest(method=method, path=path):
                response = self.api(method, path, **({'json': {}} if method != 'GET' else {}))
                self.assertEqual((response.status_code, response.json()['code']), (403, 'feature_not_included'), response.text)
