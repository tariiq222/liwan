# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
import os
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import requests
from urllib3.exceptions import ProtocolError, ReadTimeoutError

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tests.common import _super_send

from odoo.addons.liwan_core.models import sms_gateway
from odoo.addons.liwan_core.models.login_code import HOURLY_SENDS
from odoo.addons.liwan_core.models.sms_gateway import (
    AUTHENTICA,
    AUTHENTICA_ENDPOINT,
    AUTHENTICA_KEY_ENV,
    AUTHENTICA_TEMPLATE_ENV,
    PROVIDER_PARAM,
    SIMULATOR,
)

KEY = 'fixture-authentica-key-9f3a'
TEMPLATE = '42'
MOBILE = '+966590000001'
LOGGER = 'odoo.addons.liwan_core.models.sms_gateway'
SERVICE = 'VA' + '1' * 32
API_KEY = 'SK' + '2' * 32
API_SECRET = 'fixture-twilio-secret'
TWILIO_ENV = {
    'LIWAN_TWILIO_VERIFY_SERVICE_SID': SERVICE,
    'LIWAN_TWILIO_VERIFY_API_KEY_SID': API_KEY,
    'LIWAN_TWILIO_VERIFY_API_KEY_SECRET': API_SECRET,
}


def twilio_response(http_status=201, **changes):
    body = {
        'sid': 'VE' + '3' * 32, 'service_sid': SERVICE, 'to': MOBILE,
        'channel': 'sms', 'status': 'pending',
    }
    body.update(changes)
    return response(http_status, body)


def response(status=200, body=None):
    reply = requests.Response()
    reply.status_code = status
    reply._content = json.dumps({'success': True} if body is None else body).encode()
    reply._content_consumed = True
    return reply


@contextmanager
def mock_post(**kwargs):
    """Mock the external call while preserving requests response-hook semantics."""
    recorded = MagicMock(**kwargs)

    def deliver(*args, **options):
        result = recorded(*args, **options)
        hook = options.get('hooks', {}).get('response')
        return hook(result) if hook else result

    with patch.object(sms_gateway.requests, 'post', side_effect=deliver):
        yield recorded


class FailingBody:
    """A real requests.Response maps these urllib3 body faults to transport errors."""
    _original_response = None

    def __init__(self, error):
        self.error = error
        self.read = False
        self.closed = False

    def stream(self, *args, **kwargs):
        self.read = True
        raise self.error

    def close(self):
        self.closed = True

    def release_conn(self):
        pass


