# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, timedelta

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import live_support_user
from .leave_approval_case import LEAVES, LeaveApprovalCase
from .leave_cancellation_case import LeaveCancellationCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_hr.models.notification_types import (
    FINAL_APPROVAL_KIND,
    FIRST_APPROVAL_KIND,
)

ALLOCATIONS = '/api/v1/hr/leave/allocations'
SUPPORT_CODE = 'support_cannot_decide'
LEAVE_FLAGS = ('can_approve', 'can_refuse', 'can_cancel', 'can_approve_cancellation', 'can_refuse_cancellation')


@tagged('post_install', '-at_install', 'liwan')
class TestSupportDecidesNoLeave(LeaveCancellationCase):
    """Vendor support holds every leave capability, reads the leaves and decides none of them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = live_support_user(cls.env, 'leave_support_dec')

    def _as_support(self):
        self.authenticate(self.support.login, f'{self.support.login}_pass_123')

    def assert_support_refused(self, response):
        self.assertEqual((response.status_code, response.json()['code']), (403, SUPPORT_CODE), response.text)

    def shown(self, leave):
        response = self.api('GET', f'{LEAVES}/{leave.id}')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def pending_leave(self):
        return self.env['hr.leave'].create({
            'employee_id': self.staff.id, 'holiday_status_id': self.kind.id,
            'request_date_from': self.monday, 'request_date_to': self.monday,
        })

    def test_a_pending_leave_is_approved_or_refused_by_the_customer(self):
        leave = self.pending_leave()
        self._as_support()
        seen = self.shown(leave)
        self.assertEqual([seen[flag] for flag in LEAVE_FLAGS], [False] * len(LEAVE_FLAGS))
        self.assert_support_refused(self.api('POST', f'{LEAVES}/{leave.id}/approve', {}))
        self.assert_support_refused(self.api('POST', f'{LEAVES}/{leave.id}/refuse', {'reason': 'No'}))
        self.assertEqual(leave.state, 'confirm')
        self._as_manager()
        seen = self.shown(leave)
        self.assertTrue(seen['can_approve'] and seen['can_refuse'])
        # Nobody manages the employee, so one HR approval settles the leave in the default mode.
        approved = self.api('POST', f'{LEAVES}/{leave.id}/approve', {'expected_state': 'confirm'})
        self.assertEqual((approved.status_code, approved.json().get('state')), (200, 'validate'), approved.text)

    def test_an_approved_leave_is_neither_refused_nor_cancelled_by_support(self):
        leave = self._approved_leave()
        self._as_support()
        seen = self.shown(leave)
        self.assertEqual([seen[flag] for flag in LEAVE_FLAGS], [False] * len(LEAVE_FLAGS))
        self.assert_support_refused(self.api('POST', f'{LEAVES}/{leave.id}/refuse', {}))
        self.assert_support_refused(self.api('POST', f'{LEAVES}/{leave.id}/cancel', {'reason': 'Direct'}))
        self.assertEqual(leave.state, 'validate')
        # The reason is the same where the state would refuse anybody.
        self.assert_support_refused(self.api('POST', f'{LEAVES}/{leave.id}/approve', {}))
        self._as_manager()
        self.assertTrue(self.shown(leave)['can_cancel'])
        cancelled = self.api('POST', f'{LEAVES}/{leave.id}/cancel', {'reason': 'Direct'})
        self.assertEqual((cancelled.status_code, cancelled.json()['state']), (200, 'cancel'), cancelled.text)
        self._as_support()
        self.assert_support_refused(self.api('POST', f'{LEAVES}/{leave.id}/refuse', {}))

    def test_a_cancellation_request_is_decided_by_the_customer(self):
        leave = self._approved_leave()
        self._as_staff()
        pending = self.api('POST', f'{LEAVES}/{leave.id}/cancel', {'reason': 'Plans changed'}).json()['cancellation']
        self._as_support()
        seen = self.shown(leave)
        self.assertEqual(seen['cancellation']['state'], 'pending')
        self.assertEqual([seen[flag] for flag in LEAVE_FLAGS], [False] * len(LEAVE_FLAGS))
        body = {'revision': pending['revision'], 'reason': 'No'}
        for action in ('cancellation/approve', 'cancellation/refuse', 'cancel'):
            with self.subTest(action=action):
                self.assert_support_refused(self.api('POST', f'{LEAVES}/{leave.id}/{action}', body))
        self._as_manager()
        self.assertTrue(self.shown(leave)['can_approve_cancellation'])
        approved = self.api('POST', f'{LEAVES}/{leave.id}/cancellation/approve', body)
        self.assertEqual((approved.status_code, approved.json()['state']), (200, 'cancel'), approved.text)

    # --- the customer names support as the time-off approver, no approval process published ---------------

    def filed_leave(self):
        """The employee's own request through the route, which tells whoever must approve it."""
        self._as_staff()
        filed = self.api('POST', LEAVES, {
            'leave_type_id': self.kind.id, 'date_from': self.monday.isoformat(), 'date_to': self.monday.isoformat(),
        })
        self.assertEqual((filed.status_code, filed.json()['state']), (201, 'confirm'), filed.text)
        return self.env['hr.leave'].browse(filed.json()['id'])

    def approver_bells(self, leave, kind):
        return self.env['mail.notification'].search([
            ('mail_message_id.liwan_notification_kind', '=', kind), ('mail_message_id.res_id', '=', leave.id),
        ]).res_partner_id

    def flags(self, leave):
        seen = self.shown(leave)
        return seen['can_approve'], seen['can_refuse']

    def test_hr_approves_alone_when_the_direct_manager_is_support(self):
        self.staff.leave_manager_id = self.support
        leave = self.filed_leave()
        self.assertFalse(leave._liwan_direct_manager())
        self.assertFalse(self.approver_bells(leave, FIRST_APPROVAL_KIND))
        self.assertIn(self.manager.partner_id, self.approver_bells(leave, FINAL_APPROVAL_KIND))
        self.assertNotIn(self.support.partner_id, self.approver_bells(leave, FINAL_APPROVAL_KIND))
        self.assertTrue(self.env['ir.rule'].with_user(self.support)._liwan_leave_manager_read_domain().is_false())
        self._as_support()
        self.assertEqual(self.flags(leave), (False, False))
        for action in ('approve', 'refuse'):
            self.assert_support_refused(self.api('POST', f'{LEAVES}/{leave.id}/{action}', {'expected_state': 'confirm'}))
        for decide in (leave.with_user(self.support)._liwan_approve, leave.with_user(self.support)._liwan_refuse):
            with self.assertRaises(LiwanAccessRule) as caught:
                decide()
            self.assertEqual(caught.exception.code, SUPPORT_CODE)
        self._as_manager()
        self.assertEqual(self.flags(leave), (True, True))
        approved = self.api('POST', f'{LEAVES}/{leave.id}/approve', {'expected_state': 'confirm'})
        self.assertEqual((approved.status_code, approved.json().get('state')), (200, 'validate'), approved.text)
        self.assertFalse(leave.liwan_manager_decider_id)

    def test_hr_alone_decides_in_the_hr_only_mode_when_the_direct_manager_is_support(self):
        self.env['liwan.hr.leave.settings'].create({'company_id': self.env.company.id, 'approval_mode': 'hr_only'})
        self.staff.leave_manager_id = self.support
        leave = self.filed_leave()
        self.assertFalse(self.approver_bells(leave, FIRST_APPROVAL_KIND))
        self.assertIn(self.manager.partner_id, self.approver_bells(leave, FINAL_APPROVAL_KIND))
        self.assertNotIn(self.support.partner_id, self.approver_bells(leave, FINAL_APPROVAL_KIND))
        self._as_support()
        self.assertEqual(self.flags(leave), (False, False))
        self.assert_support_refused(self.api('POST', f'{LEAVES}/{leave.id}/approve', {'expected_state': 'confirm'}))
        self._as_manager()
        approved = self.api('POST', f'{LEAVES}/{leave.id}/approve', {'expected_state': 'confirm'})
        self.assertEqual((approved.status_code, approved.json().get('state')), (200, 'validate'), approved.text)

    def test_a_direct_manager_of_the_customer_still_gives_the_first_approval(self):
        colleague = self._user_with_leave_role('leave_real_manager', 'Reads leave', ['hr.leave.read', 'hr.employees.read'])
        self.staff.leave_manager_id = colleague
        leave = self.filed_leave()
        self.assertEqual(leave._liwan_direct_manager(), colleague)
        self.assertEqual(self.approver_bells(leave, FIRST_APPROVAL_KIND), colleague.partner_id)
        self._as_manager()
        self.assertEqual(self.flags(leave), (False, True))
        self.authenticate(colleague.login, f'{colleague.login}_pass_123')
        approved = self.api('POST', f'{LEAVES}/{leave.id}/approve', {'expected_state': 'confirm'})
        self.assertEqual((approved.status_code, approved.json().get('state')), (200, 'validate1'), approved.text)

    def test_a_leave_type_without_validation_still_approves_a_leave_support_records(self):
        """The type settles the leave, not whoever recorded it."""
        self.kind.leave_validation_type = 'no_validation'
        self._as_support()
        recorded = self.api('POST', LEAVES, {
            'employee_id': self.staff.id, 'leave_type_id': self.kind.id,
            'date_from': self.monday.isoformat(), 'date_to': self.monday.isoformat(),
        })
        self.assertEqual((recorded.status_code, recorded.json()['state']), (201, 'validate'), recorded.text)

    def test_a_contract_change_by_support_still_replaces_an_approved_leave(self):
        """Stock refuses the leave it is about to replace: a consequence of the contract, not a decision on the leave."""
        leave = self._approved_leave()
        self.env['hr.version'].with_user(self.support)._refuse_leave(leave.with_user(self.support).sudo(), {})
        self.assertEqual(leave.state, 'refuse')

    # --- balances ----------------------------------------------------------------------------------------

    def _grant(self, days=5):
        return self.api('POST', ALLOCATIONS, {
            'employee_id': self.staff.id, 'leave_type_id': self.balance.id, 'number_of_days': days,
            'date_from': date.today().isoformat(),
        })

    def test_a_balance_is_granted_changed_and_revoked_by_the_customer(self):
        self.balance = self.env['hr.leave.type'].create({
            'name': 'Support balance', 'requires_allocation': True, 'leave_validation_type': 'hr',
            'allocation_validation_type': 'no_validation', 'work_entry_type_id': self.kind.work_entry_type_id.id,
        })
        self._as_support()
        self.assert_support_refused(self._grant())
        self.assertFalse(self.env['hr.leave.allocation'].search_count([('employee_id', '=', self.staff.id)]))
        self._as_manager()
        granted = self._grant()
        self.assertEqual((granted.status_code, granted.json()['state']), (201, 'validate'), granted.text)
        path = f"{ALLOCATIONS}/{granted.json()['id']}"
        self._as_support()
        self.assertEqual(self.api('GET', path).status_code, 200)
        self.assert_support_refused(self.api('PATCH', path, {'number_of_days': 9}))
        self.assert_support_refused(self.api('POST', f'{path}/revoke', {}))
        self._as_manager()
        self.assertEqual(self.api('GET', path).json()['number_of_days'], 5)
        self.assertEqual(self.api('PATCH', path, {'number_of_days': 9}).status_code, 200)
        self.assertEqual(self.api('POST', f'{path}/revoke', {}).json()['state'], 'refuse')
        self._as_support()
        self.assert_support_refused(self.api('PATCH', path, {'number_of_days': 9}))
        self.assert_support_refused(self.api('POST', f'{path}/revoke', {}))

    # --- the pickers -------------------------------------------------------------------------------------

    def test_support_is_not_offered_as_a_manager_and_stays_in_the_employee_list(self):
        record = self.env['hr.employee'].create({
            'name': 'Cancellation support record', 'user_id': self.support.id, 'company_id': self.env.company.id,
        })
        without_account = self.env['hr.employee'].create({'name': 'Cancellation no account', 'company_id': self.env.company.id})
        self._as_manager()
        everyone = self.api('GET', '/api/v1/hr/employees?q=Cancellation').json()
        offered = self.api('GET', '/api/v1/hr/employees?q=Cancellation&managers=1').json()
        self.assertIn(record.id, [item['id'] for item in everyone['items']])
        offered_ids = [item['id'] for item in offered['items']]
        self.assertNotIn(record.id, offered_ids)
        self.assertLessEqual({self.staff.id, without_account.id}, set(offered_ids))
        self.assertEqual(offered['total'], everyone['total'] - 1)
        invalid = self.api('GET', '/api/v1/hr/employees?managers=yes')
        self.assertEqual((invalid.status_code, invalid.json()['field']), (422, 'managers'))


