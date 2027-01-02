# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The CI workflow's own supply chain: pinned actions, one Node version, and the ci run a release tag must carry."""
import functools
import importlib.util
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_DIR = ROOT / '.github'
GATE = ROOT / 'deploy/ci/lib/ci_gate.py'
DOCKERFILES = sorted(p for base in ('apps', 'deploy') for p in (ROOT / base).rglob('Dockerfile')
                     if 'node_modules' not in p.parts)
# `uses: actions/x@<40 hex>` or a local composite action (`./.github/actions/...`).
PINNED_ACTION = re.compile(r'^\s*(?:-\s*)?uses:\s+(\S+)')
COMMIT_SHA = re.compile(r'^[^@]+@[0-9a-f]{40}$')
CONTAINER_IMAGE = re.compile(r'^\s*image:\s+(\S+)')
IMAGE_DIGEST = re.compile(r'^[^@\s]+:[^@\s]+@sha256:[0-9a-f]{64}$')
NODE_IMAGE = re.compile(r'^FROM\s+node:([0-9]+\.[0-9]+\.[0-9]+)-')


def load_gate():
    """deploy/ci/lib/ci_gate.py, the decision `deploy/ci/publish.sh check` runs on the ci run of a tagged commit."""
    spec = importlib.util.spec_from_file_location('ci_gate', GATE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@functools.cache
def full_ci_job_names():
    """GitHub names for the full main run; expand the module groups as the scope job does."""
    names = ['scope', 'static (policies)', 'static (deploy)', 'static (deploy-restore)', 'static (deploy-restore-upgrade)',
             'static (deploy-slow)', 'static (tests)', 'ai-service', 'control-plane', 'vendor-admin', 'upgrade', 'restore-drill', 'image', 'e2e-odoo', 'contract-fixtures', 'ci-result']
    for name, count in (('odoo', 12), ('e2e-mock', 3), ('rtl-stories', 2), ('contract-fixtures-record', 4)):
        names.extend(f'{name} (shard {shard})' for shard in range(1, count + 1))
    for name, kind in (('odoo-app-standalone', 'apps'), ('odoo-bridge', 'bridges')):
        groups = json.loads(subprocess.check_output(
            [sys.executable, '-B', 'tools/app_isolation.py', 'matrix', kind], cwd=ROOT, text=True))
        names.extend(f'{name} ({group})' for group in groups)
    return tuple(names)


def workflow_run(sha, **changes):
    return {'id': 4242, 'html_url': 'https://github.com/tariiq222/liwan/actions/runs/4242', 'head_sha': sha, 'event': 'push',
            'head_branch': 'main', 'status': 'completed', 'conclusion': 'success', 'run_attempt': 1,
            'created_at': '2026-12-01T00:00:00Z', 'run_started_at': '2026-12-01T00:01:00Z', **changes}


def workflow_jobs(run, omit=(), **conclusions):
    return [
        {'id': 5000 + index, 'run_id': run['id'], 'run_attempt': run['run_attempt'], 'head_sha': run['head_sha'],
         'name': name, 'status': 'completed', 'conclusion': conclusions.get(name, 'success'),
         'started_at': '2026-12-01T00:02:00Z', 'completed_at': '2026-12-01T00:12:00Z'}
        for index, name in enumerate(full_ci_job_names()) if name not in omit
    ]


def partial_dispatch_jobs(run):
    """A `full: false` dispatch that selected every stage: GitHub lists the skipped contract jobs, the matrix unexpanded."""
    names = {'contract-fixtures': 'contract-fixtures',
             'contract-fixtures-record (shard 1)': 'contract-fixtures-record (shard ${{ matrix.shard }})'}
    jobs = workflow_jobs(run, omit=[f'contract-fixtures-record (shard {shard})' for shard in (2, 3, 4)])
    return [{**job, 'name': names[job['name']], 'conclusion': 'skipped'} if job['name'] in names else job for job in jobs]


def workflow_runs(*runs):
    return {'total_count': len(runs), 'workflow_runs': list(runs)}


def workflow_files():
    return sorted(WORKFLOW_DIR.rglob('*.yml'))


class ActionPinningTest(unittest.TestCase):
    """A floating tag would let a third party change what runs with this repository's token."""

    def test_every_external_action_is_pinned_to_a_commit(self):
        for workflow in workflow_files():
            for line in workflow.read_text().splitlines():
                match = PINNED_ACTION.match(line)
                if not match or match.group(1).startswith('./'):
                    continue
                with self.subTest(workflow=workflow.name, action=match.group(1)):
                    self.assertRegex(match.group(1), COMMIT_SHA,
                                     'pin the action to a commit SHA with a `# vX.Y.Z` comment')

    def test_the_pin_carries_the_readable_version(self):
        for workflow in workflow_files():
            for line in workflow.read_text().splitlines():
                match = PINNED_ACTION.match(line)
                if not match or match.group(1).startswith('./') or not COMMIT_SHA.match(match.group(1)):
                    continue
                with self.subTest(workflow=workflow.name, action=match.group(1)):
                    self.assertRegex(line, r'#\s*v\d+\.\d+\.\d+$')

    def test_every_container_image_is_pinned_to_a_digest(self):
        # Service and job containers: a tag alone lets the registry change what runs without a commit.
        for workflow in workflow_files():
            for line in workflow.read_text().splitlines():
                match = CONTAINER_IMAGE.match(line)
                if not match:
                    continue
                with self.subTest(workflow=workflow.name, image=match.group(1)):
                    self.assertRegex(match.group(1), IMAGE_DIGEST, 'pin the image as name:tag@sha256:<digest>')

    def test_dependabot_keeps_the_actions_moving(self):
        config = (WORKFLOW_DIR / 'dependabot.yml').read_text()
        self.assertIn('package-ecosystem: github-actions', config)


class NodeVersionTest(unittest.TestCase):
    """A different Node in the image than in CI would hide a difference the stages never exercise."""

    def test_every_node_image_uses_the_nvmrc_version(self):
        expected = (ROOT / '.nvmrc').read_text().strip()
        versions = {}
        for dockerfile in DOCKERFILES:
            for line in dockerfile.read_text().splitlines():
                match = NODE_IMAGE.match(line.strip())
                if match:
                    versions.setdefault(match.group(1), []).append(dockerfile.relative_to(ROOT).as_posix())
        self.assertTrue(versions, 'no Node image found to compare with .nvmrc')
        for version, owners in versions.items():
            with self.subTest(version=version):
                self.assertEqual(version, expected, f'.nvmrc is {expected}; {owners} use {version}')


class ConcurrencyTest(unittest.TestCase):
    """A newer push to main cancels the older main run; a manual full run stays out of its way."""
    workflow = (ROOT / '.github/workflows/ci.yml').read_text()

    def block(self, name):
        return re.search(rf'(?ms)^{name}:\n(.*?)(?=^\S)', self.workflow).group(1)

    def test_a_newer_pull_request_or_main_push_cancels_the_older_run(self):
        self.assertEqual(
            self.block('concurrency'),
            "  group: ci-${{ github.event_name }}-${{ github.ref }}"
            "${{ github.event_name == 'pull_request' && github.event.pull_request.draft && '-draft' || '' }}"
            "${{ inputs.staging_web && '-staging-web' || '' }}\n"
            "  cancel-in-progress: ${{ github.event_name == 'pull_request' || github.event_name == 'push' }}\n\n")

    def test_only_main_pushes_start_the_workflow(self):
        # The cancel expression names the event alone: a wider push trigger would cancel runs of other refs too.
        self.assertRegex(self.block('on'), r'(?m)^  push:\n    branches: \[main\]\n  \S')

    def test_a_dispatch_never_shares_a_group_with_a_push(self):
        group = re.search(r'(?m)^  group: (.+)$', self.block('concurrency')).group(1)
        self.assertTrue(group.startswith('ci-${{ github.event_name }}-'), group)


class ScopeBaseTest(unittest.TestCase):
    """The commit the static policy checks compare with, for each event."""
    workflow = (ROOT / '.github/workflows/ci.yml').read_text()

    def script(self):
        step = re.search(r'(?ms)^        id: select\n.*?^        run: \|\n(.*?)^          # A pull request or merge-queue entry skips',
                         self.workflow)
        self.assertIsNotNone(step, 'the scope job must resolve the base before it selects the stages')
        return textwrap.dedent(step.group(1))

    def test_a_full_dispatch_of_main_compares_with_the_first_parent(self):
        self.assertIn(
            'if [ "$EVENT_NAME" = workflow_dispatch ] && [ "$FULL" = true ] && [ "$GITHUB_REF_NAME" = main ]; then\n'
            '  base="$(git rev-parse --verify \'HEAD^1\')"\n'
            'fi\n', self.script())

    @staticmethod
    def git(folder, *args):
        identity = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
        return subprocess.check_output(['git', '-C', folder, *args], text=True,
                                       env={'PATH': os.environ['PATH'], 'HOME': folder, **identity}).strip()

    def resolved_base(self, folder, event, full, ref, bases):
        env = {'PATH': os.environ['PATH'], 'HOME': folder, 'EVENT_NAME': event, 'FULL': full, 'GITHUB_REF': ref,
               'GITHUB_REF_NAME': ref.split('/', 2)[2], 'PULL_REQUEST_BASE': '', 'PULL_REQUEST_HEAD': '',
               'MERGE_GROUP_BASE': '', 'PUSH_BEFORE': '', **bases}
        return subprocess.check_output(['bash', '-c', self.script() + 'echo "$base"'], cwd=folder, text=True, env=env).strip()

    def test_each_event_resolves_its_base(self):
        with tempfile.TemporaryDirectory() as folder:
            git = functools.partial(self.git, folder)
            git('init', '--quiet', '-b', 'main')
            tree = git('write-tree')
            root = git('commit-tree', tree, '-m', 'root')
            previous = git('commit-tree', tree, '-p', root, '-m', 'previous head')
            branch = git('commit-tree', tree, '-p', root, '-m', 'branch')
            merge = git('commit-tree', tree, '-p', previous, '-p', branch, '-m', 'merge')
            git('update-ref', 'refs/heads/main', merge)
            git('update-ref', 'refs/remotes/origin/main', merge)
            dispatch = 'workflow_dispatch'
            cases = (
                ('full dispatch of main', dispatch, 'true', 'refs/heads/main', {}, previous),
                # The gate reads head_branch, which is `main` for this run too.
                ('full dispatch of a tag named main', dispatch, 'true', 'refs/tags/main', {}, previous),
                ('partial dispatch of main', dispatch, 'false', 'refs/heads/main', {}, 'origin/main'),
                ('full dispatch of a branch', dispatch, 'true', 'refs/heads/feature', {}, 'origin/main'),
                ('push to main', 'push', 'true', 'refs/heads/main', {'PUSH_BEFORE': root}, root),
                # The event's base is main's tip from when the pull request was opened; main has moved since.
                ('pull request', 'pull_request', 'false', 'refs/pull/1/merge',
                 {'PULL_REQUEST_BASE': root, 'PULL_REQUEST_HEAD': branch}, previous),
                ('merge-queue entry', 'merge_group', 'false', 'refs/heads/gh-readonly-queue/main/pr-1',
                 {'MERGE_GROUP_BASE': root}, root),
            )
            for name, event, full, ref, bases, expected in cases:
                with self.subTest(name):
                    self.assertEqual(self.resolved_base(folder, event, full, ref, bases), expected)

    def test_a_pull_request_keeps_the_event_base_when_head_is_not_its_merge(self):
        with tempfile.TemporaryDirectory() as folder:
            git = functools.partial(self.git, folder)
            git('init', '--quiet', '-b', 'main')
            tree = git('write-tree')
            root = git('commit-tree', tree, '-m', 'root')
            previous = git('commit-tree', tree, '-p', root, '-m', 'previous head')
            branch = git('commit-tree', tree, '-p', root, '-m', 'branch')
            other = git('commit-tree', tree, '-p', root, '-m', 'other branch')
            heads = {
                'no parent': root,
                'one parent': branch,
                'second parent is not the pull request head': git('commit-tree', tree, '-p', previous, '-p', other, '-m', 'merge'),
                'pull request head is the first parent': git('commit-tree', tree, '-p', branch, '-p', previous, '-m', 'merge'),
                'three parents': git('commit-tree', tree, '-p', previous, '-p', branch, '-p', other, '-m', 'merge'),
            }
            for name, head in heads.items():
                with self.subTest(name):
                    git('update-ref', 'refs/heads/main', head)
                    self.assertEqual(self.resolved_base(folder, 'pull_request', 'false', 'refs/pull/1/merge',
                                                        {'PULL_REQUEST_BASE': root, 'PULL_REQUEST_HEAD': branch}), root)

    def test_a_stale_event_base_leaves_only_the_pull_request_files_in_scope(self):
        # The shape of run 52246555624: main gained other merges after the event's base, so a diff from that base
        # held their files too and selected every stage.
        changed = ['apps/web/nuxt.config.ts', 'apps/web/tests/resource-demand.test.ts']
        with tempfile.TemporaryDirectory() as folder:
            git = functools.partial(self.git, folder)

            def commit(*paths):
                for path in paths:
                    file = Path(folder, path)
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_text(f'{path}\n', encoding='utf-8')
                git('add', '--all')
                git('commit', '--quiet', '-m', 'change')
                return git('rev-parse', 'HEAD')

            git('init', '--quiet', '-b', 'main')
            stale = commit('README.md')
            git('checkout', '--quiet', '-b', 'feature')
            head = commit(*changed)
            git('checkout', '--quiet', 'main')
            current = commit('odoo-addons/liwan_core/models/a.py', 'deploy/ci/odoo.sh')
            git('merge', '--quiet', '--no-ff', '-m', 'merge', head)
            base = self.resolved_base(folder, 'pull_request', 'false', 'refs/pull/1/merge',
                                      {'PULL_REQUEST_BASE': stale, 'PULL_REQUEST_HEAD': head})
            self.assertEqual(base, current)
            listing = subprocess.check_output([sys.executable, '-B', str(ROOT / 'tools/ci_scope.py'), '--base', base, '--pull-request'],
                                              cwd=folder, text=True)
            self.assertEqual(re.findall(r'(?m)^(\S+)  <-  ', listing), changed)

    def test_the_event_values_reach_the_script_through_the_environment(self):
        self.assertIn('          PULL_REQUEST_BASE: ${{ github.event.pull_request.base.sha }}\n'
                      '          PULL_REQUEST_HEAD: ${{ github.event.pull_request.head.sha }}\n', self.workflow)
        self.assertNotIn('${{', self.script())

    def test_the_static_profile_compares_with_the_resolved_base(self):
        static = re.search(r'(?ms)^  static:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n)', self.workflow).group(1)
        self.assertIn('      CI_BASE_REF: ${{ needs.scope.outputs.base }}\n', static)
        self.assertIn('tools/ci_static_profile.py --base "$CI_BASE_REF"', static)
        # Only the scope job reads the event's base; every other job takes the one it resolved.
        self.assertEqual(self.workflow.count('github.event.pull_request.base.sha'), 1)


class StaticStageTest(unittest.TestCase):
    """`static` is one stage of parallel parts: ci-result and the stage cache still see a single job."""
    script = (ROOT / 'deploy/ci/static.sh').read_text()
    workflow = (ROOT / '.github/workflows/ci.yml').read_text()
    # Everything the single serial script ran before it was split; none of it may drop out of a part.
    COMMANDS = {
        'policies': ('ruff check odoo-addons', 'unittest tools/shared_saas_lifecycle/test_*.py', 'tools/catalog_check.py', 'tools/migration_guard.py',
                     'tools/git_policy.py', 'tools/arch_policy.py', 'tools/semgrep_gate.py', 'tools/forbidden_terms.py',
                     'deploy/image_pins.py', 'npm run check:audit', 'node --test',
                     'npm -w apps/web run postinstall', 'max-old-space-size=12288 npm -w apps/web run lint'),
        'deploy': ('unittest "${DEPLOY_TESTS[@]}"', 'discover -s deploy/environments', 'discover -s deploy/release',
                   'discover -s deploy/stack'),
        'deploy-restore': ('unittest "${DEPLOY_RESTORE_TESTS[@]}"',),
        'deploy-restore-upgrade': ('unittest "${DEPLOY_RESTORE_UPGRADE_TESTS[@]}"',),
        'deploy-slow': ('unittest "${DEPLOY_SLOW_TESTS[@]}"',),
        'tests': ('npm -w apps/web run postinstall', 'npm -w apps/vendor-admin run postinstall',
                  'npx playwright install chromium', 'npm -w packages/contracts run build',
                  'NODE_OPTIONS=--max-old-space-size=4096 npm test'),
    }

    def parts(self):
        return re.search(r'(?m)^PARTS=\(([a-z -]+)\)$', self.script).group(1).split()

    def body(self, part):
        return re.search(rf'(?ms)^{part}\(\) \{{\n(.*?)^\}}$', self.script).group(1)

    def static_job(self):
        return re.search(r'(?ms)^  static:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n)', self.workflow).group(1)

    def test_the_parts_are_the_workflow_matrix(self):
        job = self.static_job()
        self.assertEqual(self.parts(), list(self.COMMANDS))
        self.assertIn('part: [' + ', '.join(self.parts()) + ']', job)
        self.assertIn('fail-fast: false', job)
        self.assertIn('name: static (${{ matrix.part }})', job)
        self.assertIn('run: deploy/ci/static.sh ${{ matrix.part }}', job)

    def test_the_api_surface_check_runs_in_policies_on_every_run(self):
        self.assertRegex(self.body('policies'), r'(?m)^  python3 -B tools/api_surface\.py --check$')

    def test_each_part_keeps_the_commands_the_serial_script_ran(self):
        for part, commands in self.COMMANDS.items():
            for command in commands:
                with self.subTest(part=part, command=command):
                    self.assertIn(command, self.body(part))

    def test_every_command_sits_in_exactly_one_part(self):
        for part, commands in self.COMMANDS.items():
            for other in set(self.COMMANDS) - {part}:
                for command in commands:
                    if command == 'npm -w apps/web run postinstall':
                        continue  # the tests and the type check both need the generated Nuxt types
                    with self.subTest(part=part, other=other, command=command):
                        self.assertNotIn(command, self.body(other))

    def test_only_the_tests_part_installs_chromium(self):
        job = self.static_job()
        self.assertIn("playwright: ${{ matrix.part == 'tests' && 'true' || 'false' }}", job)
        self.assertIn("python: 'true'", job)
        self.assertEqual(self.script.count('playwright install'), 1)
        self.assertIn('playwright install', self.body('tests'))

    def test_only_the_deploy_parts_skip_the_npm_install_and_its_cache(self):
        for name in ('npm-ci', 'npm-cache'):
            self.assertIn(name + ": ${{ startsWith(matrix.part, 'deploy') && 'false' || 'true' }}", self.static_job())
        for part in self.parts():
            with self.subTest(part=part):
                self.assertNotEqual(part.startswith('deploy'), 'install_dependencies' in self.body(part))

    def test_pgvector_is_installed_for_each_part_whose_tests_create_the_extension(self):
        step = re.search(r'(?ms)^      - name: Postgres extensions\n(.*?)(?=^      - )', self.static_job()).group(1)
        self.assertEqual(re.findall(r"matrix\.part == '([a-z-]+)'", step), ['policies', 'deploy-restore-upgrade'])
        self.assertIn('postgresql-16-pgvector', step)

    def test_swap_is_added_before_the_web_type_check(self):
        job = self.static_job()
        step = re.search(r'(?ms)^      - name: Swap for the web type check\n(.*?)(?=^      - )', job).group(1)
        self.assertIn("if: matrix.part == 'policies' && steps.profile.outputs.mode != 'docs'", step)
        self.assertIn('sudo swapon /swapfile', step)
        self.assertIn('free -g', step)
        self.assertLess(job.index('Swap for the web type check'), job.index('run: deploy/ci/static.sh'))

    def test_the_stage_stays_one_job_for_the_aggregate_and_the_cache(self):
        self.assertNotIn('stage-pass', self.static_job())
        aggregate = re.search(r'(?ms)^  ci-result:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n)', self.workflow).group(1)
        self.assertRegex(aggregate, r'needs: \[scope, static, ')
        self.assertIn('.static.result == "success"', aggregate)

    def test_the_documentation_profile_runs_in_one_part_only(self):
        job = self.static_job()
        self.assertIn("if: steps.profile.outputs.mode == 'docs' && matrix.part == 'policies'", job)
        self.assertEqual(job.count("steps.profile.outputs.mode != 'docs'"), 5)  # setup, Python tools, Semgrep rulesets, swap, the script

    def test_the_script_runs_one_part_or_all_and_refuses_an_unknown_one(self):
        result = subprocess.run(['bash', str(ROOT / 'deploy/ci/static.sh'), 'unknown'], capture_output=True, text=True, check=False)
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('usage: static.sh', result.stderr)
        self.assertIn('all) for each in "${PARTS[@]}"; do "$each"; done', self.script)


class DeployTestSplitTest(unittest.TestCase):
    """The deploy parts run every deploy/test_*.py file exactly once; static.sh runs with a recording python3."""
    PARTS = ('deploy', 'deploy-restore', 'deploy-restore-upgrade', 'deploy-slow')

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / 'deploy/ci').mkdir(parents=True)
        shutil.copy(ROOT / 'deploy/ci/static.sh', self.root / 'deploy/ci/static.sh')
        self.files = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / 'deploy').glob('test_*.py'))
        for name in self.files:
            (self.root / name).touch()
        self.calls = self.root / 'calls'
        (self.root / 'bin').mkdir()
        python = self.root / 'bin/python3'
        python.write_text('#!/bin/sh\necho "$*" >> "$CALLS"\n')
        python.chmod(0o755)

    def run_part(self, part, **environment):
        """The result of one part and the deploy/test_*.py files it handed to unittest."""
        self.calls.write_text('')
        env = {'PATH': f"{self.root / 'bin'}:{os.environ['PATH']}", 'CALLS': str(self.calls), **environment}
        result = subprocess.run(['bash', str(self.root / 'deploy/ci/static.sh'), part], env=env, capture_output=True, text=True, check=False)
        return result, re.findall(r'(?<=\s)deploy/test_\S+', self.calls.read_text())

    def split(self):
        ran = {}
        for part in self.PARTS:
            result, ran[part] = self.run_part(part)
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            self.assertTrue(ran[part], part)
        return ran

    def assert_every_part_refuses(self, entry):
        for part in self.PARTS:
            with self.subTest(entry=entry, part=part):
                result, ran = self.run_part(part)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(entry, result.stderr)
                self.assertEqual(ran, [])

    def test_the_parts_share_no_file_and_together_run_the_whole_glob(self):
        ran = self.split()
        for one, other in itertools.combinations(self.PARTS, 2):
            self.assertEqual(set(ran[one]) & set(ran[other]), set(), (one, other))
        self.assertEqual(sorted(sum(ran.values(), [])), self.files)

    def test_each_part_installs_every_package_its_tests_import(self):
        # -S leaves site-packages out, so an import works only from the standard library, the repository or the stand-ins
        # for what the part installs, whatever this interpreter has.
        probe = textwrap.dedent('''
            import importlib, sys
            from unittest import mock
            installed, *modules = sys.argv[1:]
            sys.modules.update({name: mock.MagicMock() for name in installed.split()})
            for module in modules:
                try:
                    importlib.import_module(module)
                except ModuleNotFoundError as error:
                    print(f'{module}: {error.name}')
        ''')
        import_names = {'pyyaml': 'yaml'}
        for part in self.PARTS:
            result, files = self.run_part(part, GITHUB_ACTIONS='true')
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            calls = self.calls.read_text()
            packages = [import_names.get(name, name) for name in re.findall(r'(\S+)==', calls)]
            for folder in re.findall(r'discover -s (\S+)', calls):
                files += [path.relative_to(ROOT).as_posix() for path in (ROOT / folder).rglob('test_*.py')]
            modules = [name.removesuffix('.py').replace('/', '.') for name in files]
            with self.subTest(part=part):
                done = subprocess.run([sys.executable, '-S', '-B', '-c', probe, ' '.join(packages), *modules], cwd=ROOT,
                                      env={**os.environ, 'PYTHONPATH': 'deploy'}, capture_output=True, text=True, check=False)
                self.assertEqual((done.returncode, done.stdout), (0, ''), done.stderr)

    def test_a_new_file_runs_in_one_part_without_being_listed(self):
        for name, owner in (('deploy/test_brand_new.py', 'deploy'), ('deploy/test_workspace_restore_brand_new.py', 'deploy-restore'),
                            ('deploy/test_workspace_restore_undo.py', 'deploy')):
            (self.root / name).touch()
            self.assertEqual([part for part, files in self.split().items() if name in files], [owner])

    def test_the_upgrade_file_has_a_part_to_itself(self):
        self.assertEqual(self.split()['deploy-restore-upgrade'], ['deploy/test_workspace_restore_upgrade.py'])

    def test_a_listed_file_that_is_gone_fails_before_any_test(self):
        for name in (*self.split()['deploy-slow'], 'deploy/test_restore_original.py', 'deploy/test_workspace_restore_upgrade.py'):
            (self.root / name).rename(self.root / 'deploy/test_renamed.py')
            self.assert_every_part_refuses(name)
            (self.root / 'deploy/test_renamed.py').rename(self.root / name)

    def test_a_listed_glob_that_matches_nothing_fails_before_any_test(self):
        for path in (self.root / 'deploy').glob('test_workspace_restore_*.py'):
            path.unlink()
        self.assert_every_part_refuses('deploy/test_workspace_restore_[!u]*.py')

    def test_a_file_of_two_groups_fails_before_any_test(self):
        script = self.root / 'deploy/ci/static.sh'
        text = script.read_text()
        for name in ('deploy/test_restore_original.py', 'deploy/test_workspace_restore_upgrade.py'):
            script.write_text(text.replace('DEPLOY_SLOW_TESTS=(', f'DEPLOY_SLOW_TESTS=({name}'))
            self.assert_every_part_refuses(name)


