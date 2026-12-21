"""Exercise the actual aggregate workflow command with GitHub-shaped job results."""
from __future__ import annotations

import json
import os
import subprocess
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CiResultTest(unittest.TestCase):
    def gate(self, selected, results=None, scope='success', *, draft=False, extra_env=None):
        workflow = (ROOT / '.github/workflows/ci.yml').read_text()
        step = workflow.split('- name: Require every selected stage to pass\n', 1)[1]
        block = step.split('        run: |\n', 1)[1]
        lines = []
        for line in block.splitlines():
            if line and not line.startswith('          '):
                break
            lines.append(line)
        command = textwrap.dedent('\n'.join(lines))
        needs = {
            'scope': {'result': scope, 'outputs': {} if selected is None else {'stages': json.dumps(selected)}},
            'static': {'result': 'success', 'outputs': {}},
            'e2e-mock': {'result': 'skipped', 'outputs': {}},
        }
        for name, result in (results or {}).items():
            needs[name] = {'result': result, 'outputs': {}}
        return subprocess.run(
            ['bash', '-e', '-o', 'pipefail', '-c', command], cwd=ROOT,
            env={**os.environ, 'NEEDS': json.dumps(needs), 'IS_DRAFT': str(draft).lower(), **(extra_env or {})}, capture_output=True, text=True, check=False)

    def test_unselected_stage_can_be_skipped(self):
        self.assertEqual(self.gate(['static']).returncode, 0)

    def test_the_summary_names_the_deferred_stages_a_run_left_out(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            summary = Path(folder) / 'summary.md'
            result = self.gate(['static', 'upgrade'], {'upgrade': 'success'}, extra_env={'GITHUB_STEP_SUMMARY': str(summary)})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('restore-drill, image: left to the push to main', summary.read_text())
            self.assertIn('Deferred stages not run on this', result.stdout)

    def test_selected_stage_must_not_be_skipped(self):
        self.assertNotEqual(self.gate(['static', 'e2e-mock']).returncode, 0)

    def test_selected_success_passes(self):
        self.assertEqual(self.gate(['static', 'e2e-mock'], {'e2e-mock': 'success'}).returncode, 0)

    def test_failure_or_cancellation_never_passes(self):
        for status in ('failure', 'cancelled'):
            with self.subTest(status=status):
                self.assertNotEqual(self.gate(['static', 'e2e-mock'], {'e2e-mock': status}).returncode, 0)

    def test_selected_missing_job_fails(self):
        self.assertNotEqual(self.gate(['static', 'missing-job']).returncode, 0)

    def test_scope_failure_fails(self):
        result = self.gate(None, scope='failure')
        self.assertEqual(result.returncode, 1)
        self.assertIn('scope did not succeed (failure)', result.stdout)
        self.assertNotIn('mark the PR ready', result.stdout)

    def test_a_draft_passes_with_a_notice_and_a_summary(self):
        # A draft PR skips scope, which leaves its outputs empty; jq must not crash on the missing stages.
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            summary = Path(folder) / 'summary.md'
            result = self.gate(None, scope='skipped', draft=True, extra_env={'GITHUB_STEP_SUMMARY': str(summary)})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('::notice::This PR is a draft: no stage ran and ci-result is not reported', result.stdout)
            self.assertIn('No stage ran and `ci-result` is not reported', summary.read_text())
            self.assertNotIn('jq: error', result.stderr)

    def test_a_draft_never_carries_the_ci_result_name(self):
        workflow = (ROOT / '.github/workflows/ci.yml').read_text()
        job = workflow.split('\n  ci-result:\n', 1)[1].split('\n    if: always()', 1)[0]
        name = next(line for line in job.splitlines() if line.strip().startswith('name:'))
        self.assertIn("github.event.pull_request.draft && 'ci-draft' || 'ci-result'", name)
        self.assertNotIn("'ci-result' &&", name)

    def test_a_non_draft_skipped_scope_still_fails(self):
        self.assertEqual(self.gate(None, scope='skipped').returncode, 1)

    def test_full_scope_and_full_verdict_use_the_same_trigger(self):
        workflow = (ROOT / '.github/workflows/ci.yml').read_text()
        scope, aggregate = (workflow.split(f'\n  {job}:\n', 1)[1].split('\n  ' + following + ':', 1)[0]
                            for job, following in (('scope', 'static'), ('ci-result', 'main-alert')))
        expected = "FULL: ${{ inputs.full || (github.event_name == 'push' && github.ref == 'refs/heads/main') }}"
        self.assertIn(expected, scope)
        self.assertIn(expected, aggregate)

    def test_a_full_run_needs_both_contract_fixture_jobs_green(self):
        full = {'extra_env': {'FULL': 'true'}}
        green = {'contract-fixtures-record': 'success', 'contract-fixtures': 'success'}
        self.assertEqual(self.gate(['static'], green, **full).returncode, 0)
        for results in ({'contract-fixtures-record': 'failure', 'contract-fixtures': 'skipped'},
                        {'contract-fixtures-record': 'success', 'contract-fixtures': 'skipped'},
                        {'contract-fixtures-record': 'skipped', 'contract-fixtures': 'skipped'}):
            with self.subTest(results=results):
                self.assertNotEqual(self.gate(['static'], results, **full).returncode, 0)

    def test_both_contract_fixture_jobs_may_be_skipped_outside_a_full_run(self):
        self.assertEqual(self.gate(['static'], {'contract-fixtures-record': 'skipped', 'contract-fixtures': 'skipped'}).returncode, 0)

    def test_static_failure_fails(self):
        self.assertNotEqual(self.gate(['static'], {'static': 'failure'}).returncode, 0)

    def test_selection_cannot_omit_static(self):
        self.assertNotEqual(self.gate([]).returncode, 0)

    def test_selection_must_be_an_array(self):
        self.assertNotEqual(self.gate('static').returncode, 0)

    def test_unexpected_running_stage_failure_is_not_ignored(self):
        self.assertNotEqual(self.gate(['static'], {'e2e-mock': 'failure'}).returncode, 0)


if __name__ == '__main__':
    unittest.main()