@tagged('post_install', '-at_install', 'liwan')
class TestSupportDecidesNoLeaveWorkflow(LeaveApprovalCase):
    """The same rule for a leave its approval process governs, and for the effect of a decision a customer took."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = live_support_user(cls.env, 'leave_support_flow')

    def test_support_reads_the_stages_and_the_customer_decides_them(self):
        leave = self.file_leave()
        self.login_as(self.support)
        path = f'{LEAVES}/{leave.id}/approval'
        seen = self.api('GET', path)
        self.assertEqual((seen.status_code, seen.json()['can_review']), (200, False), seen.text)
        for action in ('approve', 'reject'):
            refused = self.api('POST', path, {'action': action, 'revision': seen.json()['revision'], 'comment': 'No'})
            self.assertEqual((refused.status_code, refused.json()['code']), (403, SUPPORT_CODE), refused.text)
        for action, body in (('approve', {}), ('refuse', {'reason': 'No'})):
            governed = self.api('POST', f'{LEAVES}/{leave.id}/{action}', body)
            self.assertEqual((governed.status_code, governed.json()['code']), (403, SUPPORT_CODE), governed.text)
        record = self.approval_request(leave)
        with self.assertRaises(LiwanAccessRule) as caught:
            record.with_user(self.support).action_return(record.revision, 'Again')
        self.assertEqual((caught.exception.code, caught.exception.status), (SUPPORT_CODE, 403))
        self.approve(record, self.manager_user)
        self.approve(record, self.officer)
        leave.invalidate_recordset()
        self.assertEqual(leave.state, 'validate')

    def test_a_leave_support_files_for_an_employee_goes_to_the_customers_reviewers(self):
        self.login_as(self.support)
        start = date.today() + timedelta(days=60)
        start += timedelta(days=(0 - start.weekday()) % 7)
        filed = self.api('POST', LEAVES, {
            'employee_id': self.staff.id, 'leave_type_id': self.annual.id,
            'date_from': start.isoformat(), 'date_to': start.isoformat(),
        })
        self.assertEqual((filed.status_code, filed.json()['state']), (201, 'confirm'), filed.text)
        record = self.approval_request(self.env['hr.leave'].browse(filed.json()['id']))
        self.assertEqual(record.requester_id, self.support)
        self.approve(record, self.manager_user)
        with self.assertRaises(AccessError):
            self.approve(record, self.support)
        self.approve(record, self.officer)
        record.invalidate_recordset()
        self.assertEqual(record.state, 'done')
