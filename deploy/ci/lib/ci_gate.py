# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Require the latest exact-SHA CI run on main, with every job from one attempt.

The run is a push run or a manual one (workflow_dispatch). The newest of both decides, whatever its result. The run
list does not say whether a manual run was a full one: its job list proves that.

The caller reads GitHub's run and attempt job lists. `select` validates the run
and prints its ID and attempt for the jobs request. `verify` judges that answer
against the current run list and the full job plan from the clean target checkout.
Both commands exit 1 with a reason whenever the evidence is incomplete.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
EVENTS = ('push', 'workflow_dispatch')
BRANCH = 'main'
COMPLETED = 'completed'
SUCCESS = 'success'
PENDING = {'requested', 'queued', 'pending', 'waiting', 'in_progress'}
NON_BINDING = {'main-alert'}
SHARD_STAGES = {'odoo', 'e2e-mock', 'rtl-stories'}
FIXED_MATRICES = {
    'static': ('policies', 'deploy', 'deploy-restore', 'deploy-restore-upgrade', 'deploy-slow', 'tests'),
    'contract-fixtures-record': tuple(f'shard {n}' for n in range(1, 5)),
}


def target_command(*argv):
    return subprocess.check_output(argv, cwd=ROOT, text=True).strip()


def expected_jobs(commit: str) -> set[str]:
    """Render the uncached full scope as GitHub job names for this checkout."""
    if target_command('git', 'rev-parse', 'HEAD') != commit:
        raise ValueError(f'check out {commit} before verifying its full CI')
    if target_command('git', '--no-optional-locks', 'status', '--porcelain', '--untracked-files=normal', '--ignore-submodules=none'):
        raise ValueError(f'verifying full CI for {commit} needs a clean checkout')

    def plan_input(tool, *args):
        return target_command(sys.executable, '-E', '-s', '-B', f'tools/{tool}.py', *args)

    plan = json.loads(plan_input(
        'ci_stage_cache', 'plan', '--stages', plan_input('ci_scope', '--full', '--stages'),
        '--odoo-shards', plan_input('odoo_shards', 'matrix'),
        '--e2e-mock-shards', plan_input('ci_stage_cache', 'e2e-mock-shards'),
        '--rtl-stories-shards', plan_input('ci_stage_cache', 'rtl-stories-shards'),
        '--apps', plan_input('app_isolation', 'matrix', 'apps'),
        '--bridges', plan_input('app_isolation', 'matrix', 'bridges')))
    jobs = {'scope', 'ci-result', 'contract-fixtures'}
    for stage in (*plan['stages'], 'contract-fixtures-record'):
        if stage in plan['matrices']:
            slots = plan['matrices'][stage]['include']
            entries = [f"shard {slot['shard']}" if stage in SHARD_STAGES else slot['group'] for slot in slots]
        elif stage in FIXED_MATRICES:
            entries = FIXED_MATRICES[stage]
        else:
            jobs.add(stage)
            continue
        jobs.update(f'{stage} ({entry})' for entry in entries)
    return jobs


def positive_integer(value):
    return type(value) is int and value > 0


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        time = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
    except ValueError:
        return None
    return time if time.tzinfo is not None else None


def read_list(document, key, label):
    """Read a complete list; a missing or inconsistent total cannot prove completeness."""
    rows = document.get(key) if isinstance(document, dict) else None
    total = document.get('total_count') if isinstance(document, dict) else None
    if not isinstance(rows, list) or type(total) is not int or total < 0:
        return None, f'the {label} or its total_count is malformed'
    if total > len(rows):
        return None, f'the {label} is truncated: read {len(rows)} of {total}'
    if total != len(rows) or not all(isinstance(row, dict) for row in rows):
        return None, f'the {label} does not match its declared count or contains malformed entries'
    return rows, None


def run_ref(run):
    return f'ci run {run.get("id")}' + (f' ({run["html_url"]})' if run.get('html_url') else '')


def select_run(document, sha):
    """Select the newest push or manual run of the exact main commit before looking at its status or conclusion."""
    runs, reason = read_list(document, 'workflow_runs', 'workflow run list')
    if reason:
        return None, reason
    candidates = {}
    for run in runs:
        if not all(isinstance(run.get(key), str) for key in ('event', 'head_branch', 'head_sha')):
            return None, 'the workflow run list contains an entry without a valid event, branch or commit'
        if run['event'] not in EVENTS or (run['head_branch'], run['head_sha']) != (BRANCH, sha):
            continue
        created = timestamp(run.get('created_at'))
        run_id = run.get('id')
        if created is None or not positive_integer(run_id) or run_id in candidates:
            return None, 'the workflow run list has an invalid timestamp, run ID or duplicate run'
        candidates[run_id] = (created, run_id, run)
    if not candidates:
        return None, f'no {" or ".join(EVENTS)} run of {BRANCH} for {sha}: full ci has not been recorded for that commit'
    return max(candidates.values())[2], None


