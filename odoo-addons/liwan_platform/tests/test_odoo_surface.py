# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib
from datetime import datetime, timedelta
from pathlib import Path

from werkzeug.exceptions import NotFound

from odoo.http import Application
from odoo.tests import HttpCase, get_db_name, new_test_user, tagged
from odoo.tools import config

BROWSER_NAVIGATION = {
    'Sec-Fetch-Dest': 'document', 'Sec-Fetch-Mode': 'navigate',
    'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-User': '?1',
}
JSON_HEADERS = {'Content-Type': 'application/json'}
# The paths a request with no database would otherwise reach: stock ``rpc`` registers them server-wide.
RPC_ROUTES = ('/xmlrpc/2/object', '/jsonrpc')
STACK_CONF_TEMPLATE = Path(__file__).resolve().parents[3] / 'deploy' / 'stack' / 'odoo.conf.template'


@tagged('post_install', '-at_install', 'liwan')
class TestSessionOdooSurface(HttpCase):
    """A signed-in request reaches /api/v1 and the app's few Odoo routes, nothing else."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        profile = cls.env.ref('liwan_platform.tenant_profile')
        profile._liwan_initialize_legacy_policy(
            cls.env['liwan.feature.registry']._liwan_installed_module_ids(),
        )
        cls.user = new_test_user(
            cls.env, login='surface_emp', password='surface_emp_pass_123',
            groups='liwan_core.group_employee',
        )
        cls.admin = new_test_user(
            cls.env, login='surface_admin', password='surface_admin_pass_123',
            groups='base.group_system',
        )
        cls.api_key = cls.env['res.users.apikeys'].with_user(cls.user)._generate(
            None, 'surface', datetime.now() + timedelta(days=1),
        )
        cls.attachment = cls.env['ir.attachment'].create({
            'name': 'surface.txt', 'raw': b'surface-bytes', 'mimetype': 'text/plain',
            'res_model': 'res.users', 'res_id': cls.user.id,
        })

    def _rpc(self, path, params):
        return self.url_open(
            path, json={'jsonrpc': '2.0', 'method': 'call', 'params': params}, headers=JSON_HEADERS,
        )

    def _assert_closed(self, response):
        # A closed route is a real 404 with no exception data, whatever dispatcher its route uses.
        self.assertEqual(response.status_code, 404, response.text[:300])
        for leak in ('debug', 'Traceback', '"data"', '"result"'):
            self.assertNotIn(leak, response.text)

    def _sign_in(self, caller):
        """Prepare the session of ``caller`` and return the extra request headers."""
        if caller == 'employee':
            self.authenticate('surface_emp', 'surface_emp_pass_123')
        elif caller == 'admin':
            self.authenticate('surface_admin', 'surface_admin_pass_123')
        else:
            self.opener.cookies.clear()
        return {'Authorization': f'bearer {self.api_key}'} if caller == 'api_key' else {}

    def test_closed_routes_answer_a_bare_404_for_every_caller(self):
        # The anonymous JSON-RPC POST is also the webhook-style caller (no cookie, a JSON-RPC body).
        closed = (
            '/web/dataset/call_kw/res.users/search_read', '/web/dataset/call_button',
            '/json/2/res.users/search_read', '/jsonrpc', '/xmlrpc/2/common', '/xmlrpc/2/object',
            '/ar/web/dataset/call_kw/res.users/search_read', '/doc', '/odoo', '/report/pdf/base.report_irmodulereference/1', '/no-route-matches-this',
        )
        body = {'jsonrpc': '2.0', 'method': 'call', 'params': {'model': 'res.users', 'method': 'search_read'}}
        for caller in ('anonymous', 'employee', 'admin', 'api_key'):
            headers = self._sign_in(caller)
            for path in closed:
                with self.subTest(caller=caller, path=path, how='json-post'):
                    self._assert_closed(self.url_open(path, json=body, headers={**JSON_HEADERS, **headers}))
                with self.subTest(caller=caller, path=path, how='get'):
                    self._assert_closed(self.url_open(path, headers=headers))
                with self.subTest(caller=caller, path=path, how='xml-post'):
                    self._assert_closed(self.url_open(
                        path, data=b'<?xml version="1.0"?><methodCall/>',
                        headers={'Content-Type': 'text/xml', **headers},
                    ))

    def test_closed_paths_are_refused_before_http_routing_can_redirect_them(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.env.cr.flush()
        modules = [cls.__module__.split('.')[2] for cls in type(self.env['ir.http']).mro() if cls.__module__.startswith('odoo.addons.')]
        self.assertLess(modules.index('liwan_platform'), modules.index('http_routing'))
        requests = (
            ('//web//dataset/call_kw/x', {}), ('/en/odoo', {}), ('/ar/odoo', {}),
            ('/odoo', {'frontend_lang': 'ar_001'}),
        )
        for path, cookies in requests:
            with self.subTest(path=path, cookies=cookies):
                self.opener.cookies.clear()
                for name, value in cookies.items():
                    self.opener.cookies.set(name, value)
                response = self.url_open(path, allow_redirects=False)
                self.assertEqual(response.status_code, 404)
                self.assertNotIn('Location', response.headers)

    def test_a_binary_attachment_never_answers_on_a_closed_path(self):
        probe = b'liwan-surface-probe-bytes'
        paths = ('/web/content/liwan-surface-probe', '/web/dataset/call_kw/x', '/odoo/liwan-surface-probe')
        for path in paths:
            self.env['ir.attachment'].create({
                'name': 'probe', 'type': 'binary', 'raw': probe, 'mimetype': 'text/plain', 'url': path, 'public': True,
            })
        self.env.cr.flush()
        for caller in ('anonymous', 'employee'):
            self._sign_in(caller)
            for path in paths:
                with self.subTest(caller=caller, path=path):
                    response = self.url_open(path)
                    self.assertEqual(response.status_code, 404)
                    self.assertNotIn(probe, response.content)

    def test_generic_orm_endpoints_are_closed_to_a_session(self):
        self.authenticate('surface_emp', 'surface_emp_pass_123')
        self._assert_closed(self._rpc('/web/dataset/call_kw/res.users/search_read', {
            'model': 'res.users', 'method': 'search_read', 'args': [], 'kwargs': {'fields': ['login']},
        }))
        for path in ('/doc/index.json', '/doc', '/report/pdf/base.report_irmodulereference/1', '/my/home'):
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path).status_code, 404)
        by_session = self.url_open(
            '/json/2/res.users/search_read', json={'fields': ['login']},
            headers={**JSON_HEADERS, **BROWSER_NAVIGATION},
        )
        self.assertEqual(by_session.status_code, 404)

    def test_an_unmatched_api_path_answers_the_json_404_never_html(self):
        self.authenticate('surface_emp', 'surface_emp_pass_123')
        for path in ('/api/v1/people/abc', '/api/v1/no-such-area/7'):
            with self.subTest(path=path):
                response = self.url_open(path)
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.headers['Content-Type'].split(';')[0], 'application/json')
                self.assertEqual(response.json()['code'], 'not_found')
        self.assertNotIn('json', self.url_open('/web/nothing-here').headers['Content-Type'])

    def test_system_admin_session_is_closed_too(self):
        self.authenticate('surface_admin', 'surface_admin_pass_123')
        for path in ('/odoo', '/odoo/action-1', '/web', '/web/webclient/load_menus', '/doc/index.json'):
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path).status_code, 404)
        self._assert_closed(self._rpc('/web/dataset/call_kw/res.users/search_read', {
            'model': 'res.users', 'method': 'search_read', 'args': [], 'kwargs': {},
        }))

    def test_api_key_cannot_reach_json2(self):
        self.opener.cookies.clear()
        response = self.url_open(
            '/json/2/res.users/search_read', json={'fields': ['login']},
            headers={**JSON_HEADERS, 'Authorization': f'bearer {self.api_key}'},
        )
        self.assertEqual(response.status_code, 404)

    def test_password_rpc_is_closed_for_everyone(self):
        self.opener.cookies.clear()
        xmlrpc = self.url_open(
            '/xmlrpc/2/object', data=b'<?xml version="1.0"?><methodCall><methodName>execute_kw</methodName></methodCall>',
            headers={'Content-Type': 'text/xml'},
        )
        self.assertEqual(xmlrpc.status_code, 404)
        self.assertEqual(self.url_open('/xmlrpc/2/common', data=b'<x/>').status_code, 404)
        jsonrpc = self.url_open(
            '/jsonrpc', json={'jsonrpc': '2.0', 'method': 'call', 'params': {
                'service': 'object', 'method': 'execute_kw',
                'args': [get_db_name(), self.user.id, 'surface_emp_pass_123', 'res.users', 'search_read', [[]]],
            }},
            headers=JSON_HEADERS,
        )
        self._assert_closed(jsonrpc)

    def test_no_database_request_has_no_rpc_route(self):
        """An RPC endpoint has no route when the request selected no database.

        A request whose Host selects no database is served by Odoo's database-free router, which is built from
        ``server_wide_modules`` alone and never passes through the ``ir.http`` guard: whatever that router knows is
        served. The deployed stack therefore loads no module that registers ``/xmlrpc`` or ``/jsonrpc``; with a
        database selected the guard answers the bare 404 (``test_password_rpc_is_closed_for_everyone``).
        """
        deployed = self._deployed_server_wide_modules()
        self.assertEqual(deployed, ['base', 'web', 'liwan_shared_dbselect'])
        router = self._database_free_router(deployed)
        for path in RPC_ROUTES:
            with self.subTest(path=path), self.assertRaises(NotFound):
                router.bind('http://tenant.example').match(path, method='POST')
        # The check has teeth: with stock ``rpc`` in the server-wide list, the same router routes both paths.
        importlib.import_module('odoo.addons.rpc.controllers')
        stock = self._database_free_router(['base', 'rpc', 'web'])
        for path in RPC_ROUTES:
            with self.subTest(path=path):
                stock.bind('http://tenant.example').match(path, method='POST')

    def _deployed_server_wide_modules(self):
        """The server-wide module list the stack template deploys, as a list."""
        for line in STACK_CONF_TEMPLATE.read_text(encoding='utf-8').splitlines():
            key, _, value = line.partition('=')
            if key.strip() == 'server_wide_modules':
                return [name.strip() for name in value.split(',')]
        raise AssertionError(f'no server_wide_modules in {STACK_CONF_TEMPLATE}')

    def _database_free_router(self, server_wide_modules):
        """The router Odoo builds for a request that selected no database, for the given server-wide modules."""
        deployed = config['server_wide_modules']
        config['server_wide_modules'] = list(server_wide_modules)
        try:
            return Application().nodb_routing_map
        finally:
            config['server_wide_modules'] = deployed

    def test_image_routes_are_limited_to_the_app_patterns(self):
        self.authenticate('surface_emp', 'surface_emp_pass_123')
        company = self.env.company
        allowed = (
            f'/web/image/res.company/{company.id}/logo/32x32?v=0123456789ab',
            '/web/binary/company_logo',
        )
        for path in allowed:
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path).status_code, 200)
        blocked = (
            f'/web/image/res.users/{self.user.id}/avatar_128',
            f'/web/image/res.company/{company.id}/logo',
            f'/web/content/res.users/{self.user.id}/avatar_128',
            f'/web/content/{self.attachment.id}/extra',
        )
        for path in blocked:
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path).status_code, 404)

    def test_stock_attachment_download_is_closed_for_sessions(self):
        # Attachments are served only by the owning /api/v1 routes, which check the app capability.
        self.authenticate('surface_emp', 'surface_emp_pass_123')
        base = f'/web/content/{self.attachment.id}'
        for path in (base, f'{base}?download=true', f'{base}?unique=1', f'{base}?model=hr.employee&field=image_1920'):
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path).status_code, 404)

    def test_image_routes_reject_unexpected_query_strings(self):
        self.authenticate('surface_emp', 'surface_emp_pass_123')
        favicon = f'/web/image/res.company/{self.env.company.id}/logo/32x32'
        version = '0123456789ab'
        self.assertEqual(self.url_open(f'{favicon}?v={version}').status_code, 200)
        for query in ('', '?v=first', f'?v={version}&width=64', '?download=true', f'?v=0-{version}'):
            with self.subTest(query=query):
                self.assertEqual(self.url_open(f'{favicon}{query}').status_code, 404)
        self.assertEqual(self.url_open('/web/image/hr.employee/1/avatar_128?x=1').status_code, 404)

    def test_report_barcode_is_closed_for_everyone(self):
        # Reports embed their QR inline; nothing legitimate fetches the stock image route.
        queries = (
            'barcode_type=QR&value=surface&width=200&height=200',
            'barcode_type=QR&value=surface&width=64&height=64',
            'barcode_type=Code128&value=surface&width=200&height=200',
            'barcode_type=QR&value=surface',
        )
        for signed_in in (False, True):
            if signed_in:
                self.authenticate('surface_emp', 'surface_emp_pass_123')
            else:
                self.opener.cookies.clear()
            for path in ('/report/barcode/', '/report/barcode'):
                for query in queries:
                    with self.subTest(signed_in=signed_in, path=path, query=query[:40]):
                        self.assertEqual(self.url_open(f'{path}?{query}').status_code, 404)
            self.assertEqual(self.url_open('/report/barcode/QR/surface').status_code, 404)

    def test_bus_http_routes_and_debug_assets_are_closed(self):
        closed = (
            '/websocket/peek_notifications', '/websocket/on_closed', '/websocket/health',
            '/web/assets/debug/web.assets_frontend.js',
        )
        for caller in ('anonymous', 'employee'):
            self._sign_in(caller)
            for path in closed:
                with self.subTest(caller=caller, path=path):
                    self._assert_closed(self.url_open(path))

    def test_anonymous_requests_reach_only_what_the_login_needs(self):
        self.opener.cookies.clear()
        for path in ('/web/health', '/web/binary/company_logo', '/api/v1/branding'):
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path).status_code, 200)
        closed = (
            '/web/login', '/web/signup', '/web/reset_password', '/odoo', '/mail/view', '/discuss/channel/1',
            '/chat/token', '/meet/token', '/web/webclient/translations', '/web/bundle/web.assets_web',
            '/web/set_profiling', '/rate/token/1', '/dashboard/share/x', f'/web/content/{self.attachment.id}',
        )
        for path in closed:
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path).status_code, 404)
        login = self._rpc('/web/session/authenticate', {
            'db': get_db_name(), 'login': 'surface_emp', 'password': 'surface_emp_pass_123',
        })
        # Two-step is mandatory: a correct password leaves the session pre-authenticated (uid None)
        # until the sign-in code or a remembered device finishes it.
        self.assertIsNone(login.json()['result']['uid'], login.text)

    def test_session_routes_the_app_needs_still_work(self):
        self.authenticate('surface_emp', 'surface_emp_pass_123')
        self.assertEqual(self.url_open('/api/v1/me').status_code, 200)
        self.assertEqual(self.url_open('/web/health').status_code, 200)
        result = self._rpc('/web/session/get_session_info', {}).json()['result']
        # The route exists only for the bus version probe: its result carries that one key and no session metadata.
        self.assertEqual(set(result), {'websocket_worker_version'}, f'session_info keys: {sorted(result)}')
        version = result['websocket_worker_version']
        self.assertTrue(isinstance(version, str) and version, 'websocket_worker_version must be a nonempty string')
        destroyed = self._rpc('/web/session/destroy', {})
        self.assertNotIn('error', destroyed.json(), destroyed.text)
        after = self.url_open('/api/v1/me')
        self.assertIn(after.status_code, (401, 403), after.text)
