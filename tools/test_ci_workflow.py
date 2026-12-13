# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The CI workflow's own supply chain: pinned actions, one Node version, and the ci run a release tag must carry."""
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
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


class StaticStageTest(unittest.TestCase):
    """`static` is one stage of parallel parts: ci-result and the stage cache still see a single job."""
    script = (ROOT / 'deploy/ci/static.sh').read_text()
    workflow = (ROOT / '.github/workflows/ci.yml').read_text()
    # Everything the single serial script ran before it was split; none of it may drop out of a part.
    COMMANDS = {
        'policies': ('ruff check odoo-addons', 'unittest deploy/test_*.py', 'discover -s deploy/environments',
                     'unittest tools/shared_saas_lifecycle/test_*.py', 'tools/catalog_check.py', 'tools/migration_guard.py',
                     'tools/git_policy.py', 'tools/arch_policy.py', 'tools/semgrep_gate.py', 'tools/forbidden_terms.py',
                     'deploy/image_pins.py', 'npm run check:audit', 'discover -s deploy/release', 'node --test',
                     'npm -w apps/web run postinstall', 'max-old-space-size=8192 npm -w apps/web run lint'),
        'tests': ('npm -w apps/web run postinstall', 'npm -w apps/vendor-admin run postinstall',
                  'npx playwright install chromium', 'npm test'),
    }

    def parts(self):
        return re.search(r'(?m)^PARTS=\(([a-z ]+)\)$', self.script).group(1).split()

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

    def test_the_stage_stays_one_job_for_the_aggregate_and_the_cache(self):
        self.assertNotIn('stage-pass', self.static_job())
        aggregate = re.search(r'(?ms)^  ci-result:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n)', self.workflow).group(1)
        self.assertRegex(aggregate, r'needs: \[scope, static, ')
        self.assertIn('.static.result == "success"', aggregate)

    def test_the_documentation_profile_runs_in_one_part_only(self):
        job = self.static_job()
        self.assertIn("if: steps.profile.outputs.mode == 'docs' && matrix.part == 'policies'", job)
        self.assertEqual(job.count("steps.profile.outputs.mode != 'docs'"), 4)  # setup, Python tools, Semgrep rulesets, the script

    def test_the_script_runs_one_part_or_all_and_refuses_an_unknown_one(self):
        result = subprocess.run(['bash', str(ROOT / 'deploy/ci/static.sh'), 'unknown'], capture_output=True, text=True, check=False)
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('usage: static.sh', result.stderr)
        self.assertIn('all) for each in "${PARTS[@]}"; do "$each"; done', self.script)


class ContractFixturesJobTest(unittest.TestCase):
    """The serializer-to-zod parity check is a full-dispatch-only job: never a pull request, always part of ci-result."""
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

    def test_both_jobs_run_on_a_full_dispatch_only(self):
        for job in (self.job(), self.record_job()):
            self.assertIn("    if: inputs.full\n", job)

    def test_the_record_matrix_matches_the_tool_shard_count(self):
        job, count = self.record_job(), self.shards()
        self.assertIn('shard: [' + ', '.join(str(n) for n in range(1, count + 1)) + ']', job)
        self.assertIn(f'deploy/ci/contract-fixtures.sh --shard ${{{{ matrix.shard }}}}/{count}', job)
        self.assertIn('fail-fast: false', job)

    def test_the_record_shards_run_on_the_odoo_toolchain_and_upload_what_they_recorded(self):
        job = self.record_job()
        self.assertIn("odoo: 'true'", job)
        self.assertIn('timeout-minutes: 60', job)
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
        self.assertIn(f"name: ${{{{ {draft} && 'ci-draft' || 'ci-result' }}}}", aggregate)
        self.assertIn(f"IS_DRAFT: ${{{{ {draft} }}}}", aggregate)


