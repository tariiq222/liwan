"""Fail closed when the manual pinned-web rehearsal could become ordinary release evidence."""
from __future__ import annotations

import itertools
import re
import unittest
from pathlib import Path

from tools import test_ci_result
from tools.test_ci_workflow import full_ci_job_names, load_gate, workflow_jobs, workflow_run, workflow_runs

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github/workflows/ci.yml'
SOURCE_JOBS = (
    'scope', 'static', 'ai-service', 'control-plane', 'vendor-admin', 'odoo',
    'odoo-app-standalone', 'odoo-bridge', 'upgrade', 'restore-drill',
    'contract-fixtures-record', 'contract-fixtures', 'image', 'e2e-mock', 'e2e-odoo', 'rtl-stories',
)
FULL_DEPTH_JOBS = {'scope', 'static', 'upgrade'}
CHECKOUT = 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'
PREPARE = 'python3 -B -m deploy.ci.lib.web_checkout'
TEST_COPY_JOBS = {'odoo', 'odoo-app-standalone', 'contract-fixtures-record'}
TEST_FLAGS = ('--test-copy', '--test-cards', '--test-browser')
STATIC_PARTS = ('policies', 'deploy', 'deploy-restore', 'deploy-restore-upgrade', 'deploy-slow', 'tests')
STATIC_SOURCE_GUARD = "inputs.staging_web && matrix.part != 'tests'"
STATIC_CARDS_GUARD = "inputs.staging_web && matrix.part == 'tests'"


def context(*, staging=False, full=False, event='workflow_dispatch', ref='refs/heads/main', draft=False):
    return {
        'inputs.staging_web': staging, 'inputs.full': full, 'github.event_name': event,
        'github.ref': ref, 'github.sha': 'a' * 40, 'github.event.pull_request.draft': draft,
    }


def expression(value, values):
    """Evaluate the workflow's boolean/string-only guards, preserving Actions' &&/|| selection."""
    body = value.strip().removeprefix('${{').removesuffix('}}').strip()
    tokens = re.findall(r"'[^']*'|[A-Za-z_][A-Za-z0-9_.]*|==|!=|&&|\|\||!|[()]", body)
    python = []
    for token in tokens:
        if token.startswith("'") or token in ('(', ')', '==', '!='):
            python.append(token)
        elif token in ('true', 'false'):
            python.append(str(token == 'true'))
        elif token in ('&&', '||', '!'):
            python.append({'&&': 'and', '||': 'or', '!': 'not'}[token])
        else:
            if token not in values:
                raise AssertionError(f'unsupported workflow expression token: {token}')
            python.append(repr(values[token]))
    return eval(' '.join(python), {'__builtins__': {}}, {})


def render(value, values):
    return re.sub(r'\$\{\{.*?\}\}', lambda match: str(expression(match.group(), values)), value)


def job(workflow, name):
    match = re.search(rf'(?ms)^  {re.escape(name)}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)',
                      workflow.split('\njobs:\n', 1)[1])
    if match is None:
        raise AssertionError(f'missing job: {name}')
    return match.group(1)


def field(body, name, indent):
    match = re.search(rf'(?m)^{" " * indent}{re.escape(name)}: (.+)$', body)
    if match is None:
        raise AssertionError(f'missing {name}')
    return match.group(1).split(' # ', 1)[0]


def expanded(workflow):
    # Resolve only complete checkout mappings and helper-step aliases, never YAML merge keys.
    mappings = {}
    for match in re.finditer(r'(?m)^        with: &([a-z-]+)\n((?:          [^\n]+\n)+)', workflow):
        mappings[match.group(1)] = match.group(2)
    for name, mapping in mappings.items():
        workflow = workflow.replace(f'        with: *{name}\n', '        with:\n' + mapping)
    workflow = re.sub(r'(?m)^(        with:) &[a-z-]+$', r'\1', workflow)
    anchored = re.search(r'(?m)^      - &([a-z-]+)\n((?:        [^\n]+\n)+)', workflow)
    if anchored:
        name, lines = anchored.groups()
        step = '      - ' + lines[8:]
        workflow = workflow.replace(anchored.group(), step)
        workflow = workflow.replace(f'      - *{name}\n', step)
    return workflow


def steps(body):
    return re.findall(r'(?ms)^      - (.*?)(?=^      - |\Z)', body.split('    steps:\n', 1)[1])


class StagingWebWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.workflow = expanded(WORKFLOW.read_text())

    def test_only_the_manual_trigger_exposes_the_opt_in_boolean_with_a_safe_default(self):
        trigger = self.workflow.split('\non:\n', 1)[1].split('\npermissions:\n', 1)[0]
        self.assertNotIn('workflow_call:', trigger)
        self.assertEqual(trigger.count('staging_web:'), 1)
        dispatch = trigger.split('  workflow_dispatch:\n', 1)[1]
        option = dispatch.split('      staging_web:\n', 1)[1]
        self.assertIn('        type: boolean\n', option)
        self.assertIn('        default: false\n', option)
        self.assertNotIn('secrets:', self.workflow)
        self.assertNotIn('secrets.', self.workflow)

    def test_partial_or_off_main_rehearsals_never_start_the_source_jobs(self):
        guard = field(job(self.workflow, 'scope'), 'if', 4)
        for staging, full, event, ref, draft in itertools.product(
                (False, True), (False, True), ('push', 'pull_request', 'merge_group', 'workflow_dispatch'),
                ('refs/heads/main', 'refs/heads/task', 'refs/tags/main'), (False, True)):
            values = context(staging=staging, full=full, event=event, ref=ref, draft=draft)
            permitted = not (event == 'pull_request' and draft)
            if staging:
                permitted = permitted and full and event == 'workflow_dispatch' and ref == 'refs/heads/main'
            with self.subTest(**values):
                self.assertEqual(bool(expression(guard, values)), permitted)
        for name in SOURCE_JOBS[1:]:
            self.assertRegex(job(self.workflow, name), r'(?m)^    needs: (?:scope|\[scope, [^\n]+\])$')

    def assert_source_switch(self, workflow):
        for name in SOURCE_JOBS:
            selected = steps(job(workflow, name))
            self.assertEqual(field(selected[0], 'uses', 0), CHECKOUT)
            for staging in (False, True):
                values = context(staging=staging, full=True)
                checkout = selected[0]
                depth = field(checkout, 'fetch-depth', 10)
                depth = expression(depth, values) if '${{' in depth else depth
                self.assertEqual(str(depth), '0' if staging or name in FULL_DEPTH_JOBS else '1')
                self.assertEqual(expression(field(checkout, 'ref', 10), values), 'a' * 40 if staging else '')
                self.assertEqual(expression(field(checkout, 'persist-credentials', 10), values), not staging)
                self.assertEqual(expression(field(checkout, 'fetch-tags', 10), values), staging)
            default_command = PREPARE + (' --test-copy' if name in TEST_COPY_JOBS
                                         else ' --test-browser' if name == 'e2e-mock' else '')
            expected = [(STATIC_SOURCE_GUARD, PREPARE),
                        (STATIC_CARDS_GUARD, PREPARE + ' --test-cards')] if name == 'static' else [
                            ('inputs.staging_web', default_command)]
            self.assertEqual(sum(PREPARE in step for step in selected), len(expected))
            for step, (guard, command) in zip(selected[1:], expected):
                self.assertEqual(field(step, 'if', 8), guard)
                self.assertEqual(field(step, 'run', 8), command)
            for staging, part, event in itertools.product(
                    (False, True), STATIC_PARTS, ('workflow_dispatch', 'push', 'pull_request', 'merge_group')):
                values = context(staging=staging, full=True, event=event) | {'matrix.part': part}
                active = [field(step, 'run', 8) for step in selected[1:1 + len(expected)]
                          if expression(field(step, 'if', 8), values)]
                active_command = PREPARE + ' --test-cards' if name == 'static' and part == 'tests' else default_command
                with self.subTest(job=name, staging=staging, part=part, event=event):
                    self.assertEqual(active, [active_command] if staging else [])

    def test_every_source_job_checks_out_trusted_main_then_switches_before_any_other_command(self):
        self.assert_source_switch(self.workflow)
        all_checkouts = {name for name in re.findall(r'(?m)^  ([a-z][a-z0-9-]*):$', self.workflow.split('\njobs:\n', 1)[1])
                         if CHECKOUT in job(self.workflow, name)}
        self.assertEqual(all_checkouts, set(SOURCE_JOBS) | {'main-alert'})

    def test_each_test_checkout_is_limited_to_its_opted_in_jobs(self):
        opted_in = {name for name in SOURCE_JOBS
                    if field(steps(job(self.workflow, name))[1], 'run', 8) == PREPARE + ' --test-copy'}
        self.assertEqual(opted_in, TEST_COPY_JOBS)
        self.assertEqual(self.workflow.count('--test-copy'), len(TEST_COPY_JOBS))
        self.assertEqual(self.workflow.count('--test-cards'), 1)
        browser = {name for name in SOURCE_JOBS
                   if field(steps(job(self.workflow, name))[1], 'run', 8) == PREPARE + ' --test-browser'}
        self.assertEqual(browser, {'e2e-mock'})
        self.assertEqual(self.workflow.count('--test-browser'), 1)
        self.assert_source_switch(self.workflow)

    def test_wrong_partition_and_malformed_or_extra_checkout_options_are_detected(self):
        for name in SOURCE_JOBS:
            body = job(self.workflow, name)
            preparations = steps(body)[1:3] if name == 'static' else steps(body)[1:2]
            for prepare in preparations:
                correct = field(prepare, 'run', 8)
                alternatives = {PREPARE, *(PREPARE + ' ' + flag for flag in TEST_FLAGS)} - {correct}
                alternatives.update(PREPARE + ' ' + flag + '=true' for flag in TEST_FLAGS)
                alternatives.update(PREPARE + ' ' + left + ' ' + right
                                    for left, right in itertools.product(TEST_FLAGS, repeat=2))
                alternatives.update({correct + ' --extra', correct + ' && echo untrusted'})
                for command in alternatives:
                    changed = prepare.replace('run: ' + correct, 'run: ' + command, 1)
                    mutated = self.workflow.replace(body, body.replace(prepare, changed, 1), 1)
                    self.assertNotEqual(mutated, self.workflow)
                    with self.subTest(job=name, command=command), self.assertRaises(AssertionError):
                        self.assert_source_switch(mutated)
                guard = field(prepare, 'if', 8)
                for wrong in ('true', '!inputs.staging_web', 'inputs.full', 'inputs.staging_web',
                              "inputs.staging_web && matrix.part == 'policies'",
                              "inputs.staging_web && matrix.part != 'policies'",
                              STATIC_SOURCE_GUARD, STATIC_CARDS_GUARD):
                    if wrong == guard:
                        continue
                    changed = prepare.replace('if: ' + guard, 'if: ' + wrong, 1)
                    mutated = self.workflow.replace(body, body.replace(prepare, changed, 1), 1)
                    self.assertNotEqual(mutated, self.workflow)
                    with self.subTest(job=name, guard=wrong), self.assertRaises(AssertionError):
                        self.assert_source_switch(mutated)
                changed = prepare.replace('        if: ' + guard + '\n', '', 1)
                mutated = self.workflow.replace(body, body.replace(prepare, changed, 1), 1)
                self.assertNotEqual(mutated, self.workflow)
                with self.subTest(job=name, guard='missing'), self.assertRaises(AssertionError):
                    self.assert_source_switch(mutated)

    def test_static_source_partition_cannot_be_removed_reordered_or_moved_after_setup(self):
        body = job(self.workflow, 'static')
        selected = steps(body)
        source, cards = ('      - ' + step for step in selected[1:3])
        for changed in (body.replace(source, '', 1), body.replace(cards, '', 1),
                        body.replace(source + cards, cards + source, 1),
                        body.replace(cards, '      - uses: ./.github/actions/setup\n' + cards, 1)):
            self.assertNotEqual(changed, body)
            with self.subTest(body=changed), self.assertRaises(AssertionError):
                self.assert_source_switch(self.workflow.replace(body, changed, 1))

    def test_omitting_checkout_or_running_setup_before_the_switch_is_detected(self):
        first = steps(job(self.workflow, 'scope'))[0]
        removed = self.workflow.replace('      - ' + first, '', 1)
        with self.assertRaises(AssertionError):
            self.assert_source_switch(removed)
        original = steps(job(self.workflow, 'static'))
        start = '      - ' + original[1]
        unsafe = self.workflow.replace(start, '      - uses: ./.github/actions/setup\n' + start, 1)
        with self.assertRaises(AssertionError):
            self.assert_source_switch(unsafe)

    def test_no_permission_or_main_alert_change_is_needed_for_the_rehearsal(self):
        permissions = self.workflow.split('\npermissions:\n', 1)[1].split('\n#', 1)[0]
        self.assertEqual(permissions, '  contents: read\n')
        alert = job(self.workflow, 'main-alert')
        self.assertEqual(field(alert, 'if', 4), "always() && github.event_name == 'push' && github.ref == 'refs/heads/main'")
        self.assertIn('      contents: read\n      actions: read\n      issues: write\n', alert)
        self.assertNotIn('staging_web', alert)
        for name in SOURCE_JOBS:
            self.assertNotIn(': write', job(self.workflow, name))

    def test_source_runs_never_share_the_ordinary_dispatch_concurrency_group(self):
        group = field(self.workflow.split('\nconcurrency:\n', 1)[1].split('\nenv:\n', 1)[0], 'group', 2)
        ordinary = render(group, context())
        self.assertEqual(ordinary, 'ci-workflow_dispatch-refs/heads/main')
        self.assertEqual(render(group, context(staging=True, full=True)), ordinary + '-staging-web')
        for event, ref, draft, want in (
                ('push', 'refs/heads/main', False, 'ci-push-refs/heads/main'),
                ('pull_request', 'refs/pull/1/merge', True, 'ci-pull_request-refs/pull/1/merge-draft'),
                ('pull_request', 'refs/pull/1/merge', False, 'ci-pull_request-refs/pull/1/merge'),
                ('merge_group', 'refs/heads/gh-readonly-queue/main/x', False,
                 'ci-merge_group-refs/heads/gh-readonly-queue/main/x')):
            self.assertEqual(render(group, context(event=event, ref=ref, draft=draft)), want)
        cancel = field(self.workflow.split('\nconcurrency:\n', 1)[1].split('\nenv:\n', 1)[0], 'cancel-in-progress', 2)
        self.assertFalse(expression(cancel, context(staging=True, full=True)))

    def test_full_scope_contract_shards_and_aggregate_remain_mandatory(self):
        full = "${{ inputs.full || (github.event_name == 'push' && github.ref == 'refs/heads/main') }}"
        scope, aggregate = (job(self.workflow, name) for name in ('scope', 'ci-result'))
        self.assertIn('          FULL: ' + full, scope)
        self.assertIn('          FULL: ' + full, aggregate)
        self.assertIn('stages="$(python3 -B tools/ci_scope.py --full --stages)"', scope)
        self.assertIn('if [ "$EVENT_NAME" = pull_request ] || [ "$EVENT_NAME" = merge_group ]; then\n'
                      '            args+=(--reuse-passes)\n          fi', scope)
        for name in ('contract-fixtures-record', 'contract-fixtures'):
            self.assertEqual(field(job(self.workflow, name), 'if', 4), full[4:-3].strip())
            self.assertIn(name, field(aggregate, 'needs', 4))
        self.assertIn('shard: [1, 2, 3, 4]', job(self.workflow, 'contract-fixtures-record'))
        self.assertIn('."contract-fixtures-record".result == "success" and ."contract-fixtures".result == "success"', aggregate)
        self.assertNotIn('continue-on-error', self.workflow)

    def test_invalid_rehearsals_fail_the_actual_aggregate_when_scope_did_not_run(self):
        for full in ('true', 'false', ''):
            result = test_ci_result.CiResultTest().gate(None, scope='skipped', extra_env={'FULL': full})
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn('scope did not succeed', result.stdout)

    def test_the_real_release_gate_refuses_the_candidate_verdict_then_accepts_a_new_ordinary_full_run(self):
        name = field(job(self.workflow, 'ci-result'), 'name', 4)
        self.assertEqual(expression(name, context(staging=True, full=True)), 'staging-web-result')
        self.assertEqual(expression(name, context(full=True)), 'ci-result')
        self.assertEqual(expression(name, context(event='pull_request', draft=True)), 'ci-draft')
        sha = 'a' * 40
        ordinary = workflow_run(sha, id=4241)
        rehearsal = workflow_run(sha, id=4242, event='workflow_dispatch', created_at='2026-12-01T00:00:01Z')
        expected = set(full_ci_job_names())
        jobs = workflow_jobs(rehearsal)
        for row in jobs:
            if row['name'] == 'ci-result':
                row['name'] = expression(name, context(staging=True, full=True))
        gate = load_gate()
        selected, reason = gate.select_run(workflow_runs(ordinary, rehearsal), sha)
        self.assertIsNone(reason)
        self.assertEqual(selected, rehearsal)
        self.assertIn('unexpected job staging-web-result', gate.check_run(selected, jobs, sha, expected))
        latest = workflow_run(sha, id=4243, event='workflow_dispatch', created_at='2026-12-01T00:00:02Z')
        selected, reason = gate.select_run(workflow_runs(latest, rehearsal, ordinary), sha)
        self.assertIsNone(reason)
        self.assertEqual(selected, latest)
        self.assertIsNone(gate.check_run(selected, workflow_jobs(latest), sha, expected))


if __name__ == '__main__':
    unittest.main()
