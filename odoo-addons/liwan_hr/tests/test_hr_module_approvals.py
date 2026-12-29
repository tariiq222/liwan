# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The operations application lists no approval of an HR module the tenant does not hold."""
from datetime import datetime, timedelta

from psycopg2.extras import Json

from odoo.tests import tagged

from .common import set_hr_feature
from .expense_claim_case import ExpenseClaimCase
from .leave_approval_case import LeaveApprovalCase


def visible(records, user):
    """The rows of ``records`` that ``user`` reads."""
    return records.with_user(user).search([('id', 'in', records.ids)])


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveApprovalsFollowHrBase(LeaveApprovalCase):

    def test_all_optional_modules_can_close_without_hiding_leave_approvals(self):
        request = self.approval_request(self.file_leave())
        for key in self.env['liwan.feature.registry']._liwan_feature_children('hr.enabled'):
            set_hr_feature(self, key, False)
        for records in (request, request.process_id, request.process_id.step_ids, request.event_ids):
            with self.subTest(model=records._name):
                self.assertTrue(records)
                self.assertEqual(visible(records, self.officer), records)

    def test_trial_fallback_uses_hr_base_and_retained_reads(self):
        request = self.approval_request(self.file_leave())
        profile = self.env['liwan.entitlement.service']._liwan_profile()
        current = dict(profile.features)
        for root_on, retained, readable in ((True, False, True), (False, False, False), (False, True, True)):
            fallback = {**current, 'hr.enabled': root_on}
            for key in self.env['liwan.feature.registry']._liwan_feature_children('hr.enabled'):
                fallback[key] = False
            self.env.cr.execute(
                'UPDATE liwan_tenant_profile SET trial_ends_at = %s, post_trial_features = %s, retained_read_features = %s WHERE id = %s',
                [datetime.now() - timedelta(days=1), Json(fallback), Json(['hr.enabled'] if retained else []), profile.id],
            )
            profile.invalidate_recordset()
            for records in (request, request.process_id, request.process_id.step_ids, request.event_ids):
                with self.subTest(root_on=root_on, retained=retained, model=records._name):
                    self.assertEqual(bool(visible(records, self.officer)), readable)

    def test_leave_approvals_leave_the_operations_lists_with_hr(self):
        request = self.approval_request(self.file_leave())
        process = request.process_id
        self.assertEqual((len(visible(request, self.officer)), len(visible(process, self.officer))), (1, 1))
        set_hr_feature(self, 'hr.enabled', False, retained=True)
        self.assertEqual((len(visible(request, self.officer)), len(visible(process, self.officer))), (1, 1))
        set_hr_feature(self, 'hr.enabled', False)
        for records in (request, process, process.step_ids, request.event_ids):
            with self.subTest(model=records._name):
                self.assertTrue(records)
                self.assertFalse(visible(records, self.officer))
        self.login_as(self.officer)
        response = self.api('GET', f'/api/v1/operations/requests/{request.id}')
        self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'))


@tagged('post_install', '-at_install', 'liwan')
class TestExpenseApprovalsFollowTheirModule(ExpenseClaimCase):

    def test_an_expense_process_leaves_the_operations_lists_with_the_module(self):
        process = self.publish_process()
        self.assertTrue(visible(process, self.hr))
        set_hr_feature(self, 'hr.payroll', False)
        self.assertTrue(visible(process, self.hr))
        set_hr_feature(self, 'hr.expenses', False)
        self.assertFalse(visible(process, self.hr))
