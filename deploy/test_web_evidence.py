"""Read-only API doubles; no request or checkout touches a real repository."""
from contextlib import redirect_stderr, redirect_stdout
import copy
import importlib
import io
import json
import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

SHA = "a" * 40
COMMIT = "b" * 40
REPO = "tariiq222/liwan"
ROOT = Path("/synthetic/actions")
EXPECTED = {"scope", "static (policies)", "contract-fixtures", "ci-result"}
ENV = {"GH_TOKEN": "test-only-sensitive-value"}


def run(number, event="workflow_dispatch"):
    return {"id": number, "run_attempt": 1, "workflow_id": 91,
            "path": ".github/workflows/ci.yml", "repository": {"full_name": REPO},
            "head_repository": {"full_name": REPO}, "head_sha": SHA,
            "head_branch": "main", "event": event, "status": "completed", "conclusion": "success",
            "created_at": f"2027-01-01T00:{number:02}:00Z",
            "run_started_at": f"2027-01-01T00:{number:02}:01Z"}


def jobs(row, web=False, expected=EXPECTED):
    names = expected - {"ci-result"} | {"staging-web-result" if web else "ci-result"}
    return {"total_count": len(names), "jobs": [
        {"id": row["id"] * 100 + n, "name": name, "run_id": row["id"],
         "run_attempt": 1, "head_sha": row["head_sha"], "status": "completed", "conclusion": "success",
         "started_at": row["run_started_at"], "completed_at": f"2027-01-01T00:{row['id']:02}:30Z"}
        for n, name in enumerate(sorted(names), 1)]}


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("deploy.ci.lib.web_evidence"), "missing dual-CI verifier")
        self.m = importlib.import_module("deploy.ci.lib.web_evidence")
        self.main, self.web = run(3, "push"), run(2)
        self.runs = {"total_count": 2, "workflow_runs": [self.main, self.web]}
        self.data = {
            "actions/workflows/ci.yml": {"id": 91, "path": ".github/workflows/ci.yml", "state": "active"},
            "git/ref/heads/main": {"ref": "refs/heads/main", "object": {"type": "commit", "sha": SHA}},
            f"actions/workflows/ci.yml/runs?branch=main&head_sha={SHA}&per_page=100": self.runs,
            "actions/runs/3/attempts/1": copy.deepcopy(self.main),
            "actions/runs/2/attempts/1": copy.deepcopy(self.web),
            "actions/runs/3/attempts/1/jobs?per_page=100": jobs(self.main),
            "actions/runs/2/attempts/1/jobs?per_page=100": jobs(self.web, True),
        }
        self.calls = []
        self.git = Mock(env={"PATH": os.defpath, "HOME": os.devnull})
        self.context = self.enterContext(patch.object(self.m.web_checkout, "_context", return_value=(self.git, SHA)))
        self.enterContext(patch.object(self.m.web_checkout, "_clean"))
        self.enterContext(patch.object(self.m.web_checkout, "_bytes"))
        self.enterContext(patch.object(self.m.web_checkout, "load_source", return_value={"pin": True}))
        self.checkout = self.enterContext(patch.object(self.m.web_checkout, "checkout_source", return_value={
            "source": {"mainCommit": SHA, "candidateTree": "c" * 40}, "checkoutCommit": COMMIT}))
        self.plan = self.enterContext(patch.object(self.m.ci_gate, "expected_jobs", return_value=EXPECTED))

    def api(self, endpoint):
        self.calls.append(endpoint)
        return copy.deepcopy(self.data[endpoint])

    def collect(self):
        return self.m.collect(ROOT, environ=ENV, api=self.api)

    def refuse(self):
        with self.assertRaises(ValueError):
            self.collect()

    def test_accepts_two_independent_complete_full_attempts_and_exact_receipt(self):
        result = self.collect()
        self.assertEqual(set(result), {"source", "checkoutCommit", "mainCi", "webCi"})
        self.assertEqual(result["checkoutCommit"], COMMIT)
        for key, number in (("mainCi", 3), ("webCi", 2)):
            self.assertEqual(set(result[key]), {"runId", "attempt", "jobsSha256"})
            self.assertEqual(result[key]["runId"], number)
            self.assertEqual(result[key]["attempt"], 1)
            self.assertRegex(result[key]["jobsSha256"], r"^[0-9a-f]{64}$")
        self.assertNotEqual(result["mainCi"]["jobsSha256"], result["webCi"]["jobsSha256"])
        self.assertEqual(self.plan.call_args_list[0].args, (SHA,))
        self.assertEqual(self.plan.call_args_list[1].args, (COMMIT,))
        self.checkout.assert_called_once_with(ROOT, expected={"pin": True}, environ=ENV)
        self.assertEqual(self.calls.count("git/ref/heads/main"), 2)
        self.assertEqual(self.calls.count(f"actions/workflows/ci.yml/runs?branch=main&head_sha={SHA}&per_page=100"), 2)

    def test_required_web_jobs_must_finish_strictly_before_main_creation(self):
        rows = self.data["actions/runs/2/attempts/1/jobs?per_page=100"]["jobs"]
        # One late required job is sufficient, even if all other jobs finished.
        for finish in ("2027-01-01T00:04:30Z", self.main["created_at"]):
            with self.subTest(finish=finish):
                rows[-1]["completed_at"] = finish
                self.refuse()

    def test_web_selected_attempt_must_start_before_main_creation(self):
        self.web["run_started_at"] = "2027-01-01T00:05:00Z"
        self.data["actions/runs/2/attempts/1"] = copy.deepcopy(self.web)
        for row in self.data["actions/runs/2/attempts/1/jobs?per_page=100"]["jobs"]:
            row.update(started_at="2027-01-01T00:05:01Z", completed_at="2027-01-01T00:06:00Z")
        self.refuse()

    def test_missing_or_ambiguous_web_chronology_refuses(self):
        row = self.data["actions/runs/2/attempts/1/jobs?per_page=100"]["jobs"][0]
        for finish in (None, "", "2027-01-01T00:02:30"):
            with self.subTest(finish=finish):
                row["completed_at"] = finish
                self.refuse()
        row["completed_at"] = "2027-01-01T00:02:30Z"
        for start in (None, self.main["created_at"]):
            self.web["run_started_at"] = start
            self.data["actions/runs/2/attempts/1"] = copy.deepcopy(self.web)
            if start is not None:
                for job in self.data["actions/runs/2/attempts/1/jobs?per_page=100"]["jobs"]:
                    job.update(started_at=start, completed_at="2027-01-01T00:03:30Z")
            with self.subTest(start=start):
                self.refuse()

    def test_ordered_selected_retry_succeeds_without_mixing_old_attempt_jobs(self):
        self.web.update(run_attempt=2, run_started_at="2027-01-01T00:02:31Z")
        self.data["actions/runs/2/attempts/2"] = copy.deepcopy(self.web)
        rows = jobs(self.web, True)
        for row in rows["jobs"]:
            row.update(run_attempt=2, started_at="2027-01-01T00:02:32Z",
                       completed_at="2027-01-01T00:02:45Z")
        self.data["actions/runs/2/attempts/2/jobs?per_page=100"] = rows
        self.assertEqual(self.collect()["webCi"]["attempt"], 2)
        rows["jobs"][0]["run_attempt"] = 1
        self.refuse()

    def test_skipped_nonbinding_alert_needs_no_completion_timestamps(self):
        for number in (2, 3):
            document = self.data[f"actions/runs/{number}/attempts/1/jobs?per_page=100"]
            document["jobs"].append({"id": number * 1000, "name": "main-alert", "run_id": number,
                                     "run_attempt": 1, "head_sha": SHA, "status": "completed",
                                     "conclusion": "skipped", "started_at": None, "completed_at": None})
            document["total_count"] += 1
        self.assertEqual(self.collect()["webCi"]["runId"], 2)

    def test_hash_is_canonical_and_changes_with_attempt_identity_or_completion(self):
        first = self.collect()["mainCi"]["jobsSha256"]
        row = self.data["actions/runs/3/attempts/1/jobs?per_page=100"]["jobs"]
        row.reverse()
        self.assertEqual(self.collect()["mainCi"]["jobsSha256"], first)
        row[0]["completed_at"] = "2027-01-01T00:03:31Z"
        self.assertNotEqual(self.collect()["mainCi"]["jobsSha256"], first)

    def test_untrusted_context_or_missing_token_refuses_before_api_or_switch(self):
        self.context.side_effect = ValueError("invalid context")
        self.refuse()
        self.assertEqual(self.calls, [])
        self.checkout.assert_not_called()
        self.context.side_effect = None
        with self.assertRaises(ValueError):
            self.m.collect(ROOT, environ={}, api=self.api)
        self.assertEqual(self.calls, [])

    def test_plan_children_have_no_token_and_environment_is_restored_even_on_failure(self):
        def planned(_):
            self.assertNotIn("GH_TOKEN", os.environ)
            self.assertNotIn("GITHUB_TOKEN", os.environ)
            self.assertNotIn("UNRELATED_SECRET", os.environ)
            return EXPECTED
        with patch.dict(os.environ, {"GH_TOKEN": "sensitive", "GITHUB_TOKEN": "other", "UNRELATED_SECRET": "private"}):
            before = dict(os.environ)
            self.plan.side_effect = planned
            self.collect()
            self.assertEqual(dict(os.environ), before)
            self.plan.side_effect = ValueError("failed plan")
            self.refuse()
            self.assertEqual(dict(os.environ), before)

    def test_wrong_workflow_branch_repository_or_commit_refuses(self):
        mutations = [("workflow_id", 92), ("path", ".github/workflows/other.yml"),
                     ("head_sha", "d" * 40), ("head_branch", "other"),
                     ("repository", {"full_name": "other/liwan"}),
                     ("head_repository", {"full_name": "other/liwan"}), ("run_attempt", True), ("run_attempt", None), ("created_at", "invalid")]
        for key, value in mutations:
            with self.subTest(key=key):
                old = self.main[key]
                self.main[key] = value
                self.refuse()
                self.main[key] = old
        for endpoint, field, value in (("actions/workflows/ci.yml", "id", True),
                                      ("git/ref/heads/main", "ref", "refs/heads/other"),
                                      ("git/ref/heads/main", "object", {"type": "commit", "sha": "f" * 40})):
            old = self.data[endpoint][field]
            self.data[endpoint][field] = value
            self.refuse()
            self.data[endpoint][field] = old

    def test_truncated_duplicate_empty_ambiguous_or_mixed_run_list_refuses(self):
        for rows, total in (([], 0), ([self.main], 1), ([self.main, self.main], 2),
                            ([self.main, self.web], 3), ([self.main, None], 2)):
            with self.subTest(rows=rows, total=total):
                self.data[f"actions/workflows/ci.yml/runs?branch=main&head_sha={SHA}&per_page=100"] = {
                    "workflow_runs": rows, "total_count": total}
                self.refuse()

    def test_same_timestamp_is_ambiguous_and_newer_non_main_events_never_prove_ci(self):
        self.web["created_at"] = self.main["created_at"]
        self.refuse()
        self.web["created_at"] = "2027-01-01T00:02:00Z"
        extra = run(4, "pull_request")
        self.runs["workflow_runs"].insert(0, extra)
        self.runs["total_count"] = 3
        self.assertEqual(self.collect()["mainCi"]["runId"], 3)

    def test_latest_failed_pending_web_or_partial_run_cannot_fall_back(self):
        for field, value in (("status", "in_progress"), ("conclusion", "failure"), ("event", "pull_request")):
            old = self.main[field]
            self.main[field] = value
            self.refuse()
            self.main[field] = old
        self.data["actions/runs/3/attempts/1/jobs?per_page=100"] = jobs(self.main, True)
        self.refuse()

    def test_predecessor_must_be_successful_manual_full_web_and_immediately_before_main(self):
        for field, value in (("event", "push"), ("conclusion", "failure")):
            old = self.web[field]
            self.web[field] = value
            self.refuse()
            self.web[field] = old
        self.runs["workflow_runs"].insert(1, run(1))
        self.runs["total_count"] = 3
        intervening = self.runs["workflow_runs"][1]
        intervening["created_at"] = "2027-01-01T00:02:45Z"
        self.data["actions/runs/1/attempts/1"] = copy.deepcopy(intervening)
        self.data["actions/runs/1/attempts/1/jobs?per_page=100"] = jobs(intervening)
        self.refuse()

    def test_both_job_plans_must_succeed_and_no_switch_occurs_after_main_refusal(self):
        row = self.data["actions/runs/3/attempts/1/jobs?per_page=100"]["jobs"][0]
        row["conclusion"] = "failure"
        self.refuse()
        self.checkout.assert_not_called()
        self.plan.assert_called_once_with(SHA)

    def test_attempt_detail_and_jobs_must_not_mix_run_or_retry_identity(self):
        for target, field, value in ((self.data["actions/runs/3/attempts/1"], "run_attempt", 2),
                                     (self.data["actions/runs/3/attempts/1"], "head_sha", "e" * 40),
                                     (self.data["actions/runs/2/attempts/1/jobs?per_page=100"]["jobs"][0], "run_id", 3),
                                     (self.data["actions/runs/3/attempts/1/jobs?per_page=100"]["jobs"][0], "run_attempt", 2),
                                     (self.data["actions/runs/3/attempts/1/jobs?per_page=100"]["jobs"][0], "started_at", "2027-01-01T00:01:01Z")):
            old = target[field]
            target[field] = value
            self.refuse()
            target[field] = old

    def test_missing_duplicate_truncated_skipped_and_unexpected_jobs_refuse(self):
        endpoint = "actions/runs/2/attempts/1/jobs?per_page=100"
        original = self.data[endpoint]
        for mutate in (lambda d: d["jobs"].pop(), lambda d: d["jobs"].__setitem__(1, copy.deepcopy(d["jobs"][0])),
                       lambda d: d["jobs"][0].update(conclusion="skipped"),
                       lambda d: d["jobs"][0].update(name="unexpected"),
                       lambda d: d.update(total_count=100)):
            self.data[endpoint] = copy.deepcopy(original)
            mutate(self.data[endpoint])
            self.refuse()
        self.data[endpoint] = original
        candidate = EXPECTED | {"candidate-only-required-stage"}
        self.plan.side_effect = [EXPECTED, candidate]
        self.refuse()

    def test_race_in_branch_run_list_or_attempt_is_refused(self):
        original_api = self.api
        counts = {}
        for endpoint in ("git/ref/heads/main", f"actions/workflows/ci.yml/runs?branch=main&head_sha={SHA}&per_page=100"):
            counts.clear()
            def changing(path):
                value = original_api(path)
                counts[path] = counts.get(path, 0) + 1
                if path == endpoint and counts[path] == 2:
                    if "workflow_runs" in value:
                        value["workflow_runs"][0]["run_attempt"] = 2
                    else:
                        value["object"]["sha"] = "e" * 40
                return value
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                self.m.collect(ROOT, environ=ENV, api=changing)

    def test_cli_no_arguments_sanitized_errors_and_single_json_success(self):
        for argv in (["web_evidence", "--sha", SHA], ["web_evidence"]):
            output, errors = io.StringIO(), io.StringIO()
            with patch("sys.argv", argv), patch.object(self.m, "collect", side_effect=ValueError(ENV["GH_TOKEN"])), redirect_stdout(output), redirect_stderr(errors):
                self.assertEqual(self.m.main(), 2)
            self.assertEqual(output.getvalue(), "")
            self.assertNotIn(ENV["GH_TOKEN"], errors.getvalue())
        output = io.StringIO()
        result = self.collect()
        with patch("sys.argv", ["web_evidence"]), patch.object(self.m, "collect", return_value=result), redirect_stdout(output):
            self.assertEqual(self.m.main(), 0)
        self.assertEqual(json.loads(output.getvalue()), result)
        self.assertEqual(len(output.getvalue().splitlines()), 1)


