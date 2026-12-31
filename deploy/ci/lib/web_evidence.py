"""Prove full main CI and its immediately preceding full staging-web rehearsal.

CLI: python3 -B -m deploy.ci.lib.web_evidence (no arguments). Requires the clean,
non-linked GitHub-hosted main workflow_dispatch checkout/context admitted by
web_checkout, GITHUB_SHA at current main, its pinned source file and GH_TOKEN
with read-only Actions/contents access. All imported controller helpers remain
in memory across the sole verified detached checkout. This single-threaded CLI
removes the caller environment from plan subprocesses and restores it afterward.
Only fixed-origin HTTPS GETs are made; redirects are refused. Success prints one
compact source/checkoutCommit/mainCi/webCi JSON receipt and leaves the disposable
runner in the verified candidate tree. No build or publication is authorized.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from deploy.ci.lib import ci_gate, web_checkout

REPOSITORY = "tariiq222/liwan"
WORKFLOW = ".github/workflows/ci.yml"
MAX_RESPONSE = 8 * 1024 * 1024
ENDPOINT = re.compile(
    r"(?:git/ref/heads/main|actions/workflows/ci\.yml(?:/runs\?branch=main&head_sha=[0-9a-f]{40}&per_page=100)?"
    r"|actions/runs/[1-9][0-9]*/attempts/[1-9][0-9]*(?:/jobs\?per_page=100)?)")
IDENTITY = ("id", "run_attempt", "workflow_id", "path", "head_sha", "head_branch", "event",
            "status", "conclusion", "created_at", "run_started_at", "repository", "head_repository")
JOB_KEYS = ("id", "name", "run_id", "run_attempt", "head_sha", "status", "conclusion",
            "started_at", "completed_at")


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _object(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "duplicate response key")
        result[key] = value
    return result


class Api:
    """Bounded, non-redirecting TLS transport; caller/response URLs are never used."""

    def __init__(self, token):
        _require(isinstance(token, str) and bool(token) and all(33 <= ord(c) <= 126 for c in token),
                 "read-only GH_TOKEN is required")
        self.token = token

    def __call__(self, endpoint):
        _require(isinstance(endpoint, str) and ENDPOINT.fullmatch(endpoint), "unsupported evidence endpoint")
        connection = http.client.HTTPSConnection("api.github.com", timeout=20)
        try:
            deadline = time.monotonic() + 40
            connection.request("GET", f"/repos/{REPOSITORY}/{endpoint}", headers={
                "Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "liwan-web-evidence"})
            response = connection.getresponse()
            _require(response.status == 200, "GitHub evidence request refused")
            raw = bytearray()
            while True:
                _require(time.monotonic() < deadline, "GitHub evidence request timed out")
                block = response.read1(min(65536, MAX_RESPONSE + 1 - len(raw)))
                if not block:
                    break
                raw.extend(block)
                _require(len(raw) <= MAX_RESPONSE, "GitHub evidence response exceeded limit")
            return json.loads(raw, object_pairs_hook=_object)
        except (OSError, http.client.HTTPException, UnicodeError, json.JSONDecodeError, RecursionError):
            raise ValueError("invalid GitHub evidence response") from None
        finally:
            connection.close()


def _expected(commit, git):
    # expected_jobs is the sole job-plan authority. Its child tools must receive
    # neither GH_TOKEN nor any unrelated caller secret or Git configuration.
    saved = dict(os.environ)
    try:
        os.environ.clear()
        os.environ.update(git.env)
        expected = ci_gate.expected_jobs(commit)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    _require(isinstance(expected, set) and "ci-result" in expected
             and "staging-web-result" not in expected and all(isinstance(n, str) and n for n in expected),
             "invalid full CI job plan")
    return expected


def _branch(document, sha):
    _require(isinstance(document, dict) and document.get("ref") == "refs/heads/main"
             and isinstance(document.get("object"), dict)
             and document["object"].get("type") == "commit" and document["object"].get("sha") == sha,
             "current main differs from controller commit")


def _run(row, workflow_id, sha):
    _require(isinstance(row, dict), "malformed workflow run")
    _require(all(ci_gate.positive_integer(row.get(k)) for k in ("id", "workflow_id", "run_attempt"))
             and row["workflow_id"] == workflow_id and row.get("path") == WORKFLOW
             and row.get("head_sha") == sha and row.get("head_branch") == "main"
             and isinstance(row.get("event"), str) and ci_gate.timestamp(row.get("created_at")) is not None,
             "mismatched workflow run identity")
    for key in ("repository", "head_repository"):
        _require(isinstance(row.get(key), dict) and row[key].get("full_name") == REPOSITORY,
                 "mismatched workflow repository")


def _select(document, workflow_id, sha):
    runs, reason = ci_gate.read_list(document, "workflow_runs", "workflow run list")
    _require(reason is None and runs, "incomplete workflow run list")
    ids, candidates = set(), []
    for row in runs:
        _run(row, workflow_id, sha)
        _require(row["id"] not in ids, "duplicate workflow run")
        ids.add(row["id"])
        if row["event"] in ci_gate.EVENTS:
            candidates.append(row)
    candidates.sort(key=lambda row: (ci_gate.timestamp(row["created_at"]), row["id"]), reverse=True)
    _require(len(candidates) >= 2, "two full workflow attempts are required")
    main, web = candidates[:2]
    _require(ci_gate.timestamp(main["created_at"]) > ci_gate.timestamp(web["created_at"]),
             "ambiguous workflow attempt order")
    _require(web["event"] == "workflow_dispatch", "preceding web run must be manual")
    return main, web


def _attempt(api, selected, workflow_id, sha):
    prefix = f'actions/runs/{selected["id"]}/attempts/{selected["run_attempt"]}'
    run = api(prefix)
    _run(run, workflow_id, sha)
    _require(all(run.get(key) == selected.get(key) for key in IDENTITY), "workflow attempt changed")
    _require(ci_gate.run_problem(run, sha) is None, "workflow attempt is not successful and complete")
    jobs, reason = ci_gate.read_list(api(prefix + "/jobs?per_page=100"), "jobs", "attempt job list")
    _require(reason is None and jobs, "incomplete attempt job list")
    return run, jobs


def _proof(run, jobs, sha, expected):
    _require(ci_gate.check_run(run, jobs, sha, expected) is None, "full attempt job evidence refused")
    # Include optional/non-binding job identities as well; hash is independent
    # of API row order and sensitive to retry identity and completion changes.
    canonical = [{key: job.get(key) for key in JOB_KEYS} for job in sorted(jobs, key=lambda j: (j["name"], j["id"]))]
    digest = hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"runId": run["id"], "attempt": run["run_attempt"], "jobsSha256": digest}


def _chronology(main, web, jobs, required):
    """The selected web attempt must finish before ordinary CI is requested."""
    created = ci_gate.timestamp(main.get("created_at"))
    started = ci_gate.timestamp(web.get("run_started_at"))
    finishes = [ci_gate.timestamp(job.get("completed_at")) for job in jobs if job["name"] in required]
    _require(created is not None and started is not None and started < created
             and all(finished is not None and finished < created for finished in finishes),
             "web attempt must finish strictly before ordinary main CI is created")


def collect(repo: Path, *, environ, api=None):
    """Validate controller context before requests; use injected API only in tests."""
    git, sha = web_checkout._context(repo, environ)
    web_checkout._clean(git)
    web_checkout._bytes(git, git.tree(sha))
    client = Api(environ.get("GH_TOKEN"))
    api = client if api is None else api
    expected_main = _expected(sha, git)
    pin = web_checkout.load_source()
    workflow = api("actions/workflows/ci.yml")
    _require(isinstance(workflow, dict) and ci_gate.positive_integer(workflow.get("id"))
             and workflow.get("path") == WORKFLOW and workflow.get("state") == "active",
             "invalid ci workflow identity")
    workflow_id = workflow["id"]
    _branch(api("git/ref/heads/main"), sha)
    runs_path = f"actions/workflows/ci.yml/runs?branch=main&head_sha={sha}&per_page=100"
    before = api(runs_path)
    main, web = _select(before, workflow_id, sha)
    main, main_jobs = _attempt(api, main, workflow_id, sha)
    web, web_jobs = _attempt(api, web, workflow_id, sha)
    main_proof = _proof(main, main_jobs, sha, expected_main)
    _require(any(job.get("name") == "staging-web-result" for job in web_jobs),
             "preceding run is not staging web CI")
    # Only the already imported main helper can mutate this disposable tree.
    checkout = web_checkout.checkout_source(repo, expected=pin, environ=environ)
    expected_web = _expected(checkout["checkoutCommit"], git) - {"ci-result"} | {"staging-web-result"}
    web_proof = _proof(web, web_jobs, sha, expected_web)
    _chronology(main, web, web_jobs, expected_web)
    after = api(runs_path)
    _select(after, workflow_id, sha)
    _require(after == before, "workflow run list changed during evidence evaluation")
    _branch(api("git/ref/heads/main"), sha)
    return {**checkout, "mainCi": main_proof, "webCi": web_proof}


def main():
    try:
        _require(len(sys.argv) == 1, "evidence verifier accepts no arguments")
        result = collect(Path.cwd(), environ=os.environ)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError):
        # Never forward exception bodies, subprocess output, headers or tokens.
        print("staging web evidence refused", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