class ContractFixturesJobTest(unittest.TestCase):
    """The serializer-to-zod parity check runs on full CI and feeds ci-result."""
    workflow = (ROOT / '.github/workflows/ci.yml').read_text()

    def job(self):
        return re.search(r'(?ms)^  contract-fixtures:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n)', self.workflow).group(1)

    def record_job(self):
        return re.search(r'(?ms)^  contract-fixtures-record:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n)', self.workflow).group(1)

    def shards(self):
        """The shard count of tools/contract_fixtures.py (SHARD_COUNT): the workflow matrix must list exactly 1..N."""
        return int(re.search(r'(?m)^SHARD_COUNT\s*=\s*(\d+)', (ROOT / 'tools/contract_fixtures.py').read_text()).group(1))

    def aggregate(self):
        return re.search(r'(?ms)^  ci-result:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n)', self.workflow).group(1)

    def test_both_jobs_run_on_a_full_dispatch_or_push_to_main(self):
        for job in (self.job(), self.record_job()):
            self.assertIn("    if: inputs.full || (github.event_name == 'push' && github.ref == 'refs/heads/main')\n", job)

    def test_the_record_matrix_matches_the_tool_shard_count(self):
        job, count = self.record_job(), self.shards()
        self.assertIn('shard: [' + ', '.join(str(n) for n in range(1, count + 1)) + ']', job)
        self.assertIn(f'deploy/ci/contract-fixtures.sh --shard ${{{{ matrix.shard }}}}/{count}', job)
        self.assertIn('fail-fast: false', job)

    def test_the_record_shards_run_on_the_odoo_toolchain_and_upload_what_they_recorded(self):
        job = self.record_job()
        self.assertIn("odoo: 'true'", job)
        self.assertIn('timeout-minutes: 120', job)
        self.assertIn('CONTRACT_FIXTURES_OUT: ${{ runner.temp }}/contract-fixtures', job)
        self.assertIn('name: contract-fixtures-${{ matrix.shard }}', job)
        self.assertNotIn('include-hidden-files', job)
        self.assertIn('if-no-files-found: error', job)
        self.assertNotIn('continue-on-error', job)

    def test_the_comparison_waits_for_every_record_shard_and_needs_no_odoo(self):
        job = self.job()
        self.assertIn('needs: [scope, contract-fixtures-record]', job)
        self.assertNotIn("odoo: 'true'", job)
        self.assertNotIn('continue-on-error', job)
        self.assertIn('uses: actions/download-artifact@', job)
        self.assertRegex(job, r'download-artifact@[0-9a-f]{40} # v')
        self.assertIn('pattern: contract-fixtures-*', job)
        self.assertNotIn('merge-multiple', job)
        self.assertNotIn('gh run download', job)
        self.assertNotIn('GH_TOKEN', job)
        dirs = ' '.join(f'"$shards/contract-fixtures-{n}"' for n in range(1, self.shards() + 1))
        self.assertIn('python3 -B tools/contract_fixtures.py --compare ' + dirs, job)

    def test_a_red_job_fails_the_aggregate(self):
        aggregate = self.aggregate()
        self.assertRegex(aggregate, r'needs: \[[^\]]*\bcontract-fixtures-record\b[^\]]*\bcontract-fixtures\b')

    def test_a_full_dispatch_requires_both_jobs_to_succeed(self):
        self.assertIn('."contract-fixtures-record".result == "success" and ."contract-fixtures".result == "success"', self.aggregate())


