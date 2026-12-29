# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import get_db_name, tagged

from .common import LiwanApiCase
from odoo.addons.liwan_api.serializers.user import dump_platform
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


@tagged('post_install', '-at_install', 'liwan')
class TestDemoWorkspaceApi(LiwanApiCase):
    """What a demo workspace tells the web app: the two `me` fields, the locked state and the sign-in refusal."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        # Fixture-only classification: the ORM refuses to change it, as it must in production.
        cls.env.cr.execute("""
            UPDATE liwan_tenant_profile SET commercial_mode='saas', entitlement_source='control_plane',
                valid_until=NULL, commercial_valid_until=NULL WHERE id=%s
        """, [cls.tenant_profile.id])
        cls.tenant_profile.invalidate_recordset()

    def _make_demo(self, expires_in):
        expires = fields.Datetime.now() + expires_in if expires_in is not None else False
        self.tenant_profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({'is_demo': True, 'demo_expires_at': expires})
        self.env.flush_all()

    def _sign_in(self):
        self.authenticate('api_emp', 'api_emp_pass_123')

    def test_me_always_carries_both_fields_for_a_paid_tenant(self):
        self._sign_in()
        platform = self.api('GET', '/api/v1/me').json()['platform']
        self.assertIs(platform['is_demo'], False)
        self.assertIsNone(platform['demo_expires_at'])

    def test_me_carries_the_demo_flag_and_its_expiry_as_an_iso_utc_string(self):
        self._make_demo(timedelta(hours=3))
        self._sign_in()
        platform = self.api('GET', '/api/v1/me').json()['platform']
        self.assertIs(platform['is_demo'], True)
        self.assertEqual(platform['state'], 'active')
        expiry = platform['demo_expires_at']
        self.assertRegex(expiry, r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        self.assertEqual(expiry, self.tenant_profile.demo_expires_at.isoformat(timespec='seconds') + 'Z')

    def test_a_sealed_template_demo_has_the_flag_and_no_expiry(self):
        self._make_demo(None)
        platform = dump_platform(self.employee)['platform']
        self.assertIs(platform['is_demo'], True)
        self.assertIsNone(platform['demo_expires_at'])

    def test_an_expired_demo_reports_demo_expired_with_the_flag_and_an_iso_expiry(self):
        self._make_demo(timedelta(seconds=-1))
        platform = dump_platform(self.employee)['platform']
        self.assertEqual(platform['state'], 'demo_expired')
        self.assertIs(platform['is_demo'], True)
        self.assertRegex(platform['demo_expires_at'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')

    def test_the_serializer_without_a_profile_still_emits_both_fields(self):
        with patch.object(
            type(self.env['liwan.entitlement.service']), '_liwan_profile',
            side_effect=UserError('no profile'),
        ):
            platform = dump_platform(self.employee)['platform']
        self.assertIs(platform['is_demo'], False)
        self.assertIsNone(platform['demo_expires_at'])

    def test_an_expired_demo_ends_the_session_with_demo_expired(self):
        self._make_demo(timedelta(hours=1))
        self._sign_in()
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 200)
        self._make_demo(timedelta(seconds=-1))
        refused = self.api('GET', '/api/v1/me')
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(refused.json()['code'], 'demo_expired')
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 401, 'the expired session is logged out')

    def test_the_password_step_names_the_expiry_only_after_the_password(self):
        self._make_demo(timedelta(seconds=-1))

        def authenticate(password):
            return self.url_open(
                '/web/session/authenticate',
                json={'jsonrpc': '2.0', 'method': 'call', 'id': 0,
                      'params': {'db': get_db_name(), 'login': 'api_emp', 'password': password}},
                headers={'Content-Type': 'application/json'},
            ).json()['error']['data']['name']

        self.assertTrue(authenticate('api_emp_pass_123').endswith('LiwanDemoExpired'))
        self.assertFalse(authenticate('not-the-password').endswith('LiwanDemoExpired'))

    def test_the_second_step_maps_the_expiry_to_demo_expired(self):
        self._make_demo(timedelta(hours=1))
        self.url_open(
            '/web/session/authenticate',
            json={'jsonrpc': '2.0', 'method': 'call', 'id': 0,
                  'params': {'db': get_db_name(), 'login': 'api_emp', 'password': 'api_emp_pass_123'}},
            headers={'Content-Type': 'application/json'},
        )
        self._make_demo(timedelta(seconds=-1))
        refused = self.api('POST', '/api/v1/auth/verify', {'code': '123456'})
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(refused.json()['code'], 'demo_expired')

    def test_demo_refuses_privileged_routes_and_keeps_me_and_sample_directory(self):
        self._make_demo(timedelta(hours=1))
        self._sign_in()
        for method, path, body in (
            ('GET', '/api/v1/admin/users', None),
            ('GET', '/api/v1/me/devices', None),
            ('POST', '/api/v1/me/password', {'current': 'api_emp_pass_123', 'new': 'new_demo_password_123'}),
            ('PATCH', '/api/v1/me/profile', {'lang': 'en_US'}),
            ('POST', '/api/v1/public/account/password/forgot', {'email': 'demo@example.test'}),
        ):
            with self.subTest(method=method, path=path):
                refused = self.api(method, path, body)
                self.assertEqual(refused.status_code, 403)
                self.assertEqual(refused.json()['code'], 'demo_operation_disabled')
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 200)
        self.assertEqual(self.api('PATCH', '/api/v1/me/appearance', {'mode': 'dark'}).status_code, 200)

    def test_demo_rejects_large_business_requests_before_processing(self):
        self._make_demo(timedelta(hours=1))
        self._sign_in()
        refused = self.api('PUT', '/api/v1/setup/progress', {'payload': 'x' * (256 * 1024)})
        self.assertEqual(refused.status_code, 413)
        self.assertEqual(refused.json()['code'], 'demo_request_too_large')

    def test_regular_workspace_keeps_own_profile_and_device_reads(self):
        self._sign_in()
        self.assertEqual(self.api('GET', '/api/v1/me/devices').status_code, 200)
        self.assertEqual(self.api('PATCH', '/api/v1/me/profile', {'lang': 'en_US'}).status_code, 200)
