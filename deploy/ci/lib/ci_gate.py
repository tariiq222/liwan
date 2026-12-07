# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The `ci` run a release tag must carry: the gate ``deploy/ci/publish.sh check`` runs before anything is built.

A ``release/19.0.X.Y.Z`` tag publishes the images of one commit, and those images are only as proved as that
commit's ``ci`` run. The tag is allowed only when the most recent completed ``ci`` run of that exact commit on
``main`` (the push run, the one that executes every selected stage with every module, shard and group) concluded
``success`` and every job of every one of the thirteen stage groups concluded ``success`` there, ``ci-result``
included: a job that was skipped, cancelled or never created is not green.

The script reads the run and its jobs from the GitHub REST API with the job token; this module only decides, so
the decision is a unit test (``tools/test_ci_workflow.py``)::

    python3 -B deploy/ci/lib/ci_gate.py select --sha <sha> --runs runs.json
    python3 -B deploy/ci/lib/ci_gate.py verify --sha <sha> --runs runs.json --jobs jobs.json

``select`` prints the id of the run to judge. ``verify`` prints the one line to report, or the reason to refuse,
and answers with its exit status: 0 green, 1 refuse. Both fail closed: an unreadable document, no completed run,
an uncovered stage or a truncated job list refuses instead of passing.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# The thirteen stage groups of `.github/workflows/ci.yml`, in the order the workflow declares them, which is also
# `STAGES` in `tools/ci_scope.py`. `contract-fixtures` is not one: it runs only in a full manual dispatch and is
# skipped on the push to `main` this gate reads, so requiring it would refuse every release.
STAGES = ('static', 'ai-service', 'control-plane', 'vendor-admin', 'odoo', 'odoo-app-standalone', 'odoo-bridge',
          'upgrade', 'restore-drill', 'image', 'e2e-mock', 'e2e-odoo', 'rtl-stories')
AGGREGATE = 'ci-result'
EVENT = 'push'
BRANCH = 'main'
COMPLETED = 'completed'
SUCCESS = 'success'


def run_ref(run):
    """How a refusal names the run it judges: its id and, when the answer carries one, its URL."""
    return f'ci run {run.get("id")}' + (f' ({run["html_url"]})' if run.get('html_url') else '')


def select_run(runs, sha):
    """(run, None) for the run to judge, else (None, reason): the newest completed push run of `main` for `sha`."""
    candidates = [run for run in runs.get('workflow_runs') or ()
                  if run.get('head_sha') == sha and run.get('event') == EVENT
                  and run.get('head_branch') == BRANCH and run.get('status') == COMPLETED]
    if not candidates:
        return None, (f'no completed {EVENT} run of {BRANCH} for {sha}: the tag would publish a commit whose '
                      f'full ci never ran')
    return max(candidates, key=lambda run: (run.get('created_at') or '', run.get('id') or 0)), None


def stage_jobs(jobs, stage):
    """The jobs of one stage group: the job itself or its matrix entries, named `<stage> (<entry>)`."""
    return [job for job in jobs if job.get('name') == stage or (job.get('name') or '').startswith(stage + ' (')]


def check_run(run, jobs, sha):
    """None when that run proves the commit passed, else the reason to refuse."""
    ref = run_ref(run)
    if run.get('head_sha') != sha:
        return f'{ref} is a run of {run.get("head_sha")}, not {sha}'
    if run.get('conclusion') != SUCCESS:
        return f'{ref} concluded {run.get("conclusion") or run.get("status") or "no conclusion"}, not {SUCCESS}'
    for stage in STAGES:
        found = stage_jobs(jobs, stage)
        if not found:
            return f'{ref} has no {stage} job: the run did not cover that stage'
        for job in found:
            if job.get('conclusion') != SUCCESS:
                return (f'{ref} stage {stage} is not green: {job.get("name")} concluded '
                        f'{job.get("conclusion") or job.get("status") or "no conclusion"}, not {SUCCESS}')
    aggregate = [job for job in jobs if job.get('name') == AGGREGATE]
    if not aggregate:
        return f'{ref} has no {AGGREGATE} job: the run recorded no verdict'
    for job in aggregate:
        if job.get('conclusion') != SUCCESS:
            return (f'{ref} {AGGREGATE} concluded {job.get("conclusion") or job.get("status") or "no conclusion"}, '
                    f'not {SUCCESS}')
    return None


def read_document(path):
    """(document, None) or (None, reason): an answer this module cannot read is a refusal, never a pass."""
    try:
        return json.loads(path.read_text()), None
    except (OSError, ValueError) as error:
        return None, f'cannot read {path}: {error}'


def main(argv=None):
    parser = argparse.ArgumentParser(description='Judge the ci run a release tag must carry.')
    parser.add_argument('command', choices=('select', 'verify'))
    parser.add_argument('--sha', required=True, help='the commit the release tag names')
    parser.add_argument('--runs', required=True, type=Path, help='the workflow-runs answer for that commit')
    parser.add_argument('--jobs', type=Path, help='the jobs answer of the selected run; verify only')
    args = parser.parse_args(argv)
    if args.command == 'verify' and args.jobs is None:
        parser.error('verify needs --jobs')
    runs, reason = read_document(args.runs)
    if reason:
        print(reason)
        return 1
    run, reason = select_run(runs, args.sha)
    if reason:
        print(reason)
        return 1
    if args.command == 'select':
        print(run.get('id'))
        return 0
    answer, reason = read_document(args.jobs)
    if reason:
        print(reason)
        return 1
    jobs = answer.get('jobs') or []
    total = answer.get('total_count')
    if isinstance(total, int) and total > len(jobs):
        print(f'only {len(jobs)} of the {total} jobs of {run_ref(run)} were read: the job list is truncated')
        return 1
    reason = check_run(run, jobs, args.sha)
    if reason:
        print(reason)
        return 1
    print(f'{run_ref(run)} is green: all {len(STAGES)} stage groups, every job and {AGGREGATE} passed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