class ChainedJobsTest(unittest.TestCase):
    """Jobs chained behind another stage keep running after a skipped upstream stage; none may use always()."""
    workflow = (ROOT / '.github/workflows/ci.yml').read_text()
    CHAIN = {'vendor-admin': ['scope', 'ai-service'], 'control-plane': ['scope', 'vendor-admin'],
             'restore-drill': ['scope', 'upgrade'], 'image': ['scope', 'restore-drill']}

    def job(self, name):
        return re.search(rf'(?ms)^  {name}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n)', self.workflow).group(1)

    def test_each_chained_job_names_its_needs_and_gates_on_scope_and_its_stage(self):
        for name, needs in self.CHAIN.items():
            job = self.job(name)
            with self.subTest(job=name):
                self.assertIn(f"    needs: [{', '.join(needs)}]\n", job)
                self.assertIn("    if: ${{ !cancelled() && needs.scope.result == 'success' && "
                              f"contains(fromJSON(needs.scope.outputs.stages), '{name}') }}}}\n", job)
                # Job level only: a step of `image` keeps `if: always()` to upload the SBOM after a failure.
                self.assertNotRegex(job, r'(?m)^    if:.*always\(\)')

    def test_the_aggregate_reads_the_draft_condition_its_name_uses(self):
        aggregate = self.job('ci-result')
        draft = "github.event_name == 'pull_request' && github.event.pull_request.draft"
        self.assertIn(f"name: ${{{{ inputs.staging_web && 'staging-web-result' || {draft} && 'ci-draft' || 'ci-result' }}}}", aggregate)
        self.assertIn(f"IS_DRAFT: ${{{{ {draft} }}}}", aggregate)


