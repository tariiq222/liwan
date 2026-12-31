# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Execute the CI stage scripts against controlled process boundaries."""
import ast
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from tools.test_ci_workflow import partial_dispatch_jobs, workflow_jobs, workflow_run, workflow_runs

ROOT = Path(__file__).resolve().parents[1]


def load_release_manifest():
    """deploy/ci/lib/release_manifest.py, the writer and the one reader of the release document."""
    spec = importlib.util.spec_from_file_location('release_manifest', ROOT / 'deploy/ci/lib/release_manifest.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def commands(name):
    """The stage script, as bash source."""
    return (ROOT / 'deploy/ci' / (name + '.sh')).read_text()


class TestPipelineExecution(unittest.TestCase):
    """A wrong PG port, a clone, missing verdict, or generic Docker name fails these."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.calls = self.root / 'calls.jsonl'
        self.odoo = self.root / 'odoo'
        self.odoo.mkdir()
        (self.odoo / 'odoo-bin').touch()
        (self.root / 'deploy/ci').mkdir(parents=True)
        for script in (ROOT / 'deploy/ci').glob('*.sh'):
            shutil.copy(script, self.root / 'deploy/ci' / script.name)
        shutil.copytree(ROOT / 'deploy/ci/lib', self.root / 'deploy/ci/lib')
        for helper in (ROOT / 'deploy/ci').glob('*.py'):
            shutil.copy(helper, self.root / 'deploy/ci' / helper.name)
        shutil.copy(ROOT / 'deploy/image_pins.py', self.root / 'deploy/image_pins.py')
        shutil.copy(ROOT / 'deploy/production-images.json', self.root / 'deploy/production-images.json')
        (self.root / 'deploy/odoo').mkdir()
        (self.root / 'deploy/shared').mkdir()
        (self.root / 'deploy/stack').mkdir()
        # A placeholder with no default and one with a default, so the proxy environment is built from the local file.
        (self.root / 'deploy/stack/Caddyfile').write_text('{$DOMAIN} {\n\tbind {$LIWAN_TRUSTED_PROXIES:192.0.2.1/32}\n}\n')
        (self.root / 'deploy/environments').mkdir()
        shutil.copy(ROOT / 'deploy/environments/local.env.example', self.root / 'deploy/environments/local.env.example')
        (self.root / 'deploy/odoo/ODOO_COMMIT').write_text('a' * 40)
        self.fake('odoo-python', '''
log = next((a.split('=',1)[1] for a in args if a.startswith('--logfile=')), None)
if log: Path(log).write_text('odoo.tests.result: 0 failed, 0 error(s) of 12 tests when loading database\\n')
if 'shell' in args: print('ROUTE_PROBE_OK')
''')
        self.fake('python3', '''
if args[0] == '-': os.execv(sys.executable, [sys.executable, *args])
if 'tools/catalog_check.py' in args: print('liwan_tasks')
if 'tools/oca_addons.py' in args: print('/oca/repo')
if 'tools/app_isolation.py' in args and 'install' in args:
 print({'liwan_tasks_pmo': 'liwan_pmo,liwan_tasks', 'liwan_api_account': 'account,liwan_api',
        'liwan_products_account': 'account,liwan_products'}.get(args[-1], args[-1]))
if 'tools/app_isolation.py' in args and 'tags' in args: print('/' + args[-1])
if 'tools/app_isolation.py' in args and 'foundation' in args: print('liwan_api')
if 'tools/app_isolation.py' in args and 'rank' in args:
 if args[-1] == 'account': sys.exit(1)  # The stock side of liwan_api_account has no LiwanOS rank.
 print({'liwan_api': 2, 'liwan_products': 3}.get(args[-1], 4))
if 'tools/contract_fixtures.py' in args and '--tags' in args: print('/liwan_tasks,/liwan_pmo')
if 'tools/odoo_shards.py' in args and 'tags' in args: print('/liwan_tasks')
if 'tools/odoo_shards.py' in args and 'extras-shard' in args: print('3')
if 'deploy/image_pins.py' in args: os.execv(sys.executable, [sys.executable, *args])
if 'deploy/classification.py' in args:
 output=Path(args[args.index('--output')+1]); output.parent.mkdir(parents=True, exist_ok=True); output.write_text('{}')
''')
        self.fake('git', "sys.exit(17)  # Read-only validated upstream must not be cloned by stages.\n")
        self.fake('dropdb', '')
        self.fake('docker', '''
joined = ' '.join(args)
if args[:1] == ['inspect']: print('healthy' if 'Health' in joined else 'true')
if args[:1] == ['exec'] and joined.endswith('id -u'): print(10001)
if args[:1] == ['exec'] and 'unknown.invalid' in joined: print(403)
if args[:1] == ['exec'] and 'wget' in joined: print('wget: server returned error: HTTP/1.1 502 Bad Gateway')  # the proxy answers; its upstreams are absent
if args[:2] == ['image', 'inspect']: print('not published' if 'RepoDigests' in joined else 'sha256:' + args[-1])
root = Path(os.environ['DOCKER_CONFIG']).parent
state = root / 'trivy-state'
if args[:1] == ['save']: Path(args[args.index('-o') + 1]).write_text(args[-1])
if args[:1] == ['create'] and any(a.startswith('aquasec/trivy:') for a in args): state.write_text(json.dumps(args))
if args[:1] == ['cp'] and args[2].startswith('liwan-ci-123-trivy:'): (root / 'trivy-tag').write_text(Path(args[1]).read_text())
if args[:1] == ['start'] and args[-1] == 'liwan-ci-123-trivy':
    # TRIVY_FAKE maps an image tag to {"exit": code, "report": trivy json, "sbom_exit": code}; an unlisted image is clean.
    tag = (root / 'trivy-tag').read_text()
    created = json.loads(state.read_text())
    with open(root / 'calls.jsonl', 'a') as out: out.write(json.dumps(['trivy-run', tag, *created]) + '\\n')
    plan = json.loads(os.environ.get('TRIVY_FAKE', '{}')).get(tag, {})
    if 'cyclonedx' in created:
        print(json.dumps({'bomFormat': 'CycloneDX', 'component': tag}))
        sys.exit(plan.get('sbom_exit', 0))
    print(json.dumps(plan.get('report', {'Results': []})))
    sys.exit(plan.get('exit', 0))
''')
        self.fake('psql', '''
if 'liwan_tasks_pmo' in ' '.join(args) and "SELECT state" in ' '.join(args): print('installed')
elif "SELECT state" in ' '.join(args): print('installed')
''')
        config = {'PGHOST': '127.0.0.1', 'PGPORT': '55432', 'PGUSER': 'odoo', 'PGPASSWORD': 'scratch',
                  'ODOO_ROOT': str(self.odoo), 'ODOO_PYTHON': str(self.bin / 'odoo-python'),
                  'GITHUB_RUN_ID': '123', 'GITHUB_SHA': 'b' * 40,
                  'ODOO_PORT': '52101', 'ISOLATION_PORT': '52102',
                  'DOCKER_CONFIG': str(self.root / 'docker')}
        self.environment = {**os.environ, **config, 'PATH': str(self.bin) + os.pathsep + os.environ['PATH']}
        # The runner's own job summary file must not capture a stage's output; tests that want it set it.
        self.environment.pop('GITHUB_STEP_SUMMARY', None)
        # The odoo stage sets the signatures and selector flags itself; one inherited from the caller must not satisfy its test.
        self.environment.pop('LIWAN_REQUIRE_ODOO_SIGNATURES', None)
        self.environment.pop('LIWAN_REQUIRE_ODOO_SELECTOR', None)
        self.environment.pop('ODOO_TEST_MODULES', None)

    def fake(self, name, body):
        file = self.bin / name
        if name == 'odoo-python':
            # `-m unittest` is a unit run of the stage, not an Odoo run: the launcher test (deploy/security) records the checkout it is given; all pass.
            body = ("if 'unittest' in args:\n if 'deploy/security' in args: Path(%r).write_text(os.environ.get('LIWAN_ODOO_ROOT', ''))\n"
                    " if 'test_odoo_override_signatures.py' in args: Path(%r).write_text(os.environ.get('LIWAN_REQUIRE_ODOO_SIGNATURES', ''))\n"
                    " if 'test_odoo_shards.py' in args: Path(%r).write_text(os.environ.get('LIWAN_REQUIRE_ODOO_SELECTOR', ''))\n sys.exit(0)\n"
                    % (str(self.root / 'launcher-root'), str(self.root / 'signatures-required'), str(self.root / 'selector-required'))) + body
        file.write_text(f'#!{sys.executable}\nimport os,sys,json\nfrom pathlib import Path\n'
                        f'args=sys.argv[1:]\nwith open({str(self.calls)!r}, "a") as out: '
                        f'out.write(json.dumps([{name!r}, *args])+"\\n")\n' + body)
        file.chmod(0o755)

    def execute(self, stage, *args):
        return subprocess.run(['bash', str(self.root / 'deploy/ci' / (stage + '.sh')), *args], cwd=self.root,
                              env=self.environment, capture_output=True, text=True, check=False)

    def test_odoo_steps_execute_against_the_isolated_connection_and_pinned_source(self):
        for name, args, wanted_modules, wanted_port in (('odoo', (), 'liwan_tasks', '52101'),
                                                        ('odoo-app-standalone', ('liwan_tasks',), 'liwan_tasks', '52102'),
                                                        ('odoo-bridge', ('liwan_tasks_pmo',), 'liwan_pmo,liwan_tasks', '52102')):
            with self.subTest(stage=name):
                self.calls.write_text('')
                process = self.execute(name, *args)
                self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
                calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
                odoo = next(x for x in calls if x[0] == 'odoo-python' and 'shell' not in x and 'unittest' not in x)
                self.assertIn('--db_port=55432', odoo)
                self.assertIn('--db_host=127.0.0.1', odoo)
                self.assertIn('--http-port=' + wanted_port, odoo)
                self.assertEqual(odoo[odoo.index('-i') + 1], wanted_modules)
                # Committed Odoo concurrency fixtures require this safe prefix.
                self.assertTrue(odoo[odoo.index('-d') + 1].startswith('liwan_scratch_'))
                self.assertEqual(odoo[1], str(self.odoo / 'odoo-bin'))
                probes = [x for x in calls if x[0] == 'odoo-python' and 'shell' in x]
                self.assertEqual(len(probes), {'odoo': 0, 'odoo-app-standalone': 1, 'odoo-bridge': 3}[name])
                for drop in (x for x in calls if x[0] == 'dropdb'):
                    self.assertEqual(drop[drop.index('-p') + 1], '55432')

    def test_a_part_of_an_application_installs_the_application_and_runs_the_tags_of_that_part(self):
        self.calls.write_text('')
        process = self.execute('odoo-app-standalone', 'liwan_tasks:1/2')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        odoo = next(x for x in calls if x[0] == 'odoo-python' and 'shell' not in x)
        self.assertEqual(odoo[odoo.index('-i') + 1], 'liwan_tasks')
        self.assertEqual(odoo[odoo.index('--test-tags') + 1], '/liwan_tasks:1/2')  # the fake prints the run it was asked for
        self.assertEqual(odoo[odoo.index('-d') + 1], 'liwan_scratch_ci_iso_liwan_tasks_123')
        self.assertIn(['python3', '-B', 'tools/app_isolation.py', 'check', 'liwan_tasks'], [x[:5] for x in calls])

    def test_a_bridge_with_one_stock_side_installs_and_checks_it_without_a_probe_of_its_own(self):
        self.calls.write_text('')
        process = self.execute('odoo-bridge', 'liwan_api_account')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        odoo = next(x for x in calls if x[0] == 'odoo-python' and 'shell' not in x and 'unittest' not in x)
        self.assertEqual(odoo[odoo.index('-i') + 1], 'account,liwan_api')
        # `rank` fails for the stock side, so it is installed and then left alone: there is no feature to switch
        # off. liwan_api is the foundation (rank 2) and owns no entitlement either, so the run keeps one probe.
        self.assertIn('account is a stock Odoo module: no rank and no LiwanOS entitlement', process.stdout)
        self.assertIn('liwan_api is not a rank-4 application and owns no entitlement of its own', process.stdout)
        self.assertEqual(len([x for x in calls if x[0] == 'odoo-python' and 'shell' in x]), 1)

    def test_a_bridge_of_a_shared_service_and_a_stock_side_need_not_answer(self):
        self.calls.write_text('')
        process = self.execute('odoo-bridge', 'liwan_products_account')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        # liwan_products gates its routes on keys the applications register, and no application is installed here:
        # the one probe only requires that the service and the bridge do not fail.
        self.assertIn('liwan_products_account: no application side', process.stdout)
        self.assertNotIn('with both sides on', process.stdout)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        self.assertEqual(len([x for x in calls if x[0] == 'odoo-python' and 'shell' in x]), 1)

    def test_missing_odoo_test_verdict_is_a_failed_stage(self):
        self.fake('odoo-python', "log=next(a.split('=',1)[1] for a in args if a.startswith('--logfile=')); Path(log).touch()\n")
        process = self.execute('odoo')
        self.assertNotEqual(process.returncode, 0)

    def contract_fixtures(self, *args, out='recorded'):
        """Run the stage into ``<root>/<out>`` (an absolute path) unless ``out`` is None."""
        if out is None:
            self.environment.pop('CONTRACT_FIXTURES_OUT', None)
        else:
            self.environment['CONTRACT_FIXTURES_OUT'] = str(self.root / out)
        self.calls.write_text('')
        return self.execute('contract-fixtures', *args)

    def odoo_calls(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def test_contract_fixtures_run_the_shard_test_tags_alone_record_into_the_output_and_mark_it(self):
        self.fake('odoo-python', """
log = next(a.split('=',1)[1] for a in args if a.startswith('--logfile='))
Path(log).write_text('odoo.tests.result: 0 failed, 0 error(s) of 12 tests when loading database\\n')
Path(os.environ['LIWAN_CONTRACT_FIXTURES'], 'recorded.json').write_text('{}')
""")
        process = self.contract_fixtures('--shard', '2/4')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        calls = self.odoo_calls()
        odoo = next(x for x in calls if x[0] == 'odoo-python')
        self.assertEqual(odoo[odoo.index('-i') + 1], 'liwan_tasks')
        self.assertEqual(odoo[odoo.index('--test-tags') + 1], '/liwan_tasks,/liwan_pmo')
        self.assertTrue(odoo[odoo.index('-d') + 1].startswith('liwan_scratch_'))
        self.assertTrue(odoo[odoo.index('-d') + 1].endswith('_s2'))
        self.assertIn(['python3', '-B', 'tools/contract_fixtures.py', '--tags', '--shard', '2/4'], calls)
        # The recording lands in CONTRACT_FIXTURES_OUT, outside the scratch root that the script removes, then is marked.
        self.assertEqual((self.root / 'recorded' / 'recorded.json').read_text(), '{}')
        marked = calls.index(['python3', '-B', 'tools/contract_fixtures.py', '--mark', '2/4', str(self.root / 'recorded')])
        self.assertGreater(marked, calls.index(odoo))
        self.assertFalse(any('--compare' in x for x in calls))

    def test_contract_fixtures_fail_without_a_green_odoo_verdict_and_never_mark_or_compare(self):
        for log in ('', "Path(log).write_text('odoo.tests.result: 0 failed, 0 error(s) of 0 tests when loading database\\n')\n"):
            with self.subTest(log=log):
                self.fake('odoo-python', "log=next(a.split('=',1)[1] for a in args if a.startswith('--logfile=')); Path(log).touch()\n" + log)
                process = self.contract_fixtures('--shard', '1/1', out='failed' + str(len(log)))
                self.assertNotEqual(process.returncode, 0)
                self.assertNotIn('--mark', self.calls.read_text())
                self.assertNotIn('--compare', self.calls.read_text())

    def test_contract_fixtures_fail_when_odoo_exits_nonzero_even_with_a_green_verdict_line(self):
        self.fake('odoo-python', """
log = next(a.split('=',1)[1] for a in args if a.startswith('--logfile='))
Path(log).write_text('odoo.tests.result: 0 failed, 0 error(s) of 12 tests when loading database\\n')
sys.exit(3)
""")
        self.assertNotEqual(self.contract_fixtures('--shard', '1/1').returncode, 0)
        self.assertNotIn('--mark', self.calls.read_text())

    def test_contract_fixtures_need_a_shard_and_an_empty_absolute_output_and_run_nothing_otherwise(self):
        busy = self.root / 'busy'
        busy.mkdir()
        (busy / 'old.json').write_text('{}')
        cases = {
            'no shard': (('',), 'recorded'),
            'a bare argument': (('1/1',), 'recorded'),
            'an extra argument': (('--shard', '1/1', 'x'), 'recorded'),
            'no output': (('--shard', '1/1'), None),
            'a relative output': (('--shard', '1/1'), 'relative'),
            'an output holding an old recording': (('--shard', '1/1'), 'busy'),
        }
        for label, (args, out) in cases.items():
            with self.subTest(label):
                args = tuple(a for a in args if a)
                process = self.contract_fixtures(*args, out=out)
                if out == 'relative':
                    self.environment['CONTRACT_FIXTURES_OUT'] = 'relative'
                    self.calls.write_text('')
                    process = self.execute('contract-fixtures', *args)
                self.assertNotEqual(process.returncode, 0)
                self.assertFalse(any(x[0] == 'odoo-python' for x in self.odoo_calls()))
                self.assertFalse(any('--mark' in x for x in self.odoo_calls()))
        self.assertEqual(sorted(path.name for path in busy.iterdir()), ['old.json'])

    def test_contract_fixtures_stop_before_odoo_when_the_tool_refuses_the_shard(self):
        self.fake('python3', "if 'tools/contract_fixtures.py' in args and '--tags' in args: sys.exit(1)\n"
                  "if 'tools/catalog_check.py' in args: print('liwan_tasks')\nif 'tools/oca_addons.py' in args: print('/oca/repo')\n")
        self.assertNotEqual(self.contract_fixtures('--shard', '9/4').returncode, 0)
        self.assertFalse(any(x[0] == 'odoo-python' for x in self.odoo_calls()))

    def test_odoo_nonzero_exit_fails_even_with_a_green_verdict_line(self):
        self.fake('odoo-python', """
log = next(a.split('=',1)[1] for a in args if a.startswith('--logfile='))
Path(log).write_text('odoo.tests.result: 0 failed, 0 error(s) of 12 tests when loading database\\n')
sys.exit(3)
""")
        process = self.execute('odoo')
        self.assertNotEqual(process.returncode, 0)
        self.assertIn('odoo exited 3', process.stderr)

    def test_upgrade_without_baseline_fails_before_any_odoo_run(self):
        process = self.execute('upgrade')
        self.assertNotEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertIn('no LiwanOS-namespace release baseline: the upgrade gate cannot run', process.stderr)
        self.assertFalse([x for x in self.calls.read_text().splitlines() if '"odoo-python"' in x])

    def test_upgrade_uses_previous_odoo_pin_without_mutating_upstream_or_worktrees(self):
        git = shutil.which('git')

        def git_at(directory, *args):
            return subprocess.check_output([git, '-C', str(directory), *args], text=True).strip()

        git_at(self.odoo, 'init', '-q')
        git_at(self.odoo, 'add', 'odoo-bin')
        git_at(self.odoo, '-c', 'user.name=CI test', '-c', 'user.email=ci@example.invalid',
               'commit', '-qm', 'old upstream')
        previous_pin = git_at(self.odoo, 'rev-parse', 'HEAD')
        pin = self.root / 'deploy/odoo/ODOO_COMMIT'
        pin.write_text(previous_pin)
        (self.root / 'deploy/odoo/upgrade_smoke.py').touch()
        (self.root / 'deploy/odoo/reseal_secrets.py').touch()
        (self.root / 'deploy/ci/upgrade_secret_box_fixture.py').touch()
        (self.root / 'deploy/ci/upgrade_lagging_modules_fixture.py').touch()
        git_at(self.root, 'init', '-q')
        git_at(self.root, 'add', 'deploy/odoo')
        git_at(self.root, '-c', 'user.name=CI test', '-c', 'user.email=ci@example.invalid',
               'commit', '-qm', 'baseline product')
        git_at(self.root, 'tag', 'release/test')
        pin.write_text('a' * 40)
        (self.bin / 'git').unlink()
        (self.bin / 'git').symlink_to(git)
        self.fake('odoo-python', '''
if 'shell' not in args: sys.exit(0)
phase = next(Path(a.split('=', 1)[1]).stem for a in args if a.startswith('--logfile='))
markers = {
 'seed-secret-box': 'SECRET_UPGRADE_BARE_FERNET_OK',
 'seed-lagging-modules': 'UPGRADE_LAGGING_MODULES_OK stock=account oca=account_asset_management',
 'box-check': 'SECRET_UPGRADE_FIXTURE_OK',
 'box-record-reseal': 'SECRET_RESEAL_OK',
 'box-verify-rerun': 'SECRET_RESEAL_RERUN_OK',
 'box-seed-rollback': 'SECRET_RESEAL_ROLLBACK_SEED_OK',
 'box-verify-rollback': 'SECRET_RESEAL_ROLLBACK_OK',
 'box-verify-retired': 'SECRET_RESEAL_RETIRED_OK',
}
labels = [item.partition(':')[0] for item in os.environ['LIWAN_SECRET_KEYS'].split(',')]
assert labels == (['k2'] if phase in ('reseal-retired', 'box-verify-retired') else ['k1', 'k2'])
if phase in markers: print(markers[phase])
elif phase.startswith('smoke'):
 assert os.environ['LIWAN_SMOKE_REQUIRE_SEALED'] == '1'
 print('UPGRADE_SMOKE_SEALED inspected=5')
 if phase == 'smoke-missing-key':
  print('UPGRADE_SMOKE_FAIL stored values name key ids absent from the ring: absent')
  sys.exit(1)
 print('UPGRADE_SMOKE_OK')
else:
 assert os.environ['LIWAN_RESEAL_CHECK'] == ('1' if phase == 'reseal-retired' else '0')
 counts, failed = {
  'reseal': ({'k1': 5}, 0),
  'reseal-rerun': ({'k2': 5}, 0),
  'reseal-rollback': ({'absent': 1, 'k1': 1, 'k2': 3}, 1),
  'reseal-retired': ({'k2': 5}, 0),
 }[phase]
 print(json.dumps({'by_key_id': counts, 'failed': failed, 'opened': 5 - failed}, sort_keys=True))
 sys.exit(failed)
''')
        self.fake('python3', '''
if args[0] == '-' or '-c' in args: os.execv(sys.executable, [sys.executable, *args])
if 'tools/catalog_check.py' in args: print('liwan_tasks')
if 'tools/upgrade_baseline.py' in args: print('release/test')
if 'deploy/classification.py' in args: Path(args[args.index('--output')+1]).write_text('{}')
''')
        worktrees = git_at(self.root, 'worktree', 'list', '--porcelain')
        process = self.execute('upgrade')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        odoo = [x for x in calls if x[0] == 'odoo-python']
        self.assertEqual(len(odoo), 16)
        self.assertTrue(all(x[1].endswith('/old-odoo/odoo-bin') for x in odoo[:3]))
        self.assertEqual([x[1] for x in odoo[3:]], [str(self.odoo / 'odoo-bin')] * 13)
        self.assertIn('SECRET_RESEAL_ROLLBACK_OK', process.stdout)
        self.assertIn('SECRET_RESEAL_RETIRED_OK', process.stdout)
        self.assertEqual(git_at(self.odoo, 'rev-parse', 'HEAD'), previous_pin)
        self.assertEqual(git_at(self.odoo, 'status', '--porcelain'), '')
        self.assertEqual(git_at(self.root, 'worktree', 'list', '--porcelain'), worktrees)

    def test_ai_tests_receive_the_isolated_database_url_and_leave_a_receipt(self):
        (self.root / 'apps/ai-service').mkdir(parents=True)
        self.fake('createdb', '')
        self.fake('pip', '')
        self.fake('ruff', '')
        self.fake('pytest', "Path('observed-url').write_text(os.environ['AI_TEST_DATABASE_URL'])\n")
        self.fake('pip-audit', '')
        (self.root / 'apps/ai-service/pip-audit-ignore.txt').write_text('# no exceptions\n')
        self.fake('python3', "if args[0] == '-': os.execv(sys.executable, [sys.executable, *args])\nif '-m' in args: sys.exit(42)  # Host Python may be older than the service requires.\n")
        self.fake('odoo-python', '''
if args[:2] == ['-m','venv']:
 directory=Path(args[2])/'bin'; directory.mkdir(parents=True)
 for name in ('pip','ruff','pytest','pip-audit'): (directory/name).symlink_to(Path(sys.argv[0]).parent/name)
''')
        process = self.execute('ai-service')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual((self.root / 'apps/ai-service/observed-url').read_text(),
                         'postgresql://odoo:scratch@127.0.0.1:55432/liwan_ai_ci_123')

    def prepare_ai_audit(self, ignore_text):
        (self.root / 'apps/ai-service').mkdir(parents=True)
        (self.root / 'apps/ai-service/pip-audit-ignore.txt').write_text(ignore_text)
        self.fake('pip-audit', '')
        self.fake('pip', '')
        self.fake('odoo-python', '''
if args[:2] == ['-m','venv']:
 directory=Path(args[2])/'bin'; directory.mkdir(parents=True)
 for name in ('pip','pip-audit'): (directory/name).symlink_to(Path(sys.argv[0]).parent/name)
''')
        self.environment['AUDIT_PYTHON'] = str(self.bin / 'odoo-python')

    def test_the_ai_audit_installs_pip_audit_from_the_hash_lock_and_audits_the_pinned_set(self):
        self.prepare_ai_audit('# no exceptions\n')
        process = subprocess.run(['bash', str(self.root / 'deploy/ci/lib/ai-service-audit.sh')], cwd=self.root,
                                 env=self.environment, capture_output=True, text=True, check=False)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        install = next(x for x in calls if x[0] == 'pip')
        self.assertIn('--require-hashes', install)
        self.assertIn('requirements-audit.txt', install)
        audit = next(x for x in calls if x[0] == 'pip-audit')
        self.assertEqual(audit[1:], ['--require-hashes', '--disable-pip', '--progress-spinner', 'off', '-r', 'requirements-dev.txt'])

    def test_the_ai_audit_tolerates_only_an_advisory_listed_with_a_reason(self):
        self.prepare_ai_audit('# note\nPYSEC-2099-1 accepted until the 2026-12 upgrade, reviewed 2026-11-10\n')
        process = subprocess.run(['bash', str(self.root / 'deploy/ci/lib/ai-service-audit.sh')], cwd=self.root,
                                 env=self.environment, capture_output=True, text=True, check=False)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        audit = next(json.loads(line) for line in self.calls.read_text().splitlines() if json.loads(line)[0] == 'pip-audit')
        self.assertEqual(audit[audit.index('--ignore-vuln') + 1], 'PYSEC-2099-1')

    def test_the_ai_audit_rejects_an_ignored_advisory_without_a_reason(self):
        self.prepare_ai_audit('PYSEC-2099-1\n')
        process = subprocess.run(['bash', str(self.root / 'deploy/ci/lib/ai-service-audit.sh')], cwd=self.root,
                                 env=self.environment, capture_output=True, text=True, check=False)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("'PYSEC-2099-1' has no reason", process.stderr)
        self.assertNotIn('pip-audit', [json.loads(line)[0] for line in self.calls.read_text().splitlines()])

    def test_the_odoo_stage_runs_the_launcher_test_once_with_its_odoo_checkout(self):
        for shard, expected in ((None, True), ('1/3', True), ('2/3', False), ('3/3', False)):
            with self.subTest(shard=shard):
                marker = self.root / 'launcher-root'
                required = self.root / 'signatures-required'
                selector_required = self.root / 'selector-required'
                for leftover in (marker, required, selector_required):
                    if leftover.exists():
                        leftover.unlink()
                self.calls.write_text('')
                process = self.execute('odoo', *(('--shard', shard) if shard else ()))
                self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
                unit_runs = [json.loads(line) for line in self.calls.read_text().splitlines()
                             if json.loads(line)[0] == 'odoo-python' and 'unittest' in json.loads(line)]
                # The stage's other unittest runs are the real-Odoo cases of the shared database selection, the recorded
                # stock signatures of our overrides, and the file-tag selector check in test_odoo_shards.py; the launcher
                # test is the discover run of deploy/security and must still run exactly once.
                launcher = [run for run in unit_runs if 'deploy/security' in run]
                database_selection = [run for run in unit_runs if 'deploy/shared/test_dbselect.py' in run]
                signatures = [run for run in unit_runs if 'test_odoo_override_signatures.py' in run]
                shards = [run for run in unit_runs if 'test_odoo_shards.py' in run]
                self.assertEqual(len(database_selection), 1 if expected else 0)
                self.assertEqual(len(signatures), 1 if expected else 0)
                self.assertEqual(len(shards), 1 if expected else 0)
                self.assertEqual(len(unit_runs), len(launcher) + len(database_selection) + len(signatures) + len(shards))
                self.assertEqual(len(launcher), 1 if expected else 0)
                if expected:
                    self.assertEqual(launcher[0][launcher[0].index('-s') + 1], 'deploy/security')
                    self.assertEqual(launcher[0][launcher[0].index('-p') + 1], 'test_odoo_secure.py')
                    self.assertEqual(marker.read_text(), str(self.odoo))
                    # Without the flag a missing or wrong checkout would skip the signatures or selector test and pass the stage.
                    self.assertEqual(required.read_text(), '1')
                    self.assertEqual(shards[0][shards[0].index('-s') + 1], 'tools')
                    self.assertEqual(shards[0][shards[0].index('-p') + 1], 'test_odoo_shards.py')
                    self.assertEqual(selector_required.read_text(), '1')
                else:
                    self.assertFalse(required.exists())
                    self.assertFalse(selector_required.exists())

    def test_the_odoo_stage_runs_extras_on_the_shard_named_by_odoo_shards_and_forwards_modules(self):
        self.fake('python3', '''
if 'tools/catalog_check.py' in args: print('liwan_tasks')
if 'tools/oca_addons.py' in args: print('/oca/repo')
if 'tools/odoo_shards.py' in args and 'tags' in args: print('/liwan_tasks')
if 'tools/odoo_shards.py' in args and 'extras-shard' in args: print('2' if '--modules' in args else '3')
if 'deploy/classification.py' in args:
 output=Path(args[args.index('--output')+1]); output.parent.mkdir(parents=True, exist_ok=True); output.write_text('{}')
''')
        cases = (
            (None, '2/3', ['python3', '-B', 'tools/odoo_shards.py', 'extras-shard', '3'], False),
            (None, '3/3', ['python3', '-B', 'tools/odoo_shards.py', 'extras-shard', '3'], True),
            ('liwan_tasks,liwan_pmo', '2/3',
             ['python3', '-B', 'tools/odoo_shards.py', 'extras-shard', '3', '--modules', 'liwan_tasks,liwan_pmo'], True),
            ('liwan_tasks,liwan_pmo', '3/3',
             ['python3', '-B', 'tools/odoo_shards.py', 'extras-shard', '3', '--modules', 'liwan_tasks,liwan_pmo'], False),
        )
        for modules, shard, expected_call, expects_extras in cases:
            with self.subTest(modules=modules, shard=shard):
                if modules is None:
                    self.environment.pop('ODOO_TEST_MODULES', None)
                else:
                    self.environment['ODOO_TEST_MODULES'] = modules
                self.calls.write_text('')
                process = self.execute('odoo', '--shard', shard)
                self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
                calls = self.odoo_calls()
                self.assertIn(expected_call, calls)
                expected_tags_call = ['python3', '-B', 'tools/odoo_shards.py', 'tags', shard]
                if modules is not None:
                    expected_tags_call += ['--modules', modules]
                self.assertIn(expected_tags_call, calls)
                odoo_runs = [x for x in calls if x[0] == 'odoo-python' and 'unittest' not in x]
                tags = [run[run.index('--test-tags') + 1] for run in odoo_runs]
                self.assertEqual(tags, ['/liwan_tasks', '/liwan_registry_probe', '/liwan_platform_center']
                                 if expects_extras else ['/liwan_tasks'])

    def test_restore_drill_uses_the_isolated_port_in_backup_restore_and_odoo(self):
        self.fake('curl', '')
        self.fake('pg_dump', '')
        self.fake('odoo-python', '''
if '--stop-after-init' not in args:
 import time
 time.sleep(10)
''')
        self.fake('psql', "print('aa/attachment')\n")
        self.fake('python3', '''
if args[0] in ('-', '-c'): os.execv(sys.executable, [sys.executable, *args])
if 'tools/catalog_check.py' in args: print('liwan_tasks')
if 'deploy/classification.py' in args: Path(args[args.index('--output')+1]).write_text('{}')
if 'deploy.backup' in args and 'capture' in args:
 registry=json.loads(Path(os.environ['LIWAN_TENANT_REGISTRY_PATH']).read_text())
 assert registry['targets'][0]['tenantId']==args[args.index('--tenant')+1]
 assert '--data-dir' in args and '--db-name' not in args and '--filestore' not in args
 store=Path(args[args.index('--store-root')+1]); tenant=args[args.index('--tenant')+1]
 (store/tenant/'hourly'/'20260101T000000Z').mkdir(parents=True)
if 'deploy.backup' in args and 'fetch' in args:
 backup=Path(args[args.index('--destination')+1]); (backup/'objects/aa').mkdir(parents=True)
 (backup/'objects/aa/attachment').write_text('data')
 (backup/'objects.index').write_text('a'*64 + '  aa/attachment\\n')
 (backup/'manifest.json').write_text('{}')
if 'deploy.backup' in args and 'verify' in args:
 backup=Path(args[args.index('--backup-dir')+1])
 assert (backup/'objects.index').is_file()
 if not (backup/'objects/aa/attachment').exists():
  (backup/'restore-verification.json').write_text(json.dumps({
   'restore_verified':False,
   'checks':{'missing_objects':['aa/attachment'],'missing_attachment_files':['aa/attachment']},
  }))
  sys.exit(3)
''')
        process = self.execute('restore-drill')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        for command in (x for x in calls if x[0] == 'odoo-python'):
            self.assertIn('--db_port=55432', command)
        scripts = [x for x in calls if x[0] == 'python3' and 'deploy.backup' in x]
        self.assertEqual(len(scripts), 4)
        for command in scripts:
            subcommand = command[command.index('deploy.backup') + 1]
            if subcommand == 'fetch':
                self.assertNotIn('--pg-port', command)
            else:
                self.assertEqual(command[command.index('--pg-port') + 1], '55432')
            if subcommand == 'verify':
                target_db = command[command.index('--target-db') + 1]
                self.assertTrue(command[command.index('--target-filestore') + 1].endswith('/filestore/' + target_db))

    def test_restore_drill_fails_when_negative_verification_omits_missing_objects(self):
        self.fake('curl', '')
        self.fake('pg_dump', '')
        self.fake('odoo-python', '''
if '--stop-after-init' not in args:
 import time
 time.sleep(10)
''')
        self.fake('psql', "print('aa/attachment')\n")
        self.fake('python3', '''
if args[0] in ('-', '-c'): os.execv(sys.executable, [sys.executable, *args])
if 'tools/catalog_check.py' in args: print('liwan_tasks')
if 'deploy/classification.py' in args: Path(args[args.index('--output')+1]).write_text('{}')
if 'deploy.backup' in args and 'capture' in args:
 store=Path(args[args.index('--store-root')+1]); tenant=args[args.index('--tenant')+1]
 (store/tenant/'hourly'/'20260101T000000Z').mkdir(parents=True)
if 'deploy.backup' in args and 'fetch' in args:
 backup=Path(args[args.index('--destination')+1]); (backup/'objects/aa').mkdir(parents=True)
 (backup/'objects/aa/attachment').write_text('data')
 (backup/'objects.index').write_text('a'*64 + '  aa/attachment\\n')
 (backup/'manifest.json').write_text('{}')
if 'deploy.backup' in args and 'verify' in args:
 backup=Path(args[args.index('--backup-dir')+1])
 if not (backup/'objects/aa/attachment').exists():
  (backup/'restore-verification.json').write_text(json.dumps({
   'restore_verified':False,
   'checks':{'missing_objects':[],'missing_attachment_files':['aa/attachment']},
  }))
  sys.exit(3)
''')
        process = self.execute('restore-drill')
        self.assertNotEqual(process.returncode, 0)

    def test_image_gate_builds_and_checks_with_owned_names_and_scratch_files(self):
        process = self.execute('image')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        build = next(x for x in calls if x[:2] == ['docker', 'build'])
        self.assertEqual(build[build.index('-t') + 1], 'liwan-odoo:ci-123')
        self.assertIn('LIWAN_REVISION=' + 'b' * 12, build)
        self.assertEqual(build[build.index('--target') + 1], 'customer')
        web = next(x for x in calls if x[:2] == ['docker', 'build'] and x[x.index('-t') + 1] == 'liwan-web:ci-123')
        self.assertEqual(web[web.index('--target') + 1], 'customer')  # the OTHER_IMAGES entry keeps its target apart from its arguments
        self.assertIn('LIWAN_TENANCY_MODE=shared', web)
        runs = [x for x in calls if x[:2] == ['docker', 'run']]
        install = next(x for x in runs if x[x.index('--name') + 1] == 'liwan-ci-123-image')
        check = next(x for x in runs if x[x.index('--name') + 1] == 'liwan-ci-123-check')
        self.assertEqual(install[install.index('--network') + 1], 'host')
        self.assertIn('--entrypoint', check)
        self.assertNotIn('-v', install)  # no job path is bind-mounted: the daemon may be on another host
        self.assertIn('liwan-odoo-files:ci-123', install)
        self.assertIn(['docker', 'rmi', '-f', 'liwan-odoo:ci-123'], calls)

    def test_image_gate_builds_smokes_cleans_and_records_every_production_image(self):
        process = self.execute('image')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        builds = {x[x.index('-t') + 1]: x for x in calls if x[:2] == ['docker', 'build'] and x[x.index('-f') + 1] != '-'}
        contexts = {'web': '.', 'control-plane': '.', 'vendor-admin': '.', 'ai-service': 'apps/ai-service', 'proxy': '.', 'guard': '.',
                    'ai-egress': 'deploy/ai-egress', 'odoo-mail': 'deploy/odoo-mail'}
        dockerfiles = {'web': 'apps/web/Dockerfile', 'control-plane': 'deploy/control-plane/Dockerfile', 'vendor-admin': 'apps/vendor-admin/Dockerfile',
                       'ai-service': 'apps/ai-service/Dockerfile', 'proxy': 'deploy/proxy/Dockerfile',
                       'guard': 'deploy/shared/Dockerfile', 'ai-egress': 'deploy/ai-egress/Dockerfile',
                       'odoo-mail': 'deploy/odoo-mail/Dockerfile'}
        self.assertEqual(set(builds), {'liwan-odoo:ci-123', *('liwan-%s:ci-123' % n for n in contexts)})
        for name, context in contexts.items():
            with self.subTest(image=name):
                tag = 'liwan-%s:ci-123' % name
                build = builds[tag]
                self.assertEqual(build[build.index('-f') + 1], dockerfiles[name])
                self.assertEqual(build[-1], context)
                self.assertIn(['docker', 'rmi', '-f', tag], calls)
                self.assertIn(['docker', 'image', 'inspect', '--format', '{{.Id}}', tag], calls)
                self.assertIn('| %s | sha256:%s | not published | %s.cdx.json |' % (tag, tag, tag.split(':', maxsplit=1)[0]), process.stdout)
                if name not in ('proxy', 'ai-egress', 'odoo-mail', 'control-plane'):  # checked without a long-running container
                    started = next(x for x in calls if x[:3] == ['docker', 'run', '-d']
                                   and x[x.index('--name') + 1] == 'liwan-ci-123-' + name)
                    # Containers that need config files run the image derived with them (a build, never a bind mount).
                    self.assertIn(tag.replace(':ci-', '-files:ci-') if name in ('web', 'guard', 'ai-service') else tag, started)
                    self.assertNotIn('-v', started)
                    self.assertIn(['docker', 'exec', 'liwan-ci-123-' + name, 'id', '-u'], calls)
                    self.assertIn(['docker', 'rm', '-fv', 'liwan-ci-123-' + name], calls)
        self.assertIn('| liwan-odoo:ci-123 | sha256:liwan-odoo:ci-123 | not published | liwan-odoo.cdx.json |', process.stdout)
        proxy = [x for x in calls if x[:2] == ['docker', 'run'] and 'liwan-proxy:ci-123' in x]
        validated = [x for x in calls if x[:2] == ['docker', 'run'] and 'liwan-proxy-files:ci-123' in x and 'validate' in x]
        self.assertEqual(len(validated), 1)
        self.assertIn('--env-file', validated[0])
        self.assertTrue(any('http.handlers.rate_limit' in ' '.join(x) for x in proxy))
        guard = next(x for x in calls if x[:3] == ['docker', 'run', '-d'] and 'liwan-ci-123-guard' in x)
        self.assertIn('LIWAN_TENANCY_MODE=shared', guard)
        # The published web image is the shared build, built and started in shared mode (its server refuses a mismatch).
        web = next(x for x in calls if x[:3] == ['docker', 'run', '-d'] and 'liwan-ci-123-web' in x)
        self.assertIn('LIWAN_TENANCY_MODE=shared', web)
        self.assertIn('LIWAN_TENANCY_MODE=shared', builds['liwan-web:ci-123'])

    def test_image_gate_runs_the_catalog_check_inside_the_control_plane_image(self):
        """The release syncs a catalog with this check from inside that image, so the stage runs it there.

        Release `.12` rolled back with `catalog_sync_failed` after the image passed CI: the check imports
        `arch_policy`, which the image did not copy, and nothing in this stage ever ran the check in it.
        """
        process = self.execute('image')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        checks = [x for x in calls if x[:2] == ['docker', 'run'] and 'liwan-control-plane:ci-123' in x]
        self.assertEqual(len(checks), 1, checks)
        check = checks[0]
        self.assertIn('--rm', check)
        self.assertEqual(check[check.index('--network') + 1], 'none')
        self.assertEqual(check[check.index('-w') + 1], '/app')
        self.assertEqual(check[check.index('--entrypoint') + 1], 'sh')
        self.assertEqual(check[-1], 'python3 -B tools/catalog_check.py --root .')

    def test_image_gate_fails_when_the_catalog_check_fails_in_the_image(self):
        # A check that cannot run must fail this stage, not the release that syncs a catalog months later.
        self.fake('docker', """
joined = ' '.join(args)
if args[:1] == ['inspect']: print('healthy' if 'Health' in joined else 'true')
if args[:1] == ['exec'] and joined.endswith('id -u'): print(10001)
if args[:1] == ['exec'] and 'unknown.invalid' in joined: print(403)
if args[:1] == ['exec'] and 'wget' in joined: print('wget: server returned error: HTTP/1.1 502 Bad Gateway')
if args[:1] == ['run'] and 'tools/catalog_check.py' in joined: sys.exit(1)
""")
        process = self.execute('image')
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        self.assertTrue(any(x[:2] == ['docker', 'run'] and 'tools/catalog_check.py' in ' '.join(x) for x in calls),
                        'the stage never ran the check in the image')
        self.assertNotEqual(process.returncode, 0, process.stdout + process.stderr)

    def test_image_gate_fails_when_an_image_runs_as_root(self):
        self.fake('docker', "if args[:1] == ['inspect']: print('true')\nif args[:1] == ['exec'] and ' '.join(args).endswith('id -u'): print(0)\n")
        process = self.execute('image')
        self.assertNotEqual(process.returncode, 0)
        self.assertIn('runs as root', process.stderr)

    def test_image_gate_writes_the_digest_table_to_the_step_summary_when_set(self):
        summary = self.root / 'summary.md'
        self.environment['GITHUB_STEP_SUMMARY'] = str(summary)
        process = self.execute('image')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertIn('| liwan-guard:ci-123 |', summary.read_text())
        self.assertNotIn('| Image |', process.stdout)

    def trivy_report(self, severity, count=1):
        return {'Results': [{'Vulnerabilities': [
            {'VulnerabilityID': 'CVE-2099-%d' % n, 'PkgName': 'libfake', 'InstalledVersion': '1.0',
             'FixedVersion': '1.1', 'Severity': severity} for n in range(count)]}]}

    def all_trivy_runs(self):
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        return [x for x in calls if x[0] == 'trivy-run']

    def trivy_runs(self):
        return [x for x in self.all_trivy_runs() if 'cyclonedx' not in x]

    def sbom_runs(self):
        return [x for x in self.all_trivy_runs() if 'cyclonedx' in x]

    def test_image_gate_writes_a_cyclonedx_sbom_for_every_image(self):
        sbom_dir = self.root / 'sbom'
        self.environment['LIWAN_SBOM_DIR'] = str(sbom_dir)
        process = self.execute('image')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        names = ('liwan-odoo', 'liwan-control-plane', 'liwan-vendor-admin', 'liwan-web', 'liwan-proxy', 'liwan-guard', 'liwan-ai-service',
                 'liwan-ai-egress', 'liwan-odoo-mail')
        self.assertEqual([x[1] for x in self.sbom_runs()], ['%s:ci-123' % name for name in names])
        for name in names:
            document = json.loads((sbom_dir / (name + '.cdx.json')).read_text())
            self.assertEqual(document, {'bomFormat': 'CycloneDX', 'component': name + ':ci-123'})
        for run in self.sbom_runs():
            self.assertEqual(run[run.index('--format') + 1], 'cyclonedx')
            self.assertRegex(next(a for a in run if a.startswith('aquasec/trivy:')), r'^aquasec/trivy:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}$')

    def test_image_gate_fails_when_an_sbom_cannot_be_produced(self):
        self.environment['TRIVY_FAKE'] = json.dumps({'liwan-guard:ci-123': {'sbom_exit': 1}})
        process = self.execute('image')
        self.assertNotEqual(process.returncode, 0)
        self.assertIn('liwan-guard:ci-123 sbom failed', process.stderr)
        self.assertEqual(len(self.trivy_runs()), 9)

    def test_image_gate_scans_every_image_with_the_pinned_scanner_and_reports_counts(self):
        self.environment['TRIVY_FAKE'] = json.dumps({'liwan-web:ci-123': {'report': self.trivy_report('HIGH', 2)}})
        summary = self.root / 'summary.md'
        self.environment['GITHUB_STEP_SUMMARY'] = str(summary)
        process = self.execute('image')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        runs = self.trivy_runs()
        tags = ['liwan-%s:ci-123' % n for n in ('odoo', 'control-plane', 'vendor-admin', 'web', 'proxy', 'guard', 'ai-service', 'ai-egress', 'odoo-mail')]
        self.assertEqual([x[1] for x in runs], tags)
        for run in runs:
            with self.subTest(image=run[1]):
                self.assertEqual(run[run.index('--name') + 1], 'liwan-ci-123-trivy')
                scanner = next(a for a in run if a.startswith('aquasec/trivy:'))
                self.assertRegex(scanner, r'^aquasec/trivy:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}$')
                self.assertNotIn('/var/run/docker.sock:/var/run/docker.sock', run)
                self.assertEqual(run[run.index('--input') + 1], '/tmp/image.tar')
                self.assertEqual(run[run.index('--severity') + 1], 'HIGH,CRITICAL')
                self.assertIn('--ignore-unfixed', run)
                self.assertEqual(run[run.index('--exit-code') + 1], '0')
        self.assertIn(['docker', 'volume', 'rm', '-f', 'liwan-ci-123-trivy-cache'], [
            json.loads(line) for line in self.calls.read_text().splitlines()])
        text = summary.read_text()
        self.assertIn('| liwan-web:ci-123 | 0 | 2 |', text)
        self.assertIn('| liwan-guard:ci-123 | 0 | 0 |', text)
        self.assertIn('liwan-web:ci-123: HIGH CVE-2099-0 libfake 1.0 -> fixed in 1.1', process.stderr)

    def test_image_gate_appends_the_listed_findings_to_the_findings_file_when_set(self):
        findings = self.root / 'scan-findings.txt'
        self.environment['TRIVY_FAKE'] = json.dumps({'liwan-web:ci-123': {'report': self.trivy_report('HIGH', 2)},
                                                     'liwan-guard:ci-123': {'report': self.trivy_report('CRITICAL')}})
        process = self.execute('image')
        self.assertNotEqual(process.returncode, 0)
        self.assertFalse(findings.exists())
        self.environment['LIWAN_SCAN_FINDINGS'] = str(findings)
        process = self.execute('image')
        self.assertNotEqual(process.returncode, 0)
        lines = ['liwan-web:ci-123: HIGH CVE-2099-0 libfake 1.0 -> fixed in 1.1',
                 'liwan-web:ci-123: HIGH CVE-2099-1 libfake 1.0 -> fixed in 1.1',
                 'liwan-guard:ci-123: CRITICAL CVE-2099-0 libfake 1.0 -> fixed in 1.1']
        self.assertEqual(findings.read_text().splitlines(), lines)
        for line in lines:
            self.assertIn(line, process.stderr)

    def test_image_gate_fails_on_a_critical_finding_after_scanning_every_image(self):
        self.environment['TRIVY_FAKE'] = json.dumps({'liwan-web:ci-123': {'report': self.trivy_report('CRITICAL')}})
        process = self.execute('image')
        self.assertNotEqual(process.returncode, 0)
        self.assertIn('liwan-web:ci-123 has 1 CRITICAL vulnerabilities with a fix available', process.stderr)
        self.assertIn('| liwan-web:ci-123 | 1 | 0 |', process.stdout)
        self.assertEqual(len(self.trivy_runs()), 9)

    def test_image_gate_fails_on_a_high_finding_when_high_blocks(self):
        self.environment['LIWAN_IMAGE_BLOCK_HIGH'] = '1'
        self.environment['TRIVY_FAKE'] = json.dumps({'liwan-web:ci-123': {'report': self.trivy_report('HIGH')}})
        process = self.execute('image')
        self.assertNotEqual(process.returncode, 0)
        self.assertIn('liwan-web:ci-123 has 1 HIGH vulnerabilities with a fix available', process.stderr)
        self.assertEqual(len(self.trivy_runs()), 9)

    def test_image_gate_fails_with_a_message_when_the_scanner_errors(self):
        self.environment['TRIVY_FAKE'] = json.dumps({'liwan-proxy:ci-123': {'exit': 1, 'report': {}}})
        process = self.execute('image')
        self.assertNotEqual(process.returncode, 0)
        self.assertIn('liwan-proxy:ci-123 scan failed: trivy exited with an error', process.stderr)
        self.assertIn('| liwan-proxy:ci-123 | scan error | scan error |', process.stdout)
        self.assertEqual(len(self.trivy_runs()), 9)

    def test_image_gate_fails_when_the_scanner_report_is_unreadable(self):
        self.fake('docker', """
joined = ' '.join(args)
if args[:1] == ['inspect']: print('healthy' if 'Health' in joined else 'true')
if args[:1] == ['exec'] and joined.endswith('id -u'): print(10001)
if args[:1] == ['exec'] and 'unknown.invalid' in joined: print(403)
if args[:1] == ['exec'] and 'wget' in joined: print('HTTP/1.1 502 Bad Gateway')
if args[:2] == ['image', 'inspect']: print('sha256:' + args[-1])
if args[:1] == ['start'] and args[-1] == 'liwan-ci-123-trivy': print('not json')
""")
        process = self.execute('image')
        self.assertNotEqual(process.returncode, 0)
        self.assertIn('scan failed: unreadable trivy report', process.stderr)

    def test_image_gate_waits_for_hardened_proxy_healthcheck_and_fails_when_not_healthy(self):
        process = self.execute('image')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        proxy_run = next(
            x for x in calls
            if x[:3] == ['docker', 'run', '-d'] and x[x.index('--name') + 1] == 'liwan-ci-123-proxy-hardened'
        )
        self.assertEqual(
            proxy_run[proxy_run.index('--health-cmd') + 1],
            'wget -q -T 3 -O /dev/null http://127.0.0.1:2019/reverse_proxy/upstreams',
        )
        health_inspects = [
            x for x in calls
            if x[:2] == ['docker', 'inspect'] and x[-1] == 'liwan-ci-123-proxy-hardened' and 'Health' in ' '.join(x)
        ]
        self.assertTrue(health_inspects)

        self.fake('sleep', '')
        for status in ('unhealthy', 'starting', 'none'):
            with self.subTest(status=status):
                self.fake('docker', f"""
joined = ' '.join(args)
if args[:1] == ['inspect']: print({status!r} if 'Health' in joined else 'true')
if args[:1] == ['exec'] and joined.endswith('id -u'): print(10001)
if args[:1] == ['exec'] and 'unknown.invalid' in joined: print(403)
if args[:1] == ['exec'] and 'wget' in joined: print('HTTP/1.1 502 Bad Gateway')
""")
                failed = self.execute('image')
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn(f'hardened proxy is not healthy (status: {status})', failed.stderr)


class TestE2EOdooStage(unittest.TestCase):
    """The real-Odoo stage's own wiring: the browser's host decides which socket carries the session."""

    def test_the_websocket_uses_the_host_the_specs_browse(self):
        script = commands('e2e-odoo')
        # An Odoo socket reaches the session cookie only on the host that set it; the specs browse localhost.
        self.assertIn('E2E_BASE_URL="http://localhost:$WEB_PORT"', script)
        self.assertIn('export NUXT_PUBLIC_WS_URL="ws://localhost:$ODOO_PORT/websocket"', script)
        self.assertNotIn('NUXT_PUBLIC_WS_URL="ws://127.0.0.1', script)

    def test_the_timeouts_cover_a_production_build_and_a_server_push(self):
        # The stage waits on the Nuxt build, then on two servers; a short bound would fail a slow runner.
        self.assertIn('timeout-minutes: 60', (ROOT / '.github/workflows/ci.yml').read_text())


class TestE2EMockStage(unittest.TestCase):
    def run_script(self, *args):
        return subprocess.run(['bash', str(ROOT / 'deploy/ci/e2e-mock.sh'), *args], cwd=ROOT, env={**os.environ, 'MOCK_PORT': ''},
                              capture_output=True, text=True, check=False)

    def test_a_malformed_shard_is_refused_before_anything_runs(self):
        for args in (('--shard', '0/3'), ('--shard', '4/3'), ('--shard', '2'), ('--shard', 'a/b'), ('--shard', '02/3'),
                     ('--shard', '1/3/3'), ('--other',)):
            with self.subTest(args=args):
                process = self.run_script(*args)
                self.assertEqual(process.returncode, 2, process.stderr)
                self.assertNotIn('MOCK_PORT', process.stderr)

    def test_a_shard_flag_without_a_value_fails_loudly(self):
        for args in (('--shard',), ('--shard', '')):
            with self.subTest(args=args):
                process = self.run_script(*args)
                self.assertNotEqual(process.returncode, 0)
                self.assertIn('usage: e2e-mock.sh --shard k/N', process.stderr)

    def test_a_valid_shard_passes_the_validation(self):
        process = self.run_script('--shard', '2/3')
        self.assertIn('MOCK_PORT', process.stderr)

    def test_the_main_specs_are_sharded_and_the_long_list_runs_in_the_last_shard_only(self):
        script = commands('e2e-mock')
        self.assertIn('npx playwright test ${SHARD:+--shard="$SHARD"} "${SPECS[@]}"', script)
        guard = 'if [ -n "$SHARD" ] && [ "${SHARD%/*}" != "${SHARD#*/}" ]; then'
        self.assertEqual(script.count(guard), 1)
        self.assertLess(script.index(guard), script.index('ci-mock-long-list-specs.txt'))
        self.assertGreater(script.index(guard), script.index('"${SPECS[@]}"'))
        self.assertLess(script.index('exit 0', script.index(guard)), script.index('ci-mock-long-list-specs.txt'))

    def test_the_tenant_isolation_checks_run_once_in_the_first_shard(self):
        script = commands('e2e-mock')
        self.assertIn('if [ -n "$SHARD" ] && [ "${SHARD%/*}" != 1 ]; then FIRST_SHARD=false; fi', script)
        # Once before a non-last shard exits, once after the long list of the unsharded (or one-shard) run.
        self.assertEqual(script.count('if [ "$FIRST_SHARD" = true ]; then tenancy_isolation; fi'), 2)
        self.assertIn('deploy/ci/lib/tenancy-isolation.sh', script)


class TestRtlStoriesStage(unittest.TestCase):
    def run_script(self, *args):
        return subprocess.run(['bash', str(ROOT / 'deploy/ci/rtl-stories.sh'), *args], cwd=ROOT,
                              capture_output=True, text=True, check=False)

    def test_a_malformed_shard_is_refused_before_anything_runs(self):
        for args in (('--shard', '0/4'), ('--shard', '5/4'), ('--shard', '2'), ('--shard', 'a/b'), ('--shard', '02/4'),
                     ('--shard', '1/4/4'), ('--other',)):
            with self.subTest(args=args):
                process = self.run_script(*args)
                self.assertEqual(process.returncode, 2, process.stderr)
                self.assertNotIn('npm', process.stderr)

    def test_a_shard_flag_without_a_value_fails_loudly(self):
        for args in (('--shard',), ('--shard', '')):
            with self.subTest(args=args):
                process = self.run_script(*args)
                self.assertNotEqual(process.returncode, 0)
                self.assertIn('usage: rtl-stories.sh --shard k/N', process.stderr)

    def test_the_shard_reaches_playwright_through_the_test_script(self):
        self.assertIn('npm run test:rtl ${SHARD:+-- --shard="$SHARD"}', commands('rtl-stories'))


class TestVendorAdminStage(unittest.TestCase):
    def test_vendor_admin_stage_prepares_lints_tests_and_builds(self):
        script = commands('vendor-admin')
        order = [script.index(command) for command in ('npx nuxt prepare', 'npm run lint', 'npm run test', 'npm run build')]
        self.assertEqual(order, sorted(order))
        self.assertIn('cd apps/vendor-admin', script)

    def test_every_script_is_executable_bash_and_run_by_the_workflow(self):
        workflow = (ROOT / '.github/workflows/ci.yml').read_text()
        scripts = sorted(path for path in (ROOT / 'deploy/ci').glob('*.sh') if path.name != 'publish.sh')
        self.assertEqual(len(scripts), 15)  # the thirteen stages, main-alert and the full CI contract-fixtures job
        for script in scripts:
            with self.subTest(script=script.name):
                self.assertTrue(os.access(script, os.X_OK))
                self.assertTrue(script.read_text().startswith('#!/usr/bin/env bash\n'))
                self.assertIn('\nset -euo pipefail\n', script.read_text())
                self.assertIn('deploy/ci/' + script.name, workflow)


class TestPublishWorkflow(unittest.TestCase):
    """The publish workflow writes to the private registry with the workflow token: its trust boundary is fixed here."""
    path = ROOT / '.github/workflows/publish.yml'
    workflow = path.read_text()
    script = commands('publish')
    document = yaml.safe_load(workflow)
    jobs = document['jobs']
    pushing = ('build', 'build-arm64', 'release')

    def step(self, job, name):
        return next(step for step in self.jobs[job]['steps'] if step.get('name') == name)

    def function(self, name):
        return re.search(rf'(?ms)^{name}\(\) \{{\n(.*?)^\}}$', self.script).group(1)

    def runs(self, job, **values):
        """Whether the `if` of a job lets it run, for the given needs values (for example `needs.build.result='failure'`)."""
        condition = re.sub(r'^\$\{\{|\}\}$', '', str(self.jobs[job]['if']).strip()).strip()
        condition = condition.replace('!cancelled()', 'True').replace('&&', ' and ').replace('||', ' or ')
        condition = re.sub(r'needs\.[\w.-]+', lambda name: repr(values.get(name.group().replace('.', '_').replace('-', '_'))), condition)
        return bool(eval(condition, {'__builtins__': {}}))  # noqa: S307 - a boolean expression of literals from our own workflow

    def run_script(self, *args, **env):
        base = {'PATH': os.environ['PATH'], 'GITHUB_SHA': 'c' * 40, 'GITHUB_RUN_ID': '1', 'GITHUB_REPOSITORY': 'tariiq222/liwan',
                'GITHUB_SERVER_URL': 'https://github.com'}
        return subprocess.run(['bash', str(ROOT / 'deploy/ci/publish.sh'), *args], capture_output=True, text=True,
                              check=False, cwd=ROOT, env={**base, **env})

    def test_no_other_delivery_system_is_left_in_the_publish_path(self):
        old_forge, old_host = 'forge' + 'jo', 'git.liwanos' + '.com'
        self.assertFalse((ROOT / ('.' + old_forge)).exists())
        self.assertFalse((ROOT / 'deploy/ci/publish-zone').exists())
        for path in ('.github/workflows/publish.yml', 'deploy/ci/publish.sh', 'deploy/ci/lib/release_manifest.py',
                     'deploy/production-images.json', 'deploy/image_pins.py', 'deploy/test_ci_stages.py',
                     'deploy/test_image_pins.py'):
            text = (ROOT / path).read_text().lower()
            with self.subTest(path=path):
                self.assertNotIn(old_forge, text)
                self.assertNotIn(old_host, text)

    def test_it_runs_only_for_release_tags(self):
        self.assertEqual(self.document[True], {'push': {'tags': ['release/**']}})
        for forbidden in ('pull_request', 'pull_request_target', 'workflow_run', 'workflow_dispatch', 'issue_comment',
                          'schedule'):
            self.assertNotIn(forbidden, self.workflow)
        self.assertEqual(self.jobs['plan']['if'], "github.repository == 'tariiq222/liwan'")
        for name, job in self.jobs.items():
            self.assertTrue(name == 'plan' or 'plan' in job['needs'], name)  # every job waits for the guarded one

    def test_runners_are_github_hosted_and_each_leg_is_native(self):
        self.assertNotIn('self-hosted', self.workflow)
        self.assertEqual({job['runs-on'] for job in self.jobs.values()}, {'ubuntu-24.04', 'ubuntu-24.04-arm'})
        self.assertEqual(self.jobs['build']['runs-on'], 'ubuntu-24.04')  # the amd64 leg, unchanged
        self.assertEqual(self.jobs['build-arm64']['runs-on'], 'ubuntu-24.04-arm')  # the arm64 leg, a native arm runner
        for name in ('plan', 'release', 'notify-staging'):  # the jobs that build nothing stay on the x86_64 runner
            self.assertEqual(self.jobs[name]['runs-on'], 'ubuntu-24.04', name)
        # Emulation is rejected (4-10x slower than a native runner): no QEMU, no binfmt, no setup action, no platform input.
        for forbidden in ('qemu', 'binfmt', 'setup-qemu', 'docker/setup', 'emulat'):
            self.assertNotIn(forbidden, re.sub(r'(?m)^\s*#.*$', '', self.workflow).lower(), forbidden)

    def test_the_token_can_write_packages_only_in_the_jobs_that_push(self):
        self.assertEqual(self.document['permissions'], {'contents': 'read'})
        for name, job in self.jobs.items():
            with self.subTest(job=name):
                granted = job.get('permissions', self.document['permissions']).get('packages')
                self.assertEqual(granted == 'write', name in self.pushing)

    def test_the_two_build_legs_are_parallel_native_jobs_that_share_nothing(self):
        self.assertEqual([name for name in self.jobs if 'build' in name], ['build', 'build-arm64'])
        legs = (self.jobs['build'], self.jobs['build-arm64'])
        for leg in legs:
            self.assertNotIn('strategy', leg)  # two plain jobs, not a matrix: nothing derives a platform from an input
            self.assertNotIn('name', leg)
            self.assertEqual(leg['if'], "needs.plan.outputs.state == 'build'")
            self.assertEqual(leg['needs'], 'plan')  # neither leg waits for the other: they run in parallel
        # The arm64 leg runs the same steps, the same services and the same permissions as the amd64 one.
        for key in ('steps', 'services', 'permissions', 'timeout-minutes', 'if', 'needs'):
            self.assertEqual(legs[0][key], legs[1][key], key)
        self.assertNotIn('PUBLISH_PLATFORM', self.workflow)  # the platform is the script's, never an input
        # No cache, artifact or job-level concurrency group: the registry tag is the only thing the jobs hand on.
        for gone in ('actions/cache', 'upload-artifact', 'download-artifact', 'cache-from', 'cache-to'):
            self.assertNotIn(gone, self.workflow)
        for name, job in self.jobs.items():
            self.assertNotIn('concurrency', job, name)

    def test_the_release_job_runs_only_when_both_legs_succeeded(self):
        release = self.jobs['release']
        self.assertEqual(release['needs'], ['plan', 'build', 'build-arm64'])
        self.assertIn('-t "$anchor:$GITHUB_SHA"', self.function('release'))  # the document is written under the commit tag
        self.assertEqual(self.step('release', 'Publish the release document')['run'], 'deploy/ci/publish.sh release')
        self.assertNotIn('skipped', release['if'])  # a skipped leg can never let the document be written
        results = ('success', 'failure', 'cancelled', 'skipped')
        for amd64 in results:
            for arm64 in results:
                with self.subTest(build=amd64, arm64=arm64):
                    self.assertEqual(self.runs('release', needs_plan_outputs_state='build', needs_build_result=amd64,
                                               needs_build_arm64_result=arm64), amd64 == arm64 == 'success')
        for state in ('published', 'build-failed', None):
            self.assertFalse(self.runs('release', needs_plan_outputs_state=state, needs_build_result='success',
                                       needs_build_arm64_result='success'), state)

    def test_staging_is_told_only_for_a_published_document_or_a_finished_release(self):
        for plan, state, release, told in (('success', 'published', 'skipped', True), ('success', 'build', 'success', True),
                                           ('success', 'build', 'failure', False), ('success', 'build', 'skipped', False),
                                           ('success', 'build', 'cancelled', False), ('failure', 'published', 'skipped', False)):
            with self.subTest(plan=plan, state=state, release=release):
                self.assertEqual(self.runs('notify-staging', needs_plan_result=plan, needs_plan_outputs_state=state,
                                           needs_release_result=release), told)

    def test_only_a_release_tag_calls_a_hook_and_it_is_the_staging_one(self):
        staging = self.jobs['notify-staging']
        self.assertNotIn('refs/heads', staging['if'])
        self.assertEqual(sorted(set(re.findall(r'secrets\.(\w+)', str(staging)))),
                         ['GITHUB_TOKEN', 'LIWAN_STAGING_HOOK_TOKEN', 'LIWAN_STAGING_HOOK_URL'])
        self.assertEqual(staging['needs'], ['plan', 'release'])
        run = self.step('notify-staging', 'Tell staging a release is ready')['run']
        self.assertIn('curl -fs -X POST -H "Authorization: Bearer $HOOK_TOKEN" "$HOOK_URL" --connect-timeout 10 --max-time 30 \\\n', run)
        self.assertNotRegex(run, r'(?m)^[^#\n]*--retry')  # curl would resend a POST the panel may already have accepted
        self.assertIn('2> /dev/null', run)  # curl's own error names the host of the secret URL
        self.assertIn('for attempt in 1 2 3; do', run)
        self.assertIn("-w '%{http_code} %{time_pretransfer}'", run)
        self.assertIn('[[ "$pretransfer" =~ ^0(\\.0+)?$ ]]', run)  # what counts as never sent
        self.assertIn('[ "$status" -eq 0 ] && [[ "$code" == 2?? ]]', run)  # a redirect started no job
        # Resent only when never sent or answered 502/503, and never when curl could not use the address.
        self.assertIn('[[ "$status" == [23] ]] || { [ "$sent" = true ] && [[ "$code" != 50[23] ]]; }', run)
        self.assertIn('ARE published, but staging was NOT told', run)
        self.assertIn('A7. Openship job and hook', run)
        self.assertEqual(staging['timeout-minutes'], 5)
        self.assertNotIn('--data', run)
        self.assertNotIn('-d ', run)
        self.assertIn('exit 1', run)
        self.assertNotIn('echo "$HOOK', run)

    def test_hook_secrets_require_a_successful_document_admission(self):
        job = self.jobs['notify-staging']
        steps = job['steps']
        send = self.step('notify-staging', 'Tell staging a release is ready')
        gate = next((step for step in steps if step.get('id') == 'admission'), None)
        self.assertIsNotNone(gate, 'published and fresh releases currently expose hook secrets without admission')
        self.assertLess(steps.index(gate), steps.index(send))
        self.assertEqual(gate['run'], 'deploy/ci/publish.sh check-staging')
        self.assertEqual(send['if'], "${{ success() && steps.admission.outcome == 'success' }}")
        self.assertEqual(job['permissions'], {'contents': 'read', 'packages': 'read'})
        for step in steps:
            if step is not send:
                self.assertNotIn('LIWAN_STAGING_HOOK', str(step))
        checkout = next(step for step in steps if step.get('uses', '').startswith('actions/checkout@'))
        self.assertFalse(checkout['with']['persist-credentials'])
        self.assertEqual(checkout['with']['fetch-depth'], 0)

    def test_no_job_or_step_refers_to_a_development_hook_and_every_need_exists(self):
        self.assertFalse([name for name in self.jobs if 'development' in name])
        self.assertNotRegex(self.workflow, r'(?i)development')
        for name, job in self.jobs.items():
            needs = job.get('needs', [])
            for need in [needs] if isinstance(needs, str) else needs:
                with self.subTest(job=name, need=need):
                    self.assertIn(need, self.jobs)

    def test_no_production_secret_hook_or_target_exists(self):
        for text in (self.workflow, self.script):
            self.assertNotIn('PRODUCTION', text)
            self.assertNotRegex(text, r'(?i)production.{0,20}hook|hook.{0,20}production')
        self.assertEqual(sorted(set(re.findall(r'secrets\.(\w+)', self.workflow))),
                         ['GITHUB_TOKEN', 'LIWAN_STAGING_HOOK_TOKEN', 'LIWAN_STAGING_HOOK_URL'])

    def test_a_secret_is_mapped_through_env_never_expanded_in_a_script_or_a_url(self):
        for name, job in self.jobs.items():
            for step in job['steps']:
                with self.subTest(job=name, step=step.get('name')):
                    self.assertNotIn('secrets.', step.get('run', ''))
        self.assertNotRegex(self.workflow, r'https://[^\s/]*\$\{\{|://[^/\s]*:[^/\s]*@')
        login = self.function('login')
        self.assertIn('--password-stdin', login)
        self.assertNotIn('--password ', self.script + self.workflow)

    def test_every_action_is_a_first_party_one_pinned_by_commit(self):
        uses = re.findall(r'(?m)^\s*(?:-\s*)?uses:\s*(\S+)', self.workflow)
        self.assertTrue(uses)
        for action in uses:
            self.assertRegex(action, r'^actions/[a-z-]+@[0-9a-f]{40}$')

    def test_runs_queue_per_commit_and_nothing_is_superseded(self):
        self.assertEqual(self.document['concurrency'], {'group': 'publish-${{ github.sha }}', 'cancel-in-progress': False})
        for gone in ('superseded', 'is_main', 'remote_head'):
            self.assertNotIn(gone, self.script)

    def test_a_tag_is_refused_unless_its_commit_is_in_main_and_it_is_a_release_tag(self):
        check = self.function('check')
        self.assertIn('require_in_main', check)
        self.assertIn('git merge-base --is-ancestor "$GITHUB_SHA" origin/main', self.function('require_in_main'))
        self.assertEqual(self.jobs['plan']['steps'][0]['with']['fetch-depth'], 0)
        for ref in ('refs/heads/main', 'refs/heads/feature', 'refs/tags/v1', 'refs/tags/release/19.0.1', 'refs/tags/release/19.0.1.2.x'):
            with self.subTest(ref=ref):
                process = self.run_script('check', GITHUB_REF=ref)
                self.assertEqual(process.returncode, 1)
                self.assertIn('release/19.0.X.Y.Z tags only', process.stderr)

    def test_every_command_that_touches_images_refuses_a_branch_ref(self):
        for command in ('check', 'build', 'push', 'release'):
            with self.subTest(command=command):
                process = self.run_script(command, GITHUB_REF='refs/heads/main')
                self.assertEqual(process.returncode, 1)
                self.assertIn('release/19.0.X.Y.Z tags only', process.stderr)

    def test_the_hook_waits_for_a_finished_release_or_an_already_complete_one(self):
        condition = self.jobs['notify-staging']['if']
        self.assertIn("needs.plan.outputs.state == 'published'", condition)
        self.assertIn("needs.release.result == 'success'", condition)
        for name in ('build', 'build-arm64', 'release'):
            self.assertIn("needs.plan.outputs.state == 'build'", self.jobs[name]['if'])
        self.assertIn('state published', self.function('check'))

    def test_nothing_reaches_the_registry_before_the_scan(self):
        build = self.function('build')
        self.assertIn('--load -t "$tag"', build)
        self.assertIn('tag="$(platform_tag "$image" "$platform")"', build)
        self.assertIn('LIWAN_IMAGE_PREBUILT=1 deploy/ci/image.sh', build)
        for forbidden in ('docker build ', 'push', 'imagetools create'):
            self.assertNotIn(forbidden, build)
        push = self.function('push')
        self.assertIn('docker push --quiet "$tag"', push)
        self.assertIn('tag="$(platform_tag "$image" "$platform")"', push)
        self.assertNotIn('image.sh', push)
        for leg in ('build', 'build-arm64'):
            steps = [step.get('name') for step in self.jobs[leg]['steps']]
            self.assertLess(steps.index('Build and scan the images'), steps.index('Push the images'), leg)
            scan = self.jobs[leg]['steps'][steps.index('Build and scan the images')]
            self.assertEqual(scan['env'], {'LIWAN_IMAGE_BLOCK_HIGH': '1'}, leg)
        daily = (ROOT / '.github/workflows/image-scan.yml').read_text()
        self.assertIn("\n  LIWAN_IMAGE_BLOCK_HIGH: '1'\n", daily)

    def test_the_pushed_tag_is_checked_against_the_pushed_digest_not_trusted(self):
        push = self.function('push')
        self.assertIn('digest="$(manifest_digest "$tag")"', push)
        self.assertIn('holds $digest, not the image this run pushed', push)
        self.assertIn('--platforms "$work/platforms.json"', self.function('release'))

    def test_the_release_document_is_a_scratch_image_with_exactly_one_file(self):
        release = self.function('release')
        self.assertIn("printf 'FROM scratch\\nCOPY release.json /release.json\\n'", release)
        self.assertIn('anchor="$(registry)/liwan-release"', release)
        self.assertIn('--platform "$PRIMARY_PLATFORM" --provenance=false --push -t "$anchor:$GITHUB_SHA"', release)
        # The carrier, `images` of the document and the finality check use one platform, named once; both platforms are
        # published, and the build leg's own platform comes from the machine, never from an input.
        self.assertEqual(re.findall(r'(?m)^PRIMARY_PLATFORM=(.*)$', self.script), ['linux/amd64'])
        self.assertEqual(re.findall(r'(?m)^PLATFORMS=(.*)$', self.script), ['(linux/amd64 linux/arm64)'])
        self.assertEqual(re.findall(r'(?m)^PLATFORM=', self.script), [])
        for gone in ('DOCUMENT_PLATFORMS', 'arch_tag', 'imagetools create', 'PUBLISH_PLATFORM', 'require_native'):
            self.assertNotIn(gone, re.sub(r'(?m)^#.*$', '', self.script), gone)

    def test_the_arm64_images_are_tagged_apart_and_no_index_joins_them(self):
        tag = self.function('platform_tag')
        self.assertIn('"$PRIMARY_PLATFORM") printf \'%s:%s\' "$1" "$GITHUB_SHA"', tag)  # amd64 keeps <image>:<commit>
        self.assertIn("printf '%s:%s-%s' \"$1\" \"$GITHUB_SHA\" \"${2#linux/}\"", tag)  # the others are <image>:<commit>-<arch>
        self.assertIn("x86_64) printf 'linux/amd64'", self.function('build_platform'))
        self.assertIn("aarch64|arm64) printf 'linux/arm64'", self.function('build_platform'))
        self.assertIn('--platform "$platform"', self.function('build'))
        self.assertNotIn('imagetools create', self.script)
        self.assertNotIn('docker manifest', self.script)

    def test_builds_are_native_never_emulated(self):
        for forbidden in ('qemu', 'binfmt'):
            self.assertNotIn(forbidden, self.workflow.lower())
            self.assertNotIn(forbidden, self.script.lower())
        self.assertIn('--platform "$platform"', self.function('build'))
        self.assertRegex(self.script, r'BUILDKIT_IMAGE="moby/buildkit:v0\.18\.2@sha256:[0-9a-f]{64}"')

    def test_the_script_is_bash_and_prints_its_plan_without_touching_docker(self):
        self.assertTrue(os.access(ROOT / 'deploy/ci/publish.sh', os.X_OK))
        self.assertTrue(self.script.startswith('#!/usr/bin/env bash\n'))
        self.assertIn('\nset -euo pipefail\n', self.script)
        plan = subprocess.run(['bash', str(ROOT / 'deploy/ci/publish.sh'), 'plan'], capture_output=True, text=True,
                              check=True, cwd=ROOT)
        self.assertIn('registry: ghcr.io/tariiq222', plan.stdout)
        self.assertIn('image: ghcr.io/tariiq222/liwan-odoo (docker build -f deploy/odoo/Dockerfile .', plan.stdout)
        # The control plane and the vendor console run in the production stack, so they are published too.
        self.assertIn('image: ghcr.io/tariiq222/liwan-control-plane (docker build -f deploy/control-plane/Dockerfile .', plan.stdout)
        self.assertIn('image: ghcr.io/tariiq222/liwan-vendor-admin (docker build -f apps/vendor-admin/Dockerfile .', plan.stdout)
        # The customer images build their own Dockerfile stage (the vendor stage is not published until the vendor builds are released).
        for reference, dockerfile, target in (('liwan-odoo', 'deploy/odoo/Dockerfile', 'customer'),
                                              ('liwan-web', 'apps/web/Dockerfile', 'customer')):
            line = next(line for line in plan.stdout.splitlines() if line.startswith(f'image: ghcr.io/tariiq222/{reference} '))
            self.assertIn(f'docker build -f {dockerfile} .', line)
            self.assertTrue(line.endswith(f'target: {target})'), line)
        for argv in (['nope'], ['promote']):
            usage = subprocess.run(['bash', str(ROOT / 'deploy/ci/publish.sh'), *argv], capture_output=True, text=True,
                                   check=False, cwd=ROOT)
            self.assertEqual(usage.returncode, 2)


class TestPublishNotification(unittest.TestCase):
    """Execute the real send script; the transport boundary is a local executable, never a webhook."""
    def test_send_retries_only_when_never_sent_or_answered_502_503(self):
        document = yaml.safe_load((ROOT / '.github/workflows/publish.yml').read_text())
        step = next(step for step in document['jobs']['notify-staging']['steps']
                    if step.get('name') == 'Tell staging a release is ready')
        cases = ((0, '200', '0.1', 1, 0), (22, '502', '0.1', 3, 1), (22, '503', '0.1', 3, 1),
                 (7, '000', '0', 3, 1), (22, '500', '0.1', 1, 1), (22, '504', '0.1', 1, 1),
                 (28, '000', '0.1', 1, 1), (0, '302', '0.1', 1, 1), (3, '000', '0', 1, 1))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            curl = root / 'curl'
            curl.write_text('#!/bin/sh\nprintf "call\\n" >> "$STUB_CALLS"\n'
                            'printf "%s %s" "$STUB_CODE" "$STUB_PRETRANSFER"\nexit "$STUB_EXIT"\n')
            curl.chmod(0o755)
            sleep = root / 'sleep'
            sleep.write_text('#!/bin/sh\nexit 0\n')
            sleep.chmod(0o755)
            for status, code, pretransfer, count, exit_code in cases:
                with self.subTest(status=status, code=code, pretransfer=pretransfer):
                    calls = root / 'calls'
                    calls.write_text('')
                    result = subprocess.run(['bash', '-c', step['run']], capture_output=True, text=True,
                        env={'PATH': f'{root}:{os.environ["PATH"]}', 'HOOK_URL': 'https://hook.invalid/never-contact',
                             'HOOK_TOKEN': 'synthetic-hook-value', 'STUB_CALLS': str(calls), 'STUB_EXIT': str(status),
                             'STUB_CODE': code, 'STUB_PRETRANSFER': pretransfer})
                    self.assertEqual(result.returncode, exit_code, result.stdout + result.stderr)
                    self.assertEqual(len(calls.read_text().splitlines()), count)
                    self.assertNotIn('synthetic-hook-value', result.stdout + result.stderr)
                    self.assertNotIn('https://hook.invalid', result.stdout + result.stderr)
                    self.assertNotIn('start it by hand', result.stdout)


class TestPublishScriptExecution(unittest.TestCase):
    """Runs publish.sh check, build, push and release against a stub docker and curl and a local git repository standing in for GitHub."""
    tag = 'refs/tags/release/19.0.1.0.0'
    docker_stub = r"""#!/usr/bin/env bash
echo "docker $*" >> "$STUB_LOG"
case "$1 $2 $3" in
  "buildx imagetools inspect")
    ref="$4"
    # STUB_MISSING_TAG: a glob of the image tags the registry does not hold.
    if [ -n "${STUB_MISSING_TAG:-}" ] && [[ "$ref" == $STUB_MISSING_TAG ]]; then echo "ERROR: $ref: not found" >&2; exit 1; fi
    if [[ "$ref" == *liwan-release:* ]]; then
      case "${STUB_ANCHOR:-missing}" in
        missing) echo "ERROR: $ref: not found" >&2; exit 1 ;;
        unknown) echo "ERROR: $ref: manifest unknown" >&2; exit 1 ;;
        denied) echo "ERROR: denied: permission_denied" >&2; exit 1 ;;
        *) echo '{}'; exit 0 ;;
      esac
    fi
    if [ "${6:-}" = '{{json .Image}}' ]; then
      # The os/architecture of image@digest: arm64 when the digest is that of the image's <commit>-arm64 tag, else amd64.
      # STUB_ARM_REPORTS / STUB_AMD_REPORTS: the architecture an arm64 / amd64 digest claims instead (a wrong-arch image).
      image="${ref%@*}"; arch=amd64
      [ "${ref#*@}" = "sha256:$(printf '%s' "$image:$GITHUB_SHA-arm64" | shasum -a 256 | cut -d' ' -f1)" ] && arch=arm64
      if [ "$arch" = arm64 ]; then arch="${STUB_ARM_REPORTS:-arm64}"; else arch="${STUB_AMD_REPORTS:-amd64}"; fi
      # STUB_PLATFORM_READ_FAILS: the registry does not answer for the platform of an image.
      [ -z "${STUB_PLATFORM_READ_FAILS:-}" ] || { echo "ERROR: $ref: cannot read" >&2; exit 1; }
      echo "{\"os\":\"linux\",\"architecture\":\"$arch\"}"; exit 0
    fi
    # STUB_SAME_DIGEST: the -arm64 tag of an image holds the same manifest as its commit tag.
    [ -z "${STUB_SAME_DIGEST:-}" ] || ref="${ref%-arm64}"
    echo "{\"digest\":\"sha256:$(printf '%s' "$ref" | shasum -a 256 | cut -d' ' -f1)\"}"; exit 0 ;;
  "image inspect --format")
    tag="${@: -1}"
    echo "${tag%:*}@sha256:$(printf '%s' "$tag" | shasum -a 256 | cut -d' ' -f1)"; exit 0 ;;
  "create "*)
    [ -z "${STUB_CREATE_FAILS:-}" ] || { echo "ERROR: cannot create" >&2; exit 1; }
    # STUB_CARRIER_PLATFORMS: the platforms the carrier image holds (a carrier published before the build moved to amd64 holds linux/arm64 alone).
    platform=""; for arg in "$@"; do [ "${prev:-}" = --platform ] && platform="$arg"; prev="$arg"; done
    case ",${STUB_CARRIER_PLATFORMS-linux/amd64}," in *",$platform,"*) ;; *) echo "ERROR: no matching manifest for $platform" >&2; exit 1 ;; esac
    # A local store: an image already in it is not refreshed by a buildx --push, only by a forced pull.
    registry="$STUB_DOCDIR"
    [ -f "$STUB_OUT/release.json" ] && registry="${STUB_AFTER_WRITE_DOCDIR:-$STUB_OUT}"
    if [[ " $* " == *" --pull always "* ]] || [ ! -f "$STUB_LOCAL/release.json" ]; then cp "$registry/release.json" "$STUB_LOCAL/release.json"; fi
    echo cid-1; exit 0 ;;
  "cp "*) tar -cf - -C "$STUB_LOCAL" release.json; exit 0 ;;
  "buildx build"*)
    [ -z "${STUB_FAIL_BUILD:-}" ] || exit 1
    for arg in "$@"; do [ "${prev:-}" = --metadata-file ] && echo '{"containerimage.digest":"sha256:'$(printf '0%.0s' $(seq 64))'"}' > "$arg"; prev="$arg"; last="$arg"; done
    cp "$last/release.json" "$STUB_OUT/release.json"; exit 0 ;;
