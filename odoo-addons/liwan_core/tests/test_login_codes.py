# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hashlib
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api, fields
from odoo.exceptions import AccessError, LockError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_core.models import login_code
from odoo.addons.liwan_core.models.login_code import (
    CODE_ATTEMPTS,
    CODE_LENGTH,
    CODE_TTL,
    HOURLY_SENDS,
    RESEND_COOLDOWN,
    USER_DAILY_SENDS,
)
from odoo.addons.liwan_core.models.sms_gateway import SmsDeliveryError

PASSWORD = 'twelve-chars-ok'
MOBILE = '+966590000001'
OTHER_MOBILE = '+966590000002'


class LoginCodeCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env, login='code_user', password=PASSWORD, name='Code User',
            groups='liwan_core.group_employee',
        )
        # A sign-in SMS goes only to a number a code has verified: the fixture holds it verified.
        cls.user.write({'liwan_mobile': MOBILE, 'liwan_mobile_verified_at': fields.Datetime.now()})
        cls.service = cls.env['liwan.login.code']
        cls.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@example.test>')

    def setUp(self):
        super().setUp()
        self.sent = []
        self.patch(
            type(self.env['liwan.sms.gateway']), '_liwan_send',
            lambda model, channel, destination, body: self.sent.append((channel, destination, body)),
        )

    def issue(self, channel='sms', user=None):
        return self.service._liwan_issue(user or self.user, channel)

    def sent_code(self):
        """The plain 6-digit code of the last message, read back out of the body the gateway was handed."""
        return self.sent[-1][2].split()[-1]

    def clear_cooldown(self, user=None):
        """Age every code of USER past its cooldown, as waiting a minute would."""
        self.env['liwan.login.code'].search([
            ('user_id', '=', (user or self.user).id),
        ]).write({'cooldown_until': fields.Datetime.now() - timedelta(seconds=1)})


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestLoginCodeIssue(LoginCodeCase):

    def test_a_code_is_six_digits_and_only_its_hash_is_stored(self):
        outcome = self.issue()
        code = self.sent_code()
        self.assertEqual(outcome.error, '')
        self.assertEqual(len(code), CODE_LENGTH)
        self.assertTrue(code.isdigit())
        self.assertEqual(outcome.channel, 'sms')
        self.assertEqual(self.sent[-1][1], MOBILE)
        self.assertEqual(outcome.destination, f'***{MOBILE[-3:]}')
        self.assertNotEqual(outcome.record.code_hash, code)
        self.assertEqual(outcome.record.code_hash, hashlib.sha256(code.encode()).hexdigest())
        self.assertFalse(outcome.record.consumed_at)

    def test_the_code_expires_after_five_minutes(self):
        outcome = self.issue()
        self.assertEqual(outcome.record.expires_at - fields.Datetime.now(), CODE_TTL)
        outcome.record.expires_at = fields.Datetime.now() - timedelta(seconds=1)
        self.assertEqual(self.service._liwan_verify(self.user, self.sent_code()), 'invalid_code')

    def test_the_destination_is_masked_in_the_hint(self):
        outcome = self.issue()
        self.assertNotIn(MOBILE, outcome.destination)
        self.assertTrue(outcome.destination.endswith(MOBILE[-3:]))

    def test_email_is_the_channel_when_no_mobile_is_saved(self):
        self.user.liwan_mobile = False
        outcome = self.issue(channel='email')
        self.assertEqual(outcome.error, '')
        self.assertEqual(outcome.channel, 'email')
        self.assertEqual(self.sent[-1][1], self.user.email)
        self.assertIn('@', outcome.destination)
        self.assertNotIn(self.user.email, outcome.destination)

    def test_email_delivery_preserves_mailbox_case(self):
        mailbox = 'CaseSensitive@EXAMPLE.test'
        self.user.email = f'Code User <{mailbox}>'
        outcome = self.issue(channel='email')
        self.assertEqual(outcome.error, '')
        self.assertEqual(outcome.record.destination, mailbox)
        self.assertEqual(self.sent[-1][1], mailbox)

    def test_email_delivery_refuses_multiple_recipients(self):
        self.user.email = 'one@example.test, two@example.test'
        outcome = self.issue(channel='email')
        self.assertEqual(outcome.error, 'channel_unavailable')
        self.assertFalse(outcome.record)
        self.assertEqual(self.sent, [])

    def email_login_user(self, email):
        user = new_test_user(
            self.env, login='Code.Login@example.test', password=PASSWORD, name='Email Login',
            groups='liwan_core.group_employee',
        )
        user.email = email
        return user

    def test_an_email_login_gets_its_code_at_the_login_when_the_contact_has_no_email(self):
        user = self.email_login_user(False)
        outcome = self.issue(channel='email', user=user)
        self.assertEqual((outcome.error, outcome.record.destination), ('', user.login))
        self.assertEqual(self.sent[-1][1], user.login)
        self.assertEqual(outcome.destination, 'C***@example.test')
        self.assertFalse(user.email)

    def test_the_contact_email_never_moves_the_code_of_an_email_login(self):
        user = self.email_login_user('contact@example.test')
        for email in ('contact@example.test', 'moved@example.test', 'one@example.test, two@example.test'):
            with self.subTest(email=email):
                user.email = email
                self.clear_cooldown(user)
                self.assertEqual(self.issue(channel='email', user=user).error, '')
                self.assertEqual(self.sent[-1][1], user.login)

    def test_only_a_login_that_is_one_plain_address_is_the_account_address(self):
        self.user.email = 'contact@example.test'
        for login, address in (
            ('person@example.test', 'person@example.test'),
            ('code_user', 'contact@example.test'),
            ('Name <person@example.test>', 'contact@example.test'),
            ('one@example.test, two@example.test', 'contact@example.test'),
        ):
            with self.subTest(login=login):
                self.user.login = login
                self.assertEqual(self.user._liwan_account_address(), address)
        self.user.write({'login': 'code_user', 'email': False})
        self.assertEqual(self.user._liwan_account_address(), '')
        self.assertEqual(self.issue(channel='email').error, 'channel_unavailable')

    def test_a_channel_without_a_destination_is_refused(self):
        self.user.liwan_mobile = False
        outcome = self.issue(channel='sms')
        self.assertEqual(outcome.error, 'channel_unavailable')
        self.assertEqual(outcome.record, self.service.browse())
        self.assertEqual(self.sent, [])

    def test_email_without_a_sender_is_refused_before_any_code_exists(self):
        self.patch(type(self.env['liwan.outbound.mail']), '_liwan_sender', lambda model: None)
        outcome = self.issue(channel='email')
        self.assertEqual(outcome.error, 'mail_unavailable')
        self.assertFalse(outcome.record)
        self.assertEqual(self.sent, [])
        self.assertFalse(self.service.search([('user_id', '=', self.user.id)]))
        # SMS never depends on the mail sender.
        self.assertEqual(self.issue(channel='sms').error, '')

    def test_an_unknown_channel_is_refused(self):
        self.assertEqual(self.issue(channel='pigeon').error, 'channel_unavailable')

    def test_production_without_a_provider_refuses_sms(self):
        self.patch(type(self.env['liwan.sms.gateway']), '_liwan_is_production', lambda model: True)
        self.assertEqual(self.issue().error, 'sms_unavailable')
        self.assertEqual(self.sent, [])
        # Email never depends on the SMS provider.
        self.assertEqual(self.issue(channel='email').error, '')

    def test_issuing_again_revokes_the_previous_code(self):
        first = self.issue().record
        first_code = self.sent_code()
        self.clear_cooldown()
        second = self.issue().record
        self.assertNotEqual(first.id, second.id)
        self.assertTrue(first.revoked_at)
        self.assertEqual(self.service._liwan_verify(self.user, first_code), 'invalid_code')
        self.assertEqual(self.service._liwan_verify(self.user, self.sent_code()), None)

    def test_resend_waits_for_the_cooldown(self):
        self.issue()
        self.assertGreater(self.service._liwan_resend_after(self.user), 0)
        self.assertLessEqual(self.service._liwan_resend_after(self.user), int(RESEND_COOLDOWN.total_seconds()))
        refused = self.issue()
        self.assertEqual(refused.error, 'resend_cooldown')
        self.assertGreater(refused.resend_after, 0)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.service.search_count([('user_id', '=', self.user.id)]), 1)

    def test_the_hourly_cap_per_user_counts_every_channel(self):
        self.user.email = 'code-user@example.test'
        for _ in range(HOURLY_SENDS):
            self.clear_cooldown()
            self.assertEqual(self.issue().error, '')
        self.clear_cooldown()
        self.assertEqual(self.issue(channel='email').error, 'send_limit_reached')

    def test_the_hourly_cap_per_destination_counts_other_users(self):
        self.user.email = 'one-mailbox@example.test'
        for _ in range(HOURLY_SENDS):
            self.clear_cooldown()
            self.assertEqual(self.issue(channel='email').error, '')
        other = new_test_user(
            self.env, login='same_inbox', password=PASSWORD, name='Same Inbox',
            email='One-Mailbox@EXAMPLE.test', groups='liwan_core.group_employee',
        )
        self.assertEqual(self.issue(channel='email', user=other).error, 'send_limit_reached')

    def other_user(self, login, mobile=OTHER_MOBILE):
        user = new_test_user(self.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee')
        user.write({'liwan_mobile': mobile, 'liwan_mobile_verified_at': fields.Datetime.now()})
        return user

    def test_the_daily_cap_per_user_refuses_only_that_user(self):
        other = self.other_user('code_other')
        # The hourly caps are not under test: lift them so only the daily count can refuse.
        with patch.object(login_code, 'HOURLY_SENDS', USER_DAILY_SENDS * 2):
            for _ in range(USER_DAILY_SENDS):
                self.clear_cooldown()
                self.assertEqual(self.issue().error, '')
            self.clear_cooldown()
            self.assertEqual(self.issue().error, 'send_limit_reached')
            self.assertEqual(self.issue(user=other).error, '')
        self.assertFalse(self.env['liwan.login.code.alert'].search([]), 'one user at their cap raises no tenant alert')

    mobiles = 0

    def set_budget(self, value):
        """The tenant's daily SMS budget of each purpose, whatever its seats."""
        self.patch(type(self.env['liwan.login.code.quota']), '_liwan_tenant_budget', lambda model: value)

    def alerts(self):
        return self.env['liwan.login.code.alert'].search([])

    def send_from(self, *logins):
        """One SMS sign-in code for each of new accounts with their own numbers, and the refusal codes they got."""
        errors = []
        for login in logins:
            self.mobiles += 1
            errors.append(self.issue(user=self.other_user(login, f'+9665900001{self.mobiles:02d}')).error)
        return errors

    def test_the_tenant_budget_is_three_codes_a_seat_and_never_under_fifty(self):
        quota = self.env['liwan.login.code.quota']
        for seats, budget in ((0, 50), (5, 50), (16, 50), (17, 51), (40, 120)):
            with self.subTest(seats=seats), patch.object(type(quota), '_liwan_seat_count', lambda model, n=seats: n):
                self.assertEqual(quota._liwan_tenant_budget(), budget)

    def test_core_counts_the_active_internal_accounts_as_seats(self):
        quota = self.env['liwan.login.code.quota']
        # The platform answers with purchased seats; this is the answer core gives without it.
        count = login_code.LiwanLoginCodeQuota._liwan_seat_count
        before = count(quota)
        employee = new_test_user(self.env, login='code_seat', groups='liwan_core.group_employee')
        new_test_user(self.env, login='code_portal', groups='base.group_portal')
        self.assertEqual(count(quota.with_context(active_test=False)), before + 1)
        employee.action_archive()
        self.assertEqual(count(quota.with_context(active_test=False)), before)

    def test_the_tenant_budget_is_out_of_reach_of_one_user(self):
        self.assertGreater(login_code.TENANT_SENDS_FLOOR, USER_DAILY_SENDS)

    def test_the_tenant_budget_refuses_when_many_users_together_exceed_it(self):
        self.set_budget(2)
        self.assertEqual(self.send_from('code_many_a', 'code_many_b'), ['', ''])
        self.assertEqual(self.issue().error, 'daily_send_cap')
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.alerts().mapped(lambda row: (row.purpose, row.level, row.attempts)),
                         [('signin', 'reached', 1)])

    def test_email_codes_neither_count_toward_the_tenant_budget_nor_are_refused_by_it(self):
        self.user.email = 'code-user@example.test'
        self.set_budget(1)
        self.assertEqual(self.issue(channel='email').error, '')
        self.assertEqual(self.send_from('code_sms_a', 'code_sms_b'), ['', 'daily_send_cap'])
        self.clear_cooldown()
        self.assertEqual(self.issue(channel='email').error, '')

    def test_the_alert_opens_once_at_80_percent_of_the_budget(self):
        self.set_budget(5)
        self.assertEqual(self.send_from('code_near_1', 'code_near_2', 'code_near_3'), ['', '', ''])
        self.assertFalse(self.alerts())
        with self.assertLogs(login_code.__name__ + '_alert', 'WARNING') as logs:
            self.assertEqual(self.send_from('code_near_4', 'code_near_5'), ['', ''])
        self.assertEqual(len(logs.records), 1, 'the crossing is logged once, not on every send past it')
        self.assertEqual(self.alerts().mapped(lambda row: (row.purpose, row.level, row.attempts)),
                         [('signin', 'near', 0)])

    def test_the_first_refusal_turns_the_days_alert_into_reached_and_counts_each(self):
        self.set_budget(1)
        self.assertEqual(self.send_from('code_last'), [''])
        self.assertEqual(self.alerts().level, 'near')
        self.assertEqual(self.issue().error, 'daily_send_cap')
        self.assertEqual(self.issue().error, 'daily_send_cap')
        self.assertEqual(self.alerts().mapped(lambda row: (row.level, row.attempts)), [('reached', 2)])
        self.assertEqual(len(self.sent), 1, 'no message may go out over the daily budget')

    def test_the_alert_of_an_earlier_day_does_not_silence_today(self):
        self.env['liwan.login.code.alert'].create({
            'day': fields.Date.today() - timedelta(days=1), 'purpose': 'signin', 'level': 'reached', 'attempts': 3,
        })
        self.set_budget(1)
        self.assertEqual(self.send_from('code_today'), [''])
        self.assertEqual(
            self.alerts().filtered(lambda row: row.day == fields.Date.today()).mapped('level'), ['near'],
        )

    def test_a_failed_send_counts_toward_the_tenant_budget(self):
        def refusing(model, channel, destination, body):
            raise SmsDeliveryError

        self.patch(type(self.env['liwan.sms.gateway']), '_liwan_send', refusing)
        self.set_budget(2)
        self.assertEqual(self.send_from('code_fail_1', 'code_fail_2'), ['channel_unavailable'] * 2)
        self.assertEqual(self.alerts().level, 'near')
        self.assertEqual(self.issue().error, 'daily_send_cap')


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestLoginCodeVerify(LoginCodeCase):

    def test_the_right_code_is_consumed_once(self):
        record = self.issue().record
        code = self.sent_code()
        self.assertIsNone(self.service._liwan_verify(self.user, code))
        self.assertTrue(record.consumed_at)
        self.assertEqual(self.service._liwan_verify(self.user, code), 'invalid_code')

    def test_five_wrong_attempts_burn_the_code(self):
        record = self.issue().record
        code = self.sent_code()
        wrong = '%06d' % ((int(code) + 1) % 1000000)
        for attempt in range(CODE_ATTEMPTS):
            self.assertEqual(self.service._liwan_verify(self.user, wrong), 'invalid_code')
            self.assertEqual(record.attempts, attempt + 1)
        self.assertTrue(record.revoked_at)
        self.assertEqual(self.service._liwan_verify(self.user, code), 'invalid_code')

    def test_an_attempt_on_a_code_locked_by_another_is_refused_uncompared(self):
        record = self.issue().record
        code = self.sent_code()

        def locked(records, **kwargs):
            msg = 'busy'
            raise LockError(msg)

        self.patch(type(record), 'lock_for_update', locked)
        self.assertEqual(self.service._liwan_verify(self.user, code), 'invalid_code')
        self.assertEqual(record.attempts, 0)
        self.assertFalse(record.consumed_at)

    def test_arabic_indic_digits_are_accepted(self):
        record = self.issue().record
        arabic = self.sent_code().translate(str.maketrans('0123456789', '٠١٢٣٤٥٦٧٨٩'))
        self.assertIsNone(self.service._liwan_verify(self.user, arabic))
        self.assertTrue(record.consumed_at)

    def test_a_malformed_code_is_refused_before_counting(self):
        record = self.issue().record
        for value in ('', '12345', 'abcdef', '1234567', None, '١٢٣'):
            with self.subTest(value=value):
                self.assertEqual(self.service._liwan_verify(self.user, value), 'invalid_code_format')
        self.assertEqual(record.attempts, 0)

    def test_a_code_is_bound_to_its_own_user(self):
        record = self.issue().record
        other = new_test_user(
            self.env, login='code_intruder', password=PASSWORD, name='Intruder',
            groups='liwan_core.group_employee',
        )
        self.assertEqual(self.service._liwan_verify(other, self.sent_code()), 'invalid_code')
        self.assertFalse(record.consumed_at)

    def test_the_code_table_is_system_only(self):
        record = self.issue().record
        with self.assertRaises(AccessError):
            self.env['liwan.login.code'].with_user(self.user).browse(record.id).read(['code_hash'])


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestLoginCodeQuotaConcurrency(TransactionCase):

    def _assert_concurrent_cap(self, *, same_mailbox, limits, refusal, channel='email'):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'A committed fixture needs a scratch database')
        prefix = 'quota_' + uuid4().hex
        with self.registry.cursor() as setup:
            env = api.Environment(setup, SUPERUSER_ID, {})
            first = new_test_user(env, login=prefix + '_a', password=PASSWORD, email=prefix + '@example.test')
            second = new_test_user(
                env, login=prefix + '_b', password=PASSWORD,
                email=prefix + ('@example.test' if same_mailbox else '_b@example.test'),
            )
            if channel == 'sms':
                for user in (first, second):
                    user.write({
                        'liwan_mobile': f'+96650{uuid4().int % 10 ** 7:07d}',
                        'liwan_mobile_verified_at': fields.Datetime.now(),
                    })
            users = first.id, second.id
            setup.commit()

        def issue(cursor, user_id):
            env = api.Environment(cursor, SUPERUSER_ID, {})
            return env['liwan.login.code']._liwan_issue(env['res.users'].browse(user_id), channel)

        try:
            with (
                patch.multiple(login_code, **limits),
                patch.object(type(self.env['liwan.sms.gateway']), '_liwan_send') as send,
                patch.object(type(self.env['liwan.outbound.mail']), '_liwan_sender', return_value='no-reply@example.test'),
            ):
                with self.registry.cursor() as stale:
                    stale.execute('SELECT 1')  # Fix B's snapshot before A's committed send.
                    with self.registry.cursor() as first_cursor:
                        self.assertEqual(issue(first_cursor, users[0]).error, '')
                        first_cursor.commit()
                    with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                        issue(stale, users[1])
                    stale.rollback()
                with self.registry.cursor() as retry:
                    self.assertEqual(issue(retry, users[1]).error, refusal)
                    retry.rollback()
                self.assertEqual(send.call_count, 1)
        finally:
            with self.registry.cursor() as cleanup:
                env = api.Environment(cleanup, SUPERUSER_ID, {})
                env['res.users'].browse(users).unlink()
                env['liwan.login.code.alert'].search([('day', '=', fields.Date.today())]).unlink()
                cleanup.commit()

    def test_stale_request_retries_against_the_destination_cap(self):
        self._assert_concurrent_cap(same_mailbox=True, limits={'HOURLY_SENDS': 1}, refusal='send_limit_reached')

    def test_stale_request_retries_against_the_tenant_budget(self):
        self._assert_concurrent_cap(
            same_mailbox=False, limits={'TENANT_SENDS_FLOOR': 1, 'TENANT_SENDS_PER_SEAT': 0},
            refusal='daily_send_cap', channel='sms',
        )
