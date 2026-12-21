"""Sample GitHub Actions timings using read-only API requests."""

import argparse
from collections import defaultdict
from datetime import datetime
from itertools import islice
import json
from math import ceil
from pathlib import Path
import re
import subprocess

DEFAULT_REPO = "tariiq222/liwan"
AMD64_COMMIT = "451a86f33c4aff392c586525095fe631d32213e4"
JOB_GROUPS = frozenset("""
scope static ai-service control-plane vendor-admin odoo odoo-app-standalone odoo-bridge
upgrade restore-drill contract-fixtures-record contract-fixtures image e2e-mock e2e-odoo
rtl-stories ci-result ci-draft main-alert plan build build-amd64 build-arm64 release notify-staging
""".split())
PUBLISH_STEPS = {
    "build_scan": {"Build and scan the images"},
    "push_images": {"Push the images"},
    "publish_release": {"Publish the release document", "Join the images and publish the release document"},
    "notify_staging": {"Tell staging a release is ready"},
}
OPERATOR_TIMESTAMPS = """
requested_at ready_at server_wake_started_at server_awake_at tag_pushed_at
checks_started_at checks_finished_at backup_started_at backup_finished_at
migration_started_at migration_finished_at write_blocked_at write_restored_at
frontend_unavailable_at service_opened_at workers_restored_at accepted_at
""".split()


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def seconds(start, end):
    if start is None or end is None or end < start:
        return None
    return (end - start).total_seconds()


def bounds(records):
    starts = [parse_time(record.get("started_at")) for record in records]
    ends = [parse_time(record.get("completed_at")) for record in records]
    return (min(starts) if starts and all(starts) else None,
            max(ends) if ends and all(ends) else None)


def span(records):
    start, end = bounds(records)
    durations = [seconds(*bounds([record])) for record in records]
    complete = bool(durations) and None not in durations
    return {
        "wall_seconds": seconds(start, end) if complete else None,
        "runner_seconds": sum(durations) if complete else None,
    }


def attempt_start(run):
    created = parse_time(run.get("created_at"))
    if run["run_attempt"] == 1:
        return created, "run_created_at"
    original = parse_time(run.get("workflow_created_at"))
    if created and original and created > original:
        return created, "attempt_created_at"
    return parse_time(run.get("run_started_at")), "attempt_run_started_at"


def measured_jobs(run, jobs):
    baseline, _ = attempt_start(run)
    started = parse_time(run.get("run_started_at"))
    copied_before = (started or baseline) if run["run_attempt"] > 1 else None
    for job in jobs:
        start, end = bounds([job])
        if job.get("conclusion") == "skipped":
            continue
        if job.get("conclusion") == "cancelled" and (not start or start == end):
            continue
        if start and copied_before and start < copied_before:
            continue
        yield job


def summarize_attempt(run: dict, jobs: list[dict]) -> dict:
    jobs = list(measured_jobs(run, jobs))
    groups = defaultdict(list)
    shards = defaultdict(list)
    for job in jobs:
        group = job["name"].partition(" (")[0]
        groups[group if group in JOB_GROUPS else "other"].append(job)
        if re.fullmatch(r"(odoo|contract-fixtures-record|rtl-stories) \(shard [0-9]+\)", job["name"]):
            shards[job["name"]].append(job)
    baseline, basis = attempt_start(run)
    # GitHub's execution start can order attempts but cannot measure rerun request latency.
    requested = baseline if basis != "attempt_run_started_at" else None
    started, _ = bounds(jobs)
    verdict_jobs = groups.get("ci-result", [])
    _, verdict = bounds(verdict_jobs)
    total = span(jobs)
    return {
        "run_id": run["id"],
        "attempt": run["run_attempt"],
        "attempt_kind": "initial" if run["run_attempt"] == 1 else "rerun",
        "sha": run["head_sha"],
        "event": run["event"],
        "conclusion": run.get("conclusion"),
        "queue_basis": basis if requested else None,
        "attempt_started_at": baseline.isoformat() if baseline else None,
        "queue_seconds": seconds(requested, started),
        "execution_seconds": total["wall_seconds"],
        "ci_verdict_seconds": seconds(requested, verdict),
        "runner_seconds": total["runner_seconds"],
        "groups": {name: span(records) for name, records in sorted(groups.items())},
        "shards": {name: span(records) for name, records in sorted(shards.items())},
    }


def platform_epoch(sha):
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        return "unknown"
    # Pass full verified hexadecimal IDs and use the checkout containing this script.
    git = ["git", "-C", str(Path(__file__).resolve().parent), "merge-base", "--is-ancestor"]
    for ancestor, descendant, epoch in (
        (AMD64_COMMIT, sha, "amd64_only"),
        (sha, AMD64_COMMIT, "pre_amd64"),
    ):
        result = subprocess.run([*git, ancestor, descendant], capture_output=True, check=False)
        if result.returncode == 0:
            return epoch
    return "unknown"


