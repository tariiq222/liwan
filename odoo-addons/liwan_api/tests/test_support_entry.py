# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Real HTTP support entry and per-request terminal revocation on a scratch tenant."""
import base64
import json
import os
from datetime import timedelta
from time import monotonic, sleep, time
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from odoo.http import root
from odoo.tests import tagged
from odoo.tests.common import HOST

from .common import LiwanApiCase
from odoo.addons.liwan_platform.models import support_broker_client, support_visit
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

WORKSPACE = '6f1c3d8e-0b52-4a7e-9d34-2c8f5e7a1b90'
ROUTE = '/api/v1/auth/support/enter'


def encoded(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportEntryHttp(LiwanApiCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        cls.tenant_profile.write({'support_access_enabled': True})
        cls.worker = cls.tenant_profile._liwan_ensure_support_account('Support team', 'support_http@vendor.example')

    def setUp(self):
        super().setUp()
        self.assertEqual(self.tenant_profile.commercial_mode, 'saas', 'authorized SaaS scratch fixture required')
        self.private = Ed25519PrivateKey.generate()
        key = self.private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.settings = {'LIWAN_SUPPORT_WORKSPACES': json.dumps({self.env.cr.dbname: WORKSPACE}),
                         'LIWAN_SUPPORT_BROKER_SOCKET': '/run/liwan/support-unit.sock',
                         'LIWAN_SUPPORT_ENTRY_PEERS': '["127.0.0.1", "::1"]',
                         'SUPPORT_ENTRY_PUBLIC_KEYS': json.dumps({'current': encoded(key)})}
        env_patch = patch.dict(os.environ, self.settings)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self.authority = None
        adapter = patch.object(support_broker_client, 'check_authority', side_effect=lambda *_args: self.authority)
        adapter.start()
        self.addCleanup(adapter.stop)

    def token(self, **changes):
        now = int(time())
        body = {'entry_id': str(uuid4()), 'workspace_id': WORKSPACE, 'employee': {'id': 7, 'name': 'سارة أحمد'},
                'iat': now, 'exp': now + 60}
        body.update(changes)
        segment = encoded(json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode())
        signature = encoded(self.private.sign(f'liwan-support-entry\ncurrent.{segment}'.encode()))
        self.authority = {'entry_id': body['entry_id'], 'workspace_id': WORKSPACE, 'issuer': 'liwan-workspace',
                          'subject': '44444444-4444-4444-8444-444444444444', 'grant_id': str(uuid4()), 'employee_id': 7,
                          'employee_name': 'سارة أحمد', 'reason': 'Customer requested help'}
        return f'current.{segment}.{signature}'

    def enter(self, token, **headers):
        return self.url_open(ROUTE, method='POST', json={'token': token}, headers={
            'Content-Type': 'application/json', 'X-Liwan-Support-Entry': 'server-to-server', **headers,
        })

    def visits(self):
        return self.env['liwan.support.visit'].with_context(**{OPERATOR_CONTEXT: True})

    def test_http_entry_rotates_cookie_keeps_attribution_and_replay_is_spent(self):
        token = self.token()
        response = self.enter(token)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'ok': True})
        self.assertIn('session_id=', response.headers.get('Set-Cookie', ''))
        saved = root.session_store.get(response.cookies['session_id'])
        self.assertNotIn(token, response.text)
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 200)
        visit = self.visits().search([('entry_id', '=', self.authority['entry_id'])])
        self.assertEqual((visit.employee_id, visit.employee_name), (7, 'سارة أحمد'))
        self.url_open('/web/session/destroy', method='POST', json={'jsonrpc': '2.0', 'params': {}})
        self.assertEqual(self.enter(token).status_code, 403)
        visit.invalidate_recordset()
        self.assertEqual(visit.end_reason, 'closed')
        root.session_store.save(saved)
        self.opener.cookies.clear()
        self.opener.cookies.set('session_id', saved.sid, domain=HOST)
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 401)

    def test_bare_browser_origin_pending_customer_or_untrusted_peer_cannot_consume(self):
        token = self.token()
        for headers in ({'X-Liwan-Support-Entry': ''}, {'Origin': 'https://evil.example'}, {'Sec-Fetch-Site': 'same-origin'}):
            with self.subTest(headers=headers):
                self.assertEqual(self.enter(token, **headers).status_code, 403)
        with patch.dict(os.environ, {'LIWAN_SUPPORT_ENTRY_PEERS': '["192.0.2.20"]'}):
            self.assertEqual(self.enter(token, **{'X-Forwarded-For': '192.0.2.20'}).status_code, 403)
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.enter(token).status_code, 403)
        self.assertFalse(self.visits().search([('entry_id', '=', self.authority['entry_id'])]))

    def test_changed_grant_denial_is_durable_even_when_original_returns(self):
        self.assertEqual(self.enter(self.token()).status_code, 200)
        original = self.authority.copy()
        self.authority = {**original, 'grant_id': str(uuid4())}
        response = self.api('GET', '/api/v1/me')
        self.assertEqual(response.status_code, 401, response.text)
        self.authority = original
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 401)
        visit = self.visits().search([('entry_id', '=', original['entry_id'])])
        self.assertEqual(visit.end_reason, 'authority_lost')

    def test_provider_timeout_and_expiration_close_before_protected_handler(self):
        self.assertEqual(self.enter(self.token()).status_code, 200)
        with patch.object(support_broker_client, 'check_authority', side_effect=TimeoutError):
            self.assertEqual(self.api('GET', '/api/v1/me').status_code, 401)
        visit = self.visits().search([('entry_id', '=', self.authority['entry_id'])])
        self.assertEqual(visit.end_reason, 'authority_lost')
        self.assertEqual(self.enter(self.token()).status_code, 200)
        with patch.object(support_visit, '_now', return_value=visit.started_at + timedelta(minutes=31)):
            self.assertEqual(self.api('GET', '/api/v1/me').status_code, 401)

    def test_foreign_expired_unconfigured_requests_fail_without_pii_errors(self):
        for token in (self.token(workspace_id=str(uuid4())), self.token(iat=int(time()) - 61, exp=int(time()) - 1), 'not-a-ticket'):
            with self.subTest(token_length=len(token)), self.assertNoLogs('odoo.sql_db', level='ERROR'):
                response = self.enter(token)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()['code'], 'support_entry_refused')
                self.assertNotIn(token, response.text)
        with patch.dict(os.environ, {'LIWAN_SUPPORT_WORKSPACES': '{}'}):
            self.assertEqual(self.enter(self.token()).status_code, 403)
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 200)

    def test_customer_switch_closes_session_and_reopening_cannot_restore_cookie(self):
        response = self.enter(self.token())
        self.assertEqual(response.status_code, 200)
        saved = root.session_store.get(response.cookies['session_id'])
        self.tenant_profile.write({'support_access_enabled': False})
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 401)
        self.tenant_profile.write({'support_access_enabled': True})
        root.session_store.save(saved)
        self.opener.cookies.clear()
        self.opener.cookies.set('session_id', saved.sid, domain=HOST)
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 401)
        visit = self.visits().search([('entry_id', '=', self.authority['entry_id'])])
        self.assertEqual(visit.end_reason, 'support_disabled')

    def test_support_session_recheck_covers_stock_fallback_and_write_paths(self):
        for method, path, payload in (('POST', '/web/session/get_session_info', {'jsonrpc': '2.0', 'params': {}}),
                                      ('GET', '/api/v1/missing-support-endpoint', None),
                                      ('PATCH', '/api/v1/me', {'name': 'must not write'})):
            with self.subTest(path=path):
                self.opener.cookies.clear()
                self.assertEqual(self.enter(self.token()).status_code, 200)
                self.authority = None
                response = self.url_open(path, method=method, json=payload, headers={'Content-Type': 'application/json'})
                self.assertEqual(response.status_code, 401, response.text)
                self.worker.invalidate_recordset()
                self.assertNotEqual(self.worker.name, 'must not write')

    def test_changed_local_worker_session_identity_is_terminal(self):
        response = self.enter(self.token())
        self.assertEqual(response.status_code, 200)
        saved = root.session_store.get(response.cookies['session_id'])
        saved.uid = self.employee.id
        saved.login = self.employee.login
        saved.session_token = self.employee._compute_session_token(saved.sid)
        root.session_store.save(saved)
        self.opener.cookies.clear()
        self.opener.cookies.set('session_id', saved.sid, domain=HOST)
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 401)
        visit = self.visits().search([('entry_id', '=', self.authority['entry_id'])])
        self.assertEqual(visit.end_reason, 'authority_lost')

    def test_revocation_refuses_export_and_attachment_downloads_before_streaming(self):
        paths = ['/api/v1/admin/tenant-export/1/download', '/api/v1/tasks/1/attachments/1/download']
        for path in paths:
            for failure in ('customer_switch', 'provider_down'):
                with self.subTest(path=path, failure=failure):
                    self.opener.cookies.clear()
                    self.tenant_profile.write({'support_access_enabled': True})
                    self.assertEqual(self.enter(self.token()).status_code, 200)
                    entry_id = self.authority['entry_id']
                    if failure == 'customer_switch':
                        self.tenant_profile.write({'support_access_enabled': False})
                        response = self.url_open(path, method='GET')
                    else:
                        with patch.object(support_broker_client, 'check_authority', side_effect=TimeoutError):
                            response = self.url_open(path, method='GET')
                    self.assertEqual(response.status_code, 401, response.text)
                    self.assertEqual(response.json()['code'], 'session_required')
                    self.assertNotIn('Content-Disposition', response.headers)
                    visit = self.visits().search([('entry_id', '=', entry_id)])
                    self.assertEqual(visit.end_reason, 'support_disabled' if failure == 'customer_switch' else 'authority_lost')

    def test_full_relay_timeout_ends_visit_before_restored_cookie_can_resume(self):
        response = self.enter(self.token())
        self.assertEqual(response.status_code, 200)
        saved = root.session_store.get(response.cookies['session_id'])
        entry_id = self.authority['entry_id']

        def full_timeout(_config, _entry_id, deadline):
            # Consume the genuine entire grant transport budget. Cleanup must
            # use its reserved slice of the same overall deadline, no new RPC.
            sleep(max(0, deadline - monotonic()))
            raise TimeoutError

        started = monotonic()
        with patch.object(support_broker_client, 'check_authority', side_effect=full_timeout):
            response = self.api('GET', '/api/v1/me')
        self.assertEqual(response.status_code, 401, response.text)
        self.assertLess(monotonic() - started, 2)
        visit = self.visits().search([('entry_id', '=', entry_id)])
        self.assertTrue(visit.ended_at)
        self.assertEqual(visit.end_reason, 'authority_lost')
        # The relay is healthy again and the old valid native session is put
        # back on disk. The persisted end must still make this cookie useless.
        root.session_store.save(saved)
        self.opener.cookies.clear()
        self.opener.cookies.set('session_id', saved.sid, domain=HOST)
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 401)
        visit.invalidate_recordset()
        self.assertEqual(visit.end_reason, 'authority_lost')
