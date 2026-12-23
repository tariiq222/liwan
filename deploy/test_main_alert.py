# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The main-alert and scan-alert jobs and their script: when it runs and which issue calls it makes for each result."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'deploy/ci/main-alert.sh'
RUN_URL = 'https://github.com/o/r/actions/runs/77'
FINDING = 'liwan-web:ci-77: HIGH CVE-2099-%d libfake 1.0 -> fixed in 1.1'


class WorkflowWiringTest(unittest.TestCase):
    workflow = (ROOT / '.github/workflows/ci.yml').read_text()

    def job(self, name):
        return re.search(rf'(?ms)^  {re.escape(name)}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)', self.workflow).group(1)

    def test_runs_after_ci_result_on_main_pushes_only(self):
        job = self.job('main-alert')
        self.assertIn('needs: ci-result\n', job)
        self.assertIn("if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'", job)
        for event in ('pull_request', 'merge_group', 'workflow_dispatch', 'schedule'):
            self.assertNotIn(event, job)

    def test_has_only_the_permissions_the_script_needs(self):
        permissions = re.search(r'(?m)^    permissions:\n((?:      [a-z]+: [a-z]+\n)+)', self.job('main-alert')).group(1)
        self.assertEqual(permissions.split(), ['contents:', 'read', 'actions:', 'read', 'issues:', 'write'])

    def test_passes_the_token_and_the_ci_result_to_the_script(self):
        job = self.job('main-alert')
        self.assertIn('- run: deploy/ci/main-alert.sh ci\n', job)
        self.assertIn('GH_TOKEN: ${{ github.token }}', job)
        self.assertIn('ALERT_RESULT: ${{ needs.ci-result.result }}', job)

    def test_the_aggregate_does_not_depend_on_the_alert(self):
        ci_result = self.job('ci-result')
        self.assertNotIn('main-alert', ci_result)
        needs = re.search(r'(?m)^    needs: \[(.*)\]$', ci_result).group(1)
        self.assertNotIn('main-alert', needs)


class ImageScanWiringTest(unittest.TestCase):
    workflow = (ROOT / '.github/workflows/image-scan.yml').read_text()
    job = WorkflowWiringTest.job

    def test_alerts_after_the_image_job_on_main_only(self):
        job = self.job('scan-alert')
        self.assertIn('needs: image\n', job)
        self.assertIn("if: always() && github.ref == 'refs/heads/main'\n", job)
        self.assertIn('timeout-minutes: 5\n', job)

    def test_only_the_alert_job_may_write_and_only_issues(self):
        permissions = re.search(r'(?m)^    permissions:\n((?:      [a-z]+: [a-z]+\n)+)', self.job('scan-alert')).group(1)
        self.assertEqual(permissions.split(), ['contents:', 'read', 'issues:', 'write'])
        self.assertIn('\npermissions:\n  contents: read\n\n', self.workflow)
        self.assertEqual(self.workflow.count('permissions:'), 2)

    def test_passes_the_token_the_result_and_the_findings_to_the_script(self):
        job = self.job('scan-alert')
        self.assertIn('- run: deploy/ci/main-alert.sh image-scan\n', job)
        self.assertIn('GH_TOKEN: ${{ github.token }}', job)
        self.assertIn('ALERT_RESULT: ${{ needs.image.result }}', job)
        self.assertIn('SCAN_FINDINGS: ${{ needs.image.outputs.findings }}', job)

    def test_the_image_job_outputs_the_findings_of_a_failed_run(self):
        self.assertIn('\n  LIWAN_SCAN_FINDINGS: ${{ github.workspace }}/scan-findings.txt\n', self.workflow)
        job = self.job('image')
        self.assertIn('findings: ${{ steps.findings.outputs.findings }}', job)
        self.assertIn('id: findings\n        if: failure()\n', job)

    def test_a_hung_scan_fails_the_job_before_the_job_timeout_cancels_it(self):
        job = self.job('image')
        step = re.search(r'(?m)^      - run: deploy/ci/image\.sh\n        timeout-minutes: (\d+)$', job)
        self.assertIsNotNone(step)
        self.assertLess(int(step.group(1)), int(re.search(r'(?m)^    timeout-minutes: (\d+)$', job).group(1)))

    def test_the_image_job_scans_the_branch_tip(self):
        self.assertRegex(self.job('image'), r'actions/checkout@\S+ # \S+\n        with:\n          ref: \$\{\{ github\.ref \}\}\n')

    def test_a_hung_checkout_or_upload_fails_the_job_too(self):
        steps = re.split(r'(?m)^      (?=- |# )', self.job('image'))
        for action in ('actions/checkout@', 'actions/upload-artifact@'):
            with self.subTest(action=action):
                step = next(step for step in steps if f'uses: {action}' in step)
                self.assertIn('\n        timeout-minutes: 5\n', step)

    def test_runs_of_one_ref_are_queued_not_cancelled(self):
        self.assertIn('\nconcurrency:\n  group: image-scan-${{ github.ref }}\n  cancel-in-progress: false\n', self.workflow)

    def collect(self, content):
        step = self.job('image').split('id: findings\n')[1].split('run: |\n')[1]
        commands = []
        for line in step.splitlines():
            if not line.startswith('          '):
                break
            commands.append(line.strip())
        with tempfile.TemporaryDirectory() as temp:
            findings, output = Path(temp) / 'findings', Path(temp) / 'output'
            output.touch()
            if content is not None:
                findings.write_text(content)
            env = {**os.environ, 'LIWAN_SCAN_FINDINGS': str(findings), 'GITHUB_OUTPUT': str(output)}
            subprocess.run(['bash', '-e', '-c', '\n'.join(commands)], env=env, check=True)
            return output.read_text().splitlines()

    def test_the_collect_step_writes_a_delimited_output_only_when_the_file_exists(self):
        lines = self.collect('one\ntwo\n')
        self.assertRegex(lines[0], r'^findings<<findings-[0-9a-f]{32}$')
        self.assertEqual(lines[1:], ['one', 'two', '', lines[0].split('<<')[1]])
        self.assertEqual(self.collect(None), [])

    def test_the_collect_step_cuts_a_long_output_and_still_closes_it(self):
        lines = self.collect('a' * 150000)
        self.assertEqual(lines[1:], ['a' * 100000, lines[0].split('<<')[1]])


class ScriptTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.calls = self.root / 'calls.jsonl'
        self.calls.touch()
        gh = self.root / 'gh'
        gh.write_text(f'#!{sys.executable}\nimport json, os, sys\n'
                      f'args = sys.argv[1:]\nopen({str(self.calls)!r}, "a").write(json.dumps(args) + "\\n")\n'
                      'if os.environ.get("GH_FAIL") == " ".join(args[:2]): sys.exit(1)\n'
                      'if args[:2] == ["issue", "list"]: print(os.environ.get("OPEN_ISSUE", ""))\n'
                      'if args[:2] == ["run", "view"]: print("odoo (shard 3), e2e-mock (shard 1)")\n'
                      'if args[:2] == ["api", "repos/o/r/commits/main"]: print(os.environ["MAIN_SHA"])\n')
        gh.chmod(0o755)

    def run_script(self, result, open_issue='', args=('ci',), **extra):
        env = {**os.environ, 'PATH': f'{self.root}{os.pathsep}{os.environ["PATH"]}', 'GH_TOKEN': 'x',
               'GITHUB_REPOSITORY': 'o/r', 'GITHUB_RUN_ID': '77', 'GITHUB_SERVER_URL': 'https://github.com',
               'GITHUB_SHA': 'abc', 'MAIN_SHA': 'abc', 'ALERT_RESULT': result, 'OPEN_ISSUE': open_issue, **extra}
        process = subprocess.run(['bash', str(SCRIPT), *args], env=env, capture_output=True, text=True, check=False)
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        return process, calls

    def run_scan(self, result, open_issue='', **extra):
        """The image-scan job's environment: no commit, so a head-of-main check could not run."""
        return self.run_script(result, open_issue, args=('image-scan',), GITHUB_SHA='', **extra)

    @staticmethod
    def body(call):
        return call[call.index('--body') + 1]

    @staticmethod
    def verbs(calls):
        """The issue and run calls, after the head-of-main check every red or green run makes first."""
        assert calls[0] == ['api', 'repos/o/r/commits/main', '--jq', '.sha'], calls
        return [' '.join(call[:2]) for call in calls[1:]]

    def test_red_run_without_an_open_issue_creates_the_label_and_the_issue(self):
        process, calls = self.run_script('failure')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(self.verbs(calls), ['run view', 'issue list', 'label create', 'issue create'])
        label = next(call for call in calls if call[:2] == ['label', 'create'])
        self.assertIn('--force', label)
        create = next(call for call in calls if call[:2] == ['issue', 'create'])
        self.assertEqual(create[create.index('--title') + 1], 'CI is red on main')
        self.assertEqual(create[create.index('--label') + 1], 'ci-red')
        body = create[create.index('--body') + 1]
        self.assertIn(RUN_URL, body)
        self.assertIn('odoo (shard 3), e2e-mock (shard 1)', body)

    def test_red_run_with_an_open_issue_only_comments(self):
        process, calls = self.run_script('failure', open_issue='41')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(self.verbs(calls), ['run view', 'issue list', 'issue comment'])
        comment = calls[-1]
        self.assertEqual(comment[2], '41')
        self.assertIn(RUN_URL, comment[comment.index('--body') + 1])

    def test_green_run_comments_and_closes_the_open_issue(self):
        process, calls = self.run_script('success', open_issue='41')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(self.verbs(calls), ['issue list', 'issue comment', 'issue close'])
        self.assertIn(RUN_URL, calls[2][calls[2].index('--body') + 1])
        self.assertEqual(calls[3][2], '41')

    def test_green_run_without_an_open_issue_changes_nothing(self):
        process, calls = self.run_script('success')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(self.verbs(calls), ['issue list'])

    def test_any_other_result_makes_no_call(self):
        for result in ('cancelled', 'skipped'):
            with self.subTest(result=result):
                process, calls = self.run_script(result)
                self.assertEqual((process.returncode, calls), (0, []))

    def test_a_run_of_an_older_commit_changes_nothing(self):
        for result in ('failure', 'success'):
            with self.subTest(result=result):
                self.calls.write_text('')
                process, calls = self.run_script(result, open_issue='41', MAIN_SHA='newer')
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertEqual(self.verbs(calls), [])
                self.assertIn('stale', process.stdout)

    def test_a_failing_issue_call_fails_the_script(self):
        process, _ = self.run_script('failure', GH_FAIL='issue create')
        self.assertNotEqual(process.returncode, 0)

    def test_missing_input_is_refused(self):
        process, _ = self.run_script('failure', GH_TOKEN='')
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(self.calls.read_text(), '')

    def test_a_missing_or_unknown_argument_is_refused(self):
        for args in ((), ('',), ('publish',)):
            with self.subTest(args=args):
                process, calls = self.run_script('failure', args=args)
                self.assertEqual((process.returncode, calls), (2, []))

    def test_red_scan_without_an_open_issue_creates_the_label_and_the_issue(self):
        process, calls = self.run_scan('failure', SCAN_FINDINGS=f'{FINDING % 1}\n{FINDING % 2}\n')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual([' '.join(call[:2]) for call in calls], ['issue list', 'label create', 'issue create'])
        self.assertEqual(calls[0][calls[0].index('--label') + 1], 'image-scan-red')
        self.assertEqual(calls[1][2], 'image-scan-red')
        self.assertEqual(calls[1][calls[1].index('--color') + 1], 'B60205')
        create = calls[2]
        self.assertEqual(create[create.index('--title') + 1], 'Image scan is red on main')
        self.assertEqual(create[create.index('--label') + 1], 'image-scan-red')
        self.assertEqual(self.body(create), f'The `image-scan` run is red: {RUN_URL}\n```\n{FINDING % 1}\n{FINDING % 2}\n```\n'
                         'The list covers only what was scanned before the run stopped: check the run log for a scanner, '
                         'SBOM or time-limit error.')

    def test_red_scan_with_an_open_issue_only_comments(self):
        process, calls = self.run_scan('failure', open_issue='41', SCAN_FINDINGS=FINDING % 1)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual([' '.join(call[:2]) for call in calls], ['issue list', 'issue comment'])
        self.assertEqual(calls[1][2], '41')
        self.assertIn(FINDING % 1, self.body(calls[1]))

    def test_red_scan_without_findings_points_at_the_run_log(self):
        process, calls = self.run_scan('failure', open_issue='41', SCAN_FINDINGS='')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn('No vulnerability line was recorded: read the run log', self.body(calls[-1]))
        self.assertNotIn('```', self.body(calls[-1]))

    def test_a_long_finding_list_is_cut_and_says_how_much(self):
        for name, lines, shown in (('lines', [FINDING % n for n in range(350)], 300),
                                   ('characters', ['x' * 999] * 80, 50)):
            with self.subTest(limit=name):
                self.calls.write_text('')
                process, calls = self.run_scan('failure', open_issue='41', SCAN_FINDINGS='\n'.join(lines))
                self.assertEqual(process.returncode, 0, process.stderr)
                body = self.body(calls[-1])
                self.assertEqual(body.split('```\n')[1].splitlines(), lines[:shown])
                self.assertIn(f'At least {len(lines) - shown} more lines left out', body)
                self.assertLess(len(body), 65536)

    def test_green_scan_comments_and_closes_the_open_issue(self):
        process, calls = self.run_scan('success', open_issue='41')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual([' '.join(call[:2]) for call in calls], ['issue list', 'issue comment', 'issue close'])
        self.assertEqual(self.body(calls[1]), f'The `image-scan` run is green again: {RUN_URL}')
        self.assertEqual(calls[2][2], '41')

    def test_a_cancelled_or_skipped_scan_makes_no_call(self):
        for result in ('cancelled', 'skipped'):
            with self.subTest(result=result):
                process, calls = self.run_scan(result, open_issue='41')
                self.assertEqual((process.returncode, calls), (0, []))


if __name__ == '__main__':
    unittest.main()
