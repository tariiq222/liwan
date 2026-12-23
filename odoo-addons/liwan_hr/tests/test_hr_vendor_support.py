# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessDenied
from odoo.tests import new_test_user, tagged

from .leave_approval_case import LeaveApprovalCase, next_monday
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_hr.hooks import remove_support_from_leave_types
from odoo.addons.liwan_hr.models.expense_constants import KIND as EXPENSE_KIND
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SUPPORT_PASSWORD = 'hr_support_pass_123'
CONTENT_ROUTES = (
    '/api/v1/hr/employees', '/api/v1/hr/departments', '/api/v1/hr/leave/settings', '/api/v1/hr/warnings',
    '/api/v1/hr/insurance/plans', '/api/v1/hr/payroll/runs', '/api/v1/hr/expenses/settings',
)


@tagged('post_install', '-at_install', 'liwan')
class TestHrVendorSupport(LeaveApprovalCase):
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

    def test_no_leave_type_names_the_support_account_as_its_officer(self):
        types = self.env['hr.leave.type'].with_context(active_test=False)
        self.assertFalse(types.search([('responsible_ids', 'in', self.seeded_support.ids)]))

    def test_the_support_account_is_taken_out_of_the_officers_of_a_leave_type(self):
        # The state stock hr_holidays data leaves, beside an officer the customer chose.
        self.annual.responsible_ids = self.seeded_support | self.officer
        for _run in range(2):
            remove_support_from_leave_types(self.env)
            self.assertEqual(self.annual.responsible_ids, self.officer)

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
