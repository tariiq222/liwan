"""Focused checks for the read-only release timing report."""

import unittest
from unittest.mock import patch

from tools.release_timings import (
    collect_attempts,
    metric_summary,
    summarize_attempt,
    summarize_metrics,
    summarize_publish,
)


def timestamp(minute):
    return None if minute is None else f"2026-12-10T00:{minute:02}:00Z"


def run(attempt, conclusion, started):
    return {
        "id": 42,
        "run_attempt": attempt,
        "event": "push",
        "head_sha": "abcd",
        "created_at": timestamp(0),
        "run_started_at": timestamp(started),
        "status": "completed",
        "conclusion": conclusion,
        "actor": {"login": "private-actor"},
    }


def job(name, start, finish, conclusion="success", steps=None):
    return {
        "name": name,
        "started_at": timestamp(start),
        "completed_at": timestamp(finish),
        "conclusion": conclusion,
        "steps": steps or [],
    }


class ReleaseTimingsTest(unittest.TestCase):
    def test_parallel_jobs_count_once_for_wall_time_and_twice_for_runner_time(self):
        prior = summarize_attempt(run(1, "failure", 10), [
            job("static (one)", 10, 16),
            job("static (two)", 10, 18, "failure"),
            job("image", 0, 40, "skipped"),
        ])
        rerun_details = {**run(2, "success", 35), "workflow_created_at": timestamp(0), "created_at": timestamp(34)}
        rerun = summarize_attempt(rerun_details, [
            job("static (two)", 36, 44),
            job("ci-result", 44, 45),
        ])
        self.assertEqual((prior["run_id"], prior["attempt"], prior["sha"], prior["event"]),
                         (42, 1, "abcd", "push"))
        self.assertEqual((prior["queue_seconds"], prior["execution_seconds"], prior["runner_seconds"]),
                         (600, 480, 840))
        self.assertEqual(prior["groups"]["static"]["wall_seconds"], 480)
        self.assertNotIn("image", prior["groups"])
        self.assertNotIn("actor", prior)
        self.assertEqual((prior["conclusion"], rerun["conclusion"]), ("failure", "success"))
        self.assertEqual((rerun["attempt"], rerun["queue_seconds"], rerun["ci_verdict_seconds"]),
                         (2, 120, 660))

    def test_rerun_execution_start_does_not_supply_request_metrics(self):
        jobs = [job("ci-result", 36, 44)]
        details = {**run(2, "success", 35), "workflow_created_at": timestamp(0)}
        unmeasured = summarize_attempt(details, jobs)
        measured = summarize_attempt({**details, "created_at": timestamp(34)}, jobs)
        self.assertEqual(unmeasured["attempt_started_at"], "2026-12-10T00:35:00+00:00")
        self.assertEqual(unmeasured["execution_seconds"], 480)
        self.assertIsNone(unmeasured["queue_seconds"])
        self.assertIsNone(unmeasured["ci_verdict_seconds"])
        metrics = summarize_metrics([unmeasured, measured], ("attempt_kind", "conclusion"))[0]["metrics"]
        self.assertEqual(metrics["queue_seconds"], {"n": 1, "p50": 120, "p95": 120})
        self.assertEqual(metrics["ci_verdict_seconds"], {"n": 1, "p50": 600, "p95": 600})

    def test_missing_end_and_cancelled_without_work_stay_unknown(self):
        partial = summarize_attempt(run(1, "failure", 10), [
            job("static (one)", 10, 16),
            job("static (two)", 10, None, "failure"),
        ])
        cancelled = summarize_attempt(run(1, "cancelled", 10), [
            job("image", 10, 10, "cancelled"),
        ])
        self.assertEqual(partial["queue_seconds"], 600)
        for key in ("execution_seconds", "runner_seconds", "ci_verdict_seconds"):
            self.assertIsNone(partial[key])
            self.assertIsNone(cancelled[key])
        self.assertIsNone(cancelled["queue_seconds"])

    def test_publish_separates_scan_push_and_notification_from_acceptance(self):
        with patch("tools.release_timings.platform_epoch", return_value="amd64_only"):
            cold = summarize_publish(run(1, "success", 1), [
                job("plan", 1, 2),
                job("build", 2, 10, steps=[
                    job("Build and scan the images", 3, 7),
                    job("Push the images", 7, 9),
                ]),
                job("release", 10, 11),
                job("notify-staging", 11, 13, steps=[
                    job("Tell staging a release is ready", 12, 13),
                ]),
            ])
            warm = summarize_publish(run(1, "success", 1), [
                job("plan", 1, 2),
                job("build", 2, 2, "skipped"),
                job("release", 2, 2, "skipped"),
                job("notify-staging", 2, 4),
            ])
        self.assertEqual((cold["platform_epoch"], cold["build_state"]), ("amd64_only", "build"))
        self.assertEqual(cold["steps"]["build_scan"]["wall_seconds"], 240)
        self.assertEqual(cold["steps"]["push_images"]["wall_seconds"], 120)
        self.assertEqual(cold["steps"]["notify_staging"]["wall_seconds"], 60)
        self.assertNotIn("accepted_at", cold)
        self.assertEqual(warm["build_state"], "reuse")
        self.assertIsNone(warm["steps"]["build_scan"]["wall_seconds"])

    def test_failed_publish_notification_preserves_reuse_path(self):
        details = run(2, "failure", 35)
        plan = [job("plan", 35, 36), job("build", 36, 36, "skipped"), job("release", 36, 36, "skipped")]
        executed = job("notify-staging", 36, 37, "failure")
        self.assertEqual(summarize_publish(details, [*plan, executed])["build_state"], "reuse")
        for notify in (
            job("notify-staging", 2, 3),
            job("notify-staging", 36, 36, "skipped"),
            {**job("notify-staging", 36, None, None), "status": "queued"},
        ):
            with self.subTest(notify=notify):
                self.assertEqual(summarize_publish(details, [*plan, notify])["build_state"], "unknown")

    def test_publish_runner_setup_failure_does_not_establish_build_or_cache_state(self):
        with patch("tools.release_timings.platform_epoch", return_value="unknown"):
            failed = summarize_publish(run(1, "failure", 1), [
                job("plan", 1, 2),
                job("build-amd64", 2, 3, "failure", steps=[
                    job("Build and scan the images", 3, 3, "skipped"),
                ]),
                job("release", 3, 3, "skipped"),
            ])
        self.assertEqual((failed["build_state"], failed["cache_state"]), ("unknown", "unknown"))
        self.assertIsNone(failed["steps"]["build_scan"]["wall_seconds"])

    def test_publish_sample_prioritizes_recent_reruns_of_old_tags(self):
        prefix = "repos/example/project/actions"
        recent_tag = {
            "id": 51, "run_attempt": 1, "created_at": timestamp(30), "updated_at": timestamp(32),
        }
        old_tag = {
            "id": 42, "run_attempt": 2, "created_at": timestamp(0), "updated_at": timestamp(47),
        }
        rerun = {**run(2, "success", 45), "created_at": timestamp(44)}
        calls = {
            (f"{prefix}/workflows/publish.yml/runs?per_page=100&page=1", False):
                {"workflow_runs": [recent_tag, old_tag]},
            (f"{prefix}/runs/42/attempts/2", False): rerun,
            (f"{prefix}/runs/42/attempts/1", False): run(1, "failure", 10),
            (f"{prefix}/runs/42/attempts/2/jobs?per_page=100", True): [
                {"jobs": [job("plan", 45, 47)]},
            ],
        }
        with patch("tools.release_timings.gh_api", side_effect=lambda path, paginate=False: calls[path, paginate]):
            attempts = collect_attempts("example/project", "publish.yml", 1)
        self.assertEqual([(row["run_id"], row["attempt"]) for row in attempts], [(42, 2)])
        self.assertEqual(attempts[0]["queue_seconds"], 60)
        self.assertEqual(attempts[0]["queue_basis"], "attempt_created_at")

    def test_publish_in_progress_rerun_keeps_earlier_completed_attempt(self):
        prefix = "repos/example/project/actions"
        run_row = {"id": 42, "run_attempt": 2, "created_at": timestamp(0), "updated_at": timestamp(23)}
        calls = {
            (f"{prefix}/workflows/publish.yml/runs?per_page=100&page=1", False):
                {"workflow_runs": [run_row]},
            (f"{prefix}/runs/42/attempts/2", False): {
                **run(2, None, 21), "created_at": timestamp(20), "status": "in_progress",
            },
            (f"{prefix}/runs/42/attempts/1", False): run(1, "failure", 10),
            (f"{prefix}/runs/42/attempts/1/jobs?per_page=100", True): [
                {"jobs": [job("plan", 10, 15, "failure")]},
            ],
        }
        completed_only = f"{prefix}/workflows/publish.yml/runs?status=completed&per_page=100&page=1"
        calls[completed_only, False] = {"workflow_runs": []}
        with patch("tools.release_timings.gh_api", side_effect=lambda path, paginate=False: calls[path, paginate]):
            attempts = collect_attempts("example/project", "publish.yml", 1)
        self.assertEqual([(row["attempt"], row["conclusion"]) for row in attempts], [(1, "failure")])

    def test_percentiles_exclude_unknowns_and_use_nearest_rank(self):
        self.assertEqual(metric_summary([None, 1, 3, 8, 11]), {"n": 4, "p50": 3, "p95": 11})
        self.assertEqual(metric_summary([None]), {"n": 0, "p50": None, "p95": None})

    def test_collect_reads_every_jobs_page_for_each_attempt(self):
        prefix = "repos/example/project/actions"
        calls = {
            (f"{prefix}/workflows/ci.yml/runs?branch=main&event=push&status=completed"
             "&per_page=100&page=1", False): {"workflow_runs": [{"id": 42, "run_attempt": 2, "created_at": timestamp(0)}]},
            (f"{prefix}/runs/42/attempts/1", False): run(1, "failure", 10),
            (f"{prefix}/runs/42/attempts/2", False): run(2, "success", 35),
            (f"{prefix}/runs/42/attempts/1/jobs?per_page=100", True): [
                {"total_count": 2, "jobs": [job("static (one)", 10, 16)]},
                {"total_count": 2, "jobs": [job("static (two)", 10, 18, "failure")]},
            ],
            (f"{prefix}/runs/42/attempts/2/jobs?per_page=100", True): [
                {"total_count": 3, "jobs": [job("static (one)", 10, 16), job("odoo (shard 2)", 36, 44)]},
                {"total_count": 3, "jobs": [job("ci-result", 44, 45)]},
            ],
        }
        with patch("tools.release_timings.gh_api", side_effect=lambda path, paginate=False: calls[path, paginate]):
            attempts = collect_attempts("example/project", "ci.yml", 1)
        self.assertEqual([(row["attempt"], row["execution_seconds"]) for row in attempts], [(2, 540), (1, 480)])
        self.assertEqual(attempts[0]["shards"]["odoo (shard 2)"]["wall_seconds"], 480)

        calls[f"{prefix}/runs/42/attempts/2/jobs?per_page=100", True].pop()
        with patch("tools.release_timings.gh_api", side_effect=lambda path, paginate=False: calls[path, paginate]):
            with self.assertRaisesRegex(RuntimeError, "Incomplete GitHub jobs response"):
                collect_attempts("example/project", "ci.yml", 1)


if __name__ == "__main__":
    unittest.main()