def summarize_publish(run, jobs):
    report = summarize_attempt(run, jobs)
    active = list(measured_jobs(run, jobs))
    steps = [
        step for job in active for step in job.get("steps", [])
        if step.get("conclusion") != "skipped" and step.get("started_at")
        and not (step.get("conclusion") == "cancelled" and step["started_at"] == step.get("completed_at"))
    ]
    steps_by_group = {
        name: [step for step in steps if step["name"] in titles]
        for name, titles in PUBLISH_STEPS.items()
    }
    build = bool(steps_by_group["build_scan"] or steps_by_group["push_images"])
    completed = {job["name"] for job in active if job.get("conclusion") == "success"}
    skipped = {job["name"] for job in jobs if job.get("conclusion") == "skipped"}
    build_jobs = {"build", "build-amd64", "build-arm64"}
    notified = any(
        job["name"] == "notify-staging"
        and job.get("started_at")
        and (job.get("conclusion") is not None or job.get("status") == "in_progress")
        for job in active
    )
    reused = "plan" in completed and notified and "release" in skipped and bool(build_jobs & skipped)
    report.update(
        platform_epoch=platform_epoch(report["sha"]),
        build_state="build" if build else "reuse" if reused else "unknown",
        cache_state="unknown",
        steps={name: span(records) for name, records in steps_by_group.items()},
    )
    return report


def metric_summary(values):
    ordered = sorted(value for value in values if value is not None)
    n = len(ordered)
    return {
        "n": n,
        "p50": ordered[ceil(n * 0.50) - 1] if n else None,
        "p95": ordered[ceil(n * 0.95) - 1] if n else None,
    }


def summarize_metrics(attempts, dimensions):
    buckets = defaultdict(list)
    for attempt in attempts:
        buckets[tuple(attempt[key] for key in dimensions)].append(attempt)
    stats = []
    for bucket, rows in buckets.items():
        stats.append({
            **dict(zip(dimensions, bucket)),
            "attempt_count": len(rows),
            "metrics": {
                key: metric_summary(row[key] for row in rows)
                for key in ("queue_seconds", "execution_seconds", "ci_verdict_seconds", "runner_seconds")
            },
            "steps": {
                name: metric_summary(row["steps"][name]["wall_seconds"] for row in rows)
                for name in rows[0].get("steps", {})
            },
        })
    return stats


def gh_api(path, paginate=False):
    command = ["gh", "api", "--method", "GET", path]
    if paginate:
        command += ["--paginate", "--slurp"]
    result = subprocess.run(command, capture_output=True, check=False, text=True)
    if result.returncode:
        raise RuntimeError(f"GitHub API GET failed (exit {result.returncode}): {path}")
    return json.loads(result.stdout)


def workflow_runs(prefix, workflow, filters):
    page = 1
    while True:
        path = f"{prefix}/workflows/{workflow}/runs?{filters}per_page=100&page={page}"
        rows = gh_api(path)["workflow_runs"]
        yield from rows
        if len(rows) < 100:
            return
        page += 1


def attempt_details(prefix, run):
    for attempt in range(run["run_attempt"], 0, -1):
        endpoint = f"{prefix}/runs/{run['id']}/attempts/{attempt}"
        details = gh_api(endpoint)
        details["workflow_created_at"] = run.get("created_at")
        yield endpoint, details


def latest_publish_attempts(prefix, runs, limit):
    # Runs are listed by original creation. A rerun of an older tag may be newer.
    # The last update bounds all attempt start times for that run.
    latest = []
    for run in sorted(runs, key=lambda row: row.get("updated_at") or "", reverse=True):
        upper_bound = parse_time(run.get("updated_at"))
        if len(latest) == limit and upper_bound and upper_bound.timestamp() < latest[-1][0]:
            break
        for endpoint, details in attempt_details(prefix, run):
            if details.get("status") != "completed":
                continue
            started, _ = attempt_start(details)
            order = started.timestamp() if started else float("-inf")
            latest.append((order, endpoint, details))
            latest.sort(key=lambda row: (row[0], row[2]["id"], row[2]["run_attempt"]), reverse=True)
            del latest[limit:]
    return [(endpoint, details) for _, endpoint, details in latest]


def collect_attempts(repo, workflow, limit):
    if not limit:
        return []
    prefix = f"repos/{repo}/actions"
    ci = workflow == "ci.yml"
    filters = "branch=main&event=push&status=completed&" if ci else ""
    runs = workflow_runs(prefix, workflow, filters)
    if ci:
        candidates = (item for run in islice(runs, limit) for item in attempt_details(prefix, run))
    else:
        candidates = latest_publish_attempts(prefix, runs, limit)
    sample = []
    for endpoint, details in candidates:
        pages = gh_api(f"{endpoint}/jobs?per_page=100", paginate=True)
        jobs = [job for page in pages for job in page["jobs"]]
        counts = {page["total_count"] for page in pages if "total_count" in page}
        if not pages or counts - {len(jobs)}:
            raise RuntimeError(f"Incomplete GitHub jobs response: {endpoint}")
        summarize = summarize_attempt if ci else summarize_publish
        sample.append(summarize(details, jobs))
    return sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--main-runs", type=int, default=20)
    parser.add_argument("--publish-attempts", type=int, default=10)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo):
        parser.error("--repo expects owner/repository")
    if min(args.main_runs, args.publish_attempts) < 0:
        parser.error("sample limits must be nonnegative")
    try:
        ci = collect_attempts(args.repo, "ci.yml", args.main_runs)
        publish = collect_attempts(args.repo, "publish.yml", args.publish_attempts)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps({
        "timing_unit": "seconds",
        "ci_attempts": ci,
        "publish_attempts": publish,
        "percentiles": {
            "ci": summarize_metrics(ci, ("attempt_kind", "conclusion")),
            "publish": summarize_metrics(publish, ("platform_epoch", "build_state", "conclusion")),
        },
        "operator_attempt_template": dict.fromkeys((
            "sha", "run_id", "attempt", "event", "conclusion", "server_start_state",
            "write_downtime_seconds", "frontend_downtime_seconds", *OPERATOR_TIMESTAMPS,
        )),
    }, indent=2))


if __name__ == "__main__":
    main()