esac
exit 0
"""
    # The machine the build runs on: `uname -m` answers $STUB_MACHINE (an x86_64 runner unless a test says otherwise).
    uname_stub = r"""#!/usr/bin/env bash
if [ "$*" = -m ]; then echo "${STUB_MACHINE-x86_64}"; exit 0; fi
exec /usr/bin/uname "$@"
"""
    curl_stub = r"""#!/usr/bin/env bash
echo "curl $*" >> "$STUB_LOG"
for arg in "$@"; do url="$arg"; done
case "$url" in
  */actions/workflows/ci.yml/runs*)
    if [ -f "$STUB_CI_REFRESHED" ] && [ -n "${STUB_CI_NEXT_RUNS:-}" ]; then cat "$STUB_CI_NEXT_RUNS"
    else touch "$STUB_CI_REFRESHED"; cat "$STUB_CI_RUNS"; fi ;;
  */actions/runs/*/attempts/*/jobs*|*/actions/runs/*/jobs*) cat "$STUB_CI_JOBS" ;;
  *) name="${url##*/}"
     mode="${STUB_VISIBILITY:-private}"
     [ "$name" = "${STUB_ONLY_PACKAGE:-$name}" ] || mode=private
     case "$mode" in
       private|public|internal) echo "{\"visibility\":\"$mode\"}" ;;
       empty) echo '{}' ;;
       *) exit 22 ;;
     esac ;;