def run_problem(run, sha):
    ref = run_ref(run)
    if run.get('head_sha') != sha:
        return f'{ref} is a run of {run.get("head_sha")}, not {sha}'
    if run.get('event') not in EVENTS or run.get('head_branch') != BRANCH:
        return f'{ref} is not a {" or ".join(EVENTS)} run of {BRANCH}'
    if not positive_integer(run.get('id')) or not positive_integer(run.get('run_attempt')):
        return f'{ref} has no valid run ID or attempt number'
    status = run.get('status')
    if isinstance(status, str) and status in PENDING:
        return f'{ref} attempt {run["run_attempt"]} is {status}: wait for it to finish'
    if status != COMPLETED:
        return f'{ref} has an unknown status: {status}'
    if run.get('conclusion') != SUCCESS:
        return f'{ref} concluded {run.get("conclusion") or "no conclusion"}, not {SUCCESS}'
    created = timestamp(run.get('created_at'))
    started = timestamp(run.get('run_started_at'))
    if created is None or started is None or started < created:
        return f'{ref} has no valid attempt start time'
    return None


def check_run(run, jobs, sha, expected):
    """Return a refusal reason, or None for one complete successful attempt."""
    reason = run_problem(run, sha)
    if reason:
        return reason
    ref = run_ref(run)
    attempt = run['run_attempt']
    attempt_started = timestamp(run['run_started_at'])
    seen_names = set()
    seen_ids = set()
    for job in jobs:
        name = job.get('name')
        if not isinstance(name, str) or not name:
            return f'{ref} has a job without a valid name'
        if name in seen_names:
            return f'{ref} has duplicate job {name}'
        job_id = job.get('id')
        if not positive_integer(job_id):
            return f'{ref} has no valid job ID for {name}'
        if job_id in seen_ids:
            return f'{ref} has duplicate job id {job_id}'
        seen_ids.add(job_id)
        seen_names.add(name)
        if (not positive_integer(job.get('run_id')) or not positive_integer(job.get('run_attempt'))
                or (job['run_id'], job['run_attempt'], job.get('head_sha')) != (run['id'], attempt, sha)):
            return f'{name} does not belong to {ref} attempt {attempt} for {sha}'
        if name in NON_BINDING:
            continue
        if name not in expected:
            return f'{ref} has unexpected job {name}'
        if job.get('status') != COMPLETED:
            return f'{ref} job {name} is {job.get("status") or "missing a status"}, not {COMPLETED}'
        if job.get('conclusion') != SUCCESS:
            return f'{ref} job {name} concluded {job.get("conclusion") or "no conclusion"}, not {SUCCESS}'
        started = timestamp(job.get('started_at'))
        finished = timestamp(job.get('completed_at'))
        if started is None or finished is None or finished < started:
            return f'{ref} job {name} has invalid execution times'
        # GitHub can copy a successful job into a rerun with a new job ID and
        # attempt number, while retaining the original execution timestamps.
        if started < attempt_started:
            return f'{ref} job {name} started before attempt {attempt}: re-run all jobs'
    missing = sorted(expected - seen_names)
    if missing:
        missing_jobs = '; '.join(f'has no {name} job' for name in missing)
        return f'{ref} attempt {attempt} {missing_jobs}: re-run all jobs'
    return None


def read_document(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise ValueError(f'cannot read {path}: {error}') from error


def main(argv=None):
    parser = argparse.ArgumentParser(description='Judge the ci run a release tag must carry.')
    parser.add_argument('command', choices=('select', 'verify'))
    parser.add_argument('--sha', required=True, help='the full SHA of the release commit')
    parser.add_argument('--runs', required=True, type=Path, help='the workflow run list for that commit')
    parser.add_argument('--jobs', type=Path, help='the job list for the selected run attempt; verify only')
    args = parser.parse_args(argv)
    if args.command == 'verify' and args.jobs is None:
        parser.error('verify needs --jobs')
    try:
        run, reason = select_run(read_document(args.runs), args.sha)
        if reason is None:
            reason = run_problem(run, args.sha)
        if reason is None and args.command == 'select':
            print(f'{run["id"]} {run["run_attempt"]}')
            return 0
        if reason is None:
            jobs, reason = read_list(read_document(args.jobs), 'jobs', 'job list')
        if reason is None:
            expected = expected_jobs(args.sha)
            reason = check_run(run, jobs, args.sha, expected)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        reason = str(error)
    if reason:
        print(reason)
        return 1
    print(f'{run_ref(run)} attempt {run["run_attempt"]} is green: all {len(expected)} required jobs passed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