class SyntheticCheckoutTests(unittest.TestCase):
    def test_real_clean_checkout_switch_and_independent_plans_without_child_secrets(self):
        from deploy.ci.lib import ci_gate, web_candidate, web_checkout, web_evidence
        from deploy.test_web_candidate import EDITED, History, LOCALE
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            history = History(root)
            guard = "import os; assert not any(k in os.environ for k in ('GH_TOKEN', 'GITHUB_TOKEN', 'UNRELATED_SECRET'))\n"
            for name in ("ci_scope", "odoo_shards", "app_isolation"):
                history.write(f"tools/{name}.py", guard + "print('[]')\n")
            template = guard + "import json,sys\nprint(json.dumps({'stages': ['%s'], 'matrices': {}}) if sys.argv[1] == 'plan' else '[]')\n"
            history.write("tools/ci_stage_cache.py", template % "image")
            history.base = history.commit()
            history.git("tag", "-a", "release/19.0.1.0.30", "-m", "accepted", history.base)
            history.merge({LOCALE: EDITED})
            history.write("tools/ci_stage_cache.py", template % "ai-service")
            sha = history.commit()
            receipt = web_candidate.compose_candidate(history.repo, base=history.base, change=history.change,
                                                       main=sha, output=root / "source.tar")
            pin = root / "source.json"
            pin.write_text(json.dumps({k: v for k, v in receipt.items() if k != "mainCommit"}))
            env = {**web_checkout.CONTEXT, "GITHUB_SHA": sha, "GITHUB_WORKSPACE": str(history.repo),
                   "GH_TOKEN": "test-only-private"}
            main, web = run(3), run(2)
            main["head_sha"] = web["head_sha"] = sha
            fixed = {"scope", "ci-result", "contract-fixtures"} | {
                f"contract-fixtures-record (shard {n})" for n in range(1, 5)}
            main_jobs, web_jobs = jobs(main, expected=fixed | {"ai-service"}), jobs(web, True, fixed | {"image"})
            data = {
                "actions/workflows/ci.yml": {"id": 91, "path": ".github/workflows/ci.yml", "state": "active"},
                "git/ref/heads/main": {"ref": "refs/heads/main", "object": {"type": "commit", "sha": sha}},
                f"actions/workflows/ci.yml/runs?branch=main&head_sha={sha}&per_page=100": {
                    "total_count": 2, "workflow_runs": [main, web]},
                "actions/runs/3/attempts/1": main, "actions/runs/2/attempts/1": web,
                "actions/runs/3/attempts/1/jobs?per_page=100": main_jobs,
                "actions/runs/2/attempts/1/jobs?per_page=100": web_jobs,
            }
            with patch.object(ci_gate, "ROOT", history.repo), patch.object(web_checkout, "PIN", pin), patch.dict(
                    os.environ, {"GH_TOKEN": "sensitive", "UNRELATED_SECRET": "also-sensitive"}):
                result = web_evidence.collect(history.repo, environ=env, api=lambda p: copy.deepcopy(data[p]))
            self.assertEqual(result["source"], receipt)
            self.assertEqual(history.git("rev-parse", "HEAD").decode(), result["checkoutCommit"])
            self.assertEqual(history.git("rev-parse", "HEAD^{tree}").decode(), receipt["candidateTree"])
            self.assertEqual(history.git("branch", "--show-current"), b"")
            self.assertEqual(history.git("status", "--porcelain"), b"")
            self.assertEqual(history.git("rev-parse", "refs/heads/main").decode(), sha)


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("deploy.ci.lib.web_evidence"), "missing dual-CI verifier")
        self.m = importlib.import_module("deploy.ci.lib.web_evidence")
        self.connection = self.enterContext(patch.object(self.m.http.client, "HTTPSConnection"))
        self.response = self.connection.return_value.getresponse.return_value
        self.response.status = 200
        self.response.read1.side_effect = [b'{"ok":true}', b'']

    def test_fixed_tls_origin_get_token_only_in_header_and_bounded_read(self):
        client = self.m.Api("private-token")
        self.assertEqual(client("git/ref/heads/main"), {"ok": True})
        self.connection.assert_called_once_with("api.github.com", timeout=20)
        arguments = self.connection.return_value.request.call_args
        self.assertEqual(arguments.args, ("GET", "/repos/tariiq222/liwan/git/ref/heads/main"))
        self.assertEqual(arguments.kwargs["headers"]["Authorization"], "Bearer private-token")
        self.assertLessEqual(self.response.read1.call_args.args[0], 65536)
        self.connection.return_value.close.assert_called_once()

    def test_rejects_redirect_http_error_oversize_invalid_json_or_duplicate_keys(self):
        for status, blocks in ((302, []), (403, []), (200, [b"x" * (self.m.MAX_RESPONSE + 1)]),
                               (200, [b"not JSON", b""]), (200, [b'{"ok":1,"ok":2}', b""])):
            self.response.status = status
            self.response.read1.side_effect = blocks
            with self.subTest(status=status), self.assertRaises(ValueError):
                self.m.Api("private-token")("git/ref/heads/main")

    def test_transport_failure_and_timeout_are_sanitized_and_connection_is_closed(self):
        self.connection.return_value.request.side_effect = OSError("private-token")
        with self.assertRaises(ValueError) as caught:
            self.m.Api("private-token")("git/ref/heads/main")
        self.assertNotIn("private-token", str(caught.exception))
        self.connection.return_value.close.assert_called_once()
        self.connection.return_value.request.side_effect = None
        with patch.object(self.m.time, "monotonic", side_effect=[0, 41]), self.assertRaises(ValueError):
            self.m.Api("private-token")("git/ref/heads/main")

    def test_untrusted_urls_hosts_or_paths_never_make_a_connection(self):
        for path in ("https://other.invalid", "../other", "actions/runs/0/attempts/1",
                     "git/ref/heads/other", "actions/workflows/other.yml"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.m.Api("private-token")(path)
        self.connection.assert_not_called()


if __name__ == "__main__":
    unittest.main()
