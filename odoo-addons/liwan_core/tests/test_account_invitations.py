# Part of Odoo. See LICENSE file for full copyright and licensing details.
import threading
from datetime import timedelta

from odoo import fields
from odoo.exceptions import (
    AccessDenied,
    AccessError,
    LockError,
    UserError,
    ValidationError,
)
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.account_token import hash_token

PASSWORD = 'twelve-chars-ok'
MOBILE = '+966500000001'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestAccountInvitations(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.admin = new_test_user(cls.env, login='invite_admin', groups='base.group_user')
        system_role = cls.env.ref('liwan_core.role_system_admin')
        cls.env['liwan.access.service']._liwan_replace_assignments(
            cls.admin, [{'role_id': system_role.id, 'company_id': cls.company.id}],
        )
        cls.role = cls.env.ref('liwan_core.role_employee')
        cls.assignments = [{'role_id': cls.role.id, 'company_id': cls.company.id}]

    def setUp(self):
        super().setUp()
        self.sent = []
        self.real_send = type(self.env['liwan.account.mail'])._liwan_send
        self.patch(
            type(self.env['liwan.account.mail']), '_liwan_send',
            lambda model, token, raw: self.sent.append((token, raw)),
        )
        self.service = self.env['liwan.access.service'].with_user(self.admin)
        self.public = self.env['liwan.access.service'].with_user(self.env.ref('base.public_user'))

    def _invite(self, login='invitee@example.com', name='Invitee'):
        return self.service._liwan_invite_account(name, login, self.assignments)

    def _version(self, user):
        return self.service._liwan_user_version(user)

    def _invitation(self, user):
        return self.service._liwan_invitation_states(user)[user.id]

    def _seats(self):
        return self.env['res.users'].search_count([('share', '=', False), ('id', '!=', self.env.ref('base.user_root').id)])

    def _stored_password(self, user):
        self.env.cr.execute('SELECT password FROM res_users WHERE id = %s', [user.id])
        return self.env.cr.fetchone()[0]

    def _can_sign_in(self, user, password):
        try:
            user.with_user(user)._check_credentials({'type': 'password', 'login': user.login, 'password': password}, {'interactive': True})
        except AccessDenied:
            return False
        return True

    def _run_postcommit(self):
        """Run the postcommit hooks, then the delivery threads they started (captured, not spawned)."""
        started = []

        class CapturedThread:
            def __init__(thread, target=None, args=(), name=None, daemon=None):
                thread.target, thread.args, thread.daemon = target, args, daemon
                thread.name = name

            def start(thread):
                started.append(thread)

        self.patch(threading, 'Thread', CapturedThread)
        self.env.flush_all()
        with self.enter_registry_test_mode():
            self.env.cr.postcommit.run()
            for thread in started:
                thread.target(*thread.args)
        return started

    def _assert_invalid_token(self, call, *args):
        with self.assertRaises(ValidationError) as caught:
            call(*args)
        self.assertEqual(caught.exception.code, 'invalid_token')
        self.assertEqual(caught.exception.status, 404)

    def test_invite_creates_passwordless_active_user_holding_a_seat(self):
        seats = self._seats()
        user = self._invite()
        self.assertTrue(user.active)
        self.assertFalse(self._stored_password(user))
        self.assertEqual(self._seats(), seats + 1)
        token = self.env['liwan.account.token'].sudo().search([('user_id', '=', user.id)])
        self.assertEqual((token.purpose, token.delivery), ('invite', 'pending'))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], token)
        self.assertEqual(token.token_hash, hash_token(self.sent[0][1]))
        self.assertEqual(self._invitation(user)['state'], 'pending')

    def test_accept_sets_password_once_and_leaves_the_number_to_the_holder(self):
        user = self._invite()
        raw = self.sent[0][1]
        accepted = self.public._liwan_accept_invitation(raw, PASSWORD)
        self.assertEqual(accepted, user)
        self.assertTrue(self._can_sign_in(user, PASSWORD))
        # The join flow carries no mobile: the signed-in holder saves and verifies it once.
        self.assertFalse(user.liwan_mobile)
        self.assertFalse(user.liwan_mobile_verified_at)
        self.assertTrue(self.env['liwan.account.token'].sudo().search([('user_id', '=', user.id)]).consumed_at)
        self._assert_invalid_token(self.public._liwan_accept_invitation, raw, PASSWORD)
        self.assertIsNone(self._invitation(user))

    def test_resend_and_login_change_revoke_previous_link(self):
        user = self._invite()
        first = self.sent[-1][1]
        self.service._liwan_resend_invitation(user, self._version(user))
        second = self.sent[-1][1]
        self.assertNotEqual(first, second)
        self._assert_invalid_token(self.public._liwan_accept_invitation, first, PASSWORD)
        self.service._liwan_change_invitation_login(user, 'fixed@example.com', self._version(user))
        third = self.sent[-1][1]
        self._assert_invalid_token(self.public._liwan_accept_invitation, second, PASSWORD)
        self.assertEqual((user.login, user.email), ('fixed@example.com', 'fixed@example.com'))
        self.public._liwan_accept_invitation(third, PASSWORD)
        self.assertTrue(self._can_sign_in(user, PASSWORD))

    def test_stale_version_refused_and_only_one_link_stays_usable(self):
        user = self._invite()
        stale = self._version(user)
        self.service._liwan_resend_invitation(user, stale)
        winner = self.sent[-1][1]
        with self.assertRaises(ValidationError) as caught:
            self.service._liwan_resend_invitation(user, stale)
        self.assertEqual((caught.exception.code, caught.exception.status), ('conflict', 409))
        self.assertTrue(self.service._liwan_token_usable(winner, 'invite'))

    def test_cancel_archives_and_frees_seat_and_kills_link(self):
        seats = self._seats()
        user = self._invite()
        raw = self.sent[0][1]
        self.service._liwan_cancel_invitation(user, self._version(user))
        self.assertFalse(user.active)
        self.assertEqual(self._seats(), seats)
        self.assertFalse(self.service._liwan_token_usable(raw, 'invite'))

    def test_accept_after_cancel_fails_and_keeps_user_archived(self):
        user = self._invite()
        raw = self.sent[0][1]
        self.service._liwan_cancel_invitation(user, self._version(user))
        self._assert_invalid_token(self.public._liwan_accept_invitation, raw, PASSWORD)
        self.assertFalse(user.active)
        self.assertFalse(self._stored_password(user))

    def test_reinvite_same_email_reactivates_archived_row(self):
        user = self._invite()
        self.service._liwan_cancel_invitation(user, self._version(user))
        again = self._invite(name='Invitee Again')
        self.assertEqual(again, user)
        self.assertTrue(user.active)
        self.assertEqual(user.name, 'Invitee Again')
        self.assertEqual(self.env['res.users'].with_context(active_test=False).search_count(
            [('login', '=', 'invitee@example.com')]), 1)
        self.assertTrue(self.service._liwan_token_usable(self.sent[-1][1], 'invite'))

    def test_existing_login_is_refused(self):
        user = self._invite()
        self.public._liwan_accept_invitation(self.sent[0][1], PASSWORD)
        with self.assertRaises(ValidationError) as caught:
            self._invite()
        self.assertEqual((caught.exception.code, caught.exception.status), ('account_exists', 409))
        user.sudo().action_archive()
        with self.assertRaises(ValidationError) as caught:
            self._invite()
        self.assertEqual(caught.exception.code, 'account_exists')

    def _outside_account(self, login, **values):
        """An account made outside the product, whose login keeps its capitals."""
        return new_test_user(self.env, login=login, email=login.lower(), groups='base.group_user', **values)

    def _assert_account_exists(self, call):
        with self.assertRaises(ValidationError) as caught:
            call()
        self.assertEqual((caught.exception.code, caught.exception.status), ('account_exists', 409))
        return caught.exception

    def test_an_upper_case_login_is_the_same_account_when_inviting(self):
        old = self._outside_account('Old.Name@Example.com')
        accounts = self.env['res.users'].with_context(active_test=False)
        before = accounts.search_count([])
        self._assert_account_exists(lambda: self._invite('old.name@example.com'))
        pending = self._invite()
        self._assert_account_exists(
            lambda: self.service._liwan_change_invitation_login(pending, 'old.name@example.com', self._version(pending)),
        )
        self.assertEqual((pending.login, accounts.search_count([])), ('invitee@example.com', before + 1))
        # "_" is a letter of the address, not the wildcard of the search.
        self.assertTrue(self._invite('old_name@example.com'))
        self.assertEqual(old.login, 'Old.Name@Example.com')

    def test_an_upper_case_login_is_the_same_account_as_a_member(self):
        branch = self.env['res.company'].create({'name': 'Invitation branch', 'parent_id': self.company.id})
        outsider = self._outside_account('Branch.Name@Example.com', company_id=branch.id, company_ids=[Command.set(branch.ids)])
        self.env['liwan.access.service']._liwan_replace_assignments(
            outsider, [{'role_id': self.role.id, 'company_id': branch.id}],
        )
        refusal = self._assert_account_exists(lambda: self._invite('branch.name@example.com'))
        self.assertEqual(refusal.details['existing_account']['home_company']['id'], branch.id)
        self.assertEqual(self.service._liwan_membership_account('branch.name@example.com', self.company), outsider)

    def test_an_upper_case_account_receives_its_reset_link(self):
        old = self._outside_account('Old.Name@Example.com')
        for typed in ('old.name@example.com', 'Old.Name@Example.com'):
            with self.subTest(typed=typed):
                self.sent.clear()
                self.public._liwan_request_password_reset(typed)
                self.assertEqual([token.user_id for token, _raw in self.sent], [old])
        # The sign-in itself stays exact.
        Users = self.env['res.users']
        self.assertEqual(Users.search(Users._get_login_domain('Old.Name@Example.com')), old)
        self.assertFalse(Users.search(Users._get_login_domain('old.name@example.com')))

    def test_the_exact_login_wins_over_another_case(self):
        capitals, exact = self._outside_account('Twin@Example.com'), self._outside_account('twin@example.com')
        self.public._liwan_request_password_reset('twin@example.com')
        self.assertEqual([token.user_id for token, _raw in self.sent], [exact])
        find = self.service._liwan_account_of_login
        self.assertEqual(find(self.env['res.users'], 'Twin@Example.com'), capitals)
        self.assertEqual(find(self.env['res.users'], 'twin@example.com', other_than=exact.ids), capitals)
        self.assertFalse(find(self.env['res.users'], 'twin@example.com', other_than=(exact | capitals).ids))

    def test_expired_invite_keeps_seat_and_reports_expired(self):
        seats = self._seats()
        user = self._invite()
        token = self.env['liwan.account.token'].sudo().search([('user_id', '=', user.id)])
        token.expires_at = fields.Datetime.now() - timedelta(minutes=1)
        self.assertEqual(self._invitation(user)['state'], 'expired')
        self.assertEqual(self._seats(), seats + 1)
        self._assert_invalid_token(self.public._liwan_accept_invitation, self.sent[0][1], PASSWORD)
        self.service._liwan_resend_invitation(user, self._version(user))
        self.assertEqual(self._invitation(user)['state'], 'pending')

    def test_reset_token_rejected_on_accept_and_invite_token_rejected_on_reset(self):
        accepted = self._invite()
        self.public._liwan_accept_invitation(self.sent[0][1], PASSWORD)
        self.service._liwan_send_reset_link(accepted, self._version(accepted))
        reset_raw = self.sent[-1][1]
        self._assert_invalid_token(self.public._liwan_accept_invitation, reset_raw, PASSWORD)
        pending = self._invite('pending@example.com')
        invite_raw = self.sent[-1][1]
        self._assert_invalid_token(self.public._liwan_reset_password_with_token, invite_raw, PASSWORD)
        self.assertIs(self.service._liwan_token_usable(invite_raw, 'reset'), False)
        self.assertTrue(self.service._liwan_token_usable(invite_raw, 'invite'))
        with self.assertRaises(ValidationError) as caught:
            self.service._liwan_send_reset_link(pending, self._version(pending))
        self.assertEqual(caught.exception.code, 'invitation_pending')

    def test_forgot_password_silent_for_unknown_and_rate_limited(self):
        user = self._invite()
        self.public._liwan_accept_invitation(self.sent[0][1], PASSWORD)
        self.sent.clear()
        for email in ('nobody@example.com', '', None, 7, 'not-an-email'):
            self.assertIsNone(self.public._liwan_request_password_reset(email))
        self.assertEqual(self.sent, [])
        for _ in range(4):
            self.assertIsNone(self.public._liwan_request_password_reset('Invitee@Example.com'))
        self.assertEqual(len(self.sent), 3)
        self.assertEqual({token.user_id for token, _raw in self.sent}, {user})

    def test_forgot_password_drops_a_request_whose_account_row_is_locked(self):
        user = self._invite()
        self.public._liwan_accept_invitation(self.sent[0][1], PASSWORD)
        self.sent.clear()

        def locked(records, **kwargs):
            msg = 'locked by a concurrent request'
            raise LockError(msg)

        self.patch(type(user), 'lock_for_update', locked)
        self.assertIsNone(self.public._liwan_request_password_reset(user.login))
        self.assertEqual(self.sent, [])

    def test_issuing_a_link_locks_the_account_row(self):
        user = self._invite()
        self.public._liwan_accept_invitation(self.sent[0][1], PASSWORD)
        calls = []
        real_lock = type(user).lock_for_update

        def spy(records, **kwargs):
            calls.append((records.ids, kwargs))
            return real_lock(records, **kwargs)

        self.patch(type(user), 'lock_for_update', spy)
        self.env['liwan.account.token']._liwan_issue(user, 'reset')
        self.assertIn(([user.id], {'allow_referencing': True}), calls)

    def test_forgot_password_audit_row_has_no_actor(self):
        user = self._invite()
        self.public._liwan_accept_invitation(self.sent[0][1], PASSWORD)
        self.public._liwan_request_password_reset(user.login)
        entry = self.env['liwan.access.audit'].search([
            ('action', '=', 'user.reset_link_requested'), ('target_id', '=', user.id),
        ])
        self.assertEqual(len(entry), 1)
        self.assertFalse(entry.actor_id)

    def test_forgot_password_ignores_pending_archived_and_protected_users(self):
        self._invite('pending@example.com')
        archived = self._invite('archived@example.com')
        self.service._liwan_cancel_invitation(archived, self._version(archived))
        new_test_user(self.env, login='vendor@example.com', groups='liwan_core.group_vendor_support')
        self.sent.clear()
        for email in ('pending@example.com', 'archived@example.com', 'vendor@example.com'):
            self.public._liwan_request_password_reset(email)
        self.assertEqual(self.sent, [])

    def test_reset_with_token_revokes_other_sessions(self):
        user = self._invite()
        self.public._liwan_accept_invitation(self.sent[0][1], PASSWORD)
        before = user._session_token_hash_compute('sid', user._session_token_get_values())
        self.public._liwan_request_password_reset(user.login)
        self.public._liwan_reset_password_with_token(self.sent[-1][1], 'another-twelve-chars')
        user.invalidate_recordset()
        after = user._session_token_hash_compute('sid', user._session_token_get_values())
        self.assertNotEqual(before, after)
        self.assertTrue(self._can_sign_in(user, 'another-twelve-chars'))
        self.assertFalse(self._can_sign_in(user, PASSWORD))
        self._assert_invalid_token(self.public._liwan_reset_password_with_token, self.sent[-1][1], PASSWORD + 'x')

    def test_reset_with_token_revokes_every_remembered_device(self):
        user = self._invite()
        self.public._liwan_accept_invitation(self.sent[0][1], PASSWORD)
        devices = self.env['liwan.login.device'].sudo()
        _record, raw = devices._liwan_issue(user, 'laptop')
        self.assertTrue(devices._liwan_usable(raw))
        self.public._liwan_request_password_reset(user.login)
        self.public._liwan_reset_password_with_token(self.sent[-1][1], 'another-twelve-chars')
        self.assertFalse(devices._liwan_usable(raw))
        audit = self.env['liwan.access.audit'].sudo().search([('action', '=', 'user.password_reset')], limit=1)
        self.assertEqual(audit.after.get('devices_revoked'), 1)

    def test_accept_refuses_a_weak_password_without_consuming_the_link(self):
        self._invite()
        raw = self.sent[0][1]
        with self.assertRaises(ValidationError) as caught:
            self.public._liwan_accept_invitation(raw, 'x' * 11)
        self.assertEqual((caught.exception.code, caught.exception.field), ('weak_password', 'password'))
        self.assertTrue(self.service._liwan_token_usable(raw, 'invite'))
        self.public._liwan_accept_invitation(raw, PASSWORD)
        self.assertFalse(self.service._liwan_token_usable(raw, 'invite'))

    def test_model_refuses_a_malformed_mobile_on_any_path(self):
        user = self._invite()
        for value in ('0500000001', '966500000001', '+0500000001', '+96650', '+9665000000010000', '+966 500000001', 'abc'):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                with self.env.cr.savepoint():
                    user.sudo().write({'liwan_mobile': value})
        user.sudo().write({'liwan_mobile': MOBILE})
        self.assertEqual(user.liwan_mobile, MOBILE)
        # A number saved without its stamp is a number to verify.
        self.assertFalse(user.liwan_mobile_verified_at)

    def test_mobile_required_rules(self):
        service = self.env['liwan.access.service']
        user = self._invite()
        self.assertTrue(service._liwan_mobile_required(user))
        self.public._liwan_accept_invitation(self.sent[0][1], PASSWORD)
        # Joining saves no number: the accepted account still owes a verified one.
        self.assertTrue(service._liwan_mobile_required(user))
        user.sudo().write({'liwan_mobile': MOBILE, 'liwan_mobile_verified_at': fields.Datetime.now()})
        self.assertFalse(service._liwan_mobile_required(user))
        self.assertFalse(service._liwan_mobile_required(self.env.ref('base.user_root')))
        vendor = new_test_user(self.env, login='vendor_mobile', groups='liwan_core.group_vendor_support')
        self.assertFalse(service._liwan_mobile_required(vendor))
        self.assertFalse(service._liwan_mobile_required(self.env.ref('base.public_user')))

    def test_send_failure_marks_delivery_failed(self):
        self.patch(type(self.env['liwan.account.mail']), '_liwan_send', self.real_send)
        self.env['ir.config_parameter'].set_param('web.base.url', 'https://tenant.example.com')
        self.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@liwanos.com>')

        def failing(server, message, *args, **kwargs):
            msg = 'smtp is down'
            raise OSError(msg)

        self.patch(type(self.env['ir.mail_server']), 'send_email', failing)
        user = self._invite()
        token = self.env['liwan.account.token'].sudo().search([('user_id', '=', user.id)])
        self.assertTrue(user.active)
        self._run_postcommit()
        token.invalidate_recordset()
        self.assertEqual(token.delivery, 'failed')
        self.assertEqual(self._invitation(user)['delivery'], 'failed')
        self.service._liwan_resend_invitation(user, self._version(user))

    def test_postcommit_hands_the_send_to_a_daemon_thread(self):
        self.patch(type(self.env['liwan.account.mail']), '_liwan_send', self.real_send)
        self.env['ir.config_parameter'].set_param('web.base.url', 'https://tenant.example.com')
        self.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@liwanos.com>')
        calls = []
        self.patch(
            type(self.env['ir.mail_server']), 'send_email',
            lambda server, message, *args, **kwargs: calls.append(message),
        )
        user = self._invite()
        token = self.env['liwan.account.token'].sudo().search([('user_id', '=', user.id)])
        started = []

        class CapturedThread:
            def __init__(thread, target=None, args=(), name=None, daemon=None):
                thread.daemon = daemon
                started.append(thread)

            def start(thread):
                thread.started = True

        self.patch(threading, 'Thread', CapturedThread)
        self.env.flush_all()
        with self.enter_registry_test_mode():
            self.env.cr.postcommit.run()
        self.assertEqual(len(started), 1)
        self.assertTrue(started[0].started)
        self.assertTrue(started[0].daemon)
        self.assertEqual(calls, [])
        token.invalidate_recordset()
        self.assertEqual(token.delivery, 'pending')

    def test_mail_server_user_error_marks_delivery_failed(self):
        self.patch(type(self.env['liwan.account.mail']), '_liwan_send', self.real_send)
        self.env['ir.config_parameter'].set_param('web.base.url', 'https://tenant.example.com')
        self.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@liwanos.com>')

        def refusing(server, message, *args, **kwargs):
            msg = 'the mail server refused the message'
            raise UserError(msg)

        self.patch(type(self.env['ir.mail_server']), 'send_email', refusing)
        user = self._invite()
        token = self.env['liwan.account.token'].sudo().search([('user_id', '=', user.id)])
        self._run_postcommit()
        token.invalidate_recordset()
        self.assertEqual(token.delivery, 'failed')

    def test_a_reset_link_goes_to_the_account_address(self):
        self.patch(type(self.env['liwan.account.mail']), '_liwan_send', self.real_send)
        self.env['ir.config_parameter'].set_param('web.base.url', 'https://tenant.example.com')
        self.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@liwanos.com>')
        captured = []
        self.patch(
            type(self.env['ir.mail_server']), 'send_email',
            lambda server, message, *args, **kwargs: captured.append(message['To']),
        )
        for login, email, recipients, delivery in (
            ('reset.login@example.com', 'contact@example.com', ['reset.login@example.com'], 'sent'),
            ('reset_login', 'contact@example.com', ['contact@example.com'], 'sent'),
            ('reset_nowhere', False, [], 'failed'),
        ):
            with self.subTest(login=login):
                captured.clear()
                user = new_test_user(self.env, login=login, groups='base.group_user')
                user.email = email
                self.service._liwan_send_reset_link(user.with_user(self.admin), self._version(user))
                self._run_postcommit()
                token = self.env['liwan.account.token'].sudo().search([('user_id', '=', user.id)])
                token.invalidate_recordset()
                self.assertEqual((captured, token.delivery), (recipients, delivery))

    def test_sent_mail_carries_link_in_both_languages_and_marks_sent(self):
        self.patch(type(self.env['liwan.account.mail']), '_liwan_send', self.real_send)
        self.env['ir.config_parameter'].set_param('web.base.url', 'https://tenant.example.com/')
        self.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@liwanos.com>')
        captured = []
        self.patch(
            type(self.env['ir.mail_server']), 'send_email',
            lambda server, message, *args, **kwargs: captured.append(message),
        )
        user = self._invite(name='Layla')
        self._run_postcommit()
        token = self.env['liwan.account.token'].sudo().search([('user_id', '=', user.id)])
        self.assertEqual((token.delivery, bool(token.sent_at)), ('sent', True))
        message = captured[0]
        self.assertEqual(message['To'], 'invitee@example.com')
        text = message.get_body(('plain',)).get_content()
        html = message.get_body(('html',)).get_content()
        self.assertIn('https://tenant.example.com/join?token=', text)
        self.assertIn('Layla', text)
        self.assertIn('Hello Layla', text)
        self.assertIn('مرحبًا', text)
        self.assertIn('https://tenant.example.com/join?token=', html)

    def test_no_raw_token_at_rest(self):
        user = self._invite()
        self.service._liwan_resend_invitation(user, self._version(user))
        raws = [raw for _token, raw in self.sent]
        self.env.cr.execute('SELECT * FROM liwan_account_token')
        columns = [column.name for column in self.env.cr.description]
        for row in self.env.cr.fetchall():
            for column, value in zip(columns, row, strict=True):
                self.assertFalse(any(raw in str(value) for raw in raws), column)
        audit = self.env['liwan.access.audit'].search([('target_id', '=', user.id)])
        for event in audit:
            self.assertFalse(any(raw in str(event.before) + str(event.after) for raw in raws))

    def test_reactivate_sends_invite_for_cancelled_invitee_and_reset_for_accepted(self):
        pending = self._invite()
        self.service._liwan_cancel_invitation(pending, self._version(pending))
        self.service._liwan_reactivate_user(pending, self._version(pending))
        self.assertEqual(self.sent[-1][0].purpose, 'invite')
        accepted = self._invite('accepted@example.com')
        self.public._liwan_accept_invitation(self.sent[-1][1], PASSWORD)
        self.service._liwan_disable_user(accepted, self._version(accepted))
        self.service._liwan_reactivate_user(accepted, self._version(accepted))
        self.assertEqual(self.sent[-1][0].purpose, 'reset')
        self.assertTrue(accepted.active)

    def test_reactivation_does_not_revive_the_old_password(self):
        user = self._invite()
        self.public._liwan_accept_invitation(self.sent[-1][1], PASSWORD)
        self.assertTrue(self._can_sign_in(user, PASSWORD))
        self.service._liwan_disable_user(user, self._version(user))
        self.service._liwan_reactivate_user(user, self._version(user))
        self.assertFalse(self._can_sign_in(user, PASSWORD))
        self.public._liwan_reset_password_with_token(self.sent[-1][1], 'another-twelve-chars')
        self.assertTrue(self._can_sign_in(user, 'another-twelve-chars'))

    def test_purge_deletes_old_links_but_keeps_the_invitation_of_a_user_who_never_accepted(self):
        old = fields.Datetime.now() - timedelta(days=31)
        recent = fields.Datetime.now() - timedelta(days=5)
        Token = self.env['liwan.account.token'].sudo()
        accepted = self._invite('accepted@example.com')
        self.public._liwan_accept_invitation(self.sent[-1][1], PASSWORD)
        self.service._liwan_send_reset_link(accepted, self._version(accepted))
        self.service._liwan_send_reset_link(accepted, self._version(accepted))
        invite, revoked_reset, live_reset = Token.search([('user_id', '=', accepted.id)], order='id')
        invite.consumed_at = old
        revoked_reset.revoked_at = old
        live_reset.expires_at = recent
        cancelled = self._invite('cancelled@example.com')
        self.service._liwan_cancel_invitation(cancelled, self._version(cancelled))
        Token.search([('user_id', '=', cancelled.id)]).revoked_at = old
        pending = self._invite('pending@example.com')
        self.service._liwan_resend_invitation(pending, self._version(pending))
        first_pending, latest_pending = Token.search([('user_id', '=', pending.id)], order='id')
        first_pending.revoked_at = old
        expired_reset = Token.create({
            'user_id': accepted.id, 'purpose': 'reset', 'token_hash': 'e' * 64, 'expires_at': old,
        })
        Token._liwan_purge()
        remaining = Token.search([]).ids
        for gone in (invite, revoked_reset, first_pending, expired_reset):
            self.assertNotIn(gone.id, remaining)
        for kept in (live_reset, latest_pending, Token.search([('user_id', '=', cancelled.id)])):
            self.assertTrue(set(kept.ids) <= set(remaining))
        self.service._liwan_invite_account('Cancelled', 'cancelled@example.com', self.assignments)
        self.assertTrue(cancelled.active)

    def test_admin_actions_need_the_right_capability_and_a_pending_user(self):
        accepted = self._invite()
        self.public._liwan_accept_invitation(self.sent[0][1], PASSWORD)
        with self.assertRaises(ValidationError) as caught:
            self.service._liwan_resend_invitation(accepted, self._version(accepted))
        self.assertEqual((caught.exception.code, caught.exception.status), ('invitation_not_pending', 409))
        plain = new_test_user(self.env, login='plain_employee', groups='base.group_user')
        with self.assertRaisesRegex(AccessError, 'forbidden'):
            self.env['liwan.access.service'].with_user(plain)._liwan_invite_account(
                'X', 'x@example.com', self.assignments,
            )
