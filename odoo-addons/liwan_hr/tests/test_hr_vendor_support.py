# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from odoo import Command
from odoo.exceptions import AccessDenied
from odoo.tests import new_test_user, tagged

from .common import make_archivable
from .leave_approval_case import (
    PROCESS,
    STAGE_OFFICERS,
    LeaveApprovalCase,
    next_monday,
)
from odoo.addons.liwan_api.tests.support_settings import (
    SupportApprovalAsserts,
    allow_support_approvals,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.liwan_hr.models.expense_constants import KIND as EXPENSE_KIND
from odoo.addons.liwan_hr.models.hr_employee import LEAVE_MANAGER_MARKER
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SUPPORT_PASSWORD = 'hr_support_pass_123'
MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.28.0' / 'post-vendor-support-groups.py'
CONTENT_ROUTES = (
    '/api/v1/hr/employees', '/api/v1/hr/departments', '/api/v1/hr/leave/settings', '/api/v1/hr/warnings',
    '/api/v1/hr/insurance/plans', '/api/v1/hr/payroll/runs', '/api/v1/hr/expenses/settings',
)


@tagged('post_install', '-at_install', 'liwan')
class TestHrVendorSupport(SupportApprovalAsserts, LeaveApprovalCase):
    """Vendor support administers HR while the switch is on, and is never one of the customer's own deciders."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.set_support_access(True)
        cls.support = new_test_user(
            cls.env, login='hr_support_live', password=SUPPORT_PASSWORD, groups='liwan_core.group_vendor_support',
            company_id=cls.env.company.id, company_ids=[Command.set(cls.env.company.ids)],
        )
        cls.seeded_support = cls.env.ref('base.user_admin')

    @classmethod
    def set_support_access(cls, enabled):
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': enabled})

    def test_support_opens_every_hr_section_and_writes_a_department(self):
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        for path in CONTENT_ROUTES:
            result = self.api('GET', path)
            self.assertEqual(result.status_code, 200, f'{path}: {result.text}')
        created = self.api('POST', '/api/v1/hr/departments', json={'name': 'Support department'})
        self.assertEqual(created.status_code, 201, created.text)

    def test_support_manages_employees_without_reading_their_documents(self):
        """Managing employees opens the employee document context to HR; documents stay closed to support (#729)."""
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        self.assertEqual(self.api('GET', f'/api/v1/hr/employees/{self.staff.id}').status_code, 200)
        refused = self.api('GET', f'/api/v1/document-contexts/employee/{self.staff.id}')
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'), refused.text)
        self.assertFalse(self.env['liwan.document'].with_user(self.support)._liwan_actor_allows('read'))

    # --- accounts belong to the customer's own administrators ----------------------------------------------

    def support_employee(self, name, user=None):
        employee = self.env['hr.employee'].create({
            'name': name, 'user_id': user.id if user else False, 'company_id': self.env.company.id,
        })
        return make_archivable(self.env, employee)

    def test_support_gives_no_employee_an_account(self):
        employee = self.env['hr.employee'].create({
            'name': 'No account', 'work_email': 'no.account@example.com', 'company_id': self.env.company.id,
        })
        assignments = [{
            'role_id': self.env.ref('liwan_core.role_employee').id, 'scope': {'kind': 'company', 'id': self.env.company.id},
        }]
        payload = {'employee_id': employee.id, 'login': 'no.account@example.com', 'assignments': assignments}
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        for method, path, body in (
            ('GET', '/api/v1/admin/employee-accounts/candidates', None),
            ('POST', '/api/v1/admin/employee-accounts', payload),
        ):
            refused = self.api(method, path, json=body)
            self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'), refused.text)
        self.patch(type(self.service), '_liwan_has_capability', lambda *args, **kwargs: True)
        with self.assertRaises(LiwanAccessRule) as caught:
            self.service.with_user(self.support)._liwan_grant_employee_account(employee.id, payload['login'], assignments)
        self.assertEqual((caught.exception.code, caught.exception.status), ('forbidden', 403))
        # The link itself is raw SQL, which no ORM fence sees.
        for service in (self.service.with_user(self.support), self.service.with_user(self.support).sudo()):
            with self.assertRaises(LiwanAccessRule) as caught:
                service._liwan_link_employee(employee.id, self.bystander.id)
            self.assertEqual(caught.exception.code, 'forbidden')
        employee.invalidate_recordset(['user_id'])
        self.assertFalse(employee.user_id)

    def test_support_archives_an_employee_and_leaves_the_account_open(self):
        administrator = self._user('hr_support_admin', 'Administrator', ['liwan_core.role_system_admin'])
        user = self._user('hr_support_leaver', 'Leaver', ['liwan_core.role_employee'])
        closed = self._user('hr_support_closed', 'Closed before', ['liwan_core.role_employee'])
        closed.active = False
        leaver = self.support_employee('Leaver with an account', user)
        others = self.support_employee('Leaver without an account') | self.support_employee('Leaver, closed account', closed)

        def account():
            self.env.invalidate_all()
            return (
                user.active, user.login, user.email, user.group_ids, user.company_ids, user.liwan_access_version,
                user.liwan_session_version, user.liwan_access_assignment_ids,
            )
        before = account()
        entries = self.env['liwan.access.audit'].search([])
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        for employee in leaver | others:
            archived = self.api('POST', f'/api/v1/hr/employees/{employee.id}/archive', json={})
            self.assertEqual(archived.status_code, 200, archived.text)
            self.env.invalidate_all()
            self.assertFalse(employee.active)
        self.assertEqual(account(), before)
        self.assertEqual((leaver.user_id, closed.active), (user, False))
        entry = self.env['liwan.access.audit'].search([]) - entries
        kept = {'active': True, 'employee_id': leaver.id}
        self.assertEqual((entry.action, entry.actor_id), ('employee.archived_access_kept', self.support))
        self.assertEqual((entry.target_type, entry.target_id, entry.before, entry.after), ('user', user.id, kept, kept))
        bells = self.env['mail.message'].search([('liwan_notification_kind', '=', 'employee.archived_access_kept')])
        self.assertIn(administrator.partner_id, bells.notified_partner_ids)
        self.assertNotIn(self.support.partner_id, bells.notified_partner_ids)
        # The holder still signs in, which is what the administrators are told.
        self.login_as(user)
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 200)

    def register_departure(self, employee, departure_date):
        return self.api('POST', '/api/v1/hr/offboarding/departures', json={
            'employee_id': employee.id, 'departure_date': departure_date.isoformat(),
            'departure_reason_id': self.env.ref('hr.departure_resigned').id, 'description': 'Resigned',
        })

    def assert_departure_refused(self, response):
        body = response.json()
        self.assertEqual((response.status_code, body['code']), (403, 'support_cannot_decide'), response.text)
        # The client words the refusal by its reason; the server's own text says the same.
        self.assertEqual(body['details'], {'reason': 'departure_needs_customer_hr'})
        self.assertIn("The customer's own HR staff record it.", body['message'])

    def test_support_records_no_departure_that_ends_a_leave(self):
        """Stock cancels, shortens or deletes a leave that outlasts the departure; the switch opens settings, no decision."""
        leave = self.file_leave(days=3)
        first_day = leave.request_date_from
        allow_support_approvals(self.env)
        for label, departure_date in (
            ('before the leave', first_day - timedelta(days=3)), ('inside the leave', first_day + timedelta(days=1)),
        ):
            with self.subTest(departure=label):
                self.authenticate(self.support.login, SUPPORT_PASSWORD)
                refused = self.register_departure(self.staff, departure_date)
                self.assert_departure_refused(refused)
        self.env.invalidate_all()
        self.assertFalse(self.staff.departure_date)
        self.assertEqual((leave.state, leave.request_date_to), ('confirm', first_day + timedelta(days=2)))
        self.login_as(self.officer)
        recorded = self.register_departure(self.staff, first_day - timedelta(days=3))
        self.assertEqual(recorded.status_code, 201, recorded.text)
        self.env.invalidate_all()
        self.assertFalse(leave.exists())

    def departure_with_a_leave_that_ends(self, days_after):
        """Support records a departure DAYS_AFTER the last day of a pending leave, which stock leaves alone."""
        leave = self.file_leave()
        days = (leave.request_date_from, leave.request_date_to)
        departure_date = leave.request_date_to + timedelta(days=days_after)
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        recorded = self.register_departure(self.staff, departure_date)
        self.assertEqual(recorded.status_code, 201, recorded.text)
        self.env.invalidate_all()
        self.assertEqual((self.staff.departure_date, leave.state), (departure_date, 'confirm'))
        self.assertEqual((leave.request_date_from, leave.request_date_to), days)
        self.assertEqual(self.approval_request(leave).state, 'pending')
        self.assertTrue(self.employee.active)

    def test_support_records_a_departure_without_coming_leaves(self):
        self.departure_with_a_leave_that_ends(days_after=7)

    def test_support_records_a_departure_on_the_last_day_of_a_leave(self):
        self.departure_with_a_leave_that_ends(days_after=0)

    def allocation(self, date_from):
        allocation = self.env['hr.leave.allocation'].create({
            'employee_id': self.staff.id, 'holiday_status_id': self.annual.id, 'number_of_days': 5, 'date_from': date_from,
        })
        if allocation.state != 'validate':
            allocation.action_approve()
        return allocation

    def test_support_records_no_departure_that_deletes_a_balance(self):
        """Stock deletes a balance that starts after the departure; only the customer's own HR staff take it back."""
        departure_date = next_monday(0)
        coming = self.allocation(departure_date + timedelta(days=1))
        balances = self.env['hr.leave.allocation'].search([('employee_id', '=', self.staff.id)])
        before = balances.mapped(lambda balance: (balance.id, balance.date_from, balance.date_to, balance.state))
        allow_support_approvals(self.env)
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        refused = self.register_departure(self.staff, departure_date)
        self.assert_departure_refused(refused)
        self.env.invalidate_all()
        self.assertFalse(self.staff.departure_date)
        self.assertEqual(
            balances.exists().mapped(lambda balance: (balance.id, balance.date_from, balance.date_to, balance.state)), before,
        )
        self.login_as(self.officer)
        recorded = self.register_departure(self.staff, departure_date)
        self.assertEqual(recorded.status_code, 201, recorded.text)
        self.env.invalidate_all()
        self.assertFalse(coming.exists())
        self.assertEqual(set((balances - coming).mapped('date_to')), {departure_date})

    def test_a_departure_that_only_end_dates_open_balances_is_recorded(self):
        """A balance that starts on the departure day has started: stock end-dates it like the others."""
        departure_date = next_monday(0)
        for user, password in ((self.support, SUPPORT_PASSWORD), (self.officer, f'{self.officer.login}_pass_123')):
            with self.subTest(recorded_by=user.login), closing(self.env.cr.savepoint()):
                started = self.allocation(departure_date)
                balances = self.env['hr.leave.allocation'].search([('employee_id', '=', self.staff.id)])
                self.assertGreater(len(balances), 1)
                self.env.flush_all()
                self.authenticate(user.login, password)
                recorded = self.register_departure(self.staff, departure_date)
                self.assertEqual(recorded.status_code, 201, recorded.text)
                self.env.invalidate_all()
                self.assertTrue(started.exists())
                self.assertEqual(set(balances.mapped('date_to')), {departure_date})
            self.env.invalidate_all()

    def test_support_reads_the_branch_switches_and_changes_neither(self):
        Strict = self.env['liwan.access.branch.strict']
        before = Strict.search([]).mapped('scope')
        # Both write capabilities are carried, so the fence is what refuses.
        self.assertLessEqual({'hr.employees.manage', 'hr.payroll.config'}, self.service._liwan_capability_keys(self.support))
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        for scope, path in (('hr', '/api/v1/hr/branch-strictness'), ('payroll', '/api/v1/hr/payroll/branch-strictness')):
            with self.subTest(scope=scope):
                read = self.api('GET', path)
                self.assertEqual(read.status_code, 200, read.text)
                refused = self.api('PATCH', path, json={'enabled': not read.json()['enabled']})
                self.assertEqual(
                    (refused.status_code, refused.json()['code']), (403, 'forbidden'), refused.text,
                )
        self.env.invalidate_all()
        self.assertEqual(Strict.search([]).mapped('scope'), before)

    def test_support_redirects_no_sign_in_email(self):
        user = new_test_user(
            self.env, login='hr_support_target@example.com', email='hr_support_target@example.com',
            groups='liwan_core.group_employee', company_id=self.env.company.id,
        )
        linked = self.support_employee('Employee with an account', user)
        plain = self.support_employee('Employee without an account')
        email = linked.work_email
        path = f'/api/v1/hr/employees/{linked.id}'
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        for value in ('redirected@example.com', ''):
            refused = self.api('PATCH', path, json={'work_email': value})
            self.assertEqual(
                (refused.status_code, refused.json()['code']), (403, 'forbidden'), refused.text,
            )
        for sudo in (False, True):
            employee = linked.with_user(self.support)
            employee = employee.sudo() if sudo else employee
            for method in (employee.write, employee._liwan_write):
                with self.subTest(method=method.__name__, sudo=sudo), self.assertRaises(LiwanAccessRule) as caught:
                    method({'work_email': 'redirected@example.com'})
                self.assertEqual(caught.exception.code, 'forbidden')
        self.env.invalidate_all()
        self.assertEqual((linked.work_email, user.email), (email, email))
        unchanged = self.api('PATCH', path, json={'work_email': email, 'job_title': 'Accountant'})
        self.assertEqual(unchanged.status_code, 200, unchanged.text)
        # The switch opens approval settings, never an account.
        allow_support_approvals(self.env)
        still = self.api('PATCH', path, json={'work_email': 'redirected@example.com'})
        self.assertEqual((still.status_code, still.json()['code']), (403, 'forbidden'), still.text)
        edited = self.api('PATCH', f'/api/v1/hr/employees/{plain.id}', json={'work_email': 'plain@example.com'})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.login_as(self.officer)
        changed = self.api('PATCH', path, json={'work_email': 'moved.by.hr@example.com'})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.env.invalidate_all()
        self.assertEqual(user.email, 'moved.by.hr@example.com')

    def test_support_redirects_no_sign_in_email_through_recruitment(self):
        """Stock writes an applicant's email, and a hired employee's work email, onto the existing contact."""
        email = 'hr_support_applicant@example.com'
        user = new_test_user(
            self.env, login=email, email=email, groups='liwan_core.group_employee', company_id=self.env.company.id,
        )
        self.env.company.email = 'office@example.com'
        department = self.env['hr.department'].create({'name': 'Hiring', 'company_id': self.env.company.id})
        job = self.env['hr.job'].create({
            'name': 'Support hire', 'department_id': department.id, 'company_id': self.env.company.id,
        })
        applicants = '/api/v1/hr/recruitment/applicants'
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        created = self.api('POST', applicants, json={'partner_name': user.name, 'job_id': job.id, 'email_from': email})
        self.assertEqual(created.status_code, 201, created.text)
        applicant = self.env['hr.applicant'].browse(created.json()['id'])
        self.assertEqual(applicant.partner_id, user.partner_id)
        path = f'{applicants}/{applicant.id}'
        for method, url, body in (
            ('PATCH', path, {'email_from': 'redirected@example.com'}),
            ('POST', f'{path}/hire', {}),
        ):
            refused = self.api(method, url, json=body)
            self.assertEqual(
                (refused.status_code, refused.json()['code']), (403, 'forbidden'), refused.text,
            )
        self.env.invalidate_all()
        self.assertEqual(user.email, email)
        self.assertFalse(applicant.employee_id)
        # A contact without an account is still edited and hired.
        other = self.api('POST', applicants, json={
            'partner_name': 'Newcomer', 'job_id': job.id, 'email_from': 'newcomer@example.com',
        })
        self.assertEqual(other.status_code, 201, other.text)
        other_path = f"{applicants}/{other.json()['id']}"
        edited = self.api('PATCH', other_path, json={'email_from': 'newcomer.moved@example.com'})
        self.assertEqual(edited.status_code, 200, edited.text)
        hired = self.api('POST', f'{other_path}/hire', json={})
        self.assertEqual(hired.status_code, 200, hired.text)

    def test_support_hires_nobody_onto_the_contact_of_an_account(self):
        """Stock leaves a contact two employees share out of the work email: the second hire would keep another address."""
        email = 'hr_support_twice@example.com'
        user = new_test_user(
            self.env, login=email, email=email, groups='liwan_core.group_employee', company_id=self.env.company.id,
        )
        # Without a company email stock hires on the applicant's own address, which changes nothing on the contact.
        self.env.company.email = False
        department = self.env['hr.department'].create({'name': 'Hiring twice', 'company_id': self.env.company.id})
        job = self.env['hr.job'].create({
            'name': 'Support hires twice', 'department_id': department.id, 'company_id': self.env.company.id,
        })
        applicants = '/api/v1/hr/recruitment/applicants'
        self.authenticate(self.support.login, SUPPORT_PASSWORD)

        def apply(name, address):
            created = self.api('POST', applicants, json={'partner_name': name, 'job_id': job.id, 'email_from': address})
            self.assertEqual(created.status_code, 201, created.text)
            return self.env['hr.applicant'].browse(created.json()['id'])

        def assert_hire_refused(applicant):
            refused = self.api('POST', f'{applicants}/{applicant.id}/hire', json={})
            self.assertEqual(
                (refused.status_code, refused.json()['code']), (403, 'forbidden'), refused.text,
            )
            self.env.invalidate_all()
            self.assertFalse(applicant.employee_id)

        def assert_hired(applicant):
            hired = self.api('POST', f'{applicants}/{applicant.id}/hire', json={})
            self.assertEqual(hired.status_code, 200, hired.text)
            self.env.invalidate_all()
            self.assertEqual(applicant.employee_id.work_contact_id, applicant.partner_id)

        first, second = apply(user.name, email), apply(user.name, email)
        self.assertEqual((first.partner_id, second.partner_id), (user.partner_id, user.partner_id))
        for applicant in (first, second):
            assert_hire_refused(applicant)
        self.login_as(self.officer)
        assert_hired(first)
        # The contact has an employee now, so the next hire would store the company's address and write no contact.
        self.env.company.email = 'office@example.com'
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        assert_hire_refused(second)
        assert_hired(apply('Newcomer hired by support', 'newcomer.twice@example.com'))
        self.login_as(self.officer)
        assert_hired(second)

    def test_support_creates_no_employee_on_the_contact_of_another_account(self):
        user = new_test_user(
            self.env, login='hr_support_contact', groups='liwan_core.group_employee', company_id=self.env.company.id,
        )
        contact = self.env['res.partner'].create({'name': 'Contact without an account'})
        Employee = self.env['hr.employee'].with_user(self.support)
        for model in (Employee, Employee.sudo()):
            for method in (model.create, model._liwan_create):
                with self.subTest(method=method.__name__, sudo=model.env.su):
                    with self.assertRaises(LiwanAccessRule) as caught:
                        method({'name': 'On an account', 'work_contact_id': user.partner_id.id})
                    self.assertEqual(caught.exception.code, 'forbidden')
        for allowed in (contact, self.support.partner_id):
            employee = Employee.create({'name': 'Allowed contact', 'work_contact_id': allowed.id})
            self.assertEqual(employee.work_contact_id, allowed)
        self.assertTrue(Employee.create({'name': 'New contact'}).work_contact_id)
        by_customer = self.env['hr.employee'].with_user(self.officer).create({
            'name': 'By the customer', 'work_contact_id': user.partner_id.id,
        })
        self.assertEqual(by_customer.work_contact_id, user.partner_id)

    def test_support_changes_no_tie_between_an_employee_and_an_account(self):
        """Each row is refused to support and changes something for the customer's HR officer."""
        def account(name):
            return new_test_user(
                self.env, login=f'hr_tie_{name}', email=f'hr_tie_{name}@example.com', groups='liwan_core.group_employee',
                company_id=self.env.company.id,
            )
        user, free = account('linked'), account('free')
        linked, plain = self.env['hr.employee'].create([
            {'name': 'Linked', 'user_id': user.id, 'company_id': self.env.company.id},
            {'name': 'Plain', 'company_id': self.env.company.id},
        ])
        job = self.env['hr.job'].create({'name': 'Interviewed', 'company_id': self.env.company.id})
        taken = self.env['resource.resource'].create(
            {'name': 'Taken', 'user_id': free.id, 'company_id': self.env.company.id},
        )
        interviewers = self.env.ref('hr_recruitment.group_hr_recruitment_interviewer')

        def state():
            self.env.flush_all()
            self.env.invalidate_all()
            return (
                linked.exists().user_id, plain.user_id, linked.resource_id.user_id, linked.exists().work_contact_id,
                plain.work_contact_id, linked.exists().work_email, user.email, interviewers in free.group_ids,
            )
        rows = [
            ('work email', linked, {'work_email': 'moved.tie@example.com'}),
            ('contact of an account', plain, {'work_contact_id': free.partner_id.id}),
            ('contact of a linked employee', linked, {'work_contact_id': plain.work_contact_id.id}),
            ('interviewer group', job, {'interviewer_ids': [Command.link(free.id)]}),
        ]
        # Without sudo the field rules of the employee and of its resource refuse everyone these three first.
        elevated_rows = [
            ('link', plain, {'user_id': free.id}),
            ('unlink', linked, {'user_id': False}),
            ('resource', linked.resource_id, {'user_id': False}),
            ('resource of an account', plain, {'resource_id': taken.id}),
        ]
        before = state()
        support = self.env(user=self.support.id)
        for env, checked in ((support, rows), (support(su=True), rows + elevated_rows)):
            for label, record, vals in checked:
                with self.subTest(refused=label, sudo=env.su):
                    with self.assertRaises(LiwanAccessRule) as caught:
                        record.with_env(env).write(vals)
                    self.assertEqual((caught.exception.code, caught.exception.status), ('forbidden', 403))
                    self.assertEqual(state(), before)
            with self.subTest(refused='delete', sudo=env.su), self.assertRaises(LiwanAccessRule) as caught:
                linked.with_env(env).unlink()
            self.assertEqual(caught.exception.code, 'forbidden')
        officer = self.env(user=self.officer.id, su=True)
        for label, record, vals in rows + elevated_rows:
            with self.subTest(allowed=label):
                with closing(self.env.cr.savepoint()):
                    record.with_env(officer).write(vals)
                    self.assertNotEqual(state(), before)
                self.env.invalidate_all()
                self.env.registry.clear_all_caches()
        linked.with_env(officer).unlink()
        self.assertFalse(linked.exists())

    # --- who approves an employee's requests belongs to the customer ----------------------------------------

    def test_support_names_no_manager_while_the_switch_is_off(self):
        responsible = self.env.ref('hr_holidays.group_hr_holidays_responsible')
        employee = self.support_employee('Managed by nobody yet')
        department = self.env['hr.department'].create({
            'name': 'Managed', 'company_id': self.env.company.id, 'manager_id': self.manager_employee.id,
        })
        bystander, manager = self.bystander_employee, self.manager_employee
        employees, departments = '/api/v1/hr/employees', '/api/v1/hr/departments'
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        for label, method, path, body in (
            ('manager of an employee', 'PATCH', f'{employees}/{employee.id}', {'parent_id': bystander.id}),
            ('new employee with another manager', 'POST', employees, {
                'name': 'New', 'department_id': department.id, 'parent_id': bystander.id,
            }),
            ('manager of a department', 'PATCH', f'{departments}/{department.id}', {'manager_id': bystander.id}),
            ('department without its manager', 'PATCH', f'{departments}/{department.id}', {'manager_id': None}),
            ('new department with a manager', 'POST', departments, {'name': 'New', 'manager_id': manager.id}),
            ('department that has a manager', 'DELETE', f'{departments}/{department.id}', None),
        ):
            with self.subTest(refused=label):
                self.assert_approval_refused(self.api(method, path, json=body), label)
        for su in (False, True):
            env = self.env(user=self.support.id, su=su)
            for label, record, vals in (
                ('manager', employee, {'parent_id': bystander.id}),
                ('time-off approver', employee, {'leave_manager_id': self.bystander.id}),
                ('officers of a leave type', self.annual, {'responsible_ids': [Command.link(self.bystander.id)]}),
                ('validation of a leave type', self.annual, {'leave_validation_type': 'no_validation'}),
            ):
                with self.subTest(refused=label, sudo=su):
                    self.assert_approval_refused_in_orm(lambda: record.with_env(env).write(vals), label)
        self.env.invalidate_all()
        self.assertFalse(employee.parent_id | department.member_ids)
        self.assertEqual(department.manager_id, manager)
        self.assertNotIn(responsible, self.bystander.group_ids)
        self.assertFalse(self.support_entries())

    def test_support_changes_no_leave_approval_process_while_the_switch_is_off(self):
        process = self.process
        before = (process.id, process.revision, process.step_ids.ids)
        edited = {'process_id': process.id, 'revision': process.revision, 'name': 'By support', 'steps': [STAGE_OFFICERS]}
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        self.assertEqual(self.api('GET', PROCESS).status_code, 200)
        self.assert_approval_refused(self.api('PATCH', f'{PROCESS}/editor', json=edited))
        self.assert_approval_refused(self.api('DELETE', PROCESS, json={'revision': process.revision}))
        self.env.invalidate_all()
        self.assertEqual((self.process.id, self.process.revision, self.process.step_ids.ids), before)
        self.archive_process()
        self.env.flush_all()
        self.assert_approval_refused(self.api('POST', f'{PROCESS}/default', json={}))
        self.assertFalse(self.process)
        allow_support_approvals(self.env)
        created = self.api('POST', f'{PROCESS}/default', json={})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertTrue(self.process)

    def test_support_names_no_interviewer_and_no_negative_balance(self):
        """An interviewer reads the applicants; a negative cap lets an employee take more than the balance."""
        recruiter, other = (
            new_test_user(
                self.env, login=f'hr_{name}', groups='base.group_user,hr_recruitment.group_hr_recruitment_user',
                company_id=self.env.company.id,
            ) for name in ('recruiter', 'other_recruiter')
        )
        job = self.env['hr.job'].create({
            'name': 'Interviewed', 'company_id': self.env.company.id, 'interviewer_ids': [Command.set(other.ids)],
        })
        applicant = self.env['hr.applicant'].create({'partner_name': 'Interviewed', 'job_id': job.id})
        name_recruiter = {'interviewer_ids': [Command.link(recruiter.id)]}
        # Stock holds that a cap above zero comes with the switch of the type, so both are sent.
        negative = {'allows_negative': True, 'max_allowed_negative': 5}
        for su in (False, True):
            env = self.env(user=self.support.id, su=su)
            for label, call in (
                ('interviewer of a job', lambda: job.with_env(env).write(name_recruiter)),
                ('job without its interviewer', lambda: job.with_env(env).write({'interviewer_ids': [Command.clear()]})),
                ('new job with an interviewer', lambda: env['hr.job'].create({'name': 'New', **name_recruiter})),
                ('interviewer of an applicant', lambda: applicant.with_env(env).write(name_recruiter)),
                ('new applicant with an interviewer', lambda: env['hr.applicant'].create({
                    'partner_name': 'New', 'job_id': job.id, **name_recruiter,
                })),
                ('negative balance', lambda: self.annual.with_env(env).write(negative)),
                ('negative balance limit', lambda: self.annual.with_env(env).write({'max_allowed_negative': 3})),
                ('new type with a negative balance', lambda: env['hr.leave.type'].sudo().create({'name': 'New', **negative})),
            ):
                with self.subTest(refused=label, sudo=su), closing(self.env.cr.savepoint()):
                    self.assert_approval_refused_in_orm(call, label)
        self.env.invalidate_all()
        self.assertEqual((job.interviewer_ids, applicant.interviewer_ids.ids), (other, []))
        self.assertFalse(self.annual.allows_negative)
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        support = self.env(user=self.support.id, su=True)
        job.with_env(support).write(name_recruiter)
        applicant.with_env(support).write(name_recruiter)
        self.annual.with_env(support).write(negative)
        self.assertEqual((job.interviewer_ids, applicant.interviewer_ids), (recruiter | other, recruiter))
        self.assertEqual(
            {entry.after['model'] for entry in self.support_entries()}, {'hr.job', 'hr.applicant', 'hr.leave.type'},
        )
        # The switch opens settings, never an account: somebody without the interviewer group would be given it.
        with self.assertRaises(LiwanAccessRule) as caught, self.env.cr.savepoint():
            job.with_env(support).write({'interviewer_ids': [Command.link(self.bystander.id)]})
        self.assertEqual((caught.exception.code, caught.exception.status), ('forbidden', 403))
        self.env.invalidate_all()
        self.assertNotIn(self.env.ref('hr_recruitment.group_hr_recruitment_interviewer'), self.bystander.group_ids)

    def test_support_removes_no_leave_balance_limit(self):
        leave_type = self.env['hr.leave.type'].create({'name': 'Limited', 'requires_allocation': True})
        self.env.flush_all()
        env = self.env(user=self.support.id, su=True)
        with self.subTest(path='change'):
            self.assert_approval_refused_in_orm(
                lambda: leave_type.with_env(env).write({'requires_allocation': False}),
            )
        with self.subTest(path='create'):
            self.assert_approval_refused_in_orm(
                lambda: env['hr.leave.type'].create({'name': 'Unlimited', 'requires_allocation': False}),
            )
        self.env.invalidate_all()
        self.assertTrue(leave_type.requires_allocation)
        # The customer's own people still decide it.
        leave_type.with_env(self.env(user=self.officer.id, su=True)).write({'requires_allocation': False})
        self.assertFalse(leave_type.requires_allocation)
        self.assertFalse(self.support_entries())

    def test_support_restores_no_leave_type_with_an_exemption(self):
        exempt = self.env['hr.leave.type'].create([
            {'name': name, 'active': False, **vals} for name, vals in (
                ('No balance', {'requires_allocation': False}),
                ('Negative balance', {'allows_negative': True, 'max_allowed_negative': 5}),
                ('No validation', {'leave_validation_type': 'no_validation'}),
                ('No validation of the balance', {'allocation_validation_type': 'no_validation'}),
            )
        ])
        plain = self.env['hr.leave.type'].create({
            'name': 'Plain', 'active': False, 'responsible_ids': [Command.link(self.officer.id)],
        })
        self.env.flush_all()
        support = self.env(user=self.support.id, su=True)
        for leave_type in exempt:
            for su in (False, True):
                env = self.env(user=self.support.id, su=su)
                with self.subTest(refused=leave_type.name, sudo=su):
                    self.assert_approval_refused_in_orm(lambda: leave_type.with_env(env).write({'active': True}), leave_type.name)
        self.env.invalidate_all()
        self.assertFalse(any(exempt.mapped('active')))
        plain.with_env(support).write({'active': True})
        self.assertTrue(plain.active)
        # The customer's own people restore an exemption, and support may still archive it.
        exempt.with_env(self.env(user=self.officer.id, su=True)).write({'active': True})
        self.assertTrue(all(exempt.mapped('active')))
        (exempt | plain).with_env(support).write({'active': False})
        self.assertFalse(any((exempt | plain).mapped('active')))
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        exempt[0].with_env(support).write({'active': True})
        self.assertEqual(self.support_entries().after['values'], {'active': True})

    def test_support_deletes_no_manager(self):
        """The foreign key would empty the manager of an employee or a department without a write."""
        def employee(name, **vals):
            return self.env['hr.employee'].create({'name': name, 'company_id': self.env.company.id, **vals})
        nobody, leader, head, former = (employee(name) for name in ('Nobody', 'Leader', 'Head', 'Former leader'))
        member = employee('Member', parent_id=leader.id)
        department = self.env['hr.department'].create({
            'name': 'Headed', 'company_id': self.env.company.id, 'manager_id': head.id,
        })
        retired = self.support_employee('Retired')
        retired.parent_id = former
        retired.action_archive()
        self.env.flush_all()
        support = self.env(user=self.support.id, su=True)
        for manager in (leader, head, former):
            for su in (False, True):
                env = self.env(user=self.support.id, su=su)
                with self.subTest(refused=manager.name, sudo=su), closing(self.env.cr.savepoint()):
                    self.assert_approval_refused_in_orm(lambda: manager.with_env(env).unlink(), manager.name)
        self.env.invalidate_all()
        self.assertEqual((member.parent_id, department.manager_id, retired.parent_id), (leader, head, former))
        nobody.with_env(support).unlink()
        self.assertFalse(nobody.exists())
        # The customer's own people still delete a manager.
        leader.with_env(self.env(user=self.officer.id, su=True)).unlink()
        self.env.invalidate_all()
        self.assertFalse(leader.exists() | member.parent_id)
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        head_id = head.id
        head.with_env(support).unlink()
        self.env.invalidate_all()
        self.assertFalse(department.manager_id)
        entry = self.support_entries()
        self.assertEqual((entry.before, entry.after['values']), (
            {'model': 'hr.department', 'record_id': department.id, 'values': {'manager_id': head_id}}, {'manager_id': None},
        ))

    def test_support_recruits_and_adds_a_leave_type_that_name_nobody(self):
        jobs, applicants = '/api/v1/hr/recruitment/jobs', '/api/v1/hr/recruitment/applicants'
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        job = self.api('POST', jobs, json={'name': 'Opened by support'})
        self.assertEqual(job.status_code, 201, job.text)
        renamed = self.api('PATCH', f"{jobs}/{job.json()['id']}", json={'name': 'Renamed by support'})
        self.assertEqual(renamed.status_code, 200, renamed.text)
        applied = self.api('POST', applicants, json={
            'partner_name': 'Plain', 'job_id': job.json()['id'], 'email_from': 'plain.applicant@example.com',
        })
        self.assertEqual(applied.status_code, 201, applied.text)
        path = f"{applicants}/{applied.json()['id']}"
        edited = self.api('PATCH', path, json={'partner_name': 'Plain applicant'})
        self.assertEqual(edited.status_code, 200, edited.text)
        hired = self.api('POST', f'{path}/hire', json={})
        self.assertEqual(hired.status_code, 200, hired.text)
        self.assertTrue(self.env['hr.applicant'].browse(applied.json()['id']).employee_id)
        # No route adds a leave type and no access right lets support do it, so sudo() is the only way there.
        leave_type = self.env['hr.leave.type'].with_user(self.support).sudo().create({'name': 'Study leave'})
        leave_type.write({'name': 'Exam leave', 'allows_negative': False, 'max_allowed_negative': 0})
        self.assertEqual((leave_type.name, leave_type.leave_validation_type), ('Exam leave', 'both'))
        self.assertFalse(self.support_entries())

    def test_support_adds_employees_and_departments_that_name_nobody_new(self):
        """The customer already chose the manager of the department, so a new employee under them names nobody."""
        department = self.env['hr.department'].create({
            'name': 'Managed', 'company_id': self.env.company.id, 'manager_id': self.manager_employee.id,
        })
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        for name, extra in (
            ('Without a manager', {'department_id': department.id}),
            ('Under the manager of the department', {'department_id': department.id, 'parent_id': self.manager_employee.id}),
            ('With a work email', {'work_email': 'new.employee@example.com'}),
        ):
            with self.subTest(employee=name):
                created = self.api('POST', '/api/v1/hr/employees', json={'name': name, **extra})
                self.assertEqual(created.status_code, 201, created.text)
        path = f'/api/v1/hr/departments/{department.id}'
        renamed = self.api('PATCH', path, json={'name': 'Renamed', 'manager_id': self.manager_employee.id})
        self.assertEqual(renamed.status_code, 200, renamed.text)
        new = self.api('POST', '/api/v1/hr/departments', json={'name': 'No manager'})
        self.assertEqual(new.status_code, 201, new.text)
        self.assertEqual(self.api('DELETE', f"/api/v1/hr/departments/{new.json()['id']}").status_code, 204)
        moved = self.support_employee('Moves department')
        patched = self.api('PATCH', f'/api/v1/hr/employees/{moved.id}', json={'department_id': department.id, 'job_title': 'Clerk'})
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertFalse(self.support_entries())

    def test_support_hires_into_a_department_with_a_manager(self):
        """Stock names the department's manager on the new employee and writes the work email a second time."""
        department = self.env['hr.department'].create({
            'name': 'Hires', 'company_id': self.env.company.id, 'manager_id': self.manager_employee.id,
        })
        job = self.env['hr.job'].create({
            'name': 'Hired by support', 'department_id': department.id, 'company_id': self.env.company.id,
        })
        applicants = '/api/v1/hr/recruitment/applicants'
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        for company_email in ('office@example.com', False):
            with self.subTest(company_email=company_email):
                self.env.company.email = company_email
                self.env.flush_all()
                address = f'newcomer.{bool(company_email)}@example.com'
                applied = self.api('POST', applicants, json={'partner_name': 'Newcomer', 'job_id': job.id, 'email_from': address})
                self.assertEqual(applied.status_code, 201, applied.text)
                hired = self.api('POST', f"{applicants}/{applied.json()['id']}/hire", json={})
                self.assertEqual(hired.status_code, 200, hired.text)
                employee = self.env['hr.applicant'].browse(applied.json()['id']).employee_id
                self.env.invalidate_all()
                self.assertEqual((employee.parent_id, employee.leave_manager_id), (self.manager_employee, self.manager_user))
                self.assertEqual(employee.work_email, company_email or address)
        self.assertFalse(self.support_entries())

    def test_support_changes_no_work_email_of_an_existing_employee(self):
        employee = self.support_employee('Has an address')
        employee.work_email = 'has.address@example.com'
        path = f'/api/v1/hr/employees/{employee.id}'
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        for value in ('moved@example.com', None):
            with self.subTest(value=value):
                self.assert_approval_refused(self.api('PATCH', path, json={'work_email': value}))
        kept = self.api('PATCH', path, json={'work_email': 'has.address@example.com', 'work_phone': '+966110000001'})
        self.assertEqual(kept.status_code, 200, kept.text)
        allow_support_approvals(self.env)
        moved = self.api('PATCH', path, json={'work_email': 'moved@example.com'})
        self.assertEqual((moved.status_code, moved.json()['work_email']), (200, 'moved@example.com'), moved.text)

    def test_support_moves_no_work_email_through_the_work_contact(self):
        """Stock recomputes the work email from the contact without a write of the employee."""
        employee = self.env['hr.employee'].create({
            'name': 'Has a contact', 'company_id': self.env.company.id, 'work_email': 'kept@example.com',
        })
        contact = employee.work_contact_id
        other = self.env['res.partner'].create({'name': 'Other', 'email': 'moved@example.com'})
        twin = self.env['res.partner'].create({'name': 'Twin', 'email': 'kept@example.com'})
        self.env.flush_all()
        self.assertTrue(contact)
        self.assertFalse(contact.user_ids)
        for archived in (False, True):
            if archived:
                make_archivable(self.env, employee)._liwan_archive()
            for su in (False, True):
                env = self.env(user=self.support.id, su=su)
                for label, record, vals in (
                    ('email of the contact', contact, {'email': 'moved@example.com'}),
                    ('no email', contact, {'email': False}),
                    ('another contact', employee, {'work_contact_id': other.id}),
                ):
                    with self.subTest(refused=label, sudo=su, archived=archived):
                        self.assert_approval_refused_in_orm(lambda: record.with_env(env).write(vals), label)
                        self.env.flush_all()
                        self.env.invalidate_all()
                        self.assertEqual((employee.work_email, contact.email), ('kept@example.com', 'kept@example.com'))
        self.assertFalse(self.support_entries())
        # What moves nobody's address stays open: the rest of the contact, a contact of no employee, the same address.
        contact.with_user(self.support).write({'name': 'Renamed', 'phone': '+966110000007', 'email': 'kept@example.com'})
        other.with_user(self.support).write({'email': 'free@example.com'})
        employee.with_user(self.support).sudo().write({'work_contact_id': twin.id})
        self.env.invalidate_all()
        self.assertEqual((employee.work_email, contact.name, other.email), ('kept@example.com', 'Renamed', 'free@example.com'))
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        twin.with_user(self.support).write({'email': 'allowed@example.com'})
        self.env.invalidate_all()
        self.assertEqual(employee.work_email, 'allowed@example.com')
        self.assertEqual(self.support_entries().after['values'], {'email': 'allowed@example.com'})

    def test_support_moves_no_work_email_through_an_application(self):
        """Stock writes an applicant's email onto the contact, which may be the work contact of an employee."""
        employee = self.env['hr.employee'].create({
            'name': 'Applies inside', 'company_id': self.env.company.id, 'work_email': 'inside@example.com',
        })
        job = self.env['hr.job'].create({'name': 'Internal opening', 'company_id': self.env.company.id})
        applicants = '/api/v1/hr/recruitment/applicants'
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        applied = self.api('POST', applicants, json={
            'partner_name': 'Applies inside', 'job_id': job.id, 'email_from': 'inside@example.com',
        })
        self.assertEqual(applied.status_code, 201, applied.text)
        applicant = self.env['hr.applicant'].browse(applied.json()['id'])
        self.assertEqual(applicant.partner_id, employee.work_contact_id)
        self.assert_approval_refused(self.api(
            'PATCH', f'{applicants}/{applicant.id}', json={'email_from': 'moved@example.com'},
        ))
        self.env.invalidate_all()
        self.assertEqual(employee.work_email, 'inside@example.com')

    def leader(self, login):
        """A manager who got an account only after being named: the employee under them has no time-off approver."""
        company = self.env.company
        leader = self.env['hr.employee'].create({'name': login, 'company_id': company.id})
        department = self.env['hr.department'].create({'name': login, 'company_id': company.id, 'manager_id': leader.id})
        member = self.env['hr.employee'].create({
            'name': f'{login} member', 'company_id': company.id, 'department_id': department.id, 'parent_id': leader.id,
        })
        leader.user_id = new_test_user(
            self.env, login=login, groups='base.group_user', company_id=company.id,
            company_ids=[Command.set(company.ids)],
        )
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual((member.parent_id, member.leave_manager_id.ids), (leader, []), 'precondition')
        return leader, department, member

    def resend_manager(self, target, leader, department, member):
        """The PATCH of a form that sends back the manager of TARGET as it read it."""
        if target == 'employee':
            return self.api('PATCH', f'/api/v1/hr/employees/{member.id}', json={'parent_id': leader.id, 'job_title': 'Clerk'})
        return self.api('PATCH', f'/api/v1/hr/departments/{department.id}', json={'name': 'Renamed', 'manager_id': leader.id})

    def test_support_resends_the_manager_of_an_employee_or_a_department(self):
        for target in ('employee', 'department'):
            with self.subTest(target=target):
                leader, department, member = self.leader(f'resent_{target}')
                self.authenticate(self.support.login, SUPPORT_PASSWORD)
                response = self.resend_manager(target, leader, department, member)
                self.assertEqual(response.status_code, 200, response.text)
                self.env.invalidate_all()
                self.assertEqual((member.parent_id, member.leave_manager_id.ids), (leader, []))
                self.assertEqual(department.manager_id, leader)
        self.assertFalse(self.support_entries())

    def test_a_resent_manager_becomes_the_approver_for_whoever_may_name_one(self):
        """Stock's own behaviour, for the customer's HR and for support while the switch is on: it fills an empty approver."""
        allow_support_approvals(self.env)
        for target in ('employee', 'department'):
            for user, password in ((self.officer, f'{self.officer.login}_pass_123'), (self.support, SUPPORT_PASSWORD)):
                with self.subTest(target=target, sent_by=user.login):
                    leader, department, member = self.leader(f'filled_{target}_{user.login}')
                    self.authenticate(user.login, password)
                    response = self.resend_manager(target, leader, department, member)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.env.invalidate_all()
                    self.assertEqual((member.parent_id, member.leave_manager_id), (leader, leader.user_id))

    def test_support_changes_no_phone_of_an_employee_with_an_account(self):
        """Stock writes the work phone onto the contact of the account."""
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        self.assert_approval_refused(self.api(
            'PATCH', f'/api/v1/hr/employees/{self.bystander_employee.id}', json={'work_phone': '+966110000005'},
        ))

    def test_support_names_a_manager_while_the_switch_is_on(self):
        """Stock gives the time-off responsible group to the manager and takes it back."""
        allow_support_approvals(self.env)
        responsible = self.env.ref('hr_holidays.group_hr_holidays_responsible')
        employee = self.support_employee('Managed by a colleague')
        department = self.env['hr.department'].create({
            'name': 'Managed', 'company_id': self.env.company.id, 'manager_id': self.manager_employee.id,
        })
        self.assertNotIn(responsible, self.bystander.group_ids)
        managed = employee.with_user(self.support)
        managed.write({'parent_id': self.bystander_employee.id})
        self.assertEqual(employee.leave_manager_id, self.bystander)
        self.assertIn(responsible, self.bystander.group_ids)
        managed.write({'leave_manager_id': False})
        self.assertNotIn(responsible, self.bystander.group_ids)
        department.with_user(self.support).write({'manager_id': self.bystander_employee.id})
        self.assertEqual(department.manager_id, self.bystander_employee)
        self.assertLessEqual({'hr.employee', 'hr.department'}, {(entry.after or entry.before)['model'] for entry in self.support_entries()})
        # Only that group: while stock moves it, another one beside it in the same write is refused.
        officers = self.env.ref('hr_holidays.group_hr_holidays_user')
        with marked(self.env, {LEAVE_MANAGER_MARKER: self.bystander.ids}), self.assertRaises(LiwanAccessRule) as caught:
            self.bystander.with_user(self.support).sudo().write({
                'group_ids': [Command.link(responsible.id), Command.link(officers.id)],
            })
        self.assertEqual(caught.exception.code, 'forbidden')

    def test_support_names_a_time_off_approver_while_the_switch_is_on(self):
        """The responsible group follows the approver, from one to the next."""
        allow_support_approvals(self.env)
        responsible = self.env.ref('hr_holidays.group_hr_holidays_responsible')
        employee = self.support_employee('Approved by a colleague')
        other = self._user('hr_support_approver', 'Other approver', ['liwan_core.role_employee'])
        for su in (False, True):
            managed = employee.with_env(self.env(user=self.support.id, su=su))
            for write in (managed.write, managed._liwan_write):
                with self.subTest(sudo=su, method=write.__name__):
                    for user, replaced in ((self.bystander, other), (other, self.bystander)):
                        write({'leave_manager_id': user.id})
                        self.assertEqual(employee.leave_manager_id, user)
                        self.assertIn(responsible, user.group_ids)
                        self.assertNotIn(responsible, replaced.group_ids)
                    write({'leave_manager_id': False})
                    self.assertNotIn(responsible, other.group_ids)
        created = self.env['hr.employee'].with_user(self.support).create({
            'name': 'New', 'company_id': self.env.company.id, 'leave_manager_id': other.id,
        })
        self.assertEqual(created.leave_manager_id, other)
        self.assertIn(responsible, other.group_ids)
        # An employee with an approver keeps it under a new manager, whom stock gives the group all the same.
        self.assertNotIn(responsible, self.bystander.group_ids)
        created.write({'parent_id': self.bystander_employee.id})
        self.assertEqual((created.parent_id, created.leave_manager_id), (self.bystander_employee, other))
        self.assertIn(responsible, self.bystander.group_ids)

    def test_support_adds_an_employee_under_the_manager_the_customer_chose(self):
        """With the switch off: the department's own manager approves, and stock gives that account the group."""
        responsible = self.env.ref('hr_holidays.group_hr_holidays_responsible')
        department = self.env['hr.department'].create({
            'name': 'Managed', 'company_id': self.env.company.id, 'manager_id': self.bystander_employee.id,
        })
        self.assertNotIn(responsible, self.bystander.group_ids)
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        created = self.api('POST', '/api/v1/hr/employees', json={
            'name': 'New', 'department_id': department.id, 'parent_id': self.bystander_employee.id,
        })
        self.assertEqual(created.status_code, 201, created.text)
        self.env.invalidate_all()
        self.assertEqual(self.env['hr.employee'].browse(created.json()['id']).leave_manager_id, self.bystander)
        self.assertIn(responsible, self.bystander.group_ids)

    def test_support_names_the_manager_of_an_empty_department_only_while_the_switch_is_on(self):
        """Stock gives the manager the group although there is no employee to move."""
        responsible = self.env.ref('hr_holidays.group_hr_holidays_responsible')
        department = self.env['hr.department'].create({'name': 'Empty', 'company_id': self.env.company.id})
        members = responsible.user_ids
        self.assertFalse(department.member_ids)
        self.assertNotIn(self.bystander, members)
        path, body = f'/api/v1/hr/departments/{department.id}', {'manager_id': self.bystander_employee.id}
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        self.assert_approval_refused(self.api('PATCH', path, json=body))
        self.env.invalidate_all()
        self.assertFalse(department.manager_id)
        self.assertEqual(responsible.user_ids, members)
        allow_support_approvals(self.env)
        # A manager of no department is named nowhere.
        for su in (False, True):
            with self.subTest(sudo=su), self.assertRaises(LiwanAccessRule) as caught:
                self.env(user=self.support.id, su=su)['hr.department'].write(body)
            self.assertEqual((caught.exception.code, caught.exception.status), ('forbidden', 403))
        self.env.invalidate_all()
        self.assertEqual(responsible.user_ids, members)
        response = self.api('PATCH', path, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        self.assertEqual(department.manager_id, self.bystander_employee)
        self.assertEqual(responsible.user_ids, members | self.bystander)

    def test_support_changes_no_member_of_the_responsible_group_itself(self):
        """Whatever the switch says: support may name an approver, never write the membership that follows."""
        responsible = self.env.ref('hr_holidays.group_hr_holidays_responsible')
        approver, outsider = self.manager_user, self.bystander
        former = self._user('hr_support_former', 'Approver of nobody', ['liwan_core.role_employee'])
        former.group_ids = [Command.link(responsible.id)]
        members = responsible.user_ids
        self.assertLessEqual(approver | former, members)
        self.assertFalse(members & (outsider | self.support))
        rows = [
            ('added on the user', outsider, {'group_ids': [Command.link(responsible.id)]}),
            ('added on the group', responsible, {'user_ids': [Command.link(outsider.id)]}),
            ('support itself', responsible, {'user_ids': [Command.link(self.support.id)]}),
            ('named on no employee', self.env['hr.employee'], {'leave_manager_id': outsider.id}),
        ]
        for user in (approver, former):
            rows += [
                (f'{user.name} removed on the user', user, {'group_ids': [Command.unlink(responsible.id)]}),
                (f'{user.name} removed on the group', responsible, {'user_ids': [Command.unlink(user.id)]}),
            ]
        for allowed in (False, True):
            allow_support_approvals(self.env, allowed)
            for su in (False, True):
                env = self.env(user=self.support.id, su=su)
                for label, record, vals in rows:
                    with self.subTest(refused=label, switch=allowed, sudo=su):
                        with self.assertRaises(LiwanAccessRule) as caught:
                            record.with_env(env).write(vals)
                        self.assertEqual((caught.exception.code, caught.exception.status), ('forbidden', 403))
                        self.env.invalidate_all()
                        self.assertEqual(responsible.user_ids, members)
        self.assertFalse(self.support_entries())

    def test_the_customers_hr_names_a_time_off_approver(self):
        responsible = self.env.ref('hr_holidays.group_hr_holidays_responsible')
        employee = self.support_employee('Approved by a colleague').with_user(self.officer)
        self.assertNotIn(responsible, self.bystander.group_ids)
        employee.write({'leave_manager_id': self.bystander.id})
        self.assertIn(responsible, self.bystander.group_ids)
        employee.write({'leave_manager_id': False})
        self.assertNotIn(responsible, self.bystander.group_ids)
        self.env['hr.employee'].with_user(self.officer).create({
            'name': 'New', 'company_id': self.env.company.id, 'parent_id': self.bystander_employee.id,
        })
        self.assertIn(responsible, self.bystander.group_ids)

    def test_without_support_access_the_login_is_refused_and_no_capability_is_left(self):
        self.set_support_access(False)
        with self.assertRaises(AccessDenied):
            self.authenticate(self.support.login, SUPPORT_PASSWORD)
        self.assertEqual(self.service._liwan_capability_keys(self.support), set())

    def test_support_implies_the_approver_groups_and_is_no_approver(self):
        for xmlid in ('liwan_hr.group_cap_hr_leave_approve', 'liwan_hr.group_cap_hr_expenses_approve'):
            group = self.env.ref(xmlid)
            for user in (self.support, self.seeded_support):
                self.assertTrue(user.has_group(xmlid), xmlid)
                self.assertNotIn(user, group.user_ids, xmlid)
        request = self.approval_request(self.file_leave())
        reviewer_ids = {user_id for stage in request.stage_snapshot for user_id in stage['reviewer_ids']}
        self.assertIn(self.officer.id, reviewer_ids)
        self.assertFalse(reviewer_ids & {self.support.id, self.seeded_support.id})

    def test_support_decides_no_expense_claim(self):
        claim = self.env['liwan.hr.expense.claim'].new({
            'employee_id': self.staff.id, 'company_id': self.env.company.id,
        })
        deciders = claim._liwan_manager_deciders()
        self.assertIn(self.officer, deciders)
        self.assertFalse(deciders & (self.support | self.seeded_support))

    def test_support_is_not_warned_about_an_insurance_plan(self):
        recipients = self.env['liwan.hr.insurance.plan']._liwan_alert_recipients(self.env.company)
        self.assertIn(self.officer, recipients)
        self.assertFalse(recipients & (self.support | self.seeded_support))

    def leave_without_a_manager(self):
        """A pending annual leave of an employee nobody manages: stock asks the officers its type names."""
        self.staff.write({'parent_id': False, 'leave_manager_id': False})
        start = next_monday(4)
        return self.env['hr.leave'].create({
            'employee_id': self.staff.id, 'holiday_status_id': self.annual.id,
            'request_date_from': start, 'request_date_to': start,
        })

    def test_a_support_account_named_officer_of_a_leave_type_receives_nothing(self):
        # Stock hr_holidays data names base.user_admin; the stored officers stay, and support is left out when they are used.
        officers = self.seeded_support | self.officer
        self.annual.responsible_ids = officers
        leave = self.leave_without_a_manager()
        self.assertEqual(leave._get_responsible_for_approval(), self.officer)
        self.assertNotIn(self.seeded_support, leave.activity_ids.user_id)
        told = leave.message_notify(body='Cancelled', partner_ids=officers.partner_id.ids)
        self.assertEqual(told.partner_ids, self.officer.partner_id)
        self.assertEqual(self.annual.responsible_ids, officers)

    def test_the_upgrade_leaves_a_customer_administrator_among_the_officers(self):
        """Provisioning hands base.user_admin to the customer: without the support group it is an officer like any other."""
        admin = self.seeded_support
        support_group = self.env.ref('liwan_core.group_vendor_support')
        # The provisioning steps: the customer's administrator roles, then the support group goes. Stock reads as
        # officers of a type only the users who hold its time-off group, which the HR role brings.
        for role in ('liwan_core.role_system_admin', 'liwan_hr.role_hr_manager'):
            self.env['liwan.access.assignment'].create({
                'user_id': admin.id, 'role_id': self.env.ref(role).id, 'company_id': self.env.company.id,
            })
        admin._liwan_access_write({'group_ids': [Command.unlink(support_group.id)]}, 'access.users.assign_roles')
        admin._liwan_sync_capability_groups()
        officers = admin | self.officer
        self.annual.responsible_ids = officers
        types = self.env['hr.leave.type'].with_context(active_test=False).search([])
        stored = {leave_type: leave_type.responsible_ids for leave_type in types}
        spec = importlib.util.spec_from_file_location('post_vendor_support_groups', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, '19.0.1.27.0')
        self.env.invalidate_all()
        self.assertEqual({leave_type: leave_type.responsible_ids for leave_type in types}, stored)
        self.assertEqual(self.annual.responsible_ids, officers)
        self.assertEqual(self.leave_without_a_manager()._get_responsible_for_approval(), officers)

    # --- the customer names the support account ------------------------------------------------------------

    def name_support_as_manager(self):
        """The support account has an employee record, and the customer makes it the requester's manager."""
        manager = self.env['hr.employee'].create({
            'name': 'Support employee', 'user_id': self.support.id, 'company_id': self.env.company.id,
        })
        self.staff.write({'parent_id': manager.id, 'leave_manager_id': self.support.id})
        self.assertEqual((self.staff.parent_id.user_id, self.staff.leave_manager_id), (self.support, self.support))

    def test_a_leave_request_skips_a_direct_manager_who_is_support(self):
        self.name_support_as_manager()
        for weeks, enabled in ((0, True), (2, False)):
            with self.subTest(support_access=enabled):
                self.set_support_access(enabled)
                record = self.approval_request(self.file_leave(weeks=weeks))
                self.assertEqual([(stage['skipped'], stage['reviewer_ids'] != []) for stage in record.stage_snapshot],
                                 [(True, False), (False, True)])
                self.assertIn(self.officer.id, record.stage_snapshot[1]['reviewer_ids'])
                self.assertNotIn(self.support, record.participant_ids)
                self.approve(record, self.officer)
                record.invalidate_recordset()
                self.assertEqual(record.state, 'done')

    def test_stock_asks_and_tells_no_support_account_about_a_leave(self):
        self.name_support_as_manager()
        self.annual.responsible_ids = self.support | self.officer
        start = next_monday(4)
        leave = self.env['hr.leave'].create({
            'employee_id': self.staff.id, 'holiday_status_id': self.annual.id,
            'request_date_from': start, 'request_date_to': start,
        })
        self.assertFalse(leave._get_responsible_for_approval())
        self.assertNotIn(self.support, leave.activity_ids.user_id)
        self.staff.write({'parent_id': False, 'leave_manager_id': False})
        self.assertEqual(leave._get_responsible_for_approval(), self.officer)
        self.staff.leave_manager_id = self.support
        partners = self.support.partner_id | self.officer.partner_id
        told = leave.message_notify(body='Refused', partner_ids=partners.ids)
        self.assertEqual(told.partner_ids, self.officer.partner_id)
        self.assertFalse(leave.message_notify(body='Refused', partner_ids=self.support.partner_id.ids))

    def test_a_support_account_named_time_off_approver_follows_no_leave(self):
        self.name_support_as_manager()
        # Stock subscribes the named approver of a type its approver alone validates. LiwanOS stores no such type any
        # more, so the row is written the way an older database holds it.
        self.annual.flush_recordset()
        self.env.cr.execute("UPDATE hr_leave_type SET leave_validation_type = 'manager' WHERE id = %s", [self.annual.id])
        self.annual.invalidate_recordset()
        start = next_monday(4)
        leave = self.env['hr.leave'].create({
            'employee_id': self.staff.id, 'holiday_status_id': self.annual.id,
            'request_date_from': start, 'request_date_to': start,
        })
        self.assertIn(self.employee.partner_id, leave.message_partner_ids)
        self.assertNotIn(self.support.partner_id, leave.message_partner_ids)
        leave.message_subscribe(partner_ids=(self.support.partner_id | self.officer.partner_id).ids)
        leave.invalidate_recordset()
        self.assertIn(self.officer.partner_id, leave.message_partner_ids)
        self.assertNotIn(self.support.partner_id, leave.message_partner_ids)

    def test_a_support_account_named_manager_and_time_off_approver_follows_no_allocation(self):
        self.name_support_as_manager()
        balance = self.env['hr.leave.type'].create({
            'name': 'Followed balance', 'requires_allocation': True, 'leave_validation_type': 'hr',
            'allocation_validation_type': 'hr', 'work_entry_type_id': self.annual.work_entry_type_id.id,
        })
        # Stock subscribes the employee's manager and time-off approver to an allocation the officers validate.
        allocation = self.env['hr.leave.allocation'].create({
            'employee_id': self.staff.id, 'holiday_status_id': balance.id, 'number_of_days': 5,
        })
        self.assertIn(self.employee.partner_id, allocation.message_partner_ids)
        self.assertNotIn(self.support.partner_id, allocation.message_partner_ids)
        allocation.message_subscribe(partner_ids=(self.support.partner_id | self.officer.partner_id).ids)
        allocation.invalidate_recordset()
        self.assertIn(self.officer.partner_id, allocation.message_partner_ids)
        self.assertNotIn(self.support.partner_id, allocation.message_partner_ids)
        # A manager of the customer's own still follows.
        self.staff.write({'parent_id': self.manager_employee.id, 'leave_manager_id': self.manager_user.id})
        followed = self.env['hr.leave.allocation'].create({
            'employee_id': self.staff.id, 'holiday_status_id': balance.id, 'number_of_days': 5,
        })
        self.assertIn(self.manager_user.partner_id, followed.message_partner_ids)

    def test_an_expense_claim_falls_back_to_the_approvers_when_the_manager_is_support(self):
        self.name_support_as_manager()
        for enabled in (True, False):
            with self.subTest(support_access=enabled):
                self.set_support_access(enabled)
                claim = self.env['liwan.hr.expense.claim'].new({
                    'employee_id': self.staff.id, 'company_id': self.env.company.id,
                })
                deciders = claim._liwan_manager_deciders()
                self.assertIn(self.officer, deciders)
                self.assertNotIn(self.support, deciders)

    def test_support_cannot_be_named_reviewer_of_an_expense_process(self):
        self.assertTrue(self.service._liwan_has_capability(self.support, 'hr.expenses.approve'))
        with self.assertRaises(LiwanAccessRule) as caught:
            self.env['liwan.operation.process']._operations_seed(
                self.env.company, {'name': 'Expense approval', 'execution_kind': EXPENSE_KIND, 'purpose': 'employee'},
                [{'name': 'Named', 'reviewer_ids': [self.support.id]}],
            )
        self.assertEqual(caught.exception.code, 'reviewer_not_eligible')