class PublishCIGateTest(unittest.TestCase):
    """A release tag must not publish a commit whose full ci run on main never passed; publish.sh check runs the gate."""
    SHA = 'a' * 40
    OTHER = 'b' * 40

    @classmethod
    def setUpClass(cls):
        cls.gate = load_gate()

    def run_of(self, **changes):
        return {'id': 4242, 'html_url': 'https://github.com/o/r/actions/runs/4242', 'head_sha': self.SHA,
                'event': 'push', 'head_branch': 'main', 'status': 'completed', 'conclusion': 'success',
                'created_at': '2026-12-01T00:00:00Z', **changes}

    def runs(self, *runs):
        return {'workflow_runs': list(runs)}

    def jobs(self, omit=(), **conclusions):
        """One job per stage group plus the aggregate, green unless a test names a conclusion."""
        names = [name for name in (*self.gate.STAGES, self.gate.AGGREGATE) if name not in omit]
        return [{'name': name, 'conclusion': conclusions.get(name, 'success')} for name in names]

    def test_the_required_stages_are_the_stage_jobs_the_workflow_declares(self):
        workflow = (WORKFLOW_DIR / 'workflows/ci.yml').read_text()
        jobs = re.search(r'(?ms)^jobs:\n(.*)\Z', workflow).group(1)
        declared = re.findall(r'(?m)^  ([a-z][a-z0-9-]+):$', jobs)
        self.assertEqual(tuple(name for name in declared if name in self.gate.STAGES), self.gate.STAGES)
        self.assertEqual(sorted(set(declared) - set(self.gate.STAGES)),
                         ['ci-result', 'contract-fixtures', 'contract-fixtures-record', 'main-alert', 'scope'])

    def test_a_green_run_passes(self):
        self.assertIsNone(self.gate.check_run(self.run_of(), self.jobs(), self.SHA))

    def test_a_failed_stage_refuses_and_names_the_run_and_the_stage(self):
        for job in ('odoo', 'odoo (shard 2/6)'):
            with self.subTest(job=job):
                jobs = [entry for entry in self.jobs() if entry['name'] != 'odoo']
                jobs.append({'name': job, 'conclusion': 'failure'})
                reason = self.gate.check_run(self.run_of(), jobs, self.SHA)
                self.assertIn('ci run 4242', reason)
                self.assertIn(f'stage odoo is not green: {job} concluded failure', reason)

    def test_a_cancelled_run_refuses(self):
        reason = self.gate.check_run(self.run_of(conclusion='cancelled'), self.jobs(), self.SHA)
        self.assertIn('ci run 4242', reason)
        self.assertIn('concluded cancelled, not success', reason)

    def test_a_run_without_ci_result_refuses(self):
        reason = self.gate.check_run(self.run_of(), self.jobs(omit=(self.gate.AGGREGATE,)), self.SHA)
        self.assertIn('has no ci-result job', reason)

    def test_a_stage_the_run_never_covered_refuses(self):
        reason = self.gate.check_run(self.run_of(), self.jobs(omit=('image',)), self.SHA)
        self.assertIn('has no image job', reason)

    def test_a_skipped_job_is_not_green(self):
        reason = self.gate.check_run(self.run_of(), self.jobs(static='skipped'), self.SHA)
        self.assertIn('stage static is not green: static concluded skipped', reason)

    def test_a_run_for_another_sha_refuses(self):
        self.assertIn(f'is a run of {self.OTHER}', self.gate.check_run(self.run_of(head_sha=self.OTHER), self.jobs(), self.SHA))
        run, reason = self.gate.select_run(self.runs(self.run_of(head_sha=self.OTHER)), self.SHA)
        self.assertIsNone(run)
        self.assertIn('no completed push run of main', reason)

    def test_only_a_completed_push_run_of_main_is_judged(self):
        for change in ({'status': 'in_progress', 'conclusion': None}, {'event': 'pull_request', 'head_branch': 'feature'},
                       {'event': 'workflow_dispatch'}, {'head_branch': 'feature'}):
            with self.subTest(run=change):
                run, reason = self.gate.select_run(self.runs(self.run_of(**change)), self.SHA)
                self.assertIsNone(run)
                self.assertIn('no completed push run of main', reason)

    def test_the_newest_completed_run_is_the_one_judged(self):
        older = self.run_of(id=1, created_at='2026-11-01T00:00:00Z')
        newer = self.run_of(id=2, created_at='2026-12-01T00:00:00Z', conclusion='failure')
        run, reason = self.gate.select_run(self.runs(older, newer), self.SHA)
        self.assertIsNone(reason)
        self.assertEqual(run['id'], 2)
        self.assertIn('ci run 2', self.gate.check_run(run, self.jobs(), self.SHA))

    def command(self, *args):
        return subprocess.run([sys.executable, '-B', str(GATE), *args], capture_output=True, text=True, check=False, cwd=ROOT)

    def test_the_command_line_prints_the_run_or_the_reason_and_answers_with_its_status(self):
        with tempfile.TemporaryDirectory() as folder:
            runs, jobs = Path(folder) / 'runs.json', Path(folder) / 'jobs.json'
            runs.write_text(json.dumps(self.runs(self.run_of())))
            jobs.write_text(json.dumps({'total_count': len(self.jobs()), 'jobs': self.jobs()}))
            selected = self.command('select', '--sha', self.SHA, '--runs', str(runs))
            self.assertEqual((selected.returncode, selected.stdout.strip()), (0, '4242'))
            verified = self.command('verify', '--sha', self.SHA, '--runs', str(runs), '--jobs', str(jobs))
            self.assertEqual(verified.returncode, 0, verified.stdout)
            self.assertIn('is green', verified.stdout)
            runs.write_text(json.dumps(self.runs(self.run_of(conclusion='failure'))))
            refused = self.command('verify', '--sha', self.SHA, '--runs', str(runs), '--jobs', str(jobs))
            self.assertEqual(refused.returncode, 1)
            self.assertIn('concluded failure', refused.stdout)
            jobs.write_text(json.dumps({'total_count': len(self.jobs()) + 1, 'jobs': self.jobs()}))
            self.assertIn('the job list is truncated', self.command(
                'verify', '--sha', self.SHA, '--runs', str(runs), '--jobs', str(jobs)).stdout)
            unreadable = self.command('select', '--sha', self.SHA, '--runs', str(Path(folder) / 'none.json'))
            self.assertEqual(unreadable.returncode, 1)
            self.assertIn('cannot read', unreadable.stdout)


if __name__ == '__main__':
    unittest.main()
