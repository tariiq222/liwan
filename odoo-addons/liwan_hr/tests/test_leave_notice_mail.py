# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .leave_approval_case import LEAVES, LeaveApprovalCase
from odoo.addons.liwan_hr.models.notification_types import (
    APPROVER_KINDS,
    FINAL_APPROVAL_KIND,
    FIRST_APPROVAL_KIND,
)

MAIL_LOGGER = 'odoo.addons.liwan_notify.models.notify_mail'
AWAITING = 'طلب إجازة بانتظار اعتمادك · Leave request awaiting your approval'
APPROVED = 'تم اعتماد طلب إجازتك · Your leave request was approved'
REFUSED = 'تم رفض طلب إجازتك · Your leave request was refused'
HR_FOLLOWS = 'After your approval it goes to HR.'


class LeaveNoticeMailCase(LeaveApprovalCase):
    """Reads the messages a leave request hands over for sending; nothing leaves the test."""

    def setUp(self):
        super().setUp()
        self.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@liwanos.com>')
        for user in (self.employee, self.manager_user, self.officer, self.officer_two):
            user.email = f'{user.login}@example.test'
        self.annual.name = 'Private leave type'
        self.sent = []

        def capture(outbound, label, uid, build, on_sent=None, on_failed=None):
            if label == 'notification email':
                self.sent.append((outbound.env.uid, outbound.env.su, build(outbound.env)))

        self.patch(type(self.env['liwan.outbound.mail']), '_liwan_send_after_commit', capture)

    def taken(self):
        """The messages sent since the last call, by the login of their recipient; one each."""
        messages = [message for _uid, _su, message in self.sent]
        self.sent.clear()
        by_login = {message['To'].removesuffix('@example.test'): message for message in messages}
        self.assertEqual(len(by_login), len(messages), 'nobody gets the same notice twice')
        return by_login

    def plain(self, message):
        return message.get_body(('plain',)).get_content().replace('\r\n', '\n')

    def bells(self, leave, kinds):
        return self.env['mail.notification'].search([
            ('mail_message_id.model', '=', 'hr.leave'), ('mail_message_id.res_id', '=', leave.id),
            ('mail_message_id.liwan_notification_kind', 'in', kinds),
        ]).res_partner_id

    def decide(self, user, leave, action, state, **payload):
        self.login_as(user)
        response = self.api('POST', f'{LEAVES}/{leave.id}/{action}', json={'expected_state': leave.state, **payload})
        self.assertEqual((response.status_code, response.json().get('state')), (200, state), response.text)
        leave.invalidate_recordset()

    def assert_dates(self, leave, text):
        self.assertIn(f'من {leave.request_date_from.isoformat()} إلى {leave.request_date_to.isoformat()}', text)
        self.assertIn(f'from {leave.request_date_from.isoformat()} to {leave.request_date_to.isoformat()}', text)


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveNoticeMail(LeaveNoticeMailCase):
    """The email beside each bell row of a leave no approval process governs."""

    def setUp(self):
        super().setUp()
        self.archive_process()

    def use_hr_only(self):
        self.env['liwan.hr.leave.settings'].create({'company_id': self.env.company.id, 'approval_mode': 'hr_only'})

    def test_an_employee_triggers_the_managers_mail_without_elevation(self):
        leave = self.file_leave()
        self.assertEqual([(uid, su) for uid, su, _message in self.sent], [(self.employee.id, False)])
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_mgr'})
        self.assertEqual(mails['lao_mgr']['Subject'], AWAITING)
        text = self.plain(mails['lao_mgr'])
        self.assertIn(f'طلب إجازة للموظف {self.staff.name} من', text)
        self.assertIn(f'A leave request for {self.staff.name} from', text)
        self.assert_dates(leave, text)
        self.assertIn('بعد اعتمادك ينتقل الطلب إلى الموارد البشرية.', text)
        self.assertIn(HR_FOLLOWS, text)
        self.assertIn(f'/hr/leave/{leave.id}\n', text)
        self.assertEqual(self.bells(leave, [FIRST_APPROVAL_KIND]), self.manager_user.partner_id)

    def test_each_step_mails_the_next_person(self):
        leave = self.file_leave()
        self.taken()
        self.decide(self.manager_user, leave, 'approve', 'validate1')
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_hr', 'lao_hr2'})
        for message in mails.values():
            self.assertEqual(message['Subject'], AWAITING)
            self.assertNotIn(HR_FOLLOWS, self.plain(message))
        self.decide(self.officer, leave, 'approve', 'validate')
        mails = self.taken()
        self.assertEqual(set(mails), {'api_emp'})
        self.assertEqual(mails['api_emp']['Subject'], APPROVED)
        text = self.plain(mails['api_emp'])
        self.assert_dates(leave, text)
        self.assertIn(f'/account/leave/{leave.id}\n', text)

    def test_hr_is_told_by_bell_and_mail_when_it_decides_alone(self):
        self.staff.leave_manager_id = False
        without_manager = self.file_leave()
        self.assertEqual(set(self.taken()), {'lao_hr', 'lao_hr2'})
        self.staff.leave_manager_id = self.manager_user
        self.use_hr_only()
        hr_only = self.file_leave(weeks=2)
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_hr', 'lao_hr2'})
        self.assertNotIn(HR_FOLLOWS, self.plain(mails['lao_hr']))
        for leave in (without_manager, hr_only):
            self.assertFalse(self.bells(leave, [FIRST_APPROVAL_KIND]))
            self.assertEqual(self.bells(leave, [FINAL_APPROVAL_KIND]), (self.officer | self.officer_two).partner_id)

    def test_a_manager_who_is_also_hr_is_asked_for_the_final_approval(self):
        self.staff.leave_manager_id = self.officer
        leave = self.file_leave()
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_hr'})
        self.assertEqual(mails['lao_hr']['Subject'], AWAITING)
        self.assertNotIn(HR_FOLLOWS, self.plain(mails['lao_hr']))
        self.assertNotIn('بعد اعتمادك', self.plain(mails['lao_hr']))
        self.assertEqual(self.bells(leave, list(APPROVER_KINDS)), self.officer.partner_id)
        self.assertFalse(self.bells(leave, [FIRST_APPROVAL_KIND]))
        self.decide(self.officer, leave, 'approve', 'validate')
        self.assertEqual(set(self.taken()), {'api_emp'})
        self.assertEqual(self.bells(leave, list(APPROVER_KINDS)), self.officer.partner_id)

    def test_hr_is_mailed_when_the_named_manager_left_hr(self):
        self.staff.leave_manager_id = self.officer
        self.service._liwan_replace_assignments(self.officer, [
            {'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': self.env.company.id},
        ])
        leave = self.file_leave()
        self.assertEqual(set(self.taken()), {'lao_hr2'})
        self.assertEqual(self.bells(leave, list(APPROVER_KINDS)), self.officer_two.partner_id)

    def test_the_mail_names_no_type_note_reason_or_decider(self):
        leave = self.file_leave()
        self.decide(self.manager_user, leave, 'approve', 'validate1')
        self.decide(self.officer, leave, 'refuse', 'refuse', reason='Team is short')
        messages = [message for _uid, _su, message in self.sent]
        self.assertEqual(len(messages), 4)
        for message in messages:
            self.assertNotIn(self.staff.name, message['Subject'])
            for part in ('plain', 'html'):
                content = message.get_body((part,)).get_content()
                for private in ('Private leave type', 'Family trip', 'Team is short', self.manager_user.name, self.officer.name):
                    self.assertNotIn(private, content)
        refused = self.taken()['api_emp']
        self.assertEqual(refused['Subject'], REFUSED)
        self.assert_dates(leave, self.plain(refused))
        self.assertIn(f'/account/leave/{leave.id}\n', self.plain(refused))

    def test_a_repeated_key_sends_no_mail(self):
        leave = self.file_leave()
        self.taken()
        leave._liwan_notify_new_request()
        self.assertFalse(self.taken())
        self.decide(self.manager_user, leave, 'refuse', 'refuse')
        self.assertEqual(set(self.taken()), {'api_emp'})
        leave._liwan_notify_decision()
        self.assertFalse(self.taken())
        self.assertEqual(len(self.bells(leave, ['hr.leave_refused'])), 1)

    def test_hr_is_mailed_once_when_a_manager_is_assigned_after_the_request(self):
        self.staff.leave_manager_id = False
        leave = self.file_leave()
        self.assertEqual(set(self.taken()), {'lao_hr', 'lao_hr2'})
        self.staff.leave_manager_id = self.manager_user
        self.decide(self.manager_user, leave, 'approve', 'validate1')
        self.assertFalse(self.taken())

    def test_a_person_without_an_address_is_skipped_and_the_request_succeeds(self):
        (self.manager_user | self.employee).email = False
        with self.assertLogs(MAIL_LOGGER, 'WARNING'):
            leave = self.file_leave()
        self.assertEqual(self.bells(leave, [FIRST_APPROVAL_KIND]), self.manager_user.partner_id)
        with self.assertLogs(MAIL_LOGGER, 'WARNING'):
            self.decide(self.manager_user, leave, 'refuse', 'refuse')
        self.assertEqual(self.bells(leave, ['hr.leave_refused']), self.employee.partner_id)
        self.assertFalse(self.taken())

    def test_neither_the_caller_nor_the_employee_is_asked_to_approve(self):
        own = self.file_leave(self.officer, leave_type_id=self.unbalanced.id)
        self.assertEqual(set(self.taken()), {'lao_hr2'})
        self.login_as(self.officer)
        for action in ('approve', 'refuse'):
            response = self.api('POST', f'{LEAVES}/{own.id}/{action}', json={'expected_state': 'confirm'})
            self.assertEqual(response.status_code, 403, response.text)
        self.staff.leave_manager_id = False
        self.file_leave(self.officer, employee_id=self.staff.id)
        self.assertEqual(set(self.taken()), {'lao_hr2'})


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveNoticeMailGoverned(LeaveNoticeMailCase):
    """A leave its approval process decides: its stages ask the reviewers, and the employee gets the one result."""

    def test_a_governed_leave_mails_its_result_once(self):
        for weeks, decide, subject in ((0, self.approve, APPROVED), (2, self.reject, REFUSED)):
            leave = self.file_leave(weeks=weeks)
            record = self.approval_request(leave)
            self.approve(record, self.manager_user)
            self.assertFalse(self.taken())
            decide(record, self.officer)
            mails = self.taken()
            self.assertEqual(set(mails), {'api_emp'})
            self.assertEqual(mails['api_emp']['Subject'], subject)
            self.assertFalse(self.bells(leave, list(APPROVER_KINDS)))