class RestoreDrillJobTest(unittest.TestCase):
    """The atomic restore needs its own PostgreSQL lock budget verified before the drill."""
    workflow = (ROOT / '.github/workflows/ci.yml').read_text()

    def job(self):
        return re.search(r'(?ms)^  restore-drill:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n)', self.workflow).group(1)

    def test_only_the_restore_drill_postgres_service_sets_the_lock_budget(self):
        self.assertRegex(
            self.job(),
            r'(?m)^    services:\n      postgres:\n        image: [^\n]+\n        env:\n'
            r'(?:          [^\n]+\n)*          POSTGRES_INITDB_ARGS: --set=max_locks_per_transaction=128$',
        )
        self.assertEqual(re.findall(r'(?m)^ *POSTGRES_INITDB_ARGS:.*max_locks_per_transaction.*$', self.workflow),
                         ['          POSTGRES_INITDB_ARGS: --set=max_locks_per_transaction=128'])

    def test_drill_runs_once_only_after_a_successful_lock_budget_check(self):
        step = re.search(r'(?m)^      - name: Run the atomic restore drill\n'
                         r'        run: \|\n((?:          [^\n]*\n|\n)+)', self.job())
        self.assertIsNotNone(step, 'the restore-drill step must check the effective PostgreSQL setting')
        script = textwrap.dedent(step.group(1))

        cases = (
            ('128', 0, True),
            ('64', 0, False),
            ('1280', 0, False),
            ('128', 1, False),
        )
        for value, psql_exit, should_run in cases:
            with self.subTest(value=value, psql_exit=psql_exit), tempfile.TemporaryDirectory() as directory:
                workspace = Path(directory)
                bin_dir = workspace / 'pg bin'
                bin_dir.mkdir()
                psql = bin_dir / 'psql'
                psql.write_text(
                    '#!/bin/sh\n'
                    'printf "psql\\n" >>calls\n'
                    'printf "%s\\n" "$@" >>calls\n'
                    'printf "%s\\n" "$PSQL_VALUE"\n'
                    'exit "$PSQL_EXIT"\n',
                )
                psql.chmod(0o755)
                drill = workspace / 'deploy/ci/restore-drill.sh'
                drill.parent.mkdir(parents=True)
                drill.write_text('#!/bin/sh\nprintf "drill\\n" >>calls\n')
                drill.chmod(0o755)

                result = subprocess.run(
                    ['/bin/bash', '-e', '-c', script],
                    cwd=workspace,
                    env={'PATH': str(bin_dir), 'PG_BIN_DIR': str(bin_dir),
                         'PSQL_VALUE': value, 'PSQL_EXIT': str(psql_exit)},
                    capture_output=True, text=True, check=False, timeout=10,
                )
                self.assertEqual(result.returncode == 0, should_run, result.stderr)
                calls = ['psql', '-X', '-At', '-d', 'postgres', '-c', 'SHOW max_locks_per_transaction']
                if should_run:
                    calls.append('drill')
                self.assertEqual((workspace / 'calls').read_text().splitlines(), calls)


