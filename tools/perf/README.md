# Local scratch read cohorts

`cohorts.py` measures direct Odoo reads on a separately provisioned, synthetic
scratch database. It does not start Odoo, seed records, change permissions, run
against a deployed host, or measure Nuxt/edge overhead. The parent reserves the
local runtime and database. Never point it at the owner development server.

Create a private JSON file (`chmod 600`) owned by the invoking user:

```json
{
  "database": "liwan_scratch_example",
  "users": [
    {"login": "synthetic_employee_1", "password": "test-only", "uid": 100, "company_id": 20, "device_token": "<that-persons-product-issued-token>"}
  ]
}
```

Supply at least as many distinct fixture users as the largest concurrency step.
Each user must have the intended ordinary roles, features and working company
already provisioned. `device_token` is optional: for normal two-step accounts,
the parent provisions a remembered device through the product fixture, using
`liwan.login.device._liwan_issue` (as in `tools/e2e_seed.py`). The raw token must
be the distinct 43-character URL-safe value issued for that person. This tool
never issues tokens or bypasses MFA. A valid pending password response is followed
by `POST /api/v1/auth/device` with `{}` and only that person's `liwan_device`
cookie; the cookie is never sent to measured reads or another login. The device
response must match the expected user/company, rotate the pending session, and
pass a fresh `/me` check. Missing/invalid tokens or malformed pending responses
fail closed. Passwords, tokens and session cookies stay in memory and never enter
the report. Keep fixture files outside version control.

```sh
python3 -B tools/perf/cohorts.py --manifest /private/path/fixture.json \
  --port 8196 --steps 1,2,4,8,10 --runs 8 --timeout 5 --deadline 120 \
  --output /private/path/cohorts.json
```

The target is fixed to `127.0.0.1`, with a numeric unprotected port. Redirects and
ambient HTTP proxies are refused. POSTs are limited to fixture authentication
and its remembered-device completion; all
measured requests are fixed GETs: identity, own tasks, own task summary and minimal
project options. A client/session belongs to one worker and is never used by two
workers concurrently. Setup checks each expected user/company marker and rejects
duplicate pending/final sessions, including before device completion. GETs retain normal Odoo authentication, capabilities and
record rules. Response shape checks and repeated identity checks detect obvious
fixture/session mistakes; they are not a complete record-isolation audit.

`--runs` means complete cycles of the four GETs per worker (1–100). Steps must
increase, with at most twelve steps. Default concurrency is capped at ten;
larger explicit steps require `--max-concurrency N` (absolute maximum 64).
Each request has a total transfer timeout (at most 30 seconds); `--deadline`
bounds setup plus all cohorts (at most 600 seconds). Errors stop further work
and the ramp, with no retries. Requests already in flight finish or time out.

The JSON report contains successful request counts, status counts, bytes,
elapsed time, throughput, per-route p50/max and p95 only with at least 30
successful samples. A failed run exits 1 and records fixed error classes and HTTP
status without upstream response text. Throughput includes worker scheduling
and response validation. Setup is excluded from cohort timing. No application
data, user IDs, company IDs, passwords or session values enter the report.
`sql_statistics: null` explicitly means this runner did not collect SQL figures;
use the parent-owned Odoo request log separately for SQL/query profiling.

Compare the same fixture volume, route mix, worker configuration and warm-up
conditions before/after. Each cohort begins with the preceding cohort's cache
state: this is a bounded warm read ramp, not a cold registry/capacity guarantee.

Offline focused checks (apply the session's required gate first):

```sh
python3 -B -m unittest tools.test_perf_cohorts
ruff check tools/perf/cohorts.py tools/test_perf_cohorts.py
```
