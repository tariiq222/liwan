# Part of Odoo. See LICENSE file for full copyright and licensing details.
import os
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta
from threading import Barrier, Thread
from unittest.mock import MagicMock, patch
from uuid import uuid4

from odoo.exceptions import AccessDenied
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_api.models import login_throttle
from odoo.addons.liwan_api.models.login_throttle import (
    ACCOUNT_MAX_FAILURES,
    ACCOUNT_WINDOW,
    AUDIT_ACTION,
    BASE_DELAY,
    FREE_FAILURES,
    MAX_DELAY,
    delay_after,
)
from odoo.addons.liwan_api.models.res_users import DEVICE_COOKIE
from odoo.addons.liwan_api.tests.common import LiwanApiCase

PASSWORD = 'throttle-pass-123'
CREDENTIAL = {'type': 'password'}
GUARD = '172.18.0.5'
START = datetime(2026, 1, 1, 12, 0, 0)
# Failures that reach the cap: the first count whose delay is MAX_DELAY.
CAP_FAILURES = next(count for count in range(FREE_FAILURES, 100) if delay_after(count) == timedelta(seconds=MAX_DELAY))


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestLoginThrottle(LiwanApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = new_test_user(cls.env, login='throttle_alice@example.com', password=PASSWORD,
                                  name='Alice', groups='liwan_core.group_employee')
        cls.bob = new_test_user(cls.env, login='throttle_bob@example.com', password=PASSWORD,
                                name='Bob', groups='liwan_core.group_employee')

    def setUp(self):
        super().setUp()
        self.now = START
        self.patch(login_throttle, '_now', lambda: self.now)
        # Odoo's own cooldown reads the request; the throttle runs only when there is one, so the tests supply it.
        request = self.request = MagicMock()
        request.cookies.get.return_value = None
        request.httprequest.cookies = {}
        request.httprequest.headers = {}
        request.httprequest.environ = {'REMOTE_ADDR': '10.0.0.1'}
        for module in ('odoo.addons.base.models.res_users', 'odoo.addons.liwan_api.models.res_users'):
            patcher = patch(f'{module}.request', request)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.mails = []
        self.patch(
            type(self.env['liwan.account.mail']), '_liwan_send_notice',
            lambda model, recipient, name, purpose: self.mails.append((recipient, name, purpose)),
        )

    def _login(self, login, password):
        with mute_logger('odoo.addons.base.models.res_users'):
            return self.env['res.users']._login({**CREDENTIAL, 'login': login, 'password': password}, {'interactive': False})

    def _refused(self, login, password):
        # Not ``assertRaises``: Odoo's wraps the block in a savepoint it rolls back, which in a test would also
        # undo the failure the throttle committed on its own cursor.
        try:
            self._login(login, password)
        except AccessDenied as refusal:
            return refusal
        self.fail('the sign-in was not refused')
        return None

    def _fail(self, login, times, step=timedelta(seconds=MAX_DELAY + 1)):
        """``times`` wrong attempts, each after the previous delay has run out."""
        for _ in range(times):
            self._refused(login, 'wrong')
            self.now += step

    def _spread(self, login, times, arrive=None):
        """``times`` wrong attempts, each from an address of its own, so that no per-origin delay applies."""
        arrive = arrive or self._from
        for number in range(times):
            arrive(f'10.1.0.{number}')
            self._refused(login, 'wrong')
        arrive('10.9.9.9')

    def _rows(self, login):
        # The counters are written by raw SQL on another cursor, so the ORM cache of this test cannot know them.
        self.env.invalidate_all()
        key = self.env['liwan.login.throttle']._liwan_key(login)
        return self.env['liwan.login.throttle'].search([('key', '=', key)])

    def _counter(self, login):
        """The counter of LOGIN from where the request now comes."""
        throttle = self.env['liwan.login.throttle']
        origin, _trusted = throttle._liwan_origin(throttle._liwan_key(login), self.request.httprequest)
        return self._rows(login).filtered(lambda row: row.origin == origin)

    def _account_counts(self, login):
        """``(admitted, failed)`` attempts of LOGIN from all origins in the current window."""
        rows = self._rows(login)
        return tuple(
            rows.filtered(lambda row: row.origin == origin).failures
            for origin in self.env['liwan.login.throttle']._liwan_account_origins()
        )

    def _assert_same_refusal(self, refusal, other):
        self.assertEqual((type(refusal), str(refusal), refusal.args), (type(other), str(other), other.args))

    def _from(self, address, device_token=None):
        self.request.httprequest.environ = {'REMOTE_ADDR': address}
        self.request.httprequest.cookies = {DEVICE_COOKIE: device_token} if device_token else {}

    def _behind_the_guard(self):
        """Run the rest of the test as the shared stack's Odoo container does: the deployment says so, not the request."""
        patcher = patch.dict(os.environ, {'LIWAN_TENANCY_MODE': 'shared'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _through_guard(self, address, device_token=None):
        """The next request comes from the guard, which relays ADDRESS as the edge set it (None: no header)."""
        self._from(GUARD, device_token)
        self.request.httprequest.headers = {} if address is None else {'X-Liwan-Client-Ip': address}

    def _device(self, user):
        return self.env['liwan.login.device']._liwan_issue(user, 'laptop')[1]

    def test_the_delay_doubles_from_the_first_free_limit_up_to_the_cap(self):
        self.assertEqual(delay_after(FREE_FAILURES - 1), timedelta(0))
        self.assertEqual(delay_after(FREE_FAILURES), timedelta(seconds=BASE_DELAY))
        self.assertEqual(delay_after(FREE_FAILURES + 1), timedelta(seconds=2 * BASE_DELAY))
        self.assertEqual(delay_after(FREE_FAILURES + 4), timedelta(seconds=16 * BASE_DELAY))
        self.assertEqual(delay_after(CAP_FAILURES), timedelta(seconds=MAX_DELAY))
        self.assertEqual(delay_after(10_000), timedelta(seconds=MAX_DELAY))

    def test_the_attempt_after_five_failures_is_refused_even_with_the_right_password_until_the_delay_ends(self):
        self._fail(self.alice.login, FREE_FAILURES - 1, step=timedelta(seconds=1))
        self.assertTrue(self._login(self.alice.login, PASSWORD), 'four failures are still free')
        self._fail(self.alice.login, FREE_FAILURES, step=timedelta(seconds=1))
        self._refused(self.alice.login, PASSWORD)
        self.now += timedelta(seconds=BASE_DELAY - 2)
        self._refused(self.alice.login, PASSWORD)
        self.now += timedelta(seconds=3)
        self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)

    def test_a_delayed_attempt_is_not_counted_and_does_not_extend_the_delay(self):
        self._fail(self.alice.login, FREE_FAILURES, step=timedelta(seconds=1))
        self.now += timedelta(seconds=BASE_DELAY // 2)
        self._refused(self.alice.login, 'wrong')
        self.assertEqual(self._counter(self.alice.login).failures, FREE_FAILURES)

    def test_failures_are_counted_on_their_own_cursor_so_the_refused_request_cannot_roll_them_back(self):
        with patch.object(self.registry, 'cursor', wraps=self.registry.cursor) as opened:
            for expected in (1, 2, 3):
                self._refused(self.alice.login, 'wrong')
                self.assertEqual(self._counter(self.alice.login).failures, expected)
            self.assertEqual(opened.call_count, 6, 'one to take the attempt and one to count each failure')

    def test_another_account_is_not_slowed_by_the_failures_of_one(self):
        self._fail(self.alice.login, FREE_FAILURES, step=timedelta(seconds=1))
        self._refused(self.alice.login, PASSWORD)
        self.assertEqual(self._login(self.bob.login, PASSWORD)['uid'], self.bob.id)

    def test_the_login_is_normalized_so_spelling_does_not_dodge_the_counter(self):
        for variant in (' Throttle_Alice@Example.com', 'THROTTLE_ALICE@EXAMPLE.COM ', self.alice.login,
                        'throttle_alice@example.com  ', 'Throttle_alice@example.com'):
            self._refused(variant, 'wrong')
        self._refused(self.alice.login, PASSWORD)

    def test_a_success_clears_the_counter(self):
        self._fail(self.alice.login, FREE_FAILURES - 1, step=timedelta(seconds=1))
        self._login(self.alice.login, PASSWORD)
        self.assertFalse(self._rows(self.alice.login))
        self._fail(self.alice.login, FREE_FAILURES - 1, step=timedelta(seconds=1))
        self.assertTrue(self._login(self.alice.login, PASSWORD))

    def test_an_unknown_login_is_throttled_like_a_known_one(self):
        known = self._refused(self.alice.login, 'wrong')
        self._fail('nobody@example.com', FREE_FAILURES, step=timedelta(seconds=1))
        delayed = self._refused('nobody@example.com', 'wrong')
        self.assertEqual(self._counter('nobody@example.com').failures, FREE_FAILURES)
        self.assertEqual(str(delayed), str(known))
        self.assertEqual(type(delayed), type(known))

    def test_a_delayed_answer_is_the_same_refusal_as_a_wrong_password(self):
        wrong = self._refused(self.alice.login, 'wrong')
        self._fail(self.alice.login, FREE_FAILURES - 1, step=timedelta(seconds=1))
        delayed = self._refused(self.alice.login, PASSWORD)
        self.assertEqual((type(delayed), str(delayed), delayed.args), (type(wrong), str(wrong), wrong.args))

    def test_the_cap_mails_the_owner_once_and_leaves_one_audit_row(self):
        audit = self.env['liwan.access.audit']
        self._fail(self.alice.login, CAP_FAILURES - 1)
        self.assertFalse(self.mails)
        self.assertFalse(audit.search([('action', '=', AUDIT_ACTION)]))
        self._fail(self.alice.login, 3)
        self.assertEqual(self.mails, [(self.alice.login, 'Alice', 'login_throttled')])
        rows = audit.search([('action', '=', AUDIT_ACTION)])
        self.assertEqual(rows.mapped('target_id'), [self.alice.id])
        self.assertEqual(rows.after, {'failures': CAP_FAILURES, 'delay_seconds': MAX_DELAY})
        self.assertFalse(rows.actor_id)

    def test_the_notice_of_a_login_that_is_no_email_goes_to_the_account_email(self):
        carol = new_test_user(self.env, login='throttle_carol', password=PASSWORD, name='Carol',
                              email='carol@example.com', groups='liwan_core.group_employee')
        self._fail(carol.login, CAP_FAILURES)
        self.assertEqual(self.mails, [('carol@example.com', 'Carol', 'login_throttled')])

    def test_a_throttled_support_login_is_audited_and_not_mailed(self):
        support = new_test_user(self.env, login='throttle_support@example.com', password=PASSWORD, name='Support',
                                groups='liwan_core.group_vendor_support')
        self._fail(support.login, CAP_FAILURES)
        self.assertEqual(self.env['liwan.access.audit'].search([('action', '=', AUDIT_ACTION)]).target_id, support.id)
        self.assertFalse(self.mails)

    def test_the_notice_is_armed_again_after_a_success(self):
        self._fail(self.alice.login, CAP_FAILURES)
        self._login(self.alice.login, PASSWORD)
        self._fail(self.alice.login, CAP_FAILURES)
        self.assertEqual(len(self.mails), 2)

    def test_the_notice_is_armed_again_after_a_day_without_failures(self):
        self._fail(self.alice.login, CAP_FAILURES)
        self.now += login_throttle.IDLE_ROW_AGE
        self._fail(self.alice.login, CAP_FAILURES)
        self.assertEqual(len(self.mails), 2)

    def test_an_unknown_login_at_the_cap_has_nobody_to_notify(self):
        self._fail('nobody@example.com', CAP_FAILURES)
        self.assertFalse(self.mails)
        self.assertFalse(self.env['liwan.access.audit'].search([('action', '=', AUDIT_ACTION)]))

    def test_a_failed_notice_does_not_change_the_refusal_and_keeps_the_count(self):
        def broken(model, recipient, name, purpose):
            raise ValueError(recipient)

        with patch.object(type(self.env['liwan.account.mail']), '_liwan_send_notice', broken):
            with mute_logger('odoo.addons.liwan_api.models.login_throttle'):
                self._fail(self.alice.login, CAP_FAILURES)
        row = self._counter(self.alice.login)
        self.assertEqual(row.failures, CAP_FAILURES)
        self.assertFalse(row.notified_at, 'a notice that failed stays unclaimed')
        self.assertFalse(self.env['liwan.access.audit'].search([('action', '=', AUDIT_ACTION)]))
        self._fail(self.alice.login, 1)
        self.assertEqual(self.mails, [(self.alice.login, 'Alice', 'login_throttled')])
        self.assertTrue(self._counter(self.alice.login).notified_at)

    def test_the_cap_reached_by_a_spelling_variant_notifies_the_real_account_once(self):
        self._fail(' Throttle_ALICE@Example.com ', CAP_FAILURES + 2)
        self.assertEqual(self.mails, [(self.alice.login, 'Alice', 'login_throttled')])
        self.assertEqual(self.env['liwan.access.audit'].search([('action', '=', AUDIT_ACTION)]).target_id, self.alice.id)

    def test_nobody_is_notified_when_the_login_matches_two_accounts(self):
        twin = new_test_user(self.env, login='THROTTLE_ALICE@example.com', password=PASSWORD, name='Twin',
                             groups='liwan_core.group_employee')
        self._fail(self.alice.login, CAP_FAILURES)
        self.assertEqual(twin.login.casefold(), self.alice.login)
        self.assertFalse(self.mails)

    def test_a_counter_fault_still_surfaces_the_plain_refusal(self):
        def broken(model, key, origin, login, trusted):
            raise ValueError(login)

        with patch.object(type(self.env['liwan.login.throttle']), '_liwan_record_failure', broken):
            with mute_logger('odoo.addons.liwan_api.models.res_users'):
                refusal = self._refused(self.alice.login, 'wrong')
        self.assertEqual(type(refusal), AccessDenied)

    def test_the_vacuum_drops_only_idle_rows(self):
        self._refused('old@example.com', 'wrong')
        self.now += login_throttle.IDLE_ROW_AGE + timedelta(hours=1)
        self._refused('new@example.com', 'wrong')
        self.env['liwan.login.throttle']._gc_idle_throttles()
        self.assertFalse(self._rows('old@example.com'))
        self.assertTrue(self._rows('new@example.com'))

    def test_a_user_id_is_throttled_under_its_login(self):
        users = self.env['res.users']
        for _ in range(FREE_FAILURES):
            with mute_logger('odoo.addons.base.models.res_users'):
                try:
                    users._check_uid_passwd(self.alice.id, 'wrong')
                except AccessDenied:
                    continue
            self.fail('the password was not refused')
        self.assertEqual(self._counter(self.alice.login).failures, FREE_FAILURES)
        self._refused(self.alice.login, PASSWORD)

    def test_a_password_set_from_a_reset_link_signs_in_at_once(self):
        self._fail(self.alice.login, FREE_FAILURES, step=timedelta(seconds=1))
        self._refused(self.alice.login, PASSWORD)
        _link, token = self.env['liwan.account.token']._liwan_issue(self.alice, 'reset')
        self.env['liwan.access.service']._liwan_reset_password_with_token(token, 'a-brand-new-pass-456')
        self.assertFalse(self._rows(self.alice.login))
        self.assertEqual(self._login(self.alice.login, 'a-brand-new-pass-456')['uid'], self.alice.id)

    def test_failures_from_one_address_do_not_close_the_account_to_another(self):
        self._fail(self.alice.login, FREE_FAILURES, step=timedelta(seconds=1))
        self._refused(self.alice.login, PASSWORD)
        self._from('10.0.0.2')
        self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)
        self._from('10.0.0.1')
        self._refused(self.alice.login, PASSWORD)

    def test_a_remembered_device_of_the_account_is_not_closed_by_the_failures_of_others(self):
        token = self._device(self.alice)
        self._fail(self.alice.login, FREE_FAILURES, step=timedelta(seconds=1))
        self._from('10.0.0.1', token)
        self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)

    def test_a_remembered_device_is_slowed_by_its_own_failures_whatever_its_address(self):
        token = self._device(self.alice)
        self._from('10.0.0.1', token)
        self._fail(self.alice.login, FREE_FAILURES, step=timedelta(seconds=1))
        self._from('10.0.0.2', token)
        self._refused(self.alice.login, PASSWORD)

    def test_the_device_of_another_account_or_a_revoked_one_opens_nothing(self):
        stranger, revoked = self._device(self.bob), self._device(self.alice)
        self.env['liwan.login.device']._liwan_revoke_user(self.alice)
        self._fail(self.alice.login, FREE_FAILURES, step=timedelta(seconds=1))
        for token in (stranger, revoked):
            self._from('10.0.0.1', token)
            self._refused(self.alice.login, PASSWORD)

    def test_one_notice_a_day_however_many_addresses_reach_the_cap(self):
        self._fail(self.alice.login, CAP_FAILURES)
        self._from('10.0.0.2')
        self._fail(self.alice.login, CAP_FAILURES)
        self.assertEqual(len(self.mails), 1)

    def test_a_password_link_drops_the_counters_of_every_address(self):
        for address in ('10.0.0.1', '10.0.0.2'):
            self._from(address)
            self._fail(self.alice.login, FREE_FAILURES, step=timedelta(seconds=1))
        self.assertEqual(len(self._rows(self.alice.login)), 4, 'two addresses and the two account rows')
        _link, token = self.env['liwan.account.token']._liwan_issue(self.alice, 'reset')
        self.env['liwan.access.service']._liwan_reset_password_with_token(token, 'a-brand-new-pass-456')
        self.assertFalse(self._rows(self.alice.login))

    def test_no_request_means_no_throttle(self):
        with patch('odoo.addons.liwan_api.models.res_users.request', None):
            with mute_logger('odoo.addons.base.models.res_users'), self.assertRaises(AccessDenied):
                self.env['res.users']._login({**CREDENTIAL, 'login': self.alice.login, 'password': 'wrong'},
                                             {'interactive': False})
        self.assertFalse(self._rows(self.alice.login))

    def test_the_account_cap_closes_the_account_to_every_origin(self):
        wrong = self._refused(self.alice.login, 'wrong')
        self._spread(self.alice.login, ACCOUNT_MAX_FAILURES - 1)
        self._assert_same_refusal(self._refused(self.alice.login, PASSWORD), wrong)
        self.assertEqual(self._account_counts(self.alice.login), (ACCOUNT_MAX_FAILURES, ACCOUNT_MAX_FAILURES),
                         'a refused attempt is not counted')
        self.assertEqual(self._login(self.bob.login, PASSWORD)['uid'], self.bob.id)

    def test_attempts_still_being_checked_take_their_place_under_the_cap(self):
        admitted = 0
        with ExitStack() as in_flight:
            for number in range(ACCOUNT_MAX_FAILURES + 10):
                self._from(f'10.1.0.{number}')
                try:
                    in_flight.enter_context(self.env['res.users']._assert_can_auth(user=self.alice.login))
                except AccessDenied:
                    continue
                admitted += 1
            self.assertEqual(admitted, ACCOUNT_MAX_FAILURES)
            self.assertFalse(self.mails, 'nothing has failed yet')

    def test_a_delayed_origin_takes_none_of_the_account_attempts(self):
        self._fail(self.alice.login, FREE_FAILURES, step=timedelta(seconds=1))
        self._refused(self.alice.login, 'wrong')
        self.assertEqual(self._account_counts(self.alice.login), (FREE_FAILURES, FREE_FAILURES))

    def test_on_one_origin_the_delay_holds_the_account_far_below_its_cap(self):
        while self.now < START + ACCOUNT_WINDOW - timedelta(seconds=10):
            self._refused(self.alice.login, 'wrong')
            self.now += timedelta(seconds=10)
        self.assertLess(self._account_counts(self.alice.login)[0], ACCOUNT_MAX_FAILURES // 3)
        self._from('10.0.0.2')
        self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)

    def test_an_unknown_login_is_capped_like_a_known_one(self):
        known = self._refused(self.alice.login, 'wrong')
        token = self._device(self.bob)
        self._spread('nobody@example.com', ACCOUNT_MAX_FAILURES)
        for device_token in (None, token):
            self._from('10.9.9.9', device_token)
            self._assert_same_refusal(self._refused('nobody@example.com', 'wrong'), known)
        self.assertEqual(self._account_counts('nobody@example.com'), (ACCOUNT_MAX_FAILURES, ACCOUNT_MAX_FAILURES))
        self.assertFalse(self.mails)

    def test_a_remembered_device_of_the_account_passes_the_cap_and_is_not_counted(self):
        token = self._device(self.alice)
        self._spread(self.alice.login, ACCOUNT_MAX_FAILURES)
        self._from('10.9.9.9', token)
        self._refused(self.alice.login, 'wrong')
        self.assertEqual(self._account_counts(self.alice.login), (ACCOUNT_MAX_FAILURES, ACCOUNT_MAX_FAILURES))
        self.assertEqual(self._counter(self.alice.login).failures, 1)
        self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)

    def test_a_remembered_device_is_not_counted_and_is_still_slowed_by_its_own_failures(self):
        self._from('10.0.0.1', self._device(self.alice))
        self._fail(self.alice.login, FREE_FAILURES, step=timedelta(seconds=1))
        self.assertEqual(self._account_counts(self.alice.login), (0, 0))
        self._refused(self.alice.login, PASSWORD)

    def test_a_foreign_revoked_or_expired_device_does_not_pass_the_cap(self):
        wrong = self._refused(self.alice.login, 'wrong')
        revoked = self._device(self.alice)
        self.env['liwan.login.device']._liwan_revoke_user(self.alice)
        expired_record, expired = self.env['liwan.login.device']._liwan_issue(self.alice, 'old laptop')
        expired_record.expires_at = datetime(2000, 1, 1)
        stranger = self._device(self.bob)
        self._spread(self.alice.login, ACCOUNT_MAX_FAILURES - 1)
        for token in (stranger, revoked, expired):
            self._from('10.9.9.9', token)
            self._assert_same_refusal(self._refused(self.alice.login, PASSWORD), wrong)

    def test_the_account_opens_again_when_the_window_ends(self):
        self._spread(self.alice.login, ACCOUNT_MAX_FAILURES)
        self.now = START + ACCOUNT_WINDOW - timedelta(seconds=1)
        self._refused(self.alice.login, PASSWORD)
        self.now = START + ACCOUNT_WINDOW
        self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)

    def test_a_success_from_any_origin_clears_the_account_counts(self):
        for _ in range(2):
            self._spread(self.alice.login, ACCOUNT_MAX_FAILURES - 1)
            self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)
            self.assertEqual(self._account_counts(self.alice.login), (0, 0))

    def test_a_fault_while_reserving_refuses_a_correct_password_without_checking_it(self):
        @contextmanager
        def broken(model, key):
            raise ValueError(key)
            yield

        wrong = self._refused(self.alice.login, 'wrong')
        user_model = type(self.env['res.users'])
        with patch.object(type(self.env['liwan.login.throttle']), '_liwan_writer', broken), \
                patch.object(user_model, '_check_credentials', side_effect=user_model._check_credentials,
                             autospec=True) as check, \
                mute_logger('odoo.addons.liwan_api.models.login_throttle'):
            refusal = self._refused(self.alice.login, PASSWORD)
            check.assert_not_called()
        self._assert_same_refusal(refusal, wrong)

    def test_a_fault_while_clearing_still_signs_in_a_correct_password(self):
        self._refused(self.alice.login, 'wrong')

        def broken(model, key, origins=None):
            raise ValueError(key)

        with patch.object(type(self.env['liwan.login.throttle']), '_liwan_clear', broken), \
                mute_logger('odoo.addons.liwan_api.models.res_users'):
            self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)

    def test_a_remembered_device_signs_in_when_the_counter_faults(self):
        @contextmanager
        def broken(model, key):
            raise ValueError(key)
            yield

        self._from('10.0.0.1', self._device(self.alice))
        with patch.object(type(self.env['liwan.login.throttle']), '_liwan_writer', broken), \
                mute_logger('odoo.addons.liwan_api.models.res_users'):
            self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)

    def test_a_password_link_opens_a_capped_account(self):
        self._spread(self.alice.login, ACCOUNT_MAX_FAILURES)
        _link, token = self.env['liwan.account.token']._liwan_issue(self.alice, 'reset')
        self.env['liwan.access.service']._liwan_reset_password_with_token(token, 'a-brand-new-pass-456')
        self.assertFalse(self._rows(self.alice.login))
        self.assertEqual(self._login(self.alice.login, 'a-brand-new-pass-456')['uid'], self.alice.id)

    def test_the_account_cap_audits_and_mails_the_owner_once_a_day(self):
        audit = self.env['liwan.access.audit']
        self._spread(self.alice.login, ACCOUNT_MAX_FAILURES - 1)
        self.assertFalse(self.mails)
        self._refused(self.alice.login, 'wrong')
        self.assertEqual(self.mails, [(self.alice.login, 'Alice', 'login_throttled')])
        row = audit.search([('action', '=', AUDIT_ACTION)])
        self.assertEqual(row.target_id, self.alice.id)
        self.assertEqual(row.after, {'failures': ACCOUNT_MAX_FAILURES,
                                     'window_seconds': int(ACCOUNT_WINDOW.total_seconds())})
        self.assertFalse(row.actor_id)
        self.now += ACCOUNT_WINDOW
        self._spread(self.alice.login, ACCOUNT_MAX_FAILURES)
        self.assertEqual(len(self.mails), 1)
        self.now += login_throttle.IDLE_ROW_AGE
        self._spread(self.alice.login, ACCOUNT_MAX_FAILURES)
        self.assertEqual(len(self.mails), 2)

    def test_behind_the_guard_failures_of_one_visitor_do_not_delay_another(self):
        self._behind_the_guard()
        self._through_guard('203.0.113.9')
        self._fail(self.alice.login, FREE_FAILURES, step=timedelta(seconds=1))
        self._refused(self.alice.login, PASSWORD)
        self._through_guard('198.51.100.7')
        self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)
        self._through_guard('203.0.113.9')
        self._refused(self.alice.login, PASSWORD)

    def test_behind_the_guard_a_remembered_device_passes_the_cap(self):
        self._behind_the_guard()
        token = self._device(self.alice)
        self._spread(self.alice.login, ACCOUNT_MAX_FAILURES, self._through_guard)
        self._refused(self.alice.login, PASSWORD)
        self._through_guard('10.9.9.9', token)
        self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)

    def test_behind_the_guard_an_unknown_device_meets_the_unchanged_cap(self):
        self._behind_the_guard()
        self.assertEqual(ACCOUNT_MAX_FAILURES, 50)
        self._spread(self.alice.login, 49, self._through_guard)
        self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id, 'the cap is not reached yet')
        self._spread(self.alice.login, 50, self._through_guard)
        for token in (None, 'never-issued', self._device(self.bob)):
            self._through_guard('198.51.100.7', token)
            self._refused(self.alice.login, PASSWORD)
        self.assertEqual(self._account_counts(self.alice.login), (50, 50))

    def test_without_a_valid_header_visitors_share_one_origin(self):
        self._behind_the_guard()
        for sent in (None, '', 'unknown', '203.0.113.9, 198.51.100.7', 'fe80::1%eth0'):
            self._through_guard(sent)
            self._refused(self.alice.login, 'wrong')
        self.assertEqual(self._counter(self.alice.login).failures, FREE_FAILURES)
        self._through_guard('not-an-ip')
        self._refused(self.alice.login, PASSWORD)
        self._through_guard('198.51.100.7')
        self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)

    def test_one_ipv6_subscriber_is_one_origin(self):
        self._behind_the_guard()
        for number in range(FREE_FAILURES):
            self._through_guard(f'2001:db8:0:1:{number}::1')
            self._refused(self.alice.login, 'wrong')
        self._through_guard('2001:db8:0:1:ffff::1')
        self._refused(self.alice.login, PASSWORD)
        self._through_guard('2001:db8:0:2::1')
        self.assertEqual(self._login(self.alice.login, PASSWORD)['uid'], self.alice.id)

    def test_outside_shared_a_sent_header_opens_no_new_origin(self):
        for number in range(FREE_FAILURES):
            self._through_guard(f'203.0.113.{number}')
            self._refused(self.alice.login, 'wrong')
        self._through_guard('198.51.100.7')
        self._refused(self.alice.login, PASSWORD)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestLoginThrottleConcurrency(TransactionCase):
    """Independent cursors: the test cursor of an HTTP case cannot show two transactions writing one counter."""

    def setUp(self):
        super().setUp()
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'A committed fixture needs a scratch database')
        self.patch(login_throttle, '_now', lambda: START)
        self.throttle = self.env['liwan.login.throttle']

    def _key(self):
        """A key of this test's own, whose committed rows are removed after it."""
        key = self.throttle._liwan_key(f'race_{uuid4().hex}@example.com')

        def remove():
            with self.registry.cursor() as cr:
                cr.execute('DELETE FROM liwan_login_throttle WHERE key = %s', [key])

        self.addCleanup(remove)
        return key

    def _at_once(self, calls):
        """Run CALLS in parallel threads released together; their results, in no order."""
        barrier, results, errors = Barrier(len(calls)), [], []

        def run(call):
            try:
                barrier.wait(timeout=30)
                results.append(call())
            except Exception as error:  # noqa: BLE001 - handed to the test thread, which asserts there is none
                errors.append(error)

        threads = [Thread(target=run, args=(call,)) for call in calls]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertFalse(errors)
        self.assertEqual(len(results), len(calls))
        return results

    def _failures(self, key):
        with self.registry.cursor() as cr:
            cr.execute('SELECT origin, failures FROM liwan_login_throttle WHERE key = %s', [key])
            return dict(cr.fetchall())

    def test_parallel_failures_are_all_counted(self):
        key = self._key()
        origins = [self.throttle._liwan_key(f'address:{number % 2}') for number in range(12)]
        self._at_once([
            lambda origin=origin: self.throttle._liwan_record_failure(key, origin, 'race', False) for origin in origins
        ])
        _attempts, account = self.throttle._liwan_account_origins()
        self.assertEqual(self._failures(key), {origins[0]: 6, origins[1]: 6, account: 12})

    def test_a_parallel_burst_takes_no_more_attempts_than_the_cap(self):
        key = self._key()
        with patch.object(login_throttle, 'ACCOUNT_MAX_FAILURES', 5):
            admitted = self._at_once([lambda: self.throttle._liwan_reserve(key)] * 20)
        self.assertEqual(admitted.count(True), 5)

    def test_the_writer_of_one_account_waits_for_its_own_account_only(self):
        held, other = self._key(), self._key()
        origin = self.throttle._liwan_key('address:race')
        same = Thread(target=self.throttle._liwan_record_failure, args=(held, origin, 'race', False))
        another = Thread(target=self.throttle._liwan_record_failure, args=(other, origin, 'race', False))
        with self.throttle._liwan_writer(held):
            same.start()
            another.start()
            another.join(timeout=30)
            same.join(timeout=1)
            self.assertFalse(another.is_alive(), 'another account is not made to wait')
            self.assertTrue(same.is_alive(), 'the same account waits its turn')
        same.join(timeout=30)
        self.assertEqual(self._failures(held)[origin], 1)
