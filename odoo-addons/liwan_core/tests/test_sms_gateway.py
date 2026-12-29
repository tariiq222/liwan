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
    AUTHENTICA_BALANCE_ENDPOINT,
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


def balance_response(balance, **changes):
    return response(200, {'success': True, 'data': {'balance': balance}, 'message': 'ok', **changes})


def response(status=200, body=None):
    reply = requests.Response()
    reply.status_code = status
    reply._content = json.dumps({'success': True} if body is None else body).encode()
    reply._content_consumed = True
    return reply


@contextmanager
def mock_call(method, **kwargs):
    """Mock the external call while preserving requests response-hook semantics."""
    recorded = MagicMock(**kwargs)

    def deliver(*args, **options):
        result = recorded(*args, **options)
        hook = options.get('hooks', {}).get('response')
        return hook(result) if hook else result

    with patch.object(sms_gateway.requests, method, side_effect=deliver):
        yield recorded


def mock_post(**kwargs):
    return mock_call('post', **kwargs)


def mock_get(**kwargs):
    return mock_call('get', **kwargs)


def broken_response(status, error):
    """A response whose body fails with ERROR when it is read."""
    reply = requests.Response()
    reply.status_code = status
    reply.raw = FailingBody(error)
    return reply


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

    def test_failures_an_empty_balance_cannot_explain_never_read_it_or_use_the_backup(self):
        self.configure()
        self.configure_backup()
        failures = [response(422), response(429), ValueError('bad value'), requests.exceptions.SSLError('bad TLS'),
                    requests.RequestException('other')]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__, status=getattr(failure, 'status_code', None)):
                with mock_post(side_effect=[failure, twilio_response()]) as post, mock_get(return_value=balance_response(0)) as get:
                    with self.assertRaises(sms_gateway.SmsDeliveryError):
                        self.gateway._liwan_send('sms', MOBILE, '012345')
                post.assert_called_once()
                get.assert_not_called()

    def test_a_refusal_with_an_empty_balance_uses_twilio_once_with_the_same_code(self):
        self.configure()
        self.configure_backup()
        not_json = response()
        not_json._content = b'<html>'
        refusals = [response(400), response(401), response(402), response(403), response(307),
                    response(body={'success': False}), response(body={}), response(body=[]), not_json]
        for refusal in refusals:
            with self.subTest(status=refusal.status_code, body=refusal._content):
                with mock_post(side_effect=[refusal, twilio_response()]) as post, mock_get(return_value=balance_response(0)) as get:
                    self.gateway._liwan_send('sms', MOBILE, '012345')
                self.assertEqual(post.call_count, 2)
                self.assertEqual(post.call_args_list[0].kwargs['json']['otp'], '012345')
                self.assertEqual(post.call_args.kwargs['data']['CustomCode'], '012345')
                get.assert_called_once()
                self.assertEqual(get.call_args.args, (AUTHENTICA_BALANCE_ENDPOINT,))
                kwargs = get.call_args.kwargs
                self.assertEqual(kwargs['headers'], {'X-Authorization': KEY, 'Accept': 'application/json'})
                self.assertFalse(kwargs['allow_redirects'])
                self.assertEqual(kwargs['timeout'], (1, 2))
                self.assertNotIn('verify', kwargs, 'TLS certificate validation stays enabled')

    def test_only_a_confirmed_finite_balance_at_or_below_zero_is_an_empty_balance(self):
        self.configure()
        self.configure_backup()
        exhausted_balances = (
            0, 0.0, -1, -0.5, -(10 ** 400),
            '0', '0.0', '0.0000', '-0', '-0.000', '-1', '-21934.50', '-0.' + '0' * 400 + '1',
        )
        for balance in exhausted_balances:
            with self.subTest(balance=balance):
                with mock_post(side_effect=[response(401), twilio_response()]) as post, mock_get(return_value=balance_response(balance)):
                    self.gateway._liwan_send('sms', MOBILE, '012345')
                self.assertEqual(post.call_count, 2)
        not_json = response()
        not_json._content = b'<html>'
        unproven = {
            'positive': balance_response(21934),
            'fraction': balance_response(0.5),
            'large positive': balance_response(10 ** 400),
            'positive text': balance_response('21934'),
            'positive decimal text': balance_response('21934.50'),
            'positive fraction text': balance_response('0.5'),
            'tiny positive text': balance_response('0.' + '0' * 400 + '1'),
            'boolean': balance_response(False),
            'true boolean': balance_response(True),
            'nan': balance_response(float('nan')),
            'infinity': balance_response(float('inf')),
            'negative infinity': balance_response(float('-inf')),
            'empty text': balance_response(''),
            'non-numeric text': balance_response('zero'),
            'plus sign': balance_response('+0'),
            'leading zero': balance_response('00'),
            'leading decimal zero': balance_response('-00.0'),
            'leading whitespace': balance_response(' 0'),
            'trailing whitespace': balance_response('0\n'),
            'separator': balance_response('0,0'),
            'underscore': balance_response('0_0'),
            'exponent': balance_response('0e0'),
            'negative exponent': balance_response('-1e-400'),
            'no integer part': balance_response('-.5'),
            'no fractional part': balance_response('0.'),
            'double sign': balance_response('--0'),
            'unicode digits': balance_response('٠'),
            'nan text': balance_response('NaN'),
            'infinity text': balance_response('-Infinity'),
            'null': balance_response(None),
            'success false': balance_response(0, success=False),
            'success not boolean': balance_response(0, success=1),
            'no data': response(body={'success': True}),
            'data not an object': response(body={'success': True, 'data': [0]}),
            'not an object': response(body=[]),
            'not json': not_json,
            'other success status': response(202, {'success': True, 'data': {'balance': 0}}),
            'redirect': response(307, {'success': True, 'data': {'balance': 0}}),
            'unauthorized': response(401),
            'server error': response(500),
            'timeout': requests.Timeout('slow'),
            'connection': requests.ConnectionError('down'),
            'tls': requests.exceptions.SSLError('bad TLS'),
        }
        for label, answer in unproven.items():
            with self.subTest(label):
                with mock_post(side_effect=[response(401), twilio_response()]) as post, mock_get(side_effect=[answer]) as get:
                    with self.assertRaises(sms_gateway.SmsDeliveryError):
                        self.gateway._liwan_send('sms', MOBILE, '012345')
                post.assert_called_once()
                get.assert_called_once()

    def test_raw_balance_json_must_be_unambiguous_and_preserve_exact_numbers(self):
        self.configure()
        self.configure_backup()
        cases = (
            ('duplicate balance', b'{"success":true,"data":{"balance":"21934.50","balance":"0"}}', False),
            ('duplicate success', b'{"success":false,"success":true,"data":{"balance":"0"}}', False),
            ('duplicate data', b'{"success":true,"data":{"balance":4},"data":{"balance":"0"}}', False),
            ('identical duplicates', b'{"success":true,"data":{"balance":0,"balance":0}}', False),
            ('escaped duplicate', b'{"success":true,"data":{"balance":4,"balan\\u0063e":0}}', False),
            ('nested duplicate', b'{"success":true,"data":{"balance":0},"extra":{"x":1,"x":2}}', False),
            ('underflow positive', b'{"success":true,"data":{"balance":1e-400}}', False),
            ('large positive', b'{"success":true,"data":{"balance":1e400}}', False),
            ('unsupported exponent', b'{"success":true,"data":{"balance":-1e9999999999999999999999999}}', False),
            ('positive', b'{"success":true,"data":{"balance":0.5}}', False),
            ('nan', b'{"success":true,"data":{"balance":NaN}}', False),
            ('infinity', b'{"success":true,"data":{"balance":Infinity}}', False),
            ('negative infinity', b'{"success":true,"data":{"balance":-Infinity}}', False),
            ('nonfinite elsewhere', b'{"success":true,"data":{"balance":0},"extra":NaN}', False),
            ('malformed', b'{"success":true,"data":{"balance":0}', False),
            ('zero', b'{"success":true,"data":{"balance":0}}', True),
            ('decimal zero', b'{"success":true,"data":{"balance":0.00}}', True),
            ('negative zero', b'{"success":true,"data":{"balance":-0.0}}', True),
            ('text zero', b'{"success":true,"data":{"balance":"0"}}', True),
            ('tiny negative', b'{"success":true,"data":{"balance":-1e-400}}', True),
            ('large negative', b'{"success":true,"data":{"balance":-1e400}}', True),
        )
        for label, raw_body, backup_expected in cases:
            with self.subTest(label):
                answer = response()
                answer._content = raw_body
                answer.close = MagicMock()
                with mock_get(return_value=answer) as get, mock_post(side_effect=[response(401), twilio_response()]) as post:
                    if backup_expected:
                        self.gateway._liwan_send('sms', MOBILE, '012345')
                    else:
                        with self.assertRaises(sms_gateway.SmsDeliveryError):
                            self.gateway._liwan_send('sms', MOBILE, '012345')
                self.assertEqual(post.call_count, 2 if backup_expected else 1)
                if backup_expected:
                    self.assertEqual(post.call_args.kwargs['data']['CustomCode'], '012345')
                get.assert_called_once()
                answer.close.assert_called_once()

    def test_an_outage_and_a_missing_backup_never_read_the_balance(self):
        self.configure()
        with mock_post(return_value=response(401)) as post, mock_get(return_value=balance_response(0)) as get:
            with self.assertRaises(sms_gateway.SmsDeliveryError):
                self.gateway._liwan_send('sms', MOBILE, '012345')
        post.assert_called_once()
        get.assert_not_called()
        self.configure_backup()
        with mock_post(side_effect=[response(503), twilio_response()]), mock_get(return_value=balance_response(0)) as get:
            self.gateway._liwan_send('sms', MOBILE, '012345')
        get.assert_not_called()

    def test_an_empty_balance_with_a_failing_backup_revokes_the_code_and_keeps_email_open(self):
        self.configure()
        self.configure_backup()
        with (
            mock_post(side_effect=[response(401), requests.Timeout('slow')]) as post,
            mock_get(return_value=balance_response(0)),
            self.assertLogs(LOGGER, 'WARNING'),
        ):
            outcome = self.codes._liwan_issue(self.user, 'sms')
        self.assertEqual(post.call_count, 2)
        self.assertEqual(outcome.error, 'channel_unavailable')
        self.assertTrue(outcome.record.revoked_at)
        self.assertEqual(self.codes._liwan_resend_after(self.user), 0)
        self.assertEqual(self.codes._liwan_issue(self.user, 'email').error, '')

    def test_the_balance_path_logs_no_credential_phone_code_or_answer(self):
        self.configure()
        self.configure_backup()
        echo = f'{KEY} {API_SECRET} {MOBILE} 012345 provider-answer'
        answers = {
            'empty': balance_response(-98765, message=echo),
            'refused': response(403, {'message': echo}),
            'failed': requests.ConnectionError(echo),
        }
        for label, answer in answers.items():
            with self.subTest(label):
                with (
                    mock_post(side_effect=[response(401, {'message': echo}), requests.Timeout(echo)]),
                    mock_get(side_effect=[answer]),
                    self.assertLogs(LOGGER, 'WARNING') as logs,
                    self.assertRaises(sms_gateway.SmsDeliveryError),
                ):
                    self.gateway._liwan_send('sms', MOBILE, '012345')
                text = '\n'.join(logs.output)
                for secret in (KEY, API_SECRET, MOBILE, '012345', 'provider-answer', '98765'):
                    self.assertNotIn(secret, text)
                self.assertEqual(text.count('balance exhausted'), 1 if label == 'empty' else 0)

    def test_the_balance_response_is_always_closed(self):
        self.configure()
        self.configure_backup()
        for balance in (0, 21934):
            with self.subTest(balance=balance):
                answer = balance_response(balance)
                answer.close = MagicMock()
                with mock_get(return_value=answer):
                    self.assertEqual(self.gateway._liwan_authentica_exhausted(), balance == 0)
                answer.close.assert_called()
        for status, is_read in ((200, True), (307, False)):
            with self.subTest(status=status):
                answer = broken_response(status, ReadTimeoutError(None, None, 'stalled body'))
                answer.headers['Location'] = 'https://example.test/balance'
                with (
                    patch.object(requests.adapters.HTTPAdapter, 'send', side_effect=[answer]) as send,
                    patch.object(requests.sessions.Session, 'send', _super_send),
                ):
                    self.assertFalse(self.gateway._liwan_authentica_exhausted())
                self.assertEqual(send.call_count, 1)
                self.assertEqual(answer.raw.read, is_read)
                self.assertTrue(answer.raw.closed)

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

    def test_a_refusal_with_a_stalled_body_is_not_read_and_does_not_count_as_an_outage(self):
        self.configure()
        self.configure_backup()
        for status, balance_reads in ((429, 0), (307, 1)):
            with self.subTest(status=status):
                primary = broken_response(status, ReadTimeoutError(None, None, 'stalled body'))
                primary.headers['Location'] = 'https://example.test/refused'
                answers = [primary, *[balance_response(21934)] * balance_reads, twilio_response()]
                with (
                    patch.object(requests.adapters.HTTPAdapter, 'send', side_effect=answers) as send,
                    patch.object(requests.sessions.Session, 'send', _super_send),
                ):
                    with self.assertRaises(sms_gateway.SmsDeliveryError):
                        self.gateway._liwan_send('sms', MOBILE, '012345')
                self.assertEqual(send.call_count, 1 + balance_reads)
                self.assertFalse(primary.raw.read)
                self.assertTrue(primary.raw.closed)

    def test_a_success_status_with_a_broken_body_qualifies_once_and_closes_the_response(self):
        self.configure()
        self.configure_backup()
        for error in (ReadTimeoutError(None, None, 'stalled body'), ProtocolError('premature EOF')):
            with self.subTest(error=type(error).__name__):
                primary = broken_response(200, error)
                with (
                    patch.object(requests.adapters.HTTPAdapter, 'send', side_effect=[primary, twilio_response()]) as send,
                    patch.object(requests.sessions.Session, 'send', _super_send),
                ):
                    self.gateway._liwan_send('sms', MOBILE, '012345')
                self.assertEqual(send.call_count, 2)
                self.assertTrue(primary.raw.read)
                self.assertTrue(primary.raw.closed)