esac
"""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name)
        cls.root, cls.bin, cls.out, cls.log = root, root / 'bin', root / 'out', root / 'log'
        cls.bin.mkdir()
        cls.out.mkdir()
        for name, body in (('docker', cls.docker_stub), ('curl', cls.curl_stub), ('uname', cls.uname_stub)):
            (cls.bin / name).write_text(body)
            (cls.bin / name).chmod(0o755)
        checkout = root / 'checkout'
        tracked = subprocess.check_output(
            ['git', 'ls-files', '-z', '--', '.github/workflows/ci.yml', 'deploy/ci', 'deploy/odoo/ODOO_COMMIT',
             'deploy/image_pins.py', 'deploy/production-images.json', 'deploy/release', 'odoo-addons', 'tools',
             'apps/web/server/middleware/tenant-boundary.ts'], cwd=ROOT)
        for entry in os.fsdecode(tracked).split('\0')[:-1]:
            target = checkout / entry
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / entry, target)
        env = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
        def git(*args):
            return subprocess.check_output(['git', '-C', str(checkout), *args], text=True, env=env).strip()

        git('init', '--quiet', '-b', 'main')
        # A commit would start a repack in the background, which removes objects while migration_history clones them.
        git('config', 'maintenance.auto', 'false')
        commit = ('-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', 'commit', '--quiet')
        git(*commit, '--allow-empty', '-m', 'previous')
        cls.previous_sha = git('rev-parse', 'HEAD')
        git('add', '--force', '--all')
        git(*commit, '-m', 'main')
        cls.main_sha = git('rev-parse', 'HEAD')
        cls.other_sha = git('commit-tree', 'HEAD^{tree}', '-m', 'not in main')
        git('update-ref', 'refs/remotes/origin/main', cls.main_sha)
        git('remote', 'add', 'origin', str(checkout))
        cls.checkout = checkout
        cls.builds = [line.split('\t') for line in subprocess.run(
            [sys.executable, '-B', 'deploy/image_pins.py', '--print-builds'], capture_output=True, text=True, check=True,
            cwd=ROOT).stdout.splitlines() if not line.startswith('-')]

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def document(self, name, platforms):
        """/release.json of the main commit covering `platforms`, written to a folder named `name`."""
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        images, covered = {}, {}
        for number, (image, reference, *_) in enumerate(self.builds):
            amd, arm = ('sha256:' + format(number + 1, 'x') * 64, 'sha256:' + format(number + 1, 'x')[::-1] * 32 + 'b' * 32)
            covered[reference] = {platform: amd if platform.endswith('amd64') else arm for platform in platforms}
            images[reference] = f'{image}@{next(iter(covered[reference].values()))}'
        (folder / 'i.json').write_text(json.dumps(images))
        (folder / 'p.json').write_text(json.dumps(covered))
        process = subprocess.run([sys.executable, '-B', 'deploy/ci/lib/release_manifest.py', '--commit', self.main_sha,
                                  '--run-id', '1', '--images', str(folder / 'i.json'), '--platforms', str(folder / 'p.json')],
                                 capture_output=True, text=True, check=True, cwd=ROOT, env={**os.environ, 'PYTHONPATH': str(ROOT)})
        (folder / 'release.json').write_text(process.stdout)
        return folder, covered

    def ci_run(self, **changes):
        """A push run of main for the tagged commit, green unless a test changes it."""
        return workflow_run(self.main_sha, **changes)

    def ci_jobs(self, run=None, omit=(), **conclusions):
        jobs = workflow_jobs(self.ci_run() if run is None else run, omit=omit, **conclusions)
        return {'total_count': len(jobs), 'jobs': jobs}

    def run_publish(self, command, ref='', anchor='missing', docs=None, sha=None, ci_runs=None, ci_jobs=None,
                    next_runs=None, **env):
        for path in (self.out, ):
            for old in path.glob('*'):
                old.unlink()
        self.log.write_text('')
        (self.root / 'github_output').write_text('')
        shutil.rmtree(self.root / 'local', ignore_errors=True)
        (self.root / 'local').mkdir()
        ci = self.root / 'ci'
        ci.mkdir(exist_ok=True)
        (ci / 'refreshed').unlink(missing_ok=True)
        (ci / 'runs.json').write_text(json.dumps(ci_runs if ci_runs is not None else workflow_runs(self.ci_run())))
        (ci / 'jobs.json').write_text(json.dumps(ci_jobs if ci_jobs is not None else self.ci_jobs()))
        if next_runs is not None:
            (ci / 'next-runs.json').write_text(json.dumps(next_runs))
            env['STUB_CI_NEXT_RUNS'] = str(ci / 'next-runs.json')
        args = [sha or self.main_sha] if command == 'verify-ci' else []
        completed = subprocess.run(
            ['bash', str(self.checkout / 'deploy/ci/publish.sh'), command, *args], capture_output=True, text=True,
            check=False, cwd=self.checkout,
            env={'PATH': f'{self.bin}:{os.environ["PATH"]}', 'HOME': str(self.root),
                 'GITHUB_REF': ref, 'GITHUB_SHA': sha or self.main_sha, 'GITHUB_OUTPUT': str(self.root / 'github_output'),
                 'GITHUB_TOKEN': 'token-value', 'GITHUB_ACTOR': 'actor', 'GITHUB_REPOSITORY': 'tariiq222/liwan',
                 'GITHUB_SERVER_URL': f'file://{self.root}/gh', 'GITHUB_RUN_ID': '7', 'STUB_LOG': str(self.log),
                 'STUB_ANCHOR': anchor, 'STUB_LOCAL': str(self.root / 'local'), 'STUB_DOCDIR': str(docs or self.root), 'STUB_OUT': str(self.out),
                 'STUB_CI_RUNS': str(ci / 'runs.json'), 'STUB_CI_JOBS': str(ci / 'jobs.json'),
                 'STUB_CI_REFRESHED': str(ci / 'refreshed'), **env})
        self.assertNotIn('token-value', completed.stdout + completed.stderr + self.log.read_text())
        return completed

    def outputs(self):
        return dict(line.split('=', 1) for line in (self.root / 'github_output').read_text().splitlines())

    def calls(self):
        return self.log.read_text().splitlines()

    def written_document(self):
        return json.loads((self.out / 'release.json').read_text()) if (self.out / 'release.json').exists() else None

    def accepted(self, document, required=('linux/amd64',)):
        return load_release_manifest().parse_release_document(json.dumps(document), self.main_sha, required)

    def staging_document(self, name='staging-online'):
        subprocess.run(['git', 'update-ref', self.tag, self.main_sha], cwd=self.checkout, check=True)
        self.addCleanup(subprocess.run, ['git', 'update-ref', '-d', self.tag], cwd=self.checkout,
                        check=True, capture_output=True)
        folder, _ = self.document(name, ['linux/amd64', 'linux/arm64'])
        document = json.loads((folder / 'release.json').read_text())
        release = document['release']
        release.update(mode='online', affectedServices=['web'], upgradeModules=[], installModules=[])
        release['compatibilityEvidence'] = {
            'reviewer': 'release-reviewer', 'reference': 'review-42', 'reviewedPaths': ['apps/web/server/middleware/tenant-boundary.ts'],
            **{key: True for key in ('apiCompatible', 'sessionCompatible', 'concurrentWritesCompatible',
                                     'jobsCompatible', 'aiCompatible')}}
        release['rollbackPolicy']['oldWritesCompatible'] = True
        (folder / 'release.json').write_text(json.dumps(document))
        return folder, document

    def test_staging_admission_accepts_only_reviewed_web_document_read_back_from_registry(self):
        folder, _ = self.staging_document()
        result = self.run_publish('check-staging', self.tag, anchor='present', docs=folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any(call.startswith('docker create ') for call in self.calls()))
        self.assertFalse(any('POST' in call or call.startswith('docker push ') for call in self.calls()))

    def test_staging_admission_rejects_ambiguous_or_malformed_tag_listings(self):
        folder, _ = self.staging_document('staging-ambiguous')
        listing = f'{self.main_sha}\t{self.tag}\n'
        module = load_release_manifest()
        for suffix in (listing, f'{self.other_sha}\t{self.tag}\n', 'not-a-listing\n'):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                module.staging_admission((folder / 'release.json').read_text(), self.main_sha, listing + suffix, self.tag)

    def test_staging_admission_refuses_an_untracked_source_file(self):
        folder, _ = self.staging_document('staging-untracked')
        unexpected = self.checkout / 'unexpected-source.py'
        unexpected.write_text('raise RuntimeError("must not be loaded")\n')
        try:
            result = self.run_publish('check-staging', self.tag, anchor='present', docs=folder)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('clean release commit', result.stderr)
            self.assertFalse(any('POST' in call for call in self.calls()))
        finally:
            unexpected.unlink()

    def test_staging_admission_refuses_an_old_or_moved_highest_tag(self):
        folder, _ = self.staging_document('staging-highest')
        tag = 'release/19.0.2.0.0'
        subprocess.run(['git', 'tag', tag, self.other_sha], cwd=self.checkout, check=True)
        try:
            result = self.run_publish('check-staging', self.tag, anchor='present', docs=folder)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('staging admission refused', result.stderr)
        finally:
            subprocess.run(['git', 'tag', '-d', tag], cwd=self.checkout, check=True, capture_output=True)
        result = self.run_publish('check-staging', self.tag, anchor='present', docs=folder, sha=self.previous_sha)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('clean release commit', result.stderr)

    def test_staging_admission_refuses_unsafe_documents_and_registry_errors_distinctly(self):
        for case in ('missing', 'corrupted', 'maintenance', 'migration', 'install', 'unknown-review',
                     'unreviewed', 'old-writes', 'cross-commit', 'non-web', 'partial', 'vendor',
                     'wrong-package', 'missing-package', 'missing-manifest-image', 'digest', 'same-platform-digest',
                     'malformed', 'denied', 'read-failed', 'duplicate', 'duplicate-rollback', 'nonfinite',
                     'missing-review-paths', 'unknown-evidence', 'mixed-paths', 'traversal', 'schema-bool'):
            with self.subTest(case=case):
                folder, document = self.staging_document('staging-' + case)
                release = document['release']
                env = {}
                anchor = 'present'
                if case == 'missing': anchor = 'missing'
                elif case == 'denied': anchor = 'denied'
                elif case == 'read-failed': env['STUB_CREATE_FAILS'] = '1'
                elif case == 'maintenance': release['mode'] = 'infrastructure_maintenance'
                elif case == 'missing-review-paths': release['compatibilityEvidence'].pop('reviewedPaths')
                elif case == 'unknown-evidence': release['compatibilityEvidence']['unknown'] = True
                elif case == 'mixed-paths': release['compatibilityEvidence']['reviewedPaths'].append('deploy/ci')
                elif case == 'traversal': release['compatibilityEvidence']['reviewedPaths'] = ['apps/web/../web/server']
                elif case == 'migration': release['upgradeModules'] = ['liwan_core']
                elif case == 'install': release['installModules'] = ['liwan_core']
                elif case in ('unknown-review', 'unreviewed'):
                    release['compatibilityEvidence']['reviewer'] = 'unknown' if case == 'unknown-review' else 'unreviewed-ci'
                elif case == 'old-writes': release['rollbackPolicy']['oldWritesCompatible'] = False
                elif case == 'cross-commit': document['commit'] = self.other_sha
                elif case == 'non-web': release['affectedServices'] = ['web', 'odoo']
                elif case == 'partial':
                    for covered in document['platforms'].values(): covered.pop('linux/arm64')
                elif case == 'vendor':
                    document['images']['liwan-web-vendor'] = document['images']['liwan-web'].replace('/liwan-web@', '/liwan-web-vendor@')
                    document['platforms']['liwan-web-vendor'] = document['platforms']['liwan-web']
                elif case == 'wrong-package': document['images']['liwan-web'] = document['images']['liwan-web'].replace('/liwan-web@', '/liwan-odoo@')
                elif case == 'missing-package':
                    del document['images']['liwan-caddy']; del document['platforms']['liwan-caddy']
                elif case == 'digest': document['platforms']['liwan-web']['linux/amd64'] = 'sha256:' + 'f' * 64
                elif case == 'malformed': document['release']['affectedServices'] = [{}]
                elif case == 'schema-bool': document['schemaVersion'] = True
                elif case == 'missing-manifest-image': del release['images']['ai']
                elif case == 'same-platform-digest':
                    document['platforms']['liwan-web']['linux/arm64'] = document['platforms']['liwan-web']['linux/amd64']
                text = json.dumps(document)
                if case == 'corrupted': text = '{'
                elif case == 'duplicate': text = text.replace('"mode": "online"', '"mode": "infrastructure_maintenance", "mode": "online"')
                elif case == 'duplicate-rollback': text = text.replace('"oldWritesCompatible": true', '"oldWritesCompatible": false, "oldWritesCompatible": true')
                elif case == 'nonfinite': text = text[:-1] + ', "extra": NaN}'
                (folder / 'release.json').write_text(text)
                for retry in range(2):
                    result = self.run_publish('check-staging', self.tag, anchor=anchor, docs=folder, **env)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('staging admission', result.stderr)
                    self.assertEqual('registry read failed' in result.stderr, case in ('denied', 'read-failed'))
                    self.assertFalse(any('POST' in call for call in self.calls()))
                    self.assertNotIn('::error::', result.stdout)

    def test_the_release_document_is_read_for_amd64_the_platform_of_the_carrier_image(self):
        folder, _ = self.document('amd64-carrier', ['linux/amd64'])
        self.run_publish('check', self.tag, anchor='present', docs=folder)
        creates = [call for call in self.calls() if call.startswith('docker create ')]
        self.assertTrue(creates)
        for call in creates:
            self.assertIn('--platform linux/amd64', call)

    def test_a_tag_without_a_document_is_built(self):
        self.assertEqual(self.run_publish('check', self.tag).returncode, 0)
        self.assertEqual(self.outputs(), {'state': 'build'})

    def test_a_branch_ref_is_refused_before_anything_is_read(self):
        process = self.run_publish('check', 'refs/heads/main')
        self.assertEqual(process.returncode, 1)
        self.assertIn('release/19.0.X.Y.Z tags only', process.stderr)
        self.assertEqual(self.outputs(), {})
        self.assertFalse(self.calls())

    def test_a_registry_answer_that_is_neither_found_nor_not_found_is_a_hard_failure(self):
        process = self.run_publish('check', self.tag, anchor='denied')
        self.assertEqual(process.returncode, 1)
        self.assertIn('cannot tell whether', process.stderr)
        self.assertEqual(self.outputs(), {})
        self.run_publish('check', self.tag, anchor='unknown')
        self.assertEqual(self.outputs()['state'], 'build')

    def test_an_existing_valid_document_that_records_amd64_is_final(self):
        # A commit published for amd64 stays as it is, and so would a document covering both. A rerun rebuilds
        # nothing, pushes nothing, writes nothing and still tells staging (state `published`).
        for name, platforms in (('amd-only', ['linux/amd64']), ('both', ['linux/arm64', 'linux/amd64'])):
            folder, _ = self.document(name, platforms)
            with self.subTest(document=name):
                self.run_publish('check', self.tag, anchor='present', docs=folder)
                self.assertEqual(self.outputs(), {'state': 'published'})
                for command in ('push', 'release'):
                    process = self.run_publish(command, self.tag, anchor='present', docs=folder, STUB_CARRIER_PLATFORMS='linux/arm64,linux/amd64')
                    self.assertEqual(process.returncode, 0, process.stderr)
                    self.assertIn('already published and final', process.stdout)
                    self.assertFalse([call for call in self.calls()
                                      if call.startswith(('docker buildx build', 'docker buildx imagetools create', 'docker push'))])
                    self.assertIsNone(self.written_document())

    def test_an_incomplete_or_invalid_document_is_not_final_and_is_built_again(self):
        # A document that is not JSON (a write cut short) and one that is not valid for this commit are replaced.
        garbage = self.root / 'garbage'
        garbage.mkdir(exist_ok=True)
        (garbage / 'release.json').write_text('{')
        other, _ = self.document('other-commit', ['linux/amd64'])
        document = json.loads((other / 'release.json').read_text())
        document['commit'] = 'e' * 40
        (other / 'release.json').write_text(json.dumps(document))
        for name, folder in (('not json', garbage), ('another commit', other)):
            with self.subTest(document=name):
                process = self.run_publish('check', self.tag, anchor='present', docs=folder)
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertEqual(self.outputs(), {'state': 'build'})

    def test_a_document_that_cannot_be_read_from_the_registry_is_never_replaced(self):
        # An unreadable document might be final: the run stops instead of treating it as absent. That includes the
        # carrier published before the build moved to amd64, which holds linux/arm64 alone.
        folder, _ = self.document('amd-only', ['linux/amd64'])
        for name, env in (('create fails', {'STUB_CREATE_FAILS': '1'}), ('arm64-only carrier', {'STUB_CARRIER_PLATFORMS': 'linux/arm64'})):
            for command in ('check', 'push', 'release'):
                with self.subTest(case=name, command=command):
                    process = self.run_publish(command, self.tag, anchor='present', docs=folder, **env)
                    self.assertEqual(process.returncode, 1)
                    self.assertIn('a document that may be final is not replaced', process.stderr)
                    self.assertEqual(self.outputs(), {})
                    self.assertFalse([call for call in self.calls()
                                      if call.startswith(('docker buildx build', 'docker push'))])

    def test_a_tag_whose_commit_is_not_in_main_is_refused(self):
        process = self.run_publish('check', self.tag, sha=self.other_sha)
        self.assertEqual(process.returncode, 1)
        self.assertIn('not in main', process.stderr)
        self.assertEqual(self.outputs(), {})

    def test_a_tag_on_a_commit_whose_ci_run_is_red_is_refused(self):
        process = self.run_publish('check', self.tag, ci_runs=workflow_runs(self.ci_run(conclusion='failure')))
        self.assertEqual(process.returncode, 1)
        self.assertIn('ci run 4242', process.stderr)
        self.assertIn('concluded failure', process.stderr)
        self.assertEqual(self.outputs(), {})
        self.assertFalse([call for call in self.calls() if call.startswith('docker buildx build')])

    def test_a_tag_on_a_commit_with_only_a_cancelled_ci_run_is_refused(self):
        process = self.run_publish('check', self.tag, ci_runs=workflow_runs(self.ci_run(conclusion='cancelled')))
        self.assertEqual(process.returncode, 1)
        self.assertIn('concluded cancelled', process.stderr)
        self.assertEqual(self.outputs(), {})

    def test_a_tag_on_a_commit_without_a_completed_ci_run_on_main_is_refused(self):
        for name, runs in (('in progress', workflow_runs(self.ci_run(status='in_progress', conclusion=None))),
                           ('other branch', workflow_runs(self.ci_run(head_branch='feature'))),
                           ('manual run of another branch',
                            workflow_runs(self.ci_run(event='workflow_dispatch', head_branch='feature'))),
                           ('other event', workflow_runs(self.ci_run(event='pull_request'))),
                           ('no run', workflow_runs())):
            with self.subTest(run=name):
                process = self.run_publish('check', self.tag, ci_runs=runs)
                self.assertEqual(process.returncode, 1)
                self.assertIn('wait for it to finish' if name == 'in progress' else 'no push or workflow_dispatch run of main',
                              process.stderr)
                self.assertEqual(self.outputs(), {})

    def test_a_green_run_of_another_commit_refuses_the_tag(self):
        process = self.run_publish('check', self.tag, ci_runs=workflow_runs(self.ci_run(head_sha=self.other_sha)))
        self.assertEqual(process.returncode, 1)
        self.assertIn(f'no push or workflow_dispatch run of main for {self.main_sha}', process.stderr)
        self.assertEqual(self.outputs(), {})

    def test_a_complete_manual_full_run_of_main_is_evidence_even_after_a_cancelled_push_run(self):
        cancelled = self.ci_run(id=4241, conclusion='cancelled', created_at='2026-11-30T00:00:00Z')
        manual = self.ci_run(event='workflow_dispatch')
        process = self.run_publish('check', self.tag, ci_runs=workflow_runs(manual, cancelled), ci_jobs=self.ci_jobs(manual))
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn('ci run 4242', process.stdout)
        self.assertEqual(self.outputs(), {'state': 'build'})
        requests = [call for call in self.calls() if '/actions/workflows/ci.yml/runs' in call]
        self.assertEqual(len(requests), 2)
        for call in requests:
            self.assertIn(f'/runs?head_sha={self.main_sha}&branch=main&per_page=100', call)

    def test_a_partial_manual_run_refuses_the_tag(self):
        run = self.ci_run(event='workflow_dispatch')
        jobs = partial_dispatch_jobs(run)
        process = self.run_publish('check', self.tag, ci_runs=workflow_runs(run),
                                   ci_jobs={'total_count': len(jobs), 'jobs': jobs})
        self.assertEqual(process.returncode, 1)
        self.assertIn('contract-fixtures', process.stderr)
        self.assertEqual(self.outputs(), {})

    def test_a_newer_run_that_is_not_green_blocks_an_older_green_one_of_the_other_event(self):
        for older_event, newer_event in (('push', 'workflow_dispatch'), ('workflow_dispatch', 'push')):
            older = self.ci_run(id=4241, event=older_event, created_at='2026-11-30T00:00:00Z')
            for conclusion in ('cancelled', 'failure'):
                with self.subTest(newer=newer_event, conclusion=conclusion):
                    newer = self.ci_run(event=newer_event, conclusion=conclusion)
                    process = self.run_publish('check', self.tag, ci_runs=workflow_runs(newer, older))
                    self.assertEqual(process.returncode, 1)
                    self.assertIn(f'concluded {conclusion}', process.stderr)
                    self.assertEqual(self.outputs(), {})

    def test_a_stage_job_that_is_not_green_refuses_the_tag_and_is_named(self):
        for conclusion in ('failure', 'cancelled', 'skipped'):
            with self.subTest(conclusion=conclusion):
                process = self.run_publish('check', self.tag, ci_jobs=self.ci_jobs(**{'odoo (shard 1)': conclusion}))
                self.assertEqual(process.returncode, 1)
                self.assertIn('ci run 4242', process.stderr)
                self.assertIn(f'odoo (shard 1) concluded {conclusion}', process.stderr)
                self.assertEqual(self.outputs(), {})

    def test_a_run_without_ci_result_refuses_the_tag(self):
        process = self.run_publish('check', self.tag, ci_jobs=self.ci_jobs(omit=('ci-result',)))
        self.assertEqual(process.returncode, 1)
        self.assertIn('has no ci-result job', process.stderr)
        self.assertEqual(self.outputs(), {})

    def test_a_stage_the_run_never_covered_refuses_the_tag(self):
        process = self.run_publish('check', self.tag, ci_jobs=self.ci_jobs(omit=('e2e-odoo',)))
        self.assertEqual(process.returncode, 1)
        self.assertIn('has no e2e-odoo job', process.stderr)
        self.assertEqual(self.outputs(), {})

    def test_a_green_full_run_of_the_commit_passes_and_is_reported(self):
        process = self.run_publish('check', self.tag)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn('ci run 4242', process.stdout)
        self.assertIn('is green', process.stdout)
        self.assertEqual(self.outputs(), {'state': 'build'})

    def migration_history(self, **tags):
        """Two merged branches bump one addon to the same version, each with its own migration file, then an unrelated merge.

        `tags` names the release tags of a point: `start`, `first` and `second` (that bump is merged) or `last` (the
        release commit).
        The test then runs against this clone, checked out at the release commit.
        """
        clone = Path(tempfile.mkdtemp(dir=self.root))
        env = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}

        def git(*args):
            return subprocess.check_output(['git', '-C', str(clone), '-c', 'commit.gpgsign=false', '-c', 'tag.gpgsign=false',
                                            '-c', 'core.hooksPath=/dev/null', *args], text=True, env=env).strip()

        def land(branch, files):
            git('checkout', '--quiet', '-b', branch, start)
            for name, text in files.items():
                (clone / name).parent.mkdir(parents=True, exist_ok=True)
                (clone / name).write_text(text)
            git('add', '--force', '--all')
            git('commit', '--quiet', '-m', branch)
            git('checkout', '--quiet', 'main')
            git('merge', '--quiet', '--no-ff', '-m', f'merge {branch}', branch)
            return git('rev-parse', 'HEAD')

        subprocess.run(['git', 'clone', '--quiet', '-c', 'maintenance.auto=false', str(self.checkout), str(clone)], check=True, env=env)
        start = git('rev-parse', 'HEAD')
        addon = 'odoo-addons/liwan_core'
        manifest = (clone / addon / '__manifest__.py').read_text()
        old = ast.literal_eval(manifest)['version']
        new = '.'.join([*old.split('.')[:-1], str(int(old.split('.')[-1]) + 1)])
        bumped = manifest.replace(f"'version': '{old}'", f"'version': '{new}'")
        self.assertNotEqual(bumped, manifest)
        points = {'start': start}
        points['first'], points['second'], points['last'] = (
            land('first', {f'{addon}/__manifest__.py': bumped, f'{addon}/migrations/{new}/post-first.py': ''}),
            land('second', {f'{addon}/__manifest__.py': bumped, f'{addon}/migrations/{new}/post-second.py': ''}),
            land('unrelated', {'unrelated.txt': ''}))
        for point, names in tags.items():
            for name in names:
                git('tag', f'release/{name}', points[point])
        git('update-ref', 'refs/remotes/origin/main', points['last'])
        self.checkout, self.main_sha = clone, points['last']

    def test_a_migration_added_to_an_already_released_version_refuses_the_release(self):
        # The run that would have compared the second bump with the first was cancelled; the last merge shows nothing.
        self.migration_history(start=['19.0.1.0.9'], first=['19.0.1.0.10'])
        blind = subprocess.run([sys.executable, '-B', 'tools/migration_guard.py', '--base', 'HEAD^1'], cwd=self.checkout, check=False)
        self.assertEqual(blind.returncode, 0)
        for command, ref in (('check', self.tag), ('verify-ci', '')):
            with self.subTest(command=command):
                process = self.run_publish(command, ref)
                self.assertEqual(process.returncode, 1)
                self.assertIn('is new but the base is already at', process.stderr)
                self.assertIn('do not hold against the earlier release tag release/19.0.1.0.10', process.stderr)
                self.assertEqual(self.outputs(), {})

    def test_the_same_migrations_pass_when_neither_was_released(self):
        self.migration_history(start=['19.0.1.0.9'])
        for command, ref in (('check', self.tag), ('verify-ci', '')):
            with self.subTest(command=command):
                process = self.run_publish(command, ref)
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertIn('hold against every earlier release tag (1 checked)', process.stdout)

    def test_a_refused_tag_does_not_hide_its_violation_from_the_next_release(self):
        # The refused tag already carries the second migration, so a comparison with it alone shows nothing.
        self.migration_history(first=['19.0.1.0.10'], second=['19.0.1.0.11'], last=['19.0.1.0.12'])
        for command, ref in (('check', self.tag), ('verify-ci', '')):
            with self.subTest(command=command):
                process = self.run_publish(command, ref)
                self.assertEqual(process.returncode, 1)
                self.assertIn('do not hold against the earlier release tag release/19.0.1.0.10', process.stderr)
                self.assertEqual(self.outputs(), {})

    def test_a_tag_on_the_release_commit_is_not_an_earlier_release(self):
        self.migration_history(first=['19.0.1.0.10'], last=['19.0.1.0.11'])
        process = self.run_publish('check', self.tag)
        self.assertEqual(process.returncode, 1)
        self.assertIn('do not hold against the earlier release tag release/19.0.1.0.10', process.stderr)

    def test_a_commit_without_an_earlier_release_passes_and_says_so(self):
        for command, ref in (('check', self.tag), ('verify-ci', '')):
            with self.subTest(command=command):
                process = self.run_publish(command, ref)
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertIn(f'no release tag before {self.main_sha}: no earlier release to compare', process.stdout)

    def test_gate_cli_selects_and_verifies_only_complete_successful_evidence(self):
        gate = self.checkout / 'deploy/ci/lib/ci_gate.py'
        runs, jobs = self.root / 'gate-runs.json', self.root / 'gate-jobs.json'
        runs.write_text(json.dumps(workflow_runs(self.ci_run())))
        jobs.write_text(json.dumps(self.ci_jobs()))

        def command(mode, *args):
            return subprocess.run([sys.executable, '-B', str(gate), mode, '--sha', self.main_sha,
                                   '--runs', str(runs), *args], cwd=self.checkout, capture_output=True, text=True)

        selected = command('select')
        self.assertEqual((selected.returncode, selected.stdout.strip()), (0, '4242 1'))
        verified = command('verify', '--jobs', str(jobs))
        self.assertEqual(verified.returncode, 0, verified.stdout)
        self.assertIn('ci run 4242', verified.stdout)
        self.assertIn('attempt 1 is green', verified.stdout)

        runs.write_text(json.dumps(workflow_runs(self.ci_run(conclusion='failure'))))
        refused = command('verify', '--jobs', str(jobs))
        self.assertEqual(refused.returncode, 1)
        self.assertIn('concluded failure', refused.stdout)

        runs.write_text(json.dumps(workflow_runs(self.ci_run())))
        answer = self.ci_jobs()
        answer['total_count'] += 1
        jobs.write_text(json.dumps(answer))
        refused = command('verify', '--jobs', str(jobs))
        self.assertEqual(refused.returncode, 1)
        self.assertIn('the job list is truncated', refused.stdout)

    def test_pre_tag_check_reads_actions_only_without_a_ref_or_github_sha(self):
        process = self.run_publish('verify-ci', GITHUB_SHA='')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn('is green', process.stdout)
        self.assertEqual(self.outputs(), {})
        self.assertEqual(len(self.calls()), 3)
        self.assertTrue(all('/actions/' in call for call in self.calls()))
        self.assertIn('/actions/runs/4242/attempts/1/jobs?', self.calls()[1])
        self.assertNotIn('status=completed', self.calls()[0])

    def test_the_same_sha_on_a_fork_cannot_supply_release_evidence(self):
        for command, ref in (('verify-ci', ''), ('check', self.tag)):
            with self.subTest(command=command):
                process = self.run_publish(command, ref, GITHUB_REPOSITORY='other/liwan')
                self.assertEqual(process.returncode, 1)
                self.assertIn('tariiq222/liwan', process.stderr)
                self.assertEqual(self.outputs(), {})
                self.assertFalse(any('/actions/' in call or call.startswith('docker') for call in self.calls()))

    def test_pre_tag_check_refuses_dirty_or_mismatched_checkouts(self):
        dirty = self.checkout / 'tools/ci_scope.py'
        before = dirty.read_bytes()
        try:
            dirty.write_bytes(before + b'\n# local edit\n')
            process = self.run_publish('verify-ci')
            self.assertEqual(process.returncode, 1)
            self.assertIn('clean checkout', process.stderr)
            self.assertEqual(self.outputs(), {})
        finally:
            dirty.write_bytes(before)
        run = self.ci_run(head_sha=self.previous_sha)
        process = self.run_publish('verify-ci', sha=self.previous_sha, ci_runs=workflow_runs(run), ci_jobs=self.ci_jobs(run))
        self.assertEqual(process.returncode, 1)
        self.assertIn(f'check out {self.previous_sha}', process.stderr)

    def test_tag_check_refuses_a_new_run_or_attempt_seen_after_reading_jobs(self):
        for later in (self.ci_run(id=4243, status='queued', conclusion=None),
                      self.ci_run(run_attempt=2, status='in_progress', conclusion=None),
                      self.ci_run(run_attempt=2)):
            with self.subTest(run_id=later['id'], attempt=later['run_attempt'], status=later['status']):
                runs = workflow_runs(later) if later['id'] == 4242 else workflow_runs(self.ci_run(), later)
                process = self.run_publish('check', self.tag, next_runs=runs)
                self.assertEqual(process.returncode, 1)
                self.assertIn('wait for it to finish' if later['status'] != 'completed' else 'does not belong to', process.stderr)
                self.assertEqual(self.outputs(), {})
                self.assertFalse(any(call.startswith('docker') for call in self.calls()))

    def test_tag_check_refuses_a_paginated_or_malformed_attempt_job_list(self):
        for count in (None, True, '32', 1, 100):
            with self.subTest(count=count):
                jobs = self.ci_jobs()
                jobs['total_count'] = count
                process = self.run_publish('check', self.tag, ci_jobs=jobs)
                self.assertEqual(process.returncode, 1)
                self.assertIn('job list', process.stderr)
                self.assertEqual(self.outputs(), {})

    def tag_digest(self, image, platform='linux/amd64'):
        """The digest the docker stub answers for the tag of an image on a platform (amd64: <commit>, arm64: <commit>-arm64)."""
        suffix = '' if platform == 'linux/amd64' else '-arm64'
        return 'sha256:' + hashlib.sha256(f'{image}:{self.main_sha}{suffix}'.encode()).hexdigest()

    def tags_read(self):
        """The registry tags `release` asked the stub for (the platform inspections of image@digest are not tag reads)."""
        return [call.split()[4] for call in self.calls() if call.startswith('docker buildx imagetools inspect')
                and 'liwan-release' not in call and '.Image' not in call]

    def test_release_reads_both_platform_tags_of_every_image_and_writes_a_uniform_document(self):
        process = self.run_publish('release', self.tag)
        self.assertEqual(process.returncode, 0, process.stderr)
        expected = [f'{image}:{self.main_sha}{suffix}' for image, *_ in self.builds for suffix in ('', '-arm64')]
        self.assertEqual(sorted(self.tags_read()), sorted(expected))
        self.assertFalse([call for call in self.calls() if call.startswith('docker buildx imagetools create')])  # no index to join
        written = self.written_document()
        for image, reference, *_ in self.builds:
            # Every reference records both platforms; `images` names the amd64 digest, as for a host on the old command.
            self.assertEqual(written['platforms'][reference], {'linux/amd64': self.tag_digest(image),
                                                               'linux/arm64': self.tag_digest(image, 'linux/arm64')})
            self.assertEqual(written['images'][reference], f'{image}@{self.tag_digest(image)}')
        carrier = [call for call in self.calls() if call.startswith('docker buildx build') and f'liwan-release:{self.main_sha}' in call]
        self.assertEqual(len(carrier), 1)
        self.assertIn('--platform linux/amd64 ', carrier[0])  # the carrier stays amd64 whatever the leg that wrote it

    def test_release_checks_the_architecture_of_every_digest_it_records(self):
        process = self.run_publish('release', self.tag)
        self.assertEqual(process.returncode, 0, process.stderr)
        inspected = [call.split()[4] for call in self.calls() if call.startswith('docker buildx imagetools inspect') and '.Image' in call]
        expected = [f'{image}@{self.tag_digest(image, platform)}' for image, *_ in self.builds
                    for platform in ('linux/amd64', 'linux/arm64')]
        self.assertEqual(sorted(inspected), sorted(expected))

    def test_the_document_release_writes_is_accepted_by_either_host(self):
        self.assertEqual(self.run_publish('release', self.tag).returncode, 0)
        document = self.written_document()
        for required in (('linux/amd64',), ('linux/arm64',), ('linux/amd64', 'linux/arm64')):
            self.assertEqual(self.accepted(document, required)['commit'], self.main_sha)

    def test_a_document_that_covers_both_platforms_is_still_accepted_by_either_host(self):
        folder, _ = self.document('both', ['linux/amd64', 'linux/arm64'])
        document = json.loads((folder / 'release.json').read_text())
        for required in (('linux/amd64',), ('linux/arm64',), ('linux/amd64', 'linux/arm64')):
            self.assertEqual(self.accepted(document, required)['commit'], self.main_sha)

    def test_release_without_the_tag_of_an_image_writes_nothing(self):
        last_image = self.builds[-1][0]
        # The amd64 tag or the arm64 tag, of every image or only of the last one.
        for pattern, platform in (('*/liwan-*:*', 'linux/amd64'), (f'*{last_image.rsplit("/", 1)[1]}:{"?" * 40}', 'linux/amd64'),
                                  (f'*{last_image.rsplit("/", 1)[1]}:*-arm64', 'linux/arm64'), ('*-arm64', 'linux/arm64')):
            with self.subTest(pattern=pattern):
                process = self.run_publish('release', self.tag, STUB_MISSING_TAG=pattern)
                self.assertEqual(process.returncode, 1)
                self.assertIn(f'is not in the registry: the {platform} build did not push it, so no release document is written',
                              process.stderr)
                self.assertIsNone(self.written_document())
                # Nothing is created before every tag is known: no carrier image.
                self.assertFalse([call for call in self.calls() if call.startswith('docker buildx build')])

    def test_release_refuses_a_digest_of_another_architecture_than_the_platform_it_is_recorded_under(self):
        for name, env, claimed in (('arm64 digest claims amd64', {'STUB_ARM_REPORTS': 'amd64'}, 'is linux/amd64, not linux/arm64'),
                                   ('amd64 digest claims arm64', {'STUB_AMD_REPORTS': 'arm64'}, 'is linux/arm64, not linux/amd64'),
                                   ('arm64 digest claims a third one', {'STUB_ARM_REPORTS': 'riscv64'}, 'is linux/riscv64, not linux/arm64')):
            with self.subTest(case=name):
                process = self.run_publish('release', self.tag, **env)
                self.assertEqual(process.returncode, 1)
                self.assertIn(claimed, process.stderr)
                self.assertIn('no release document is written', process.stderr)
                self.assertIsNone(self.written_document())
                self.assertFalse([call for call in self.calls() if call.startswith('docker buildx build')])

    def test_release_writes_no_document_when_the_platform_of_an_image_cannot_be_read(self):
        process = self.run_publish('release', self.tag, STUB_PLATFORM_READ_FAILS='1')
        self.assertEqual(process.returncode, 1)
        self.assertIn('cannot read the platform of', process.stderr)
        self.assertIn('no release document is written', process.stderr)
        self.assertIsNone(self.written_document())
        self.assertFalse([call for call in self.calls() if call.startswith('docker buildx build')])

    def test_release_refuses_equal_digests_for_the_two_platforms_of_one_image(self):
        process = self.run_publish('release', self.tag, STUB_SAME_DIGEST='1')
        self.assertEqual(process.returncode, 1)
        self.assertIn('the digest of another platform', process.stderr)
        self.assertIn('no release document is written', process.stderr)
        self.assertIsNone(self.written_document())
        self.assertFalse([call for call in self.calls() if call.startswith('docker buildx build')])

    def test_release_replaces_an_invalid_document(self):
        folder = self.root / 'garbage'
        folder.mkdir(exist_ok=True)
        (folder / 'release.json').write_text('{')  # a write cut short
        process = self.run_publish('release', self.tag, anchor='present', docs=folder)
        self.assertEqual(process.returncode, 0, process.stderr)
        for platforms in self.written_document()['platforms'].values():
            self.assertEqual(sorted(platforms), ['linux/amd64', 'linux/arm64'])

    def test_release_refuses_a_registry_answer_it_cannot_read(self):
        process = self.run_publish('release', self.tag, anchor='denied')
        self.assertEqual(process.returncode, 1)
        self.assertIsNone(self.written_document())

    def test_a_tag_form_other_than_the_release_command_accepts_is_refused(self):
        for tag in ('release/19.0.01.0.0', 'release/19.0.1.00.0', 'release/19.0.1.0.00', 'release/19.0.1.0', 'release/19.0.1.0.0.0',
                    'release/19.0.1.0.0x', 'release/19.0.1.0.١', 'release/18.0.1.0.0', 'release/19.0.-1.0.0'):
            with self.subTest(tag=tag):
                process = self.run_publish('check', f'refs/tags/{tag}')
                self.assertEqual(process.returncode, 1)
                self.assertIn('release/19.0.X.Y.Z tags only', process.stderr)
        for tag in ('release/19.0.0.0.0', 'release/19.0.10.20.30'):
            with self.subTest(tag=tag):
                self.assertEqual(self.run_publish('check', f'refs/tags/{tag}').returncode, 0)

    def test_push_sends_the_commit_tag_of_every_image_from_an_amd64_machine(self):
        process = self.run_publish('push', self.tag)
        self.assertEqual(process.returncode, 0, process.stderr)
        pushed = [call.split()[-1] for call in self.calls() if call.startswith('docker push')]
        self.assertEqual(sorted(pushed), sorted(f'{image}:{self.main_sha}' for image, *_ in self.builds))

    def test_push_from_an_arm64_machine_sends_only_the_arm64_tag_of_every_image(self):
        for machine in ('aarch64', 'arm64'):
            with self.subTest(machine=machine):
                process = self.run_publish('push', self.tag, STUB_MACHINE=machine)
                self.assertEqual(process.returncode, 0, process.stderr)
                pushed = [call.split()[-1] for call in self.calls() if call.startswith('docker push')]
                self.assertEqual(sorted(pushed), sorted(f'{image}:{self.main_sha}-arm64' for image, *_ in self.builds))

    def test_build_makes_the_amd64_image_under_the_commit_tag(self):
        process = self.run_publish('build', self.tag, STUB_FAIL_BUILD='1')  # stops at the first build
        self.assertEqual(process.returncode, 1)
        builds = [call for call in self.calls() if call.startswith('docker buildx build')]
        self.assertEqual(len(builds), 1)
        self.assertIn('--platform linux/amd64 ', builds[0])
        self.assertIn(f' -t {self.builds[0][0]}:{self.main_sha} ', builds[0])
        self.assertIn(' --target customer ', builds[0])

    def test_build_makes_the_arm64_image_natively_under_the_arm64_tag(self):
        for machine in ('aarch64', 'arm64'):
            with self.subTest(machine=machine):
                process = self.run_publish('build', self.tag, STUB_FAIL_BUILD='1', STUB_MACHINE=machine)
                self.assertEqual(process.returncode, 1)
                builds = [call for call in self.calls() if call.startswith('docker buildx build')]
                self.assertEqual(len(builds), 1)
                self.assertIn('--platform linux/arm64 ', builds[0])
                self.assertIn(f' -t {self.builds[0][0]}:{self.main_sha}-arm64 ', builds[0])
                self.assertIn(' --target customer ', builds[0])
        self.assertFalse([call for call in self.calls() if 'qemu' in call or 'binfmt' in call])

    def test_a_machine_that_is_neither_x86_64_nor_arm64_is_refused_before_anything_is_touched(self):
        for machine in ('riscv64', 'i686', 'armv7l', 'ppc64le', ''):
            for command in ('build', 'push'):
                with self.subTest(machine=machine, command=command):
                    process = self.run_publish(command, self.tag, STUB_MACHINE=machine)
                    self.assertEqual(process.returncode, 1)
                    self.assertIn(f'cannot build on a {machine} machine', process.stderr)
                    self.assertFalse(self.calls())

    def test_the_arm64_leg_leaves_a_final_document_alone_and_pushes_nothing(self):
        folder, _ = self.document('amd-only', ['linux/amd64'])
        process = self.run_publish('push', self.tag, anchor='present', docs=folder, STUB_MACHINE='aarch64')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn('already published and final', process.stdout)
        self.assertFalse([call for call in self.calls() if call.startswith('docker push')])

    def test_push_goes_on_when_the_document_is_not_final_or_does_not_exist(self):
        garbage = self.root / 'garbage'
        garbage.mkdir(exist_ok=True)
        (garbage / 'release.json').write_text('{')
        for anchor, folder in (('present', garbage), ('missing', None)):
            with self.subTest(anchor=anchor):
                self.run_publish('push', self.tag, anchor=anchor, docs=folder)
                self.assertTrue([call for call in self.calls() if call.startswith('docker push')])

    def test_a_document_another_run_replaced_during_the_write_fails_loudly(self):
        other, _ = self.document('replacement', ['linux/amd64'])  # a document that does not hold the digests this run wrote
        process = self.run_publish('release', self.tag, STUB_AFTER_WRITE_DOCDIR=str(other))
        self.assertEqual(process.returncode, 1)
        self.assertIn('another run replaced the document', process.stderr)
        self.assertEqual(self.run_publish('release', self.tag).returncode, 0)

    def test_a_replacement_that_holds_the_amd64_digests_but_not_the_arm64_ones_fails_loudly(self):
        # verify_written compares the full expected map: matching amd64 digests are not enough.
        folder = self.root / 'amd64-digests-only'
        folder.mkdir(exist_ok=True)
        images = {reference: f'{image}@{self.tag_digest(image)}' for image, reference, *_ in self.builds}
        platforms = {reference: {'linux/amd64': self.tag_digest(image)} for image, reference, *_ in self.builds}
        (folder / 'i.json').write_text(json.dumps(images))
        (folder / 'p.json').write_text(json.dumps(platforms))
        process = subprocess.run([sys.executable, '-B', 'deploy/ci/lib/release_manifest.py', '--commit', self.main_sha,
                                  '--run-id', '1', '--images', str(folder / 'i.json'), '--platforms', str(folder / 'p.json')],
                                 capture_output=True, text=True, check=True, cwd=ROOT, env={**os.environ, 'PYTHONPATH': str(ROOT)})
        (folder / 'release.json').write_text(process.stdout)
        result = self.run_publish('release', self.tag, STUB_AFTER_WRITE_DOCDIR=str(folder))
        self.assertEqual(result.returncode, 1)
        self.assertIn('another run replaced the document', result.stderr)

    def test_every_package_is_checked_before_anything_is_pushed_and_only_private_passes(self):
        self.assertEqual(self.run_publish('check', self.tag).returncode, 0)
        asked = [call.split()[-1].rsplit('/', 1)[1] for call in self.calls()
                 if call.startswith('curl') and '/packages/container/' in call]
        self.assertEqual(sorted(asked), sorted({build[1] for build in self.builds} | {'liwan-release'}))
        self.assertTrue(all(call.split()[-1].startswith('https://api.github.com/users/tariiq222/packages/container/')
                            for call in self.calls() if call.startswith('curl') and '/packages/container/' in call))
        for mode in ('public', 'internal', 'missing', 'forbidden', 'empty'):  # 404 and 403 and a network error exit non-zero
            for command in ('check', 'release', 'push'):
                with self.subTest(mode=mode, command=command):
                    process = self.run_publish(command, self.tag, STUB_VISIBILITY=mode, STUB_ONLY_PACKAGE='liwan-release'
                                               if mode == 'empty' else 'liwan-odoo')
                    self.assertEqual(process.returncode, 1)
                    self.assertIn('is not confirmed private', process.stderr)
                    self.assertIn('create it as a private package', process.stderr)
                    self.assertFalse([call for call in self.calls()
                                      if call.startswith(('docker push', 'docker buildx build', 'docker buildx imagetools create'))])
        process = self.run_publish('check', self.tag, STUB_VISIBILITY='public', STUB_ONLY_PACKAGE='liwan-release')
        self.assertIn('package liwan-release of tariiq222', process.stderr)


class TestReleaseDocument(unittest.TestCase):
    """The document the workflow publishes must be a release manifest the release operator accepts."""
    commit = 'c' * 40
    registry = 'ghcr.io/tariiq222'

    @classmethod
    def setUpClass(cls):
        cls.module = load_release_manifest()

    def images(self):
        return {reference: f'{self.registry}/{reference}@sha256:{"a" * 64}'
                for reference in ('liwan-odoo', 'liwan-web', 'liwan-guard', 'liwan-ai-service', 'liwan-caddy')}

    def platforms(self, *names):
        return {reference: {name: 'sha256:' + ('a' if name.endswith('amd64') else 'b') * 64 for name in names or ('linux/amd64',)}
                for reference in self.images()}

    def document(self, images=None, platforms=None):
        return self.module.release_document(self.commit, '42', images or self.images(), platforms or self.platforms(),
                                            'a' * 40, {'liwan_core': '19.0.1.0.0', 'liwan_crm': '19.0.1.2.0'})

    def test_it_carries_the_commit_and_every_image_by_digest(self):
        document = self.document()
        self.assertEqual(document['release']['liwanCommit'], self.commit)
        self.assertEqual(document['commit'], self.commit)
        self.assertEqual(document['images'], self.images())
        self.assertEqual(document['platforms'], self.platforms())
        self.assertEqual(sorted(document['release']['images']), ['ai', 'guard', 'odoo', 'web'])
        self.assertEqual(document['release']['upgradeModules'], ['liwan_core', 'liwan_crm'])

    def test_it_is_conservative_and_names_the_run_not_a_human_review(self):
        release = self.document()['release']
        self.assertEqual(release['mode'], 'infrastructure_maintenance')
        self.assertEqual(release['compatibilityEvidence'], {'reviewer': 'unreviewed-ci', 'reference': 'run-42'})

    def test_an_image_without_a_digest_or_from_another_registry_is_refused(self):
        for image in (f'{self.registry}/liwan-odoo:latest', 'docker.io/acme/liwan-odoo@sha256:' + 'd' * 64,
                      'ghcr.io/other/liwan-odoo@sha256:' + 'd' * 64, f'{self.registry}/liwan-web@sha256:' + 'd' * 64):
            images = self.images()
            images['liwan-odoo'] = image
            with self.subTest(image=image), self.assertRaises(ValueError):
                self.document(images)

    def test_a_platform_map_that_does_not_match_the_images_is_refused(self):
        extra_arch = self.platforms()
        extra_arch['liwan-odoo']['linux/s390x'] = 'sha256:' + 'e' * 64
        uneven = self.platforms()
        uneven['liwan-odoo']['linux/arm64'] = 'sha256:' + 'b' * 64
        empty = self.platforms()
        empty['liwan-odoo'] = {}
        bad_digest = self.platforms()
        bad_digest['liwan-odoo']['linux/amd64'] = 'sha256:short'
        missing_image = self.platforms()
        del missing_image['liwan-web']
        for name, platforms in (('extra arch', extra_arch), ('uneven arches', uneven), ('empty', empty),
                                ('bad digest', bad_digest), ('missing image', missing_image)):
            with self.subTest(name), self.assertRaises(ValueError):
                self.document(platforms=platforms)

    def test_the_release_manifest_images_must_agree_with_the_documents_images(self):
        for key, image in (('odoo', f'{self.registry}/liwan-odoo@sha256:{"c" * 64}'),
                           ('odoo', 'docker.io/acme/liwan-odoo@sha256:' + 'a' * 64),
                           ('odoo', f'{self.registry}/liwan-web@sha256:{"a" * 64}'),
                           ('web', f'{self.registry}/liwan-odoo@sha256:{"a" * 64}')):
            document = self.document()
            document['release'] = {**document['release'], 'images': {**document['release']['images'], key: image}}
            with self.subTest(key=key, image=image), self.assertRaises(ValueError):
                self.module.validate_document(document, self.commit)

    def test_the_vendor_images_sit_in_the_documents_top_level_only(self):
        # Like the proxy and the egress image, the vendor images have no field in the release manifest: they are in the
        # document's images and platforms, and the manifest's images keep to the four keys of its format.
        vendor = ('liwan-odoo-vendor', 'liwan-web-vendor')
        images = {**self.images(), **{reference: f'{self.registry}/{reference}@sha256:{"a" * 64}' for reference in vendor}}
        platforms = {**self.platforms(), **{reference: {'linux/amd64': 'sha256:' + 'a' * 64} for reference in vendor}}
        document = self.document(images, platforms)
        self.assertEqual(self.module.validate_document(document, self.commit), document)
        self.assertEqual(sorted(document['release']['images']), ['ai', 'guard', 'odoo', 'web'])
        for key, reference in (('odooVendor', 'liwan-odoo-vendor'), ('webVendor', 'liwan-web-vendor')):
            release_images = {**document['release']['images'], key: images[reference]}
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.module.validate_document({**document, 'release': {**document['release'], 'images': release_images}}, self.commit)
        for name, uncovered in (('platforms lack a vendor image', {k: v for k, v in platforms.items() if k != 'liwan-web-vendor'}),
                                ('platforms name an image the document lacks', {**platforms, 'liwan-guard-vendor': platforms['liwan-odoo']})):
            with self.subTest(name), self.assertRaises(ValueError):
                self.document(images, uncovered)

    def test_an_existing_document_is_read_back_as_its_platform_map(self):
        text = self.text(platforms=self.platforms('linux/amd64', 'linux/arm64'))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'release.json'
            path.write_text(text)
            process = subprocess.run([sys.executable, '-B', str(ROOT / 'deploy/ci/lib/release_manifest.py'), '--read',
                                      str(path), '--commit', self.commit], capture_output=True, text=True, check=False,
                                     cwd=ROOT, env={**os.environ, 'PYTHONPATH': str(ROOT)})
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertEqual(json.loads(process.stdout), self.platforms('linux/amd64', 'linux/arm64'))
            other = subprocess.run([sys.executable, '-B', str(ROOT / 'deploy/ci/lib/release_manifest.py'), '--read',
                                    str(path), '--commit', 'e' * 40], capture_output=True, text=True, check=False,
                                   cwd=ROOT, env={**os.environ, 'PYTHONPATH': str(ROOT)})
            self.assertNotEqual(other.returncode, 0)

    def test_a_trailing_newline_does_not_pass_as_a_commit_or_a_digest(self):
        with self.assertRaises(ValueError):
            self.module.release_document(self.commit + '\n', '1', self.images(), self.platforms(), 'a' * 40, {'liwan_core': '19.0.1.0.0'})
        platforms = self.platforms()
        platforms['liwan-odoo']['linux/amd64'] = 'sha256:' + 'a' * 64 + '\n'
        with self.assertRaises(ValueError):
            self.document(platforms=platforms)
        with self.assertRaises(ValueError):
            self.module.parse_release_document(self.text(commit=self.commit + '\n'))

    def test_an_image_digest_that_is_none_of_its_platform_digests_is_refused(self):
        images = self.images()
        images['liwan-odoo'] = f'{self.registry}/liwan-odoo@sha256:{"c" * 64}'
        with self.assertRaisesRegex(ValueError, 'does not end with the digest of any of its platform images'):
            self.document(images=images)
        images = {reference: f'{self.registry}/{reference}@sha256:{"a" * 64}' for reference in self.images()}
        self.assertEqual(self.document(images=images)['images'], images)

    def test_the_real_addons_produce_a_valid_document(self):
        versions = self.module.module_versions(ROOT / 'odoo-addons')
        self.assertIn('liwan_core', versions)
        document = self.module.release_document(self.commit, '1', self.images(), self.platforms(), 'a' * 40, versions)
        self.assertEqual(sorted(document['release']['moduleVersions']), sorted(versions))

    # The one reader of /release.json, used by the release command.
    def text(self, **changes):
        document = {**self.document(), **changes}
        return json.dumps(document)

    def test_a_published_document_round_trips_for_its_commit_and_architecture(self):
        parsed = self.module.parse_release_document(self.text(), self.commit, ('linux/amd64',))
        self.assertEqual(parsed, self.document())

    def test_it_refuses_text_that_is_not_json_or_not_this_commit(self):
        with self.assertRaisesRegex(ValueError, 'not valid JSON'):
            self.module.parse_release_document('{')
        with self.assertRaisesRegex(ValueError, 'is for commit'):
            self.module.parse_release_document(self.text(), 'e' * 40)
        with self.assertRaisesRegex(ValueError, 'schemaVersion'):
            self.module.parse_release_document(self.text(schemaVersion=2))

    def test_a_document_without_the_hosts_architecture_names_the_missing_one(self):
        with self.assertRaisesRegex(ValueError, r'no linux/arm64 image \(it covers linux/amd64\)'):
            self.module.parse_release_document(self.text(), self.commit, ('linux/arm64',))
        both = self.text(platforms=self.platforms('linux/amd64', 'linux/arm64'))
        self.module.parse_release_document(both, self.commit, ('linux/amd64', 'linux/arm64'))

    def test_a_release_manifest_for_another_commit_is_refused(self):
        document = self.document()
        document['release'] = {**document['release'], 'liwanCommit': 'f' * 40}
        with self.assertRaisesRegex(ValueError, 'another commit'):
            self.module.parse_release_document(json.dumps(document), self.commit)


if __name__ == '__main__':
    unittest.main()