@tagged('post_install', '-at_install')
class SmsGatewayCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env, login='sms_user', password='twelve-chars-ok', name='Sms User',
            groups='liwan_core.group_employee',
        )
        # A sign-in SMS goes only to a number a code has verified: the fixture holds it verified.
        cls.user.write({'liwan_mobile': MOBILE, 'liwan_mobile_verified_at': fields.Datetime.now()})
        cls.gateway = cls.env['liwan.sms.gateway']
        cls.codes = cls.env['liwan.login.code']
        cls.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@example.test>')

    def setUp(self):
        super().setUp()
        patcher = patch.dict(os.environ, dict.fromkeys(TWILIO_ENV, ''))
        patcher.start()
        self.addCleanup(patcher.stop)

    def configure_backup(self, **changes):
        env = {**TWILIO_ENV, **changes}
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def configure(self, *, key=KEY, template=TEMPLATE, provider=AUTHENTICA):
        env = {AUTHENTICA_KEY_ENV: key, AUTHENTICA_TEMPLATE_ENV: template}
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        if provider:
            self.env['ir.config_parameter'].set_param(PROVIDER_PARAM, provider)

    def unconfigure(self):
        patcher = patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(AUTHENTICA_KEY_ENV, None)
        os.environ.pop(AUTHENTICA_TEMPLATE_ENV, None)

    def clear_cooldown(self):
        self.codes.search([('user_id', '=', self.user.id)]).write({'cooldown_until': '2000-01-01 00:00:00'})

    # -- the happy path -------------------------------------------------------------------------

    def test_the_generated_code_is_sent_once_with_the_template(self):
        self.configure()
        with mock_post(return_value=response()) as post:
            outcome = self.codes._liwan_issue(self.user, 'sms')
        self.assertEqual(outcome.error, '')
        post.assert_called_once()
        self.assertEqual(post.call_args.args, (AUTHENTICA_ENDPOINT,))
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs['headers']['X-Authorization'], KEY)
        self.assertEqual(kwargs['json']['method'], 'sms')
        self.assertEqual(kwargs['json']['phone'], MOBILE)
        self.assertEqual(kwargs['json']['template_id'], 42)
        self.assertEqual(set(kwargs['json']), {'method', 'phone', 'otp', 'template_id'})
        self.assertFalse(kwargs['allow_redirects'])
        self.assertEqual(kwargs['timeout'], sms_gateway.AUTHENTICA_TIMEOUT)
        # The code Authentica delivers is the one Odoo verifies.
        self.assertIsNone(self.codes._liwan_verify(self.user, kwargs['json']['otp']))

    def test_the_provider_is_authentica_without_a_parameter_when_credentials_exist(self):
        self.configure(provider=None)
        self.env['ir.config_parameter'].set_param(PROVIDER_PARAM, False)
        self.assertEqual(self.gateway._liwan_provider(), AUTHENTICA)
        self.assertTrue(self.gateway._liwan_sms_available())

    def test_success_logs_nothing(self):
        self.configure()
        with mock_post(return_value=response()), self.assertNoLogs(LOGGER):
            self.codes._liwan_issue(self.user, 'sms')

    # -- missing configuration ------------------------------------------------------------------

    def test_without_credentials_sms_is_not_offered_and_nothing_is_sent(self):
        self.unconfigure()
        self.env['ir.config_parameter'].set_param(PROVIDER_PARAM, AUTHENTICA)
        self.assertFalse(self.gateway._liwan_sms_available())
        with mock_post() as post:
            outcome = self.codes._liwan_issue(self.user, 'sms')
        self.assertEqual(outcome.error, 'sms_unavailable')
        post.assert_not_called()
        self.assertFalse(self.codes.search([('user_id', '=', self.user.id)]))
        # Email is unaffected.
        self.assertEqual(self.codes._liwan_issue(self.user, 'email').error, '')

    def test_a_malformed_template_id_is_not_configured(self):
        for template in ('', 'abc', '4 2', '٤٢'):
            with self.subTest(template=template):
                self.configure(template=template)
                self.assertFalse(self.gateway._liwan_sms_available())

    def test_an_unknown_provider_is_unavailable(self):
        self.configure(provider='pigeon')
        self.assertFalse(self.gateway._liwan_sms_available())

    def test_the_simulator_is_refused_in_production(self):
        self.unconfigure()
        self.env['ir.config_parameter'].set_param(PROVIDER_PARAM, SIMULATOR)
        self.assertTrue(self.gateway._liwan_sms_available())
        self.patch(type(self.gateway), '_liwan_is_production', lambda model: True)
        self.assertFalse(self.gateway._liwan_sms_available())

    # -- provider failure -----------------------------------------------------------------------

    def test_a_provider_failure_is_one_attempt_and_leaves_email_open(self):
        failures = {
            'http error': response(status=500),
            'redirect': response(status=307),
            'rejection': response(body={'success': False}),
            'missing flag': response(body={}),
            'not an object': response(body=[]),
            'timeout': requests.Timeout('slow'),
            'connection': requests.ConnectionError('down'),
            'bad json': ValueError('not json'),
        }
        for label, outcome_of_post in failures.items():
            with self.subTest(label):
                self.codes.search([('user_id', '=', self.user.id)]).unlink()
                self.configure()
                kwargs = {'side_effect': outcome_of_post} if isinstance(outcome_of_post, Exception) else {
                    'return_value': outcome_of_post,
                }
                with mock_post(**kwargs) as post, self.assertLogs(LOGGER, 'WARNING'):
                    outcome = self.codes._liwan_issue(self.user, 'sms')
                self.assertEqual(outcome.error, 'channel_unavailable')
                self.assertEqual(post.call_count, 1, 'a failure must not send a second SMS')
                # The failed row counts toward the caps but holds no cooldown or usable code.
                self.assertEqual(self.codes.search_count([('user_id', '=', self.user.id)]), 1)
                self.assertTrue(outcome.record.revoked_at)
                self.assertEqual(self.codes._liwan_resend_after(self.user), 0)
                self.assertEqual(self.codes._liwan_issue(self.user, 'email').error, '')

    def test_the_credentials_phone_and_code_never_reach_the_logs(self):
        self.configure()
        secret_error = requests.ConnectionError(f'{KEY} {MOBILE} 123456')
        with mock_post(side_effect=secret_error), self.assertLogs(
            LOGGER, 'WARNING',
        ) as logs:
            self.codes._liwan_issue(self.user, 'sms')
        text = '\n'.join(logs.output)
        self.assertNotIn(KEY, text)
        self.assertNotIn(MOBILE, text)
        self.assertNotIn('123456', text)
        with mock_post(return_value=response(status=401)), self.assertLogs(
            LOGGER, 'WARNING',
        ) as logs:
            self.clear_cooldown()
            self.codes._liwan_issue(self.user, 'sms')
        self.assertNotIn(KEY, '\n'.join(logs.output))
        self.assertNotIn(MOBILE, '\n'.join(logs.output))

    def test_a_failing_provider_cannot_be_hammered_past_the_caps(self):
        self.configure()
        with mock_post(side_effect=requests.Timeout), self.assertLogs(
            LOGGER, 'WARNING',
        ):
            errors = []
            for _ in range(HOURLY_SENDS + 1):
                errors.append(self.codes._liwan_issue(self.user, 'sms').error)
        self.assertEqual(errors[-1], 'send_limit_reached')

    def test_an_outage_uses_twilio_once_with_the_same_leading_zero_code(self):
        self.configure()
        self.configure_backup()
        for failure in (requests.Timeout('slow'), requests.ConnectionError('down'), response(408), response(500), response(503)):
            with self.subTest(failure=type(failure).__name__):
                with mock_post(side_effect=[failure, twilio_response()]) as post:
                    self.gateway._liwan_send('sms', MOBILE, '012345')
                self.assertEqual(post.call_count, 2)
                args, kwargs = post.call_args
                self.assertEqual(args, ('https://verify.twilio.com/v2/Services/' + SERVICE + '/Verifications',))
                self.assertEqual(kwargs['auth'], (API_KEY, API_SECRET))
                self.assertEqual(kwargs['data'], {'To': MOBILE, 'Channel': 'sms', 'CustomCode': '012345', 'Locale': 'ar'})
                self.assertFalse(kwargs['allow_redirects'])
                self.assertEqual(kwargs['timeout'], (3, 5))
                self.assertNotIn('verify', kwargs, 'TLS certificate validation stays enabled')

    def test_primary_success_never_uses_the_backup(self):
        self.configure()
        self.configure_backup()
        with mock_post(return_value=response()) as post:
            self.gateway._liwan_send('sms', MOBILE, '012345')
        post.assert_called_once()

    def test_non_outage_failures_never_use_the_backup(self):
        self.configure()
        self.configure_backup()
        failures = [response(400), response(401), response(403), response(429), response(307),
                    response(body={'success': False}), response(body={}), response(body=[]),
                    ValueError('bad json'), requests.exceptions.SSLError('bad TLS'), requests.RequestException('other')]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                with mock_post(side_effect=[failure, twilio_response()]) as post:
                    with self.assertRaises(sms_gateway.SmsDeliveryError):
                        self.gateway._liwan_send('sms', MOBILE, '012345')
                post.assert_called_once()

    def test_the_backup_is_opt_in_and_cannot_replace_missing_primary_configuration(self):
        self.configure()
        for name in TWILIO_ENV:
            with self.subTest(missing=name):
                self.configure_backup(**{name: ''})
                with mock_post(return_value=response(500)) as post:
                    with self.assertRaises(sms_gateway.SmsDeliveryError):
                        self.gateway._liwan_send('sms', MOBILE, '012345')
                post.assert_called_once()
        self.unconfigure()
        self.configure_backup()
        with mock_post() as post:
            with self.assertRaises(ValidationError):
                self.gateway._liwan_send('sms', MOBILE, '012345')
        post.assert_not_called()

    def test_twilio_rejects_invalid_inputs_and_identifiers_before_the_network(self):
        self.configure_backup()
        for mobile, code in ((MOBILE, '١٢٣٤٥٦'), (MOBILE, '12345'), (MOBILE, '1234567'),
                             ('+15550000001', '123456'), ('+966400000001', '123456'),
                             (MOBILE + '\n', '123456'), (MOBILE, '123456\n')):
            with self.subTest(mobile=mobile, code=code), mock_post() as post:
                with self.assertRaises(sms_gateway.SmsDeliveryError):
                    self.gateway._liwan_send_twilio(mobile, code)
                post.assert_not_called()
        for name, value in (('LIWAN_TWILIO_VERIFY_SERVICE_SID', 'VA' + 'x' * 32),
                            ('LIWAN_TWILIO_VERIFY_SERVICE_SID', '../service'),
                            ('LIWAN_TWILIO_VERIFY_API_KEY_SID', 'AC' + '2' * 32),
                            ('LIWAN_TWILIO_VERIFY_API_KEY_SECRET', 'سر'),
                            ('LIWAN_TWILIO_VERIFY_API_KEY_SECRET', 'bad\nsecret'),
                            ('LIWAN_TWILIO_VERIFY_API_KEY_SECRET', 'bad secret'),
                            ('LIWAN_TWILIO_VERIFY_API_KEY_SECRET', 'REPLACE_WITH_PROJECT_SECRET')):
            with self.subTest(name=name, value=value):
                self.configure_backup(**{name: value})
                with mock_post() as post:
                    with self.assertRaises(sms_gateway.SmsDeliveryError):
                        self.gateway._liwan_send_twilio(MOBILE, '123456')
                post.assert_not_called()

    def test_twilio_requires_a_matching_pending_verification_and_never_retries(self):
        self.configure_backup()
        failures = [twilio_response(302), twilio_response(400), twilio_response(429), twilio_response(500),
                    twilio_response(status='approved'), twilio_response(sid='bad'), twilio_response(service_sid='VA' + '4' * 32),
                    twilio_response(to='+966590000002'), twilio_response(channel='call'), response(body=[]),
                    ValueError('bad json'), requests.Timeout('slow')]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                with mock_post(side_effect=[failure]) as post:
                    with self.assertRaises(sms_gateway.SmsDeliveryError):
                        self.gateway._liwan_send_twilio(MOBILE, '012345')
                post.assert_called_once()

    def test_double_failure_preserves_caps_and_revokes_the_code(self):
        self.configure()
        self.configure_backup()
        failure = requests.Timeout(f'{KEY} {API_SECRET} {MOBILE} 012345')
        with mock_post(side_effect=failure) as post, self.assertLogs(LOGGER, 'WARNING') as logs:
            outcomes = [self.codes._liwan_issue(self.user, 'sms') for _ in range(HOURLY_SENDS + 1)]
        self.assertEqual(post.call_count, 2 * HOURLY_SENDS)
        self.assertEqual(outcomes[-1].error, 'send_limit_reached')
        self.assertTrue(all(outcome.record.revoked_at for outcome in outcomes[:-1]))
        self.assertEqual(self.codes._liwan_resend_after(self.user), 0)
        for secret in (KEY, API_SECRET, MOBILE, '012345'):
            self.assertNotIn(secret, '\n'.join(logs.output))
        self.assertEqual(self.codes._liwan_issue(self.user, 'email').error, 'send_limit_reached')

    def test_double_failure_keeps_email_open_before_the_send_cap(self):
        self.configure()
        self.configure_backup()
        with mock_post(side_effect=requests.Timeout('slow')) as post, self.assertLogs(LOGGER, 'WARNING'):
            outcome = self.codes._liwan_issue(self.user, 'sms')
        self.assertEqual(post.call_count, 2)
        self.assertEqual(outcome.error, 'channel_unavailable')
        self.assertTrue(outcome.record.revoked_at)
        self.assertEqual(self.codes._liwan_resend_after(self.user), 0)
        self.assertEqual(self.codes._liwan_issue(self.user, 'email').error, '')

    def test_a_backup_delivery_is_verified_locally(self):
        self.configure()
        self.configure_backup()

        def deliver(url, **kwargs):
            if url == AUTHENTICA_ENDPOINT:
                return response(503)
            return twilio_response()
        with mock_post(side_effect=deliver) as post:
            outcome = self.codes._liwan_issue(self.user, 'sms')
        self.assertEqual(outcome.error, '')
        self.assertIsNone(self.codes._liwan_verify(self.user, post.call_args.kwargs['data']['CustomCode']))

    def test_client_refusal_or_redirect_with_a_stalled_body_never_falls_back(self):
        self.configure()
        self.configure_backup()
        for status in (429, 307):
            with self.subTest(status=status):
                raw = FailingBody(ReadTimeoutError(None, None, 'stalled body'))
                primary = requests.Response()
                primary.status_code = status
                primary.raw = raw
                primary.headers['Location'] = 'https://example.test/refused'
                with (
                    patch.object(requests.adapters.HTTPAdapter, 'send', side_effect=[primary, twilio_response()]) as send,
                    patch.object(requests.sessions.Session, 'send', _super_send),
                ):
                    with self.assertRaises(sms_gateway.SmsDeliveryError):
                        self.gateway._liwan_send('sms', MOBILE, '012345')
                self.assertEqual(send.call_count, 1)
                self.assertFalse(raw.read)
                self.assertTrue(raw.closed)

    def test_a_success_status_with_a_broken_body_qualifies_once_and_closes_the_response(self):
        self.configure()
        self.configure_backup()
        for error in (ReadTimeoutError(None, None, 'stalled body'), ProtocolError('premature EOF')):
            with self.subTest(error=type(error).__name__):
                raw = FailingBody(error)
                primary = requests.Response()
                primary.status_code = 200
                primary.raw = raw
                with (
                    patch.object(requests.adapters.HTTPAdapter, 'send', side_effect=[primary, twilio_response()]) as send,
                    patch.object(requests.sessions.Session, 'send', _super_send),
                ):
                    self.gateway._liwan_send('sms', MOBILE, '012345')
                self.assertEqual(send.call_count, 2)
                self.assertTrue(raw.read)
                self.assertTrue(raw.closed)
