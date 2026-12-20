# Part of Odoo. See LICENSE file for full copyright and licensing details.
import contextlib
import io
import json
from types import SimpleNamespace
import tempfile
import unittest
import unittest.mock
from pathlib import Path
import shutil
import subprocess
from deploy.release import tenant_template
from tools.shared_saas_lifecycle import odoo_effect
from tools.shared_saas_lifecycle.test_tenant_drop_effect import (
    POSTGRES, POSTGRES_AVAILABLE, PostgresCluster, assert_no_hostile_effect, plant_hostile_code,
)

class PhysicalBoundaryTests(unittest.TestCase):
    def test_database_and_modules_fail_closed(self):
        self.assertEqual(odoo_effect.validate_database('liwan_scratch_' + 'a' * 32), 'liwan_scratch_' + 'a' * 32)
        for value in ['odoo19', 'postgres', 'liwan_scratch_prod', 'liwan_scratch_a;drop']:
            with self.assertRaises(odoo_effect.EffectError):
                odoo_effect.validate_database(value)
        for value in [['liwan_core', 'sale'], ['liwan_core', 'liwan_not_shipped'], ['liwan_core', 'liwan_registry_probe'], [{'a': 1}], [], ['liwan_core', 'liwan_core'], 'liwan_core']:
            with self.subTest(value=value), self.assertRaises(odoo_effect.EffectError):
                odoo_effect.validate_modules(value)
        release = ['liwan_core', 'liwan_platform', 'liwan_api', 'liwan_pmo', 'liwan_meetings', 'liwan_hr', 'liwan_chat']
        self.assertEqual(odoo_effect.validate_modules(release), release)
        self.assertFalse(hasattr(odoo_effect, 'ALLOWED_MODULES'))

    def test_permanent_reservation_refuses_reclaim_or_symlink(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            odoo_effect.reserve(root / 'db.json', {'attempt': 'first'})
            with self.assertRaises(odoo_effect.EffectError):
                odoo_effect.reserve(root / 'db.json', {'attempt': 'second'})
            (root / 'link.json').symlink_to(root / 'db.json')
            with self.assertRaises(odoo_effect.EffectError):
                odoo_effect.reserve(root / 'link.json', {'attempt': 'third'})

    def test_existing_database_or_filestore_is_never_adopted(self):
        for database_exists, filestore_exists in [(True, False), (False, True), (True, True)]:
            with self.assertRaises(odoo_effect.EffectError):
                odoo_effect.require_new_target(database_exists, filestore_exists)
        odoo_effect.require_new_target(False, False)

    def test_observation_never_returns_present_from_marker_only(self):
        self.assertEqual(odoo_effect.verified_observation({}, False), {'state': 'partial'})

class PasswordStepScriptTests(unittest.TestCase):
    def test_probe_requires_pending_session_and_an_email_channel(self):
        script = odoo_effect.password_step_script('liwan_scratch_probe', {'login': 'admin@example.test', 'password': 'fixture'})
        for login, channels, verified in (
            ({'result': {'uid': None}}, {'has_email': True, 'channels': ['email']}, True),
            ({'result': {'uid': None}}, {'has_email': True, 'channels': []}, True),
            ({'result': {'uid': None}}, {'has_email': False, 'channels': ['email']}, False),
            ({'result': {'uid': 2}}, None, False),
            ({'error': {'message': 'Access denied'}}, None, False),
        ):
            with self.subTest(login=login, channels=channels):
                bodies = [io.BytesIO(json.dumps(body).encode()) for body in (login, channels) if body is not None]
                opener = SimpleNamespace(open=unittest.mock.Mock(side_effect=bodies))
                output = io.StringIO()
                with unittest.mock.patch('urllib.request.build_opener', return_value=opener) as build, contextlib.redirect_stdout(output):
                    exec(compile(script, '<password-step>', 'exec'), {})
                self.assertEqual(json.loads(output.getvalue()), {'passwordStepVerified': verified})
                self.assertEqual(type(build.call_args.args[0]).__name__, 'HTTPCookieProcessor')
                self.assertEqual(
                    [call.args[0].selector for call in opener.open.call_args_list],
                    ['/web/session/authenticate'] + (['/api/v1/auth/channels'] if channels else []),
                )


class AdministratorScriptTests(unittest.TestCase):
    """Execute the generated control flow with a minimal Odoo protocol double.

    This verifies catalog provisioning and fail-closed readback, not ORM or
    actual quota semantics; the parent owns fresh isolated Odoo acceptance.
    """
    HOST = 't' + 'c' * 32 + '.example.test'
    CONTROL_TENANT = '3f2b8c1e-5d4a-4e6f-9a7b-0c1d2e3f4a5b'

    def run_script(self, *, snapshot=False, support=True, count=None, limit=None, origin=None, marker=CONTROL_TENANT, mobile=None, mobile_taken=False):
        writes = []

        class AccessRule(Exception):
            pass
        # A snapshot reads what an earlier apply pinned; `origin` and `marker` state other values on purpose.
        params = ({'web.base.url': origin or 'https://' + self.HOST, 'web.base.url.freeze': 'True',
                   **({} if marker is None else {odoo_effect.TENANT_MARKER_PARAMETER: marker})} if snapshot else {})
        roles = {'existing_customer_role'}
        company = SimpleNamespace(id=1, name='Company')
        company.write = lambda values: (writes.append(('company', values)), setattr(company, 'name', values['name']))

        class Admin:
            id = 2
            active = True
            share = False
            company_id = company
            login = 'customer@example.test' if snapshot else 'admin'
            name = 'Customer administrator' if snapshot else 'Administrator'
            email = 'customer@example.test' if snapshot else 'admin@localhost'
            support_member = support
            def _liwan_access_write(self, values, capability):
                if mobile_taken and 'liwan_mobile' in values:
                    raise AccessRule('mobile_taken')
                writes.append(('user', values, capability))
                for key, value in values.items():
                    if key == 'group_ids':
                        if value != [(3, 99, 0)]:
                            raise AssertionError('must unlink only vendor support')
                        self.support_member = False
                    else:
                        setattr(self, key, value)
            def _liwan_sync_capability_groups(self):
                writes.append(('sync', set(roles)))
            def has_group(self, xmlid):
                assert xmlid == 'liwan_core.group_vendor_support'
                return self.support_member
            def _crypt_context(self):
                return SimpleNamespace(verify=lambda value, hashed: value == 'known-secret' and hashed == 'hash')

        admin = Admin()
        if snapshot:
            roles.update({'system_admin', 'pmo_manager', 'hr_manager'})

        class Records(list):
            policy_revision = 1
            root_company_id = company
            def mapped(self, path):
                assert path == 'role_id.key'
                return sorted(roles)
            def with_context(self, **context):
                assert context == {'operator-context': True}
                return self
            def _liwan_set_public_origin(self, host):
                writes.append(('origin', host))
                params.update({'web.base.url': 'https://' + host, 'web.base.url.freeze': 'True'})

        class Assignments:
            def search(self, domain):
                key = next((value for field, op, value in domain if field == 'role_id'), None)
                return Records([key] if key in roles or key is None else [])
            def create(self, values):
                roles.add(values['role_id'])
                writes.append(('role', values['role_id']))

        class Cursor:
            dbname = 'liwan_scratch_' + 'a' * 32
            def rollback(self):
                pass
            def commit(self):
                writes.append(('commit',))
            def execute(self, sql, params=None):
                assert sql == 'SET TRANSACTION READ ONLY' or sql == 'SELECT password FROM res_users WHERE id=%s'
            def fetchone(self):
                return ('hash',)

        class Environment:
            su = True
            uid = 1
            cr = Cursor()
            registry = SimpleNamespace(signal_changes=lambda: writes.append(('signal',)))
            def __getitem__(self, model):
                if model == 'liwan.tenant.profile':
                    return SimpleNamespace(search=lambda *args, **kwargs: Records([1]))
                if model == 'liwan.access.assignment':
                    return Assignments()
                if model == 'liwan.entitlement.service':
                    return SimpleNamespace(
                        _liwan_excluded_user_ids=lambda: (1, 2) if admin.support_member else (1,),
                        _liwan_count_users=lambda: count if count is not None else (0 if admin.support_member else 1),
                        _liwan_entitled_admin_roles=lambda: ['system_admin', 'pmo_manager', 'hr_manager'],
                        _liwan_limit_value=lambda key: limit if key == 'users.limit' else None,
                    )
                if model == 'liwan.access.role':
                    return SimpleNamespace(search=lambda domain, limit=None: SimpleNamespace(id=domain[0][2]))
                if model == 'liwan.access.service':
                    @contextlib.contextmanager
                    def guard():
                        yield
                    return SimpleNamespace(_liwan_normalize_mobile=lambda value: value if value.startswith('+') else (_ for _ in ()).throw(AccessRule('invalid_mobile')),
                                           _liwan_mobile_guard=guard)
                if model == 'ir.config_parameter':
                    return SimpleNamespace(get_param=params.get, set_param=lambda key, value: (writes.append(('param', key, value)), params.update({key: value})))
                raise AssertionError(model)
            def ref(self, xmlid):
                if xmlid == 'base.user_admin':
                    return admin
                if xmlid == 'liwan_core.group_vendor_support':
                    return SimpleNamespace(id=99)
                raise AssertionError(xmlid)
            def invalidate_all(self, **kwargs):
                pass
            def flush_all(self):
                writes.append(('flush',))

        runner = object.__new__(odoo_effect.Runner)
        runner.database = Cursor.dbname
        runner.request = {'admin': {'name': 'Customer administrator', 'login': 'customer@example.test'},
                          'companyName': 'Company', 'host': self.HOST,
                          'controlTenantId': self.CONTROL_TENANT, 'job': {'policy': {'modules': ['liwan_core', 'liwan_platform', 'liwan_api', 'liwan_pmo', 'liwan_hr']}}}
        if mobile is not None:
            runner.request['admin']['mobile'] = mobile
        output = io.StringIO()
        platform = SimpleNamespace(OPERATOR_CONTEXT='operator-context')
        access = SimpleNamespace(LiwanAccessRule=AccessRule)
        with unittest.mock.patch.dict('sys.modules', {'odoo.addons.liwan_platform.models.entitlement_service': platform,
                                                       'odoo.addons.liwan_core.models.access_service': access}), \
                contextlib.redirect_stdout(output):
            exec(compile(runner.admin_script('known-secret', snapshot=snapshot), '<generated-admin>', 'exec'), {'env': Environment()})
        result = json.loads(output.getvalue().strip().removeprefix('LIWAN_SHARED_ADMIN:'))
        return result, writes, admin, roles

    def test_admin_script_saves_the_verified_signup_mobile(self):
        _, writes, admin, _ = self.run_script(mobile='+966555000111')
        self.assertEqual(admin.liwan_mobile, '+966555000111')
        # The number and its verification are one write: a later number without it verifies again.
        [entry] = [w for w in writes if w[0] == 'user' and 'liwan_mobile' in w[1]]
        self.assertEqual(entry[2], 'access.users.update')
        self.assertEqual(set(entry[1]), {'liwan_mobile', 'liwan_mobile_verified_at'})
        self.assertRegex(entry[1]['liwan_mobile_verified_at'], r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}')
        self.assertEqual(admin.liwan_mobile_verified_at, entry[1]['liwan_mobile_verified_at'])

    def test_admin_script_without_a_mobile_leaves_the_gate(self):
        result, writes, admin, _ = self.run_script()
        self.assertTrue(result['verified'])
        self.assertFalse(hasattr(admin, 'liwan_mobile'))
        self.assertFalse([w for w in writes if w[0] == 'user' and 'liwan_mobile' in w[1]])

    def test_admin_script_keeps_provisioning_when_the_mobile_is_taken_or_invalid(self):
        for options in ({'mobile': '+966555000111', 'mobile_taken': True}, {'mobile': '0555000111'}):
            with self.subTest(options=options):
                result, _, admin, _ = self.run_script(**options)
                self.assertTrue(result['verified'])
                self.assertFalse(hasattr(admin, 'liwan_mobile'))

    def test_admin_snapshot_never_writes_the_mobile(self):
        _, writes, _, _ = self.run_script(snapshot=True, mobile='+966555000111')
        self.assertFalse([w for w in writes if w[0] == 'user'])

    def test_admin_script_reads_roles_from_the_entitlement_not_modules(self):
        script = object.__new__(odoo_effect.Runner)
        script.database = 'liwan_scratch_' + 'a' * 32
        script.request = {'admin': {'name': 'A', 'login': 'a@example.test'}, 'companyName': 'C', 'host': 'a.example.test',
                          'controlTenantId': self.CONTROL_TENANT, 'job': {'policy': {'modules': ['liwan_core', 'liwan_platform', 'liwan_api', 'liwan_pmo', 'liwan_hr']}}}
        text = script.admin_script('known-secret', snapshot=False)
        self.assertIn('_liwan_entitled_admin_roles()', text)
        self.assertNotIn("'liwan_pmo' in values['modules']", text)
        self.assertNotIn('"modules"', text.split('\n', 2)[1])

    def test_apply_removes_only_support_and_preserves_customer_roles(self):
        result, writes, admin, roles = self.run_script()
        self.assertEqual(result, {'verified': True, 'uid': 2})
        self.assertEqual(admin.email, 'customer@example.test')
        self.assertFalse(admin.support_member)
        self.assertEqual(roles, {'existing_customer_role', 'system_admin', 'pmo_manager', 'hr_manager'})
        self.assertIn(('user', {'group_ids': [(3, 99, 0)]}, 'access.users.assign_roles'), writes)
        self.assertTrue(any(entry[0] == 'sync' for entry in writes))

    def test_snapshot_refuses_support_or_missing_count_without_writes(self):
        for support, count in [(True, 1), (False, 0)]:
            with self.subTest(support=support, count=count):
                result, writes, _admin, _roles = self.run_script(snapshot=True, support=support, count=count)
                self.assertEqual(result, {'verified': False})
                self.assertEqual(writes, [])

    def test_snapshot_accepts_counted_customer_without_writes(self):
        result, writes, _admin, _roles = self.run_script(snapshot=True, support=False, count=1)
        self.assertEqual(result, {'verified': True, 'uid': 2})
        self.assertEqual(writes, [])

    def test_apply_pins_the_routed_host_as_the_frozen_public_origin(self):
        result, writes, _admin, _roles = self.run_script()
        self.assertEqual(result, {'verified': True, 'uid': 2})
        self.assertIn(('origin', self.HOST), writes)
        self.assertLess(writes.index(('origin', self.HOST)), writes.index(('commit',)))
        # A running shared server rereads the pinned origin after the commit.
        self.assertLess(writes.index(('commit',)), writes.index(('signal',)))

    def test_apply_binds_the_database_to_its_control_tenant_once_and_before_the_commit(self):
        result, writes, _admin, _roles = self.run_script()
        self.assertEqual(result, {'verified': True, 'uid': 2})
        marker = ('param', odoo_effect.TENANT_MARKER_PARAMETER, self.CONTROL_TENANT)
        self.assertEqual(writes.count(marker), 1)
        self.assertLess(writes.index(marker), writes.index(('commit',)))

    def test_snapshot_needs_the_marker_of_the_expected_control_tenant(self):
        for marker in (None, '', '00000000-0000-4000-8000-000000000000'):
            with self.subTest(marker=marker):
                result, writes, _admin, _roles = self.run_script(snapshot=True, support=False, count=1, marker=marker)
                self.assertEqual(result, {'verified': False})
                self.assertEqual(writes, [])
        result, _writes, _admin, _roles = self.run_script(snapshot=True, support=False, count=1)
        self.assertEqual(result, {'verified': True, 'uid': 2})

    def test_a_provision_request_needs_a_control_tenant_id(self):
        for value in (None, '', 'not-a-uuid', 7, '3F2B8C1E-5D4A-4E6F-9A7B-0C1D2E3F4A5B'):
            with self.subTest(value=value):
                runner = object.__new__(odoo_effect.Runner)
                request = {'controlTenantId': value, 'job': {'operation': 'provision', 'binding': {'database': 'liwan_scratch_' + 'a' * 32,
                           'filestore': 'liwan_scratch_' + 'a' * 32}, 'policy': {'modules': ['liwan_core']}}, 'host': 'a.example.test',
                           'config': {'schemaVersion': 1, 'projectName': 'liwan-shared-marker', 'composeFile': '/synthetic/c.yml',
                                      'envFile': '/synthetic/e.env', 'stateDir': '/synthetic/s', 'domainSuffix': 'example.test'}}
                with unittest.mock.patch.object(odoo_effect, 'no_symlink', side_effect=Path), \
                        self.assertRaisesRegex(odoo_effect.EffectError, '^input_invalid$'):
                    odoo_effect.Runner.__init__(runner, request)

    def test_snapshot_refuses_a_public_origin_that_is_not_the_routed_host(self):
        for origin in ('https://' + self.HOST + '.other.test', 'http://' + self.HOST, 'https://liwan_scratch_' + 'a' * 32):
            with self.subTest(origin=origin):
                result, writes, _admin, _roles = self.run_script(snapshot=True, support=False, count=1, origin=origin)
                self.assertEqual(result, {'verified': False})
                self.assertEqual(writes, [])

    def test_a_provision_request_needs_a_host_of_this_runtime(self):
        for host in (None, '', 'Tenant.example.test', 'tenant', 'tenant.example.test/x', 'https://tenant.example.test',
                     'tenant.other.test', 'example.test', 'tenant.example.test.evil'):
            with self.subTest(host=host), self.assertRaises(odoo_effect.EffectError):
                odoo_effect.validate_host(host, 'example.test')
        self.assertEqual(odoo_effect.validate_host(self.HOST, 'example.test'), self.HOST)

    def test_apply_refuses_a_tenant_born_over_its_users_limit(self):
        result, writes, _admin, _roles = self.run_script(limit=0)
        self.assertEqual(result, {'verified': False})
        self.assertNotIn(('commit',), writes)
        result, _writes, _admin, _roles = self.run_script(limit=1)
        self.assertEqual(result, {'verified': True, 'uid': 2})

class DiagnosticsAndCatalogTests(unittest.TestCase):
    SYNTHETIC_DIAGNOSTIC = (
        'password=synthetic-password; script=synthetic-script; '
        'stdout=synthetic-stdout; stderr=synthetic-stderr; '
        'Traceback: synthetic-traceback; path=/synthetic/private'
    )

    def assert_preflight_failure(self, error, expected_stdout, users_limit=None):
        """Exercise real main/observe/preflight, with no runtime or file access."""
        config = {'schemaVersion': 1, 'projectName': 'liwan-shared-diagnostic',
                  'composeFile': '/synthetic/compose.yml', 'envFile': '/synthetic/runtime.env',
                  'stateDir': '/synthetic/state', 'domainSuffix': 'example.test'}
        database = 'liwan_scratch_' + 'a' * 32
        digest = 'b' * 64
        request = {'action': 'observe', 'config': config, 'host': 'tenant.example.test',
                   'controlTenantId': '3f2b8c1e-5d4a-4e6f-9a7b-0c1d2e3f4a5b', 'job': {'operation': 'provision',
                           'binding': {'database': database, 'filestore': database},
                           'policy': {'schema_version': 1, 'channel': 'control_plane',
                                      'modules': ['liwan_core', 'liwan_platform', 'liwan_api'],
                                      'features': {'users.limit': users_limit, 'storage.limit_mb': None,
                                                   'branches.extra_limit': 0}},
                           'catalog': {'sourceSha256': digest}}}
        base = ['docker', 'compose', '--project-name', config['projectName'],
                '--env-file', config['envFile'], '--file', config['composeFile']]
        container = 'c' * 64
        commands = [base + ['config', '--format', 'json'], base + ['ps', '-q', 'db'],
                    ['docker', 'inspect', container]]
        replies = [json.dumps({'name': config['projectName'], 'services': {'db': {}, 'odoo': {}}}),
                   container + '\n',
                   json.dumps([{'Config': {'Labels': {
                       'com.docker.compose.project': config['projectName'],
                       'com.docker.compose.service': 'db'}}}])]
        events = []

        def command(_runner, args, *, stdin='', timeout=90):
            index = len(events)
            events.append(('command', args))
            self.assertLess(index, len(commands), 'unexpected post-refusal command')
            self.assertEqual(args, commands[index])
            self.assertEqual((stdin, timeout), ('', 90))
            return replies[index]

        def source(sha):
            events.append(('catalog', sha))
            raise error

        def path_validation(path):
            self.assertIn(path, [config[key] for key in ('composeFile', 'envFile', 'stateDir')])
            return Path(path)

        def path_exists(path):
            self.assertEqual(path, Path(config['stateDir']) / 'runtime-gate')
            return False

        out, err = io.StringIO(), io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            stack.enter_context(unittest.mock.patch.object(odoo_effect.sys, 'stdin', io.StringIO(json.dumps(request) + '\n')))
            stack.enter_context(unittest.mock.patch.object(odoo_effect.signal, 'signal'))
            paths = stack.enter_context(unittest.mock.patch.object(odoo_effect, 'no_symlink', side_effect=path_validation))
            exists = stack.enter_context(unittest.mock.patch.object(Path, 'exists', autospec=True, side_effect=path_exists))
            stack.enter_context(unittest.mock.patch.object(odoo_effect.Runner, 'command', autospec=True, side_effect=command))
            resolver = stack.enter_context(unittest.mock.patch.object(odoo_effect, 'resolve_catalog_path', side_effect=source))
            # main catches AssertionError too: verify every guard's call count
            # outside the error boundary, not just its fail-fast side effect.
            guards = []
            for target, names in (
                (odoo_effect.subprocess, ('Popen', 'run')),
                (Path, ('read_text', 'read_bytes')),
                (odoo_effect.Runner, ('exists', 'filestore_exists', 'shell', 'apply_owned', 'apply',
                                      'assert_no_effect_containers')),
                (odoo_effect.RuntimeGate, ('acquire', 'complete')),
                (odoo_effect, ('parse_create_policy', 'reserve', 'permit')),
            ):
                for name in names:
                    guard = stack.enter_context(unittest.mock.patch.object(
                        target, name, side_effect=AssertionError('unexpected downstream/physical access: ' + name)))
                    guards.append(guard)
            result = odoo_effect.main()

        catalog = [] if users_limit is not None else [('catalog', digest)]
        self.assertEqual(events, [('command', args) for args in commands] + catalog)
        if users_limit is None:
            resolver.assert_called_once_with(digest)
        else:
            resolver.assert_not_called()
        self.assertEqual(paths.call_args_list, [unittest.mock.call(config[key])
                                              for key in ('composeFile', 'envFile', 'stateDir')])
        exists.assert_called_once_with(Path(config['stateDir']) / 'runtime-gate')
        for guard in guards:
            guard.assert_not_called()
        self.assertEqual(result, 1)
        self.assertEqual(out.getvalue(), expected_stdout)
        self.assertEqual(err.getvalue(), '')

    def catalog_error(self, code):
        error = odoo_effect.CatalogSourceError(code)
        # Keep the existing typed code while making exception text sensitive.
        error.args = (self.SYNTHETIC_DIAGNOSTIC,)
        return error

    def test_main_reports_missing_pinned_catalog_through_real_preflight(self):
        self.assert_preflight_failure(self.catalog_error('catalog_source_unavailable'),
                                      '{"error_code":"catalog_source_unavailable"}\n')

    def test_main_reports_ambiguous_pinned_catalog_through_real_preflight(self):
        self.assert_preflight_failure(self.catalog_error('catalog_source_ambiguous'),
                                      '{"error_code":"catalog_source_ambiguous"}\n')

    def test_preflight_refuses_a_users_limit_without_room_for_the_admin(self):
        # Refused before catalog resolution, reserve and install: no half-provisioned tenant.
        for limit in (0, -1, 1.5, True, '1'):
            with self.subTest(limit=limit):
                self.assert_preflight_failure(None, '{"error_code":"shared_effect_unverified"}\n', users_limit=limit)

    def test_main_keeps_untyped_unknown_and_near_match_errors_opaque(self):
        errors = [odoo_effect.EffectError(self.SYNTHETIC_DIAGNOSTIC),
                  RuntimeError(self.SYNTHETIC_DIAGNOSTIC),
                  self.catalog_error('unknown_catalog_code')]
        for code in ('catalog_source_unavailable', 'catalog_source_ambiguous'):
            for near_match in ('prefix_' + code, code + '_suffix', ' ' + code, code + ' '):
                errors.append(self.catalog_error(near_match))
        for code in sorted(odoo_effect.REPORTABLE_CODES):
            errors.extend((ValueError(code), odoo_effect.EffectError(code),
                           RuntimeError(self.SYNTHETIC_DIAGNOSTIC + '; ' + code)))
        for index, error in enumerate(errors):
            with self.subTest(index=index, error_type=type(error).__name__, code=getattr(error, 'code', None)):
                self.assert_preflight_failure(error, '{"error_code":"shared_effect_unverified"}\n')

    def test_classify_error_allowlists_non_secret_codes_only(self):
        from tools.liwan_cli.managed_verify import VerificationError
        from tools.shared_saas_lifecycle.catalog_source import CatalogSourceError
        for code in ('policy_script_failed', 'target_mismatch', 'policy_already_initialized',
                     'features_mismatch', 'modules_mismatch', 'snapshot_invalid'):
            self.assertEqual(odoo_effect.classify_error(VerificationError(code)), code)
        self.assertEqual(odoo_effect.classify_error(CatalogSourceError('catalog_source_ambiguous')),
                         'catalog_source_ambiguous')
        # Managed-policy refusal codes are stable safe identifiers and propagate.
        from tools.liwan_cli.managed_policy import POLICY_ERROR_CODES, PolicyError
        for code in POLICY_ERROR_CODES:
            self.assertEqual(odoo_effect.classify_error(PolicyError(code)), code)
        self.assertEqual(odoo_effect.classify_error(PolicyError('not_an_allowlisted_code')),
                         'shared_effect_unverified')
        for error in (Exception('secret stderr text'), odoo_effect.EffectError('runtime_path_invalid'),
                      ValueError('target_mismatch')):
            self.assertEqual(odoo_effect.classify_error(error), 'shared_effect_unverified')

    def test_main_emits_only_the_classified_code_never_exception_text(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), unittest.mock.patch(
                'sys.stdin', io.StringIO('{not json secret-token')):
            self.assertEqual(odoo_effect.main(), 1)
        self.assertEqual(json.loads(out.getvalue()), {'error_code': 'shared_effect_unverified'})
        self.assertNotIn('secret-token', out.getvalue())

    def test_policy_payload_is_checked_against_sha_pinned_catalog_bytes(self):
        import hashlib
        from tools.liwan_cli.managed_policy import PolicyError, _catalog_compositions, parse_create_policy
        from tools.shared_saas_lifecycle.catalog_source import resolve_catalog_path
        root = Path(__file__).resolve().parents[2]
        raw = (root / 'deploy/catalog/solutions/platform_v5.json').read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        catalog = json.loads(raw)
        modules, features = _catalog_compositions(catalog)[0]
        policy = {'schema_version': 1, 'channel': 'control_plane', 'modules': modules,
                  'features': features}
        path = resolve_catalog_path(digest, root)
        self.assertEqual(path.name, 'platform_v5.json')
        parse_create_policy(json.dumps(policy).encode(), catalog_path=path,
                            catalog_sha256='sha256:' + digest, commercial_mode='saas')
        # The two-limit payload is no longer a complete release policy.
        del policy['features']['branches.extra_limit']
        with self.assertRaises(PolicyError):
            parse_create_policy(json.dumps(policy).encode(), catalog_path=path,
                                catalog_sha256='sha256:' + digest, commercial_mode='saas')

class RuntimeWriterCodeTests(unittest.TestCase):
    PROJECT = 'liwan-shared-test'

    def test_codes_cross_the_boundary_by_name(self):
        for code in ('runtime_writer_present', 'runtime_writer_after_effect', 'artifact_limit', 'archive_limit'):
            self.assertEqual(odoo_effect.classify_error(odoo_effect.EffectError(code)), code)
        self.assertEqual(odoo_effect.classify_error(odoo_effect.EffectError('anything_else')), 'shared_effect_unverified')

    def test_writer_found_after_effects_uses_the_after_effect_code_and_keeps_the_gate(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = object.__new__(odoo_effect.Runner)
            runner.root = Path(raw).resolve()
            runner.config = {'projectName': self.PROJECT}
            runner.request = {'attemptId': 'one', 'fence': 1, 'payloadDigest': 'a' * 64}
            seen = []
            def command(args, **_):
                seen.append(1)
                return '' if len(seen) == 1 else self.PROJECT + '-effect-12345678-install'
            runner.command = command
            runner.apply = lambda: None
            with unittest.mock.patch.object(odoo_effect, 'permit', lambda stage: None), self.assertRaises(odoo_effect.EffectError) as caught:
                runner.apply_owned()
            self.assertEqual(str(caught.exception), 'runtime_writer_after_effect')
            self.assertTrue((runner.root / 'runtime-gate').exists())


class RuntimeWriterCheckOrderTests(unittest.TestCase):
    """The writer check runs before the gate exists, so a busy project never wedges the lane."""
    PROJECT = 'liwan-shared-test'

    def runner(self, root, containers, calls):
        runner = object.__new__(odoo_effect.Runner)
        runner.root = Path(root).resolve()
        runner.config = {'projectName': self.PROJECT}
        runner.request = {'attemptId': 'one', 'fence': 1, 'payloadDigest': 'a' * 64}
        runner.command = lambda args, **_: '\n'.join(containers)
        runner.apply = lambda: calls.append('effect')
        return runner

    def test_a_release_that_is_building_the_tenant_template_is_a_writer_at_both_checks(self):
        name = self.PROJECT + tenant_template.BUILD_CONTAINER_SUFFIX
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, [name], [])
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_writer_present$'):
                runner.assert_no_effect_containers()
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_writer_after_effect$'):
                runner.assert_no_effect_containers(ignore_observe=True, code='runtime_writer_after_effect')
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_writer_present$'):
                runner.assert_no_effect_containers(ignore_attempt='12345678-aaaa')
            runner.command = lambda args, **_: self.PROJECT + '-odoo-1\n' + self.PROJECT + '-template-builder-1'
            runner.assert_no_effect_containers()

    def test_writer_found_before_acquire_leaves_no_gate_and_runs_no_effect(self):
        for name in (self.PROJECT + '-effect-12345678-observe-abcd1234', self.PROJECT + '-effect-12345678-install'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as raw:
                calls = []
                runner = self.runner(raw, [name], calls)
                stages = []
                with unittest.mock.patch.object(odoo_effect, 'permit', stages.append), self.assertRaises(odoo_effect.EffectError) as caught:
                    runner.apply_owned()
                self.assertEqual(str(caught.exception), 'runtime_writer_present')
                self.assertEqual(calls, [])
                self.assertEqual(stages, ['runtime'])
                self.assertFalse((runner.root / 'runtime-gate').exists())
                # A retry after the container ended acquires normally.
                runner.command = lambda args, **_: ''
                with unittest.mock.patch.object(odoo_effect, 'permit', lambda stage: None):
                    runner.apply_owned()
                self.assertEqual(calls, ['effect'])
                self.assertFalse((runner.root / 'runtime-gate').exists())

    def test_release_check_ignores_a_lingering_observation_but_not_a_writer(self):
        observe = self.PROJECT + '-effect-ffffffff-observe-abcd1234'
        for containers, ok in (([observe], True), ([observe, self.PROJECT + '-effect-ffffffff-apply'], False)):
            with self.subTest(containers=containers), tempfile.TemporaryDirectory() as raw:
                calls = []
                runner = self.runner(raw, [], calls)
                # Containers appear only once the effect has run.
                runner.apply = lambda: (calls.append('effect'), setattr(runner, 'command', lambda args, **_: '\n'.join(containers)))
                with unittest.mock.patch.object(odoo_effect, 'permit', lambda stage: None):
                    if ok:
                        runner.apply_owned()
                        self.assertFalse((runner.root / 'runtime-gate').exists())
                    else:
                        with self.assertRaises(odoo_effect.EffectError):
                            runner.apply_owned()
                        self.assertTrue((runner.root / 'runtime-gate').exists())


IMAGE_ID = 'sha256:' + 'e' * 64
IDENTITY = tenant_template.IDENTITY_MARKER + '{"regenerated": true}\n'
BUILT = tenant_template.BUILD_MARKER + '{"installed": true, "unlisted_tokens": [], "unlisted_parameters": []}\n'


def command_kind(args):
    if 'psql' in args:
        return 'query' if '-At' in args else 'psql'
    if '/opt/venv/bin/python' in args:
        return 'filestore'
    if 'ai' in args:
        return 'ai'
    if '-i' in args:
        return 'install'
    if 'shell' in args:
        return 'shell'
    return 'image' if args[:3] == ['docker', 'image', 'inspect'] else 'config'


class TenantCloneOrderTests(unittest.TestCase):
    """A tenant database is a copy of the sealed template, closed to PUBLIC as it is created; a failure stops the job."""
    PROJECT = 'liwan-shared-test'
    DATABASE = 'liwan_scratch_' + 'a' * 32

    def runner(self, root, fail_on=None, ai_enabled=False, template_exists=True, shell_output=IDENTITY, built=BUILT):
        runner = object.__new__(odoo_effect.Runner)
        runner.root = Path(root).resolve()
        (runner.root / 'classifications').mkdir()
        runner.config = {'projectName': self.PROJECT}
        runner.database = self.DATABASE
        runner.base = ['docker', 'compose']
        runner.request = {'attemptId': 'a' * 36, 'fence': 1, 'payloadDigest': 'b' * 64,
                          'admin': {'login': 'admin@example.test'},
                          'job': {'requestId': 'r', 'policy': {'modules': ['liwan_core']}}}
        runner.reservation = runner.root / 'reservation.json'
        runner.credential = runner.root / 'credential.json'
        runner.classification = runner.root / 'classification.json'
        runner.preflight = lambda: ai_enabled
        runner.exists = lambda: False
        runner.filestore_exists = lambda: False
        runner.current_container = None
        self.commands = []
        self.containers = []
        self.classification_files = []
        self.template = tenant_template.template_name(IMAGE_ID, runner.template_modules())

        def command(args, *, stdin='', timeout=90):
            self.commands.append((args, stdin))
            self.containers.append(runner.current_container)
            if fail_on and fail_on(args):
                raise odoo_effect.EffectError('runtime_command_failed')
            kind = command_kind(args)
            if kind == 'install':
                self.classification_files.append(sorted(path.name for path in (runner.root / 'classifications').iterdir()))
            return {'config': json.dumps({'services': {'odoo': {'image': 'liwan-odoo:tag'}}}), 'image': IMAGE_ID + '\n',
                    'query': '1\n' if template_exists else '0\n',
                    'shell': built if '-d' in args and args[args.index('-d') + 1].endswith('_build') else shell_output}.get(kind, '')
        runner.command = command
        return runner

    def apply(self, runner):
        def reserve(path, _payload):
            Path(path).write_text('{}')
        self.permits = []
        with unittest.mock.patch.object(odoo_effect, 'reserve', reserve), \
                unittest.mock.patch.object(odoo_effect, 'permit', self.permits.append), \
                unittest.mock.patch.object(odoo_effect, 'build_policy_script', lambda *args: 'POLICY\n'):
            runner.apply()

    def kinds(self):
        return [command_kind(args) for args, _ in self.commands]

    def psql_calls(self):
        return [(args[args.index('-d') + 1], stdin) for args, stdin in self.commands if command_kind(args) == 'psql']

    def test_the_database_is_copied_from_the_sealed_template_and_closed_in_the_same_script(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, fail_on=lambda args: 'shell' in args)
            with self.assertRaises(odoo_effect.EffectError):
                self.apply(runner)
        # No install: the template exists. The last psql is the AI schema script, the shell is the policy step.
        self.assertEqual(self.kinds(), ['config', 'image', 'query', 'psql', 'filestore', 'psql', 'shell'])
        (clone_db, clone_sql), _ = self.psql_calls()
        self.assertEqual(clone_db, 'postgres')
        create = f'CREATE DATABASE "{self.DATABASE}" TEMPLATE "{self.template}" STRATEGY FILE_COPY'
        revoke = clone_sql.index('REVOKE CONNECT ON DATABASE "' + self.DATABASE + '" FROM PUBLIC')
        grant = clone_sql.index('GRANT CONNECT ON DATABASE "' + self.DATABASE + '" TO "odoo"')
        self.assertEqual(clone_sql.count(create), 1)
        self.assertLess(clone_sql.index(create), revoke)
        self.assertLess(revoke, grant)
        self.assertLess(grant, clone_sql.index('public_connect_not_revoked'))
        exists_args = self.commands[2][0]
        self.assertIn(f"datname = '{self.template}' AND NOT datallowconn", exists_args[-1])
        filestore_script = self.commands[4][0][-1]
        self.assertIn(repr(self.template), filestore_script)
        self.assertIn(repr(self.DATABASE), filestore_script)
        self.assertIn('shutil.copytree(source, target)', filestore_script)
        for args, _ in self.commands:
            if 'psql' in args:
                # Every admin statement of a clone runs in `postgres`: no admin session opens inside the tenant database.
                self.assertIn('ON_ERROR_STOP=1', args)
                self.assertEqual(args[args.index('-U') + 1], 'postgres')
                self.assertEqual(args[args.index('-d') + 1], 'postgres')

    def test_a_failed_copy_fails_the_job_before_any_tenant_step(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, fail_on=lambda args: command_kind(args) == 'psql')
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_command_failed$'):
                self.apply(runner)
        self.assertEqual(self.kinds(), ['config', 'image', 'query', 'psql'])
        self.assertNotIn('policy', self.permits)

    def test_a_missing_template_is_built_sealed_and_then_copied(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, fail_on=lambda args: 'shell' in args and '-d' in args and args[args.index('-d') + 1] == self.DATABASE,
                                 template_exists=False)
            modules = runner.template_modules()
            with self.assertRaises(odoo_effect.EffectError):
                self.apply(runner)
        build = self.template + '_build'
        self.assertEqual(self.kinds(), ['config', 'image', 'query', 'psql', 'filestore', 'psql', 'psql', 'install', 'shell',
                                        'filestore', 'psql', 'psql', 'filestore', 'psql', 'shell'])
        (drop_db, drop_sql), (create_db, create_sql), (bootstrap_db, bootstrap_sql), (seal_db, seal_sql), (clone_db, clone_sql), _ = self.psql_calls()
        self.assertEqual((drop_db, create_db, seal_db, clone_db), ('postgres',) * 4)
        self.assertEqual(drop_sql, f'DROP DATABASE IF EXISTS "{build}" WITH (FORCE);\n')
        self.assertIn(f'CREATE DATABASE "{build}" ENCODING \'unicode\' LC_COLLATE \'C\' TEMPLATE template0', create_sql)
        self.assertIn(f'REVOKE CONNECT ON DATABASE "{build}" FROM PUBLIC', create_sql)
        # The one admin session outside `postgres`: the fixed bootstrap in the still empty build database.
        self.assertEqual(bootstrap_db, build)
        self.assertTrue(bootstrap_sql.startswith('SET search_path = pg_catalog;'))
        install = next(args for args, _ in self.commands if '-i' in args)
        self.assertEqual(install[install.index('-i') + 1], ','.join(modules))
        self.assertEqual(install[install.index('-d') + 1], build)
        self.assertEqual(install[install.index('--name') + 1], self.PROJECT + '-effect-aaaaaaaa-install')
        self.assertIn(f'LIWAN_COMMERCIAL_CONFIG=/run/liwan-runtime/classifications/{build}.json', install)
        self.assertIn('--without-demo=all', install)
        self.assertEqual(self.classification_files, [[build + '.json']])
        # The seal closes the build for good before it takes the final name; the copy comes only after it.
        allow = seal_sql.index(f'ALTER DATABASE "{build}" ALLOW_CONNECTIONS false')
        revoke = seal_sql.index(f'REVOKE CONNECT ON DATABASE "{build}" FROM "odoo"')
        rename = seal_sql.index(f'ALTER DATABASE "{build}" RENAME TO "{self.template}"')
        self.assertLess(allow, seal_sql.index('pg_terminate_backend'))
        self.assertLess(revoke, rename)
        self.assertIn(f'TEMPLATE "{self.template}"', clone_sql)
        # `cancel` kills the install container by name while it runs, and nothing else is named after it ends.
        kinds = self.kinds()
        self.assertEqual(self.containers[kinds.index('install')], self.PROJECT + '-effect-aaaaaaaa-install')
        self.assertIsNone(self.containers[len(kinds) - 1 - kinds[::-1].index('psql')])

    def test_a_build_whose_modules_do_not_read_installed_is_never_sealed_or_copied(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, template_exists=False, built=BUILT.replace('"installed": true', '"installed": false'))
            with self.assertRaisesRegex(tenant_template.TemplateError, '^template_modules_not_installed$'):
                self.apply(runner)
            self.assertEqual(list((Path(raw).resolve() / 'classifications').iterdir()), [])
        self.assertFalse(any('RENAME TO' in stdin or 'TEMPLATE "liwan_template_' in stdin for _, stdin in self.commands))
        self.assertEqual(odoo_effect.classify_error(tenant_template.TemplateError('template_modules_not_installed')), 'shared_effect_unverified')

    def test_a_build_that_holds_an_unlisted_random_value_is_never_sealed_or_copied(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, template_exists=False, built=BUILT.replace('"unlisted_tokens": []', '"unlisted_tokens": ["x.model.token"]'))
            with self.assertRaisesRegex(tenant_template.TemplateError, '^template_identity_unlisted$'):
                self.apply(runner)
        self.assertFalse(any('RENAME TO' in stdin or 'TEMPLATE "liwan_template_' in stdin for _, stdin in self.commands))

    def test_a_failed_install_removes_its_container_by_name(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, fail_on=lambda args: '-i' in args, template_exists=False)
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_command_failed$'):
                self.apply(runner)
        container = self.PROJECT + '-effect-aaaaaaaa-install'
        # The container goes first; only then is the build database dropped (psql) and its filestore removed.
        kill = self.commands.index((['docker', 'kill', container], ''))
        self.assertEqual([args for args, _ in self.commands[kill:kill + 2]], [['docker', 'kill', container], ['docker', 'rm', '--force', container]])
        self.assertEqual([command_kind(args) for args, _ in self.commands[kill + 2:]], ['psql', 'filestore'])
        self.assertIn('DROP DATABASE IF EXISTS "' + self.template + '_build"', self.commands[kill + 2][1])

    def test_the_tenant_classification_is_the_one_the_template_was_installed_with(self):
        written = {}
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, fail_on=lambda args: True)
            with unittest.mock.patch.object(odoo_effect, 'reserve', lambda path, payload: written.update({Path(path).name: payload}) or Path(path).write_text('{}')), \
                    unittest.mock.patch.object(odoo_effect, 'permit', lambda stage: None):
                with self.assertRaises(odoo_effect.EffectError):
                    runner.apply()
        self.assertEqual(written['classification.json'], tenant_template.classification(self.DATABASE))
        self.assertEqual({key: value for key, value in written['classification.json'].items() if key != 'database'},
                         {key: value for key, value in tenant_template.classification('other').items() if key != 'database'})

    def test_a_failed_install_leaves_no_template_and_no_tenant_database(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, fail_on=lambda args: '-i' in args, template_exists=False)
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_command_failed$'):
                self.apply(runner)
            self.assertEqual(list((Path(raw).resolve() / 'classifications').iterdir()), [])
        kinds = self.kinds()
        # After the failed install: kill and rm of the container (both classed 'config'), then the build database is dropped; nothing is cloned.
        self.assertEqual(kinds[kinds.index('install') + 1:], ['config', 'config', 'psql', 'filestore'])
        self.assertIn('DROP DATABASE IF EXISTS "' + self.template + '_build"', self.commands[-2][1])
        self.assertIsNone(runner.current_container)

    def test_the_copy_gets_its_own_identity_in_the_shell_that_applies_the_policy(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, shell_output='')
            with self.assertRaisesRegex(tenant_template.TemplateError, '^tenant_identity_unverified$'):
                self.apply(runner)
        script = next(stdin for args, stdin in self.commands if 'shell' in args)
        self.assertEqual(script, tenant_template.identity_script() + 'POLICY\n')
        self.assertEqual([kind for kind in self.kinds() if kind == 'shell'], ['shell'])  # nothing ran after the refusal
        self.assertNotIn('password', self.permits)
        self.assertNotIn('complete', self.permits)

    def test_ai_state_is_prepared_on_the_copy_before_any_tenant_step(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, fail_on=lambda args: 'shell' in args, ai_enabled=True)
            with self.assertRaises(odoo_effect.EffectError):
                self.apply(runner)
        self.assertEqual(self.kinds(), ['config', 'image', 'query', 'psql', 'filestore', 'psql', 'ai', 'ai', 'shell'])
        schema_args, schema_sql = [(args, stdin) for args, stdin in self.commands if command_kind(args) == 'psql'][1]
        self.assertEqual(schema_sql, odoo_effect.AI_TENANT_SCHEMA.read_text())
        self.assertEqual(schema_args[schema_args.index('-d') + 1], 'postgres')
        self.assertIn('tenant_db=' + self.DATABASE, schema_args)
        control_args, tenant_args = self.commands[6][0], self.commands[7][0]
        self.assertEqual(control_args[-1], '--initialize-control')
        self.assertEqual(tenant_args[-2:], ['--initialize-tenant', self.DATABASE])
        self.assertIn('--no-deps', control_args)
        self.assertIn('--no-deps', tenant_args)

    def test_a_failed_control_initialization_stops_before_any_tenant_state(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, fail_on=lambda args: '--initialize-control' in args, ai_enabled=True)
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_command_failed$'):
                self.apply(runner)
        self.assertEqual(self.kinds()[-1], 'ai')
        self.assertFalse(any('--initialize-tenant' in args for args, _ in self.commands))

    def test_a_preflight_that_reports_no_ai_decision_fails_loudly(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, ai_enabled=None)
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_invalid$'):
                self.apply(runner)
        self.assertEqual(self.commands, [])

    def test_a_deployment_without_the_ai_profile_runs_only_the_schema_script(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, fail_on=lambda args: 'shell' in args)
            with self.assertRaises(odoo_effect.EffectError):
                self.apply(runner)
        self.assertNotIn('ai', self.kinds())

    def test_a_failed_ai_schema_script_fails_the_job_before_the_policy_and_complete(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, fail_on=lambda args: 'tenant_db=' + self.DATABASE in args, ai_enabled=True)
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_command_failed$'):
                self.apply(runner)
        self.assertNotIn('shell', self.kinds())
        self.assertNotIn('complete', self.permits)

    def test_a_failed_ai_initialization_fails_the_job_before_the_policy_and_complete(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = self.runner(raw, fail_on=lambda args: 'ai' in args, ai_enabled=True)
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_command_failed$'):
                self.apply(runner)
        self.assertNotIn('shell', self.kinds())
        self.assertNotIn('complete', self.permits)


class CancelRemovesContainerTests(unittest.TestCase):
    """A timeout kills the one-off container, then removes it: `--rm` never removes one that was only created."""

    def runner(self, container):
        runner = object.__new__(odoo_effect.Runner)
        runner.base = ['docker', 'compose']
        runner.current_container = container
        runner.child = None
        return runner

    def timeout(self, runner, docker):
        sleeper = subprocess.Popen(['sleep', '30'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(sleeper.kill)
        self.addCleanup(sleeper.wait)
        with unittest.mock.patch.object(odoo_effect.subprocess, 'Popen', return_value=sleeper), \
                unittest.mock.patch.object(odoo_effect.subprocess, 'run', side_effect=docker) as run:
            with self.assertRaisesRegex(odoo_effect.EffectError, '^runtime_timeout$'):
                runner.command(['docker', 'compose', 'run'], timeout=0.05)
        return [call.args[0] for call in run.call_args_list]

    def test_a_timeout_kills_then_removes_the_container_that_never_started(self):
        name = 'liwan-effect-aaaaaaaa-install'
        issued = self.timeout(self.runner(name), lambda *args, **kwargs: None)
        self.assertEqual(issued, [['docker', 'kill', name], ['docker', 'rm', '--force', name]])

    def test_a_timeout_without_a_container_emits_no_docker_command(self):
        self.assertEqual(self.timeout(self.runner(None), lambda *args, **kwargs: None), [])

    def test_a_failing_removal_leaves_the_reported_error_unchanged(self):
        def docker(args, **kwargs):
            if args[1] == 'kill':
                raise subprocess.TimeoutExpired(args, 15)
            raise OSError('docker missing')
        issued = self.timeout(self.runner('liwan-effect-bbbbbbbb-install'), docker)
        self.assertEqual([args[1] for args in issued], ['kill', 'rm'])


class AdminIdentityResultTests(unittest.TestCase):
    """What the control plane needs from a finished provision: the administrator the trial belongs to."""
    DATABASE = 'liwan_scratch_' + 'c' * 32
    CONTROL_TENANT = '3f2b8c1e-5d4a-4e6f-9a7b-0c1d2e3f4a5b'

    def test_apply_reports_the_administrator_it_verified(self):
        with tempfile.TemporaryDirectory() as raw:
            runner = object.__new__(odoo_effect.Runner)
            runner.root = Path(raw).resolve()
            runner.config = {'projectName': 'liwan-shared-test'}
            runner.base = ['docker', 'compose']
            runner.database = self.DATABASE
            runner.current_container = None
            runner.request = {'attemptId': 'a' * 32, 'fence': 1, 'payloadDigest': 'b' * 64,
                              'admin': {'name': 'Customer administrator', 'login': 'owner@example.test',
                                        'mobile': '+966555000111'},
                              'companyName': 'Company', 'host': 'tenant.example.test',
                              'controlTenantId': self.CONTROL_TENANT,
                              'job': {'requestId': 'r', 'policy': {'modules': ['liwan_core']}}}
            runner.reservation = runner.root / 'reservation.json'
            runner.credential = runner.root / 'credential.json'
            runner.classification = runner.root / 'classification.json'
            runner.preflight = lambda: False
            runner.exists = lambda: False
            runner.filestore_exists = lambda: False
            runner.clone_template = lambda: None
            runner.prepare_ai_state = lambda _enabled: None
            runner.command = lambda args, **_: ''
            # The admin step is the only one whose readback names the user; the policy step proves the copy's own identity.
            runner.shell = lambda _script, stage, mutate=False: ('LIWAN_SHARED_ADMIN:{"verified":true,"uid":2}' if stage == 'admin'
                                                                 else IDENTITY if stage == 'policy' else '{}')
            emitted = []

            def reserve(path, _payload):
                Path(path).write_text('{}')
            with unittest.mock.patch.object(odoo_effect, 'reserve', reserve), \
                    unittest.mock.patch.object(odoo_effect, 'permit', lambda stage: None), \
                    unittest.mock.patch.object(odoo_effect, 'build_policy_script', lambda *args: 'policy'), \
                    unittest.mock.patch.object(odoo_effect, 'build_credentials_script', lambda *args: 'credentials'), \
                    unittest.mock.patch.object(odoo_effect, 'parse_snapshot', lambda *args, **kwargs: None), \
                    unittest.mock.patch.object(odoo_effect, 'parse_credentials', lambda *args, **kwargs: None), \
                    unittest.mock.patch.object(odoo_effect, 'emit', emitted.append):
                runner.apply()
        self.assertEqual(emitted[-1], {'result': {'applied': True, 'admin_user_id': 2}})
        self.assertEqual([event for event in emitted if 'error_code' in event], [])


@unittest.skipUnless(POSTGRES_AVAILABLE, 'initdb, pg_ctl and psql are required for the real PostgreSQL tests')
class RealTemplateTests(unittest.TestCase):
    """The template against a real server: built, sealed and copied; admin statements stay in `postgres` or in the fixed bootstrap."""
    DATABASE = 'liwan_scratch_' + 'b' * 32
    MODULES = ['liwan_api', 'liwan_core']
    TEMPLATE = tenant_template.template_name(IMAGE_ID, MODULES)

    @classmethod
    def setUpClass(cls):
        cls.cluster = PostgresCluster()
        cls.available = 'pg_trgm' in cls.cluster.sql('postgres', 'SELECT name FROM pg_available_extensions').split()

    @classmethod
    def tearDownClass(cls):
        cls.cluster.stop()

    def setUp(self):
        if not self.available:
            self.skipTest('the pg_trgm extension is not installed on this PostgreSQL')
        self.root = Path(tempfile.mkdtemp(prefix='liwan-template-real-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.filestore = self.root / 'filestore'
        self.filestore.mkdir()
        (self.root / 'classifications').mkdir()
        patcher = unittest.mock.patch.object(tenant_template, 'FILESTORE_ROOT', str(self.filestore))
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in (self.DATABASE, self.TEMPLATE, self.TEMPLATE + '_build'):
            self.addCleanup(self.cluster.sql, 'postgres', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        self.databases = []
        self.installed = True
        self.templates = tenant_template.TenantTemplates(['docker', 'compose'], self.run_command)

    def run_command(self, args, *, stdin='', timeout=90):
        """psql goes to the real server; the Odoo container is played by the application role and a local Python."""
        kind = command_kind(args)
        if kind in ('psql', 'query'):
            arguments = args[args.index('psql') + 1:]
            self.databases.append(arguments[arguments.index('-d') + 1])
            done = subprocess.run([POSTGRES['psql'], '-h', str(self.cluster.socket), '-p', self.cluster.port, '-X', *arguments],
                                  input=stdin.encode(), capture_output=True, check=True)
            return done.stdout.decode()
        if kind == 'filestore':
            exec(args[-1], {})  # noqa: S102 - the module's own fixed script, run where the container would run it
            return ''
        database = args[args.index('-d') + 1] if '-d' in args else None
        if kind == 'install':
            self.classification = json.loads((self.root / 'classifications' / (database + '.json')).read_text())
            self.cluster.sql(database, "CREATE TABLE ir_config_parameter (key text PRIMARY KEY, value text); "
                             "INSERT INTO ir_config_parameter VALUES ('database.uuid', 'template-uuid')", role='odoo')
            (self.filestore / database / 'ab').mkdir(parents=True)
            (self.filestore / database / 'ab' / 'abcdef').write_text('attachment')
            return ''
        if kind == 'shell':
            return tenant_template.BUILD_MARKER + json.dumps({'installed': self.installed, 'unlisted_tokens': [], 'unlisted_parameters': []}) + '\n'
        return {'config': json.dumps({'services': {'odoo': {'image': 'liwan-odoo:tag'}}}), 'image': IMAGE_ID + '\n'}[kind]

    def ensure(self):
        return self.templates.ensure(self.MODULES, 'liwan-template-build', self.root / 'classifications')

    def connect_grantees(self, database):
        return self.cluster.sql('postgres', "SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END "
                                "FROM pg_database d, LATERAL aclexplode(COALESCE(d.datacl, acldefault('d', d.datdba))) a "
                                f"WHERE d.datname = '{database}' AND a.privilege_type = 'CONNECT' ORDER BY 1").split()

    def test_a_built_template_is_sealed_and_a_second_call_reuses_it(self):
        self.assertEqual(self.ensure(), (self.TEMPLATE, True))
        build = self.TEMPLATE + '_build'
        self.assertEqual(self.classification, tenant_template.classification(build))
        self.assertEqual(list((self.root / 'classifications').iterdir()), [])
        # Admin sessions: `postgres`, and the bootstrap in the build database before the install wrote anything.
        self.assertEqual(set(self.databases), {'postgres', build})
        self.assertEqual(self.databases.count(build), 1)
        self.assertFalse(self.cluster.exists(build))
        self.assertEqual(self.cluster.sql('postgres', f"SELECT datallowconn, pg_get_userbyid(datdba) FROM pg_database WHERE datname = '{self.TEMPLATE}'"), 'f|postgres')
        self.assertEqual(self.connect_grantees(self.TEMPLATE), ['postgres'])
        with self.assertRaises(subprocess.CalledProcessError):  # not even the admin role opens a session in it
            self.cluster.sql(self.TEMPLATE, 'SELECT 1')
        self.assertEqual(sorted(path.name for path in self.filestore.iterdir()), [self.TEMPLATE])
        self.databases.clear()
        self.assertEqual(self.ensure(), (self.TEMPLATE, False))
        self.assertEqual(self.databases, ['postgres'])

    def test_a_copy_is_closed_to_public_owns_its_tables_and_shares_no_file_with_the_template(self):
        self.ensure()
        self.databases.clear()
        self.templates.clone(self.TEMPLATE, self.DATABASE)
        self.assertEqual(self.databases, ['postgres'])  # no admin session inside the tenant database
        self.assertEqual(self.connect_grantees(self.DATABASE), ['odoo', 'postgres'])
        self.assertEqual(self.cluster.sql('postgres', f"SELECT datallowconn, pg_get_userbyid(datdba) FROM pg_database WHERE datname = '{self.DATABASE}'"), 't|postgres')
        self.assertEqual(self.cluster.sql(self.DATABASE, "SELECT value FROM ir_config_parameter WHERE key = 'database.uuid'", role='odoo'), 'template-uuid')
        self.assertEqual(self.cluster.sql(self.DATABASE, "SELECT tableowner FROM pg_tables WHERE tablename = 'ir_config_parameter'"), 'odoo')
        self.assertEqual(self.cluster.sql(self.DATABASE, "SELECT nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE extname = 'pg_trgm'"), 'public')
        self.cluster.sql(self.DATABASE, 'CREATE TABLE res_partner (id integer)', role='odoo')  # the schema grant came with the copy
        copied = self.filestore / self.DATABASE / 'ab' / 'abcdef'
        self.assertEqual(copied.read_text(), 'attachment')
        self.assertNotEqual(copied.stat().st_ino, (self.filestore / self.TEMPLATE / 'ab' / 'abcdef').stat().st_ino)
        with self.assertRaises(subprocess.CalledProcessError):  # a second tenant never lands on an existing database
            self.templates.clone(self.TEMPLATE, self.DATABASE)

    def test_a_build_that_did_not_install_leaves_no_template_and_the_next_build_starts_clean(self):
        self.installed = False
        with self.assertRaisesRegex(tenant_template.TemplateError, '^template_modules_not_installed$'):
            self.ensure()
        self.assertFalse(self.cluster.exists(self.TEMPLATE))
        self.assertFalse(self.cluster.exists(self.TEMPLATE + '_build'))  # the failed build drops its own database
        self.installed = True
        self.assertEqual(self.ensure(), (self.TEMPLATE, True))
        self.assertFalse(self.cluster.exists(self.TEMPLATE + '_build'))

    def test_the_prune_drops_only_the_templates_of_images_that_are_not_kept(self):
        self.ensure()
        stale = tenant_template.template_name('sha256:' + 'f' * 64, self.MODULES)
        for name in (stale, stale + '_build'):
            self.cluster.sql('postgres', f'CREATE DATABASE "{name}"')
            self.addCleanup(self.cluster.sql, 'postgres', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            (self.filestore / name).mkdir()
        orphan = tenant_template.template_name('sha256:' + 'd' * 64, self.MODULES)
        (self.filestore / orphan).mkdir()  # its database is already gone: a prune that stopped after the drop
        self.cluster.sql('postgres', f'CREATE DATABASE "{self.DATABASE}"')
        self.assertEqual(self.templates.prune([IMAGE_ID]), [stale, stale + '_build'])
        self.assertTrue(self.cluster.exists(self.TEMPLATE) and self.cluster.exists(self.DATABASE))
        self.assertFalse(self.cluster.exists(stale) or self.cluster.exists(stale + '_build'))
        self.assertEqual(sorted(path.name for path in self.filestore.iterdir()), [self.TEMPLATE])

    def test_planted_code_runs_in_no_superuser_session_when_a_tenant_database_is_copied(self):
        self.ensure()
        marker_file = self.root / 'program-ran'
        # A template cannot be written to; the hostile database stands for a tenant whose role planted code before a copy.
        self.cluster.sql('postgres', f'ALTER DATABASE "{self.TEMPLATE}" ALLOW_CONNECTIONS true; GRANT CONNECT ON DATABASE "{self.TEMPLATE}" TO odoo')
        plant_hostile_code(self.cluster, self.TEMPLATE, marker_file)
        self.cluster.sql('postgres', f'ALTER DATABASE "{self.TEMPLATE}" ALLOW_CONNECTIONS false')
        self.templates.clone(self.TEMPLATE, self.DATABASE)
        self.assertEqual(assert_no_hostile_effect(self, self.cluster, marker_file, self.DATABASE), set())


if __name__ == '__main__':
    unittest.main()
