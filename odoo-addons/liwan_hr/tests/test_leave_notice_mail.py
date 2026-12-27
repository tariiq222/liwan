# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import tagged

from .leave_approval_case import (
    APPROVE_ONLY,
    LEAVES,
    STAGE_MANAGER,
    STAGE_OFFICERS,
    LeaveApprovalCase,
)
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
        for user in (self.employee, self.manager_user, self.officer, self.officer_two, self.bystander):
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
        self.decide(self.officer, without_manager, 'refuse', 'refuse')
        self.staff.leave_manager_id = self.manager_user
        self.use_hr_only()
        self.taken()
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
        leave._liwan_notify_deciders()
        self.assertFalse(self.taken())
        self.decide(self.manager_user, leave, 'refuse', 'refuse')
        self.assertEqual(set(self.taken()), {'api_emp'})
        leave._liwan_notify_decision()
        self.assertFalse(self.taken())
        self.assertEqual(len(self.bells(leave, ['hr.leave_refused'])), 1)

    def change_manager(self, employee):
        """HR names another manager on the employee page; the time-off approver follows."""
        self.login_as(self.officer)
        response = self.api('PATCH', f'/api/v1/hr/employees/{self.staff.id}', json={'parent_id': employee.id})
        self.assertEqual(response.status_code, 200, response.text)

    def change_mode(self, mode):
        self.login_as(self.officer)
        current = self.api('GET', '/api/v1/hr/leave/settings').json()
        response = self.api('PATCH', '/api/v1/hr/leave/settings', json={
            'cancellation_policy': current['cancellation_policy'], 'approval_mode': mode, 'revision': current['revision'],
        })
        self.assertEqual(response.status_code, 200, response.text)

    def test_a_manager_named_after_the_request_is_told_and_hr_again_at_its_turn(self):
        self.staff.leave_manager_id = False
        leave = self.file_leave()
        self.assertEqual(set(self.taken()), {'lao_hr', 'lao_hr2'})
        self.change_manager(self.manager_employee)
        self.assertEqual(self.staff.leave_manager_id, self.manager_user)
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_mgr'})
        self.assertIn(HR_FOLLOWS, self.plain(mails['lao_mgr']))
        self.decide(self.manager_user, leave, 'approve', 'validate1')
        self.assertEqual(set(self.taken()), {'lao_hr', 'lao_hr2'})

    def test_a_new_manager_is_told_of_undecided_requests_only_and_once(self):
        self.staff.parent_id = self.manager_employee
        waiting, decided = self.file_leave(), self.file_leave(weeks=2)
        self.decide(self.manager_user, decided, 'refuse', 'refuse')
        self.sent.clear()
        self.change_manager(self.bystander_employee)
        self.assertEqual(self.staff.leave_manager_id, self.bystander)
        self.assertEqual(set(self.taken()), {'lao_by'})
        self.assertEqual(self.bells(waiting, [FIRST_APPROVAL_KIND]), (self.manager_user | self.bystander).partner_id)
        self.assertNotIn(self.bystander.partner_id, self.bells(decided, list(APPROVER_KINDS)))
        self.change_manager(self.manager_employee)
        self.change_manager(self.bystander_employee)
        self.assertFalse(self.taken())

    def test_the_mode_change_tells_whoever_now_decides(self):
        self.staff.parent_id = self.manager_employee
        waiting = self.file_leave()
        self.taken()
        self.change_mode('hr_only')
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_hr2'}, 'the officer who made the change is not told')
        self.assertNotIn(HR_FOLLOWS, self.plain(mails['lao_hr2']))
        self.change_manager(self.bystander_employee)
        self.assertEqual(self.staff.leave_manager_id, self.bystander)
        self.assertFalse(self.taken(), 'the manager decides nothing in this mode')
        self.change_mode('manager_then_hr')
        self.assertEqual(set(self.taken()), {'lao_by'})
        self.change_mode('hr_only')
        self.assertFalse(self.taken())
        self.assertEqual(self.bells(waiting, [FINAL_APPROVAL_KIND]), self.officer_two.partner_id)

    def test_an_archived_account_is_never_asked(self):
        """The employee page writes with archived records shown."""
        self.staff.parent_id = self.manager_employee
        self.use_hr_only()
        self.officer_two.active = False
        leave = self.file_leave()
        self.assertEqual(set(self.taken()), {'lao_hr'})
        self.change_manager(self.bystander_employee)
        self.assertFalse(self.taken())
        self.assertEqual(self.bells(leave, list(APPROVER_KINDS)), self.officer.partner_id)

    def test_a_writer_who_reads_no_leave_still_changes_the_manager(self):
        clerk = self.custom_user('lao_clerk', ('hr.employees.read', 'hr.employees.manage'))
        leave = self.file_leave()
        self.taken()
        self.staff.with_user(clerk)._liwan_write({'leave_manager_id': self.bystander.id})
        self.assertEqual(self.staff.leave_manager_id, self.bystander)
        self.assertFalse(self.taken())
        self.assertEqual(self.bells(leave, list(APPROVER_KINDS)), self.manager_user.partner_id)

    def test_only_who_can_settle_for_hr_is_asked_for_the_final_approval(self):
        partial = self.custom_user('lao_partial', APPROVE_ONLY)
        partial.email = 'lao_partial@example.test'
        self.staff.leave_manager_id = partial
        leave = self.file_leave()
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_partial'})
        self.assertIn(HR_FOLLOWS, self.plain(mails['lao_partial']))
        self.assertFalse(self.bells(leave, [FINAL_APPROVAL_KIND]))
        self.staff.leave_manager_id = False
        self.assertEqual(set(self.taken()), {'lao_hr', 'lao_hr2'})

    def test_an_approved_leave_that_hr_then_refuses_gives_two_results(self):
        self.staff.leave_manager_id = False
        leave = self.file_leave()
        self.taken()
        for action, state, kind, subject in (
            ('approve', 'validate', 'hr.leave_approved', APPROVED), ('refuse', 'refuse', 'hr.leave_refused', REFUSED),
        ):
            self.decide(self.officer, leave, action, state)
            mails = self.taken()
            self.assertEqual({login: mail['Subject'] for login, mail in mails.items()}, {'api_emp': subject})
            self.assertEqual(self.bells(leave, [kind]), self.employee.partner_id)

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
    """A leave its approval process decides: the leave asks the reviewers of each stage and tells the employee once."""

    def assert_no_operations_row(self, leave):
        self.assertFalse(self.env['mail.message'].search_count([
            ('model', '=', 'liwan.operation.request'), ('res_id', 'in', leave.liwan_approval_request_ids.ids),
            ('liwan_notification', '=', True),
        ]))

    def test_each_stage_asks_its_reviewers_by_bell_and_mail(self):
        leave = self.file_leave()
        self.assertEqual([(uid, su) for uid, su, _message in self.sent], [(self.employee.id, False)])
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_mgr'})
        self.assertEqual(mails['lao_mgr']['Subject'], AWAITING)
        self.assertIn(HR_FOLLOWS, self.plain(mails['lao_mgr']))
        self.assertEqual(self.bells(leave, [FIRST_APPROVAL_KIND]), self.manager_user.partner_id)
        self.assertFalse(self.bells(leave, [FINAL_APPROVAL_KIND]))
        self.login_as(self.manager_user)
        rows = self.api('GET', '/api/v1/notifications').json()['items']
        self.assertEqual([(row['kind'], row['leave_id']) for row in rows], [(FIRST_APPROVAL_KIND, leave.id)])
        self.approve(self.approval_request(leave), self.manager_user)
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_hr', 'lao_hr2'})
        for message in mails.values():
            self.assertNotIn(HR_FOLLOWS, self.plain(message))
        self.assertEqual(self.bells(leave, [FINAL_APPROVAL_KIND]), (self.officer | self.officer_two).partner_id)
        self.assertEqual(self.bells(leave, [FIRST_APPROVAL_KIND]), self.manager_user.partner_id)
        self.assert_no_operations_row(leave)

    def test_a_governed_leave_mails_its_result_once(self):
        filers = ((self.employee, {}), (self.officer_two, {'employee_id': self.staff.id}))
        weeks = 0
        for filer, extra in filers:
            for decide, subject, kind in ((self.approve, APPROVED, 'hr.leave_approved'), (self.reject, REFUSED, 'hr.leave_refused')):
                leave = self.file_leave(filer, weeks=weeks, **extra)
                weeks += 2
                record = self.approval_request(leave)
                self.approve(record, self.manager_user)
                asked = self.taken()
                self.assertNotIn(filer.login, asked)
                self.assertNotIn('api_emp', asked)
                decide(record, self.officer)
                mails = self.taken()
                self.assertEqual({login: mail['Subject'] for login, mail in mails.items()}, {'api_emp': subject})
                self.assertEqual(self.bells(leave, ['hr.leave_approved', 'hr.leave_refused']), self.employee.partner_id)
                self.assertEqual(len(self.bells(leave, [kind])), 1)
                self.assert_no_operations_row(leave)

    def test_a_manager_who_is_also_hr_is_asked_for_the_final_approval(self):
        self.staff.leave_manager_id = self.officer
        leave = self.file_leave()
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_hr'})
        self.assertNotIn(HR_FOLLOWS, self.plain(mails['lao_hr']))
        self.assertEqual(self.bells(leave, [FINAL_APPROVAL_KIND]), self.officer.partner_id)
        self.approve(self.approval_request(leave), self.officer)
        self.assertEqual(set(self.taken()), {'api_emp'})
        self.assertEqual(self.bells(leave, list(APPROVER_KINDS)), self.officer.partner_id)
        self.assert_no_operations_row(leave)

    def test_per_stage_asks_the_same_person_for_a_first_approval_and_never_after_their_own(self):
        self.archive_process()
        self.publish_process([STAGE_MANAGER, STAGE_OFFICERS], mode='per_stage')
        self.staff.leave_manager_id = self.officer
        leave = self.file_leave()
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_hr'})
        self.assertIn(HR_FOLLOWS, self.plain(mails['lao_hr']))
        self.approve(self.approval_request(leave), self.officer)
        self.assertEqual(set(self.taken()), {'lao_hr2'})
        self.assertEqual(self.bells(leave, [FINAL_APPROVAL_KIND]), self.officer_two.partner_id)

    def test_the_kind_follows_each_reviewer_and_every_stage_asks_again(self):
        self.service._liwan_replace_assignments(self.officer_two, [
            {'role_id': self.env.ref(role).id, 'company_id': self.env.company.id}
            for role in ('liwan_core.role_employee', 'liwan_hr.role_hr_manager', 'liwan_operations.role_operations_reviewer')
        ])
        self.archive_process()
        self.publish_process([
            STAGE_OFFICERS, {'name': 'Named', 'reviewer_ids': [self.officer_two.id]}, STAGE_OFFICERS,
        ], mode='single')
        leave = self.file_leave()
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_hr', 'lao_hr2'})
        self.assertIn(HR_FOLLOWS, self.plain(mails['lao_hr']))
        self.assertNotIn(HR_FOLLOWS, self.plain(mails['lao_hr2']))
        self.assertEqual(self.bells(leave, [FIRST_APPROVAL_KIND]), self.officer.partner_id)
        self.assertEqual(self.bells(leave, [FINAL_APPROVAL_KIND]), self.officer_two.partner_id)
        self.approve(self.approval_request(leave), self.officer)
        self.assertEqual(set(self.taken()), {'lao_hr2'})

    def test_hr_is_asked_when_the_manager_stage_is_skipped(self):
        self.staff.leave_manager_id = False
        leave = self.file_leave(self.officer, employee_id=self.staff.id)
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_hr2'}, 'never the person who filed it')
        self.assertNotIn(HR_FOLLOWS, self.plain(mails['lao_hr2']))
        self.assertFalse(self.bells(leave, [FIRST_APPROVAL_KIND]))

    def test_only_who_can_settle_for_hr_is_asked_at_the_last_stage(self):
        partial = self.custom_user('lao_partial', APPROVE_ONLY)
        partial.email = 'lao_partial@example.test'
        self.staff.leave_manager_id = partial
        leave = self.file_leave()
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_partial'})
        self.assertIn(HR_FOLLOWS, self.plain(mails['lao_partial']))
        self.staff.leave_manager_id = False
        self.file_leave(weeks=2)
        self.assertEqual(set(self.taken()), {'lao_hr', 'lao_hr2'})
        self.assertFalse(self.bells(leave, [FINAL_APPROVAL_KIND]))

    def approve_cold(self, record, user):
        """An approval that reads everything again: a warm cache hides what the approver may not read."""
        self.env.flush_all()
        self.env.invalidate_all()
        self.approve(record, user)

    def test_hr_is_told_when_a_replaced_manager_approves(self):
        leave = self.file_leave()
        self.staff.leave_manager_id = self.bystander
        self.taken()
        record = self.approval_request(leave)
        self.assertFalse(leave.with_user(self.manager_user).search([('id', '=', leave.id)]))
        self.approve_cold(record, self.manager_user)
        self.assertEqual((record.state, leave.state), ('pending', 'confirm'))
        self.assertEqual({su for _uid, su, _message in self.sent}, {False})
        mails = self.taken()
        self.assertEqual(set(mails), {'lao_hr', 'lao_hr2'})
        self.assertIn(f'A leave request for {self.staff.name} from', self.plain(mails['lao_hr']))
        self.assert_dates(leave, self.plain(mails['lao_hr']))
        self.assertEqual(self.bells(leave, [FINAL_APPROVAL_KIND]), (self.officer | self.officer_two).partner_id)
        self.assert_no_operations_row(leave)

    def test_an_officer_who_can_no_longer_decide_gets_no_notice(self):
        """The snapshot still names an account that was disabled, lost its role or left the company."""
        away = self.env['res.company'].create({'name': 'LAO Elsewhere'})

        def disable():
            self.officer_two.active = False

        def take_role():
            self.officer_two.active = True
            self.service._liwan_replace_assignments(self.officer_two, [
                {'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': self.env.company.id},
            ])

        def leave_company():
            self.service._liwan_replace_assignments(self.officer_two, [])
            self.officer_two.write({'company_ids': [Command.set(away.ids)], 'company_id': away.id})

        leaves = [self.file_leave(weeks=weeks) for weeks in (0, 2, 4)]
        self.sent.clear()
        for leave, change in zip(leaves, (disable, take_role, leave_company), strict=True):
            with self.subTest(change=change.__name__):
                record = self.approval_request(leave)
                self.assertIn(self.officer_two.id, record.stage_snapshot[1]['reviewer_ids'])
                change()
                self.approve_cold(record, self.manager_user)
                self.assertEqual(set(self.taken()), {'lao_hr'})
                self.assertEqual(self.bells(leave, [FINAL_APPROVAL_KIND]), self.officer.partner_id)

    def test_a_middle_stage_reviewer_who_lost_the_role_gets_no_notice(self):
        for user in (self.officer, self.officer_two):
            self.service._liwan_replace_assignments(user, [
                {'role_id': self.env.ref(role).id, 'company_id': self.env.company.id}
                for role in ('liwan_core.role_employee', 'liwan_hr.role_hr_manager', 'liwan_operations.role_operations_reviewer')
            ])
        self.archive_process()
        self.publish_process([
            STAGE_MANAGER, {'name': 'Named', 'reviewer_ids': [self.officer.id, self.officer_two.id]}, STAGE_OFFICERS,
        ], mode='per_stage')
        leave = self.file_leave()
        self.taken()
        self.service._liwan_replace_assignments(self.officer_two, [
            {'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': self.env.company.id},
        ])
        self.approve_cold(self.approval_request(leave), self.manager_user)
        self.assertEqual(set(self.taken()), {'lao_hr'})
        self.assertEqual(self.bells(leave, [FIRST_APPROVAL_KIND]), (self.manager_user | self.officer).partner_id)