class PublishCIGateTest(unittest.TestCase):
    """A release tag must not publish a commit whose full ci run on main never passed; publish.sh check runs the gate."""
    SHA = 'a' * 40
    OTHER = 'b' * 40

    @classmethod
    def setUpClass(cls):
        cls.gate = load_gate()

    def verdict(self, run=None, jobs=None):
        run = self.run_of() if run is None else run
        jobs = self.jobs(run) if jobs is None else jobs
        return self.gate.check_run(run, jobs, self.SHA, set(full_ci_job_names())) or ''

    def run_of(self, **changes):
        return workflow_run(self.SHA, **changes)

    def jobs(self, run=None, omit=(), **conclusions):
        return workflow_jobs(self.run_of() if run is None else run, omit=omit, **conclusions)

    def test_the_stage_list_matches_the_workflow_jobs(self):
        workflow = (WORKFLOW_DIR / 'workflows/ci.yml').read_text()
        declared = re.findall(r'(?m)^  ([a-z][a-z0-9-]+):$', workflow.split('\njobs:\n', 1)[1])
        stages = json.loads(subprocess.check_output(
            [sys.executable, '-B', 'tools/ci_scope.py', '--full', '--stages'], cwd=ROOT, text=True))
        self.assertEqual([name for name in declared if name in stages], stages)
        self.assertEqual(sorted(set(declared) - set(stages)),
                         ['ci-result', 'contract-fixtures', 'contract-fixtures-record', 'main-alert', 'scope'])
        static = workflow.split('\n  static:\n', 1)[1].split('\n  ai-service:\n', 1)[0]
        self.assertEqual(re.findall(r'(?m)^        part: \[([^\n]+)\]$', static), ['policies, deploy, deploy-restore, deploy-restore-upgrade, deploy-slow, tests'])

    def test_a_green_run_passes(self):
        self.assertEqual('', self.verdict())

    def test_a_failed_or_skipped_job_names_the_exact_job_and_conclusion(self):
        cases = [('odoo (shard 2)', 'failure'), ('image', 'cancelled'), ('contract-fixtures', 'skipped')]
        for name, conclusion in cases:
            with self.subTest(name=name, conclusion=conclusion):
                reason = self.verdict(jobs=self.jobs(**{name: conclusion}))
                self.assertIn('ci run 4242', reason)
                self.assertIn(f'{name} concluded {conclusion}', reason)

    def test_a_cancelled_run_refuses(self):
        reason = self.verdict(self.run_of(conclusion='cancelled'))
        self.assertIn('ci run 4242', reason)
        self.assertIn('concluded cancelled, not success', reason)

    def test_a_full_run_cannot_omit_any_required_job(self):
        cases = ('ci-result', 'scope', 'static (tests)', 'image', 'odoo (shard 4)', 'contract-fixtures-record (shard 3)',
                 *[name for name in full_ci_job_names() if name.startswith(('odoo-app-standalone (', 'odoo-bridge ('))])
        for name in cases:
            with self.subTest(name=name):
                self.assertIn(f'has no {name} job', self.verdict(jobs=self.jobs(omit=(name,))))

    def test_an_unknown_or_duplicate_job_cannot_pass(self):
        for change, reason in (({'name': 'unknown'}, 'unexpected job unknown'),
                               ({}, 'duplicate job static (tests)'),
                               ({'id': 5000, 'name': 'main-alert'}, 'duplicate job id 5000')):
            with self.subTest(change=change):
                jobs = self.jobs()
                job = next(job for job in jobs if job['name'] == 'static (tests)')
                jobs.append({**job, 'id': 6161, **change})
                self.assertIn(reason, self.verdict(jobs=jobs))

    def test_main_alert_does_not_bind_the_verdict_of_a_successful_run(self):
        jobs = self.jobs()
        jobs.append({**jobs[0], 'id': 6161, 'name': 'main-alert', 'conclusion': 'skipped', 'started_at': None})
        self.assertEqual('', self.verdict(jobs=jobs))

    def test_a_success_conclusion_does_not_prove_an_unfinished_job(self):
        jobs = self.jobs()
        jobs[0]['status'] = 'in_progress'
        self.assertIn('job scope is in_progress, not completed', self.verdict(jobs=jobs))

    def test_a_job_with_malformed_execution_times_is_not_proof(self):
        for change in ({'started_at': None}, {'started_at': '2026-12-01T00:02:00'},
                       {'completed_at': '2026-11-30T23:59:00Z'}):
            with self.subTest(change=change):
                jobs = self.jobs()
                jobs[0].update(change)
                self.assertIn('job scope has invalid execution times', self.verdict(jobs=jobs))

    def test_a_job_from_another_sha_run_or_attempt_cannot_pass(self):
        for change in ({'head_sha': self.OTHER}, {'run_id': 91}, {'run_attempt': 2}, {'run_attempt': True}):
            with self.subTest(change=change):
                jobs = self.jobs()
                jobs[0].update(change)
                self.assertIn('scope does not belong to', self.verdict(jobs=jobs))

    def test_a_failed_jobs_only_rerun_cannot_pass_with_a_copied_success(self):
        run = self.run_of(run_attempt=2, run_started_at='2026-12-01T01:01:00Z')
        jobs = [{**job, 'started_at': '2026-12-01T01:02:00Z', 'completed_at': '2026-12-01T01:12:00Z'}
                for job in self.jobs(run)]
        self.assertEqual('', self.verdict(run, jobs))
        # GitHub may copy a green job to attempt 2 with a new ID and a new
        # run_attempt field while retaining the original execution timestamps.
        jobs[0].update(id=7890, started_at='2026-12-01T00:02:00Z', completed_at='2026-12-01T00:12:00Z')
        self.assertIn('re-run all jobs', self.verdict(run, jobs))

    def test_a_run_for_another_sha_refuses(self):
        self.assertIn(f'is a run of {self.OTHER}', self.verdict(self.run_of(head_sha=self.OTHER)))
        run, reason = self.gate.select_run(workflow_runs(self.run_of(head_sha=self.OTHER)), self.SHA)
        self.assertIsNone(run)
        self.assertIn('no push or workflow_dispatch run of main', reason)

    def test_only_a_push_or_manual_run_of_main_is_judged(self):
        for change in ({'event': 'pull_request', 'head_branch': 'feature'}, {'event': 'pull_request'},
                       {'event': 'merge_group'}, {'event': 'schedule'}, {'head_branch': 'feature'},
                       {'event': 'workflow_dispatch', 'head_branch': 'feature'}):
            with self.subTest(run=change):
                run, reason = self.gate.select_run(workflow_runs(self.run_of(**change)), self.SHA)
                self.assertIsNone(run)
                self.assertIn('no push or workflow_dispatch run of main', reason)
                self.assertIn('is not a push or workflow_dispatch run of main', self.verdict(self.run_of(**change)))

    def test_a_complete_manual_full_run_of_main_passes(self):
        run = self.run_of(event='workflow_dispatch')
        self.assertEqual((run, None), self.gate.select_run(workflow_runs(run), self.SHA))
        self.assertEqual('', self.verdict(run))

    def test_a_partial_manual_run_cannot_pass(self):
        run = self.run_of(event='workflow_dispatch')
        self.assertIn('not success', self.verdict(run, partial_dispatch_jobs(run)))
        static_only = self.jobs(run, omit=[name for name in full_ci_job_names()
                                           if name not in ('scope', 'ci-result') and not name.startswith('static (')])
        self.assertIn('has no image job', self.verdict(run, static_only))

    def test_the_newest_run_decides_across_the_two_events(self):
        for older_event, newer_event in (('push', 'workflow_dispatch'), ('workflow_dispatch', 'push')):
            older = self.run_of(id=1, event=older_event, created_at='2026-11-01T00:00:00Z')
            for status, conclusion in (('completed', 'cancelled'), ('completed', 'failure'), ('queued', None)):
                with self.subTest(newer=newer_event, status=status, conclusion=conclusion):
                    newer = self.run_of(id=2, event=newer_event, status=status, conclusion=conclusion)
                    run, reason = self.gate.select_run(workflow_runs(newer, older), self.SHA)
                    self.assertIsNone(reason)
                    self.assertEqual(run['id'], 2)
                    self.assertIn('ci run 2', self.verdict(run))
            with self.subTest(newer=newer_event, older='cancelled'):
                cancelled = {**older, 'conclusion': 'cancelled'}
                run, _ = self.gate.select_run(workflow_runs(self.run_of(id=2, event=newer_event), cancelled), self.SHA)
                self.assertEqual('', self.verdict(run))

    def test_the_newest_run_is_judged_even_when_it_is_pending(self):
        older = self.run_of(id=1, created_at='2026-11-01T00:00:00Z')
        for status, conclusion in (('completed', 'failure'), ('in_progress', None), ('queued', None)):
            with self.subTest(status=status):
                newer = self.run_of(id=2, status=status, conclusion=conclusion)
                run, reason = self.gate.select_run(workflow_runs(older, newer), self.SHA)
                self.assertIsNone(reason)
                self.assertEqual(run['id'], 2)
                self.assertIn('ci run 2', self.verdict(run))

    def test_a_missing_or_truncated_run_list_cannot_pass(self):
        for total in (None, True, '1', 2, 0):
            with self.subTest(total=total):
                run, reason = self.gate.select_run({'total_count': total, 'workflow_runs': [self.run_of()]}, self.SHA)
                self.assertIsNone(run)
                self.assertIn('workflow run list', reason)

    def command(self, *args):
        return subprocess.run([sys.executable, '-B', str(GATE), *args], capture_output=True, text=True, check=False, cwd=ROOT)

    def test_select_cli_reports_an_unreadable_runs_document(self):
        with tempfile.TemporaryDirectory() as folder:
            unreadable = self.command('select', '--sha', self.SHA, '--runs', str(Path(folder) / 'none.json'))
            self.assertEqual(unreadable.returncode, 1)
            self.assertIn('cannot read', unreadable.stdout)


if __name__ == '__main__':
    unittest.main()
