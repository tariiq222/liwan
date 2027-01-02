# Daily QA

`.github/workflows/daily-qa.yml` checks `main` every day at 05:00 Riyadh (02:00 UTC) on GitHub's runners, so it needs no
developer machine. It also starts by hand: Actions → `daily-qa` → Run workflow, on `main`. Both work only once the
workflow is on `main`.

## What it checks

[areas.json](areas.json) owns the scope. Every area runs every day:

- individual stages of company onboarding and sign-in, access and isolation, and the shared shell;
- every application included free by `deploy/catalog/solutions/platform_v5.json` (tasks, internal chat, meetings,
  documents, operations, the assistant, the Saudi integrations status page, the tenant's payment gateway connection);
- customer messages (Inbox), CRM and Inbox to CRM, which are separately enabled applications, not free ones.

Deterministic suites, with no model: the Odoo tests of the in-scope modules, their bridges and shared services
(`python3 -B tools/daily_qa.py modules`), the mock browser specs, the real-Odoo journeys, web unit tests, story tests,
control plane, vendor console, Liwan team console and assistant service tests. Workspace setup uses Odoo and Docker
test doubles. CRM-140 and CRM-141 use real scratch Odoo to link seeded conversations to opportunities and verify
the links after reload. Results outside the areas are listed separately.

Exploration, in a browser against scratch Odoo:

- checked-in cases visit every listed page with every account of its area, expecting what [areas.json](areas.json)
  gives that account there, and open each area's first page once on a phone. A behaviour two areas declare runs once and
  counts in both;
- Claude proposes up to two cases per area from the register rows asked about least recently and a dimension that rotates
  each run (success, rejection, invalid, boundary, roles, isolation, concurrency, retry, persistence, lifecycle, limits,
  journey). It also proposes new scenarios; they appear in the report and never edit the register. A proposal that
  comes with its own account and steps runs like a case; one in prose only stays a suggestion;
- stored cases from earlier runs replay, whether or not Claude answered (see [Permanent cases](#permanent-cases)).

A page probe fails on a server error (500 or higher), a page error, or what the page itself shows (an error page, a
refusal, unexpected access or a wrong redirect). It does not assert on a background API request answered 403: many pages
make unrelated background requests that are refused. Whether the server refuses an action needs its own behaviour test.

The model returns data only. A case is kept when its steps are in the finite set of `tools/daily_qa.py`, its pages,
accounts, element names and values come from closed lists, and its requirement is a register row of the same area that
is not dropped, a gap or awaiting a decision. Names are literal strings of the Arabic locale files, values are chosen by
kind, and the browser reaches localhost only.

The assistant's pages run against the scripted service of the mock browser stack
([ai-service-mock.mjs](../../apps/web/e2e/ai-service-mock.mjs)) on loopback, started by `deploy/ci/e2e-odoo.sh` for the
exploration only, with values made for the run. It calls no model.
The scratch company has not signed the AI acknowledgement, so the checked-in cases cover the assistant's pages, and a
message is refused before it reaches the scripted service unless a case signs first.

## Permanent cases

`tools/daily_qa_cases.py` keeps the model's useful cases and runs them every day. The register is not edited.

A case qualifies when all of this holds:

- it clicks, fills or presses, and ends on `see` or `path_is` for something other than the label it pressed or the page
  it opened. After the first action it cannot use `goto`, `back`, `new_tab`, `switch_tab` or `phone`. The browser
  checks that the expectation was not already met before that action.
- its register row is not `automated` or `covered`;
- nothing about it is sensitive by the screening below, including the row's expected text;
- no checked-in, permanent, pending or same-run case does the same thing. A behaviour is the account, the canonical steps
  and what the account is expected to get on each page it opens. Titles, key order, the requirement cited, the area,
  immediate repeats and the order of consecutive expectations do not make a new case.

A new case is stored as `pending` only when it ran clean, and becomes `permanent` after it ran clean in two different
workflow runs. A clean run means the case passed and the exploration completed; other failures of the same run do not
matter, except a withheld one in the same area (see Privacy). A new case that was blocked, flaky, unmet, failed or
withheld is not stored. A rerun of a run never counts. A pending case that is flaky, unmet or failed is dropped; a
blocked one waits, and expires after 14 days without progress. At most 100 cases are permanent and 40 pending.

Requirements can share one behaviour. One entry of it counts and runs: a permanent one first, then the most clean runs,
then the first requirement key. Its other pending entries are deleted; a second permanent one stays and takes over if the
counted one goes stale.

A permanent case that fails twice in a run, including on a step it can no longer perform, is a regression. It stays
stored and gets its own issue, unless the failure is withheld.

**Store.** One issue titled «سجل الحالات الدائمة للفحص اليومي», opened by the workflow without labels, one comment per
case. Only an unedited comment of `github-actions[bot]` on an issue that bot opened is read, and a change posts a new
comment and deletes the old one. To stop a case, delete its comment. Locking the conversation keeps others from adding
comments, which are ignored anyway.

**Revalidation.** Every load checks each case against today's repository. One whose row was removed, settled, automated
or reworded, whose account, page or element name is no longer allowed, or whose expected verdict changed, is listed in
the report as stale and does not run. It stays stored until someone deletes it.

**Privacy.** Only declarative steps over public names and paths are stored. In an area with a withheld exploratory result
that did not pass, no case is added, advances or is dropped for its outcome in that run, so the store does not tell
which case was withheld.

**Permissions and failure.** The `stored` job reads the issue with `issues: read`; only `report` writes, with the
`issues: write` it already had. If the issue cannot be read, nothing is written, the other cases still run and the run is
red. A failed write is red too, and a later run retries it.

## Claude subscription

- Only the `discover` job holds a token: the secret `CLAUDE_CODE_OAUTH_TOKEN` of the GitHub environment `agent`, which is
  restricted to `main`. It is a subscription token from `claude setup-token`; renew it there when it expires.
- The CLI process gets a fresh environment: no API key, cloud provider or endpoint variable, no tools, no fallback model,
  one call of at most ten minutes. A token that is not an OAuth token is refused before any call.
- The run prints and reports only: token source, auth method, provider, API key source, CLI version, requested and used
  models, rate-limit window when the CLI sends one, success and a reason code. Never the token, account or raw output.
- If discovery fails, the deterministic suites and checked-in cases still run, and the run is red with the reason.

## Reading the result

The job summary is in Arabic; the `daily-qa-report` artifact adds `coverage.md` with every in-scope register row.

- Register coverage and today's executions are separate tables. «له دليل آلي اليوم» means a test the row names ran and
  passed; it may not cover the whole row. A cited file is matched by its repository path: a name several files share
  proves nothing. Rows with no evidence are listed as not run, blocked, awaiting a decision, a product gap or explored
  only. Exploration is never counted as a passing scenario.
- A run is incomplete and red when a source reported nothing, was skipped or cancelled, executed no test (an empty report
  or everything skipped), left any exploratory case blocked or without a result, or when discovery failed (token, usage
  limit or any other reason). It is also incomplete when a stage failed without a specific failing test: a stage with only
  a pass or fail outcome (story, vendor console, workspace effect and assistant tests), a class setup or suite that did
  not load, or a failure around tests that all passed (for example the assistant not starting after the journeys). None of
  these opens an issue. A passing outcome-only stage counts that outcome as its evidence.
- A confirmed failure is a specific failed deterministic test (browser tests after one retry), or an exploratory case
  that hit a server or page error twice (a checked-in case: any failure twice; a model's case also when it contradicts
  the checked-in access expectations twice). A model's other unmet expectation is only listed for review.
- Each confirmed public failure gets one issue with Arabic reproduction steps, under the existing labels `bug`,
  `priority:P2`, `area:quality` and `state:triage`; the run creates no label. At most ten new issues open per run. The
  rest are listed as not yet filed and kept in the history backlog, so a later run files them even if they do not recur.
- The summary links the issues opened now and those already open. Reruns match a hidden fingerprint in open issues
  written by the workflow, whatever their labels. Close an issue when fixed; a later recurrence opens a new one.

## Public repository

Issue bodies and the summary's failure lines are a fixed template over validated code identifiers (test file, Odoo test
method, register ID, page path): no browser or unit test title, exception, message or model text.

Each result is screened in the job that produced it, on its whole original strings (module, file, class, test, suite and
test titles, cited scenario titles; for exploration the reason, path and requirement title), in English and Arabic.
The policy is deliberately broad and fails closed, so ordinary failures can be withheld too:

- everything in the onboarding and access areas, including faults that have nothing to do with security, such as paging;
- any result whose strings contain a security, permission, membership, visibility, ownership or download term;
- a `no_roles`, `reader` or `anonymous` exploratory case, except on the area's first listed account (`reader` on tasks).
  When an unrestricted account hits the same server error, its evidence is published whatever the order of the cases.

The uploaded results keep no free-text title. A sensitive result has no record of its own: no file, test, case ID,
account, path, reason, hash or position, only a count per area and status. Passed exploratory cases are counted the same
way, so a case missing from a list does not show that it was withheld, and nothing in the results joins to the planned
cases in the discovery artifact. The list of explored register rows takes a model case whatever it ended with, unless it
was blocked or its area, account or requirement is sensitive.

A withheld failure opens no issue, stays out of the backlog and is only counted: check the run and open a private security
advisory. A register row that reads as sensitive shows the same label whether its test passed or failed, and in an area
with a withheld deterministic failure no row claims passing evidence. Queued issues are screened again, and those queued
under an older screening rule are dropped and counted.

Every command that runs tests goes through `daily_qa_report.py quiet`, which discards its output and its job summary and
prints only the exit status; service containers keep no log. Runner output, server logs and SQL errors therefore never
reach the public job log. To see why a stage failed, run it locally. Job logs (status and counts) and the one-day result
artifacts are public. Exploratory runs do not capture or upload screenshots.

The screening is a keyword match, not a guarantee. The counts still show which area a withheld failure is in, and if
every other case of a small area were listed as failed, the remaining one could be inferred. The marks of listed tests,
built from a public repository's identifiers, can be recomputed.

## Limits

- The workflow cannot prove the plan behind a token, nor stop paid overage the account allows. Keep extra usage disabled
  in the Claude account; a response that reports overage is discarded and fails the run.
- Not exercised: provisioning a real new company end to end, the invitation and workspace-finder pages on real Odoo,
  setting the new administrator’s password in tenant Odoo, that administrator’s first login, live email delivery,
  receiving a message from a provider, external providers (WhatsApp, TikTok, payment gateways, SMS), a real model inside the product, branch accounts in the
  browser, the separate `e2e/tests` suite, upgrade, restore and image stages.
- GitHub may start a schedule late, and disables schedules of a repository with no activity for 60 days.
- Duplicate control remembers, in the Actions cache, past proposals and the cases that can never be stored; if GitHub
  evicts it, they can repeat. A storable case is not remembered there, so one the store did not take can be proposed
  again. Stored cases live in the tracking issue, are deduplicated against it and do not depend on the cache.
- Prose is compared with earlier prose, not by meaning with the register rows. A stored case is compared with the
  register by its row's status only.
- A case that keeps failing or blocked with a withheld result stops promotion in its area until it is fixed.
