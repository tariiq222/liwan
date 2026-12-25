# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The operations application lists no approval of an HR module the tenant does not hold."""
from odoo.tests import tagged

from .common import set_hr_feature
from .expense_claim_case import ExpenseClaimCase
from .leave_approval_case import LeaveApprovalCase


def visible(records, user):
    """The rows of ``records`` that ``user`` reads."""
    return records.with_user(user).search([('id', 'in', records.ids)])


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveApprovalsFollowTheirModule(LeaveApprovalCase):

    def test_leave_approvals_leave_the_operations_lists_with_the_module(self):
        request = self.approval_request(self.file_leave())
        process = request.process_id
        self.assertEqual((len(visible(request, self.officer)), len(visible(process, self.officer))), (1, 1))
        set_hr_feature(self, 'hr.leave', False, retained=True)
        self.assertEqual((len(visible(request, self.officer)), len(visible(process, self.officer))), (1, 1))
        set_hr_feature(self, 'hr.leave', False)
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
        set_hr_feature(self, 'hr.leave', False)
        self.assertTrue(visible(process, self.hr))
        set_hr_feature(self, 'hr.expenses', False)
        self.assertFalse(visible(process, self.hr))
