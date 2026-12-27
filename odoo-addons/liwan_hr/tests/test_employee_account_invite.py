# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import get_db_name, new_test_user, tagged

from odoo.addons.liwan_api.tests.common import LiwanApiCase

PASSWORD = 'invitee-chosen-pass-1'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestEmployeeAccountInvite(LiwanApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = new_test_user(
            cls.env, login='employee_invite_admin', password='employee_invite_admin_pass_123',
            groups='liwan_core.group_access_admin,liwan_core.group_employee',
        )
        cls.employee_record = cls.env['hr.employee'].create({
            'name': 'Invite Target', 'work_email': 'invite.target@example.com',
            'company_id': cls.env.company.id,
        })
        cls.role = cls.env.ref('liwan_core.role_employee')
        cls.hr_manager = new_test_user(
            cls.env, login='employee_invite_hr', password='employee_invite_hr_pass_123', groups='base.group_user',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.hr_manager, [
            {'role_id': cls.env.ref('liwan_hr.role_hr_manager').id, 'company_id': cls.env.company.id},
        ])
        cls.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@example.test>')

    def setUp(self):
        super().setUp()
        self.sent = []
        self.patch(
            type(self.env['liwan.account.mail']), '_liwan_send',
            lambda model, token, raw: self.sent.append((token.purpose, token.user_id.login, raw)),
        )
        self.codes = []
        self.patch(
            type(self.env['liwan.sms.gateway']), '_liwan_send',
            lambda model, channel, destination, body: self.codes.append((channel, destination)),
        )
        self._admin()

    def _admin(self):
        self.authenticate('employee_invite_admin', 'employee_invite_admin_pass_123')

    def _accept(self):
        """Set the password from the last invitation link, as its receiver."""
        self.authenticate(None, None)
        accepted = self.api('POST', '/api/v1/public/account/invitation/accept', {'token': self.sent[-1][2], 'password': PASSWORD})
        self.assertEqual(accepted.status_code, 200, accepted.text)

    def _assert_code_goes_to(self, login):
        """The password step of LOGIN offers the email channel, and the code goes to LOGIN."""
        self.authenticate(None, None)
        self.env['liwan.login.code'].search([]).unlink()
        step = self.url_open('/web/session/authenticate', json={
            'jsonrpc': '2.0', 'method': 'call', 'id': 0,
            'params': {'db': get_db_name(), 'login': login, 'password': PASSWORD},
        }, headers={'Content-Type': 'application/json'})
        self.assertIsNone(step.json()['result']['uid'], step.text)
        channels = self.api('GET', '/api/v1/auth/channels')
        self.assertIs(channels.json()['has_email'], True, channels.text)
        sent = self.api('POST', '/api/v1/auth/code', {'channel': 'email'})
        self.assertEqual(sent.status_code, 200, sent.text)
        self.assertEqual(self.codes[-1], ('email', login))

    def _grant(self, **overrides):
        return self.api('POST', '/api/v1/admin/employee-accounts', {
            'employee_id': self.employee_record.id,
            'login': 'invite.target@example.com',
            'assignments': [{'role_id': self.role.id, 'scope': {'kind': 'company', 'id': self.env.company.id}}],
            **overrides,
        })

    def test_employee_grant_sends_invite_and_keeps_work_email(self):
        response = self._grant(login='  Chosen.Login@Example.com ')
        self.assertEqual(response.status_code, 201, response.text)
        created = response.json()
        self.assertEqual(created['login'], 'chosen.login@example.com')
        self.assertEqual(created['invitation']['state'], 'pending')
        self.assertEqual(created['employee']['id'], self.employee_record.id)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], 'invite')
        self.employee_record.invalidate_recordset()
        self.assertEqual(self.employee_record.work_email, 'invite.target@example.com')
        self.assertEqual(self.employee_record.user_id.id, created['id'])

        edited = self.api('PATCH', f"/api/v1/admin/users/{created['id']}/invitation", {
            'login': 'second.choice@example.com', 'expected_version': created['version'],
        })
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()['login'], 'second.choice@example.com')
        self.employee_record.invalidate_recordset()
        self.employee_record.work_contact_id.invalidate_recordset()
        self.assertEqual(self.employee_record.work_email, 'invite.target@example.com')
        self.assertEqual(self.employee_record.work_contact_id.email, 'invite.target@example.com')
        self.assertEqual(self.sent[-1][1], 'second.choice@example.com')

    def test_an_employee_without_a_work_email_signs_in_with_a_code_at_the_login(self):
        self.employee_record.work_email = False
        created = self._grant(login='first.choice@example.com')
        self.assertEqual(created.status_code, 201, created.text)
        body = created.json()
        # The address of the code follows the corrected login of a pending invitation.
        edited = self.api('PATCH', f"/api/v1/admin/users/{body['id']}/invitation", {
            'login': 'corrected.choice@example.com', 'expected_version': body['version'],
        })
        self.assertEqual(edited.status_code, 200, edited.text)
        self._accept()
        self._assert_code_goes_to('corrected.choice@example.com')
        self.env.invalidate_all()
        self.assertFalse(self.employee_record.work_email)
        self.assertFalse(self.employee_record.work_contact_id.email)

    def test_a_cancelled_invitation_sent_again_without_a_work_email_reaches_the_login(self):
        self.employee_record.work_email = False
        created = self._grant().json()
        cancelled = self.api('POST', f"/api/v1/admin/users/{created['id']}/invitation/cancel", {
            'expected_version': created['version'],
        })
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        again = self.api('POST', '/api/v1/admin/users', {
            'name': 'Invite Target', 'login': 'invite.target@example.com',
            'assignments': [{'role_id': self.role.id, 'scope': {'kind': 'company', 'id': self.env.company.id}}],
        })
        self.assertEqual((again.status_code, again.json()['id']), (201, created['id']), again.text)
        self._accept()
        self._assert_code_goes_to('invite.target@example.com')
        self.env.invalidate_all()
        self.assertFalse(self.employee_record.work_email)

    def test_an_hr_edit_of_the_work_email_does_not_move_the_sign_in_code(self):
        created = self._grant(login='own.login@example.com')
        self.assertEqual(created.status_code, 201, created.text)
        self._accept()
        self._assert_code_goes_to('own.login@example.com')
        self.assertFalse(self.env['liwan.access.service']._liwan_has_capability(self.hr_manager, 'access.users.grant'))
        self.authenticate('employee_invite_hr', 'employee_invite_hr_pass_123')
        edited = self.api('PATCH', f'/api/v1/hr/employees/{self.employee_record.id}', {'work_email': 'taken.over@example.com'})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.env.invalidate_all()
        self.assertEqual(self.employee_record.user_id.email, 'taken.over@example.com')
        self._assert_code_goes_to('own.login@example.com')

    def test_cancelled_invitation_login_cannot_be_taken_by_another_employee(self):
        first = self._grant()
        self.assertEqual(first.status_code, 201, first.text)
        created = first.json()
        cancelled = self.api('POST', f"/api/v1/admin/users/{created['id']}/invitation/cancel", {
            'expected_version': created['version'],
        })
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        other = self.env['hr.employee'].create({
            'name': 'Other Employee', 'work_email': 'other.employee@example.com',
            'company_id': self.env.company.id,
        })
        sent = len(self.sent)
        response = self._grant(employee_id=other.id)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'account_exists'), response.text)
        self.assertEqual(response.json()['field'], 'login')
        self.assertEqual(len(self.sent), sent)
        other.invalidate_recordset(['user_id'])
        self.assertFalse(other.user_id)

    def test_employee_grant_rejects_password_key(self):
        response = self._grant(password='twelve-chars-ok')
        self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))
        self.assertEqual(response.json()['field'], 'password')
        self.employee_record.invalidate_recordset(['user_id'])
        self.assertFalse(self.employee_record.user_id)
        self.assertEqual(self.sent, [])
