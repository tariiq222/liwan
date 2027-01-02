# Testing guide

liwan has four test layers (layer 3 has a mock variant and a real-Odoo variant, 3b). Pick the cheapest one that proves the change.

| Layer | Use it for | Run |
| --- | --- | --- |
| 1. Odoo `TransactionCase` / `HttpCase` | Models, access rules, API routes, migrations | Odoo test run on a fresh scratch DB (see `docs/agents/odoo-rules.md` "Check commands"; `npm run test:odoo` wraps it) |
| 2. Contracts + web unit tests | Zod contracts, composables, pure UI logic | `npm test`, `npm -w apps/web run lint` |
| 3. Playwright mock specs | Page behaviour against the mock API, no model needed | `cd apps/web && npm run test:e2e` (CI step `e2e-mock`) |
| 3b. Playwright real-Odoo specs | Journeys that write real data through a production build on a scratch Odoo | `deploy/ci/e2e-odoo.sh` (CI stage `e2e-odoo`) |
| 4. Agentic e2e | Whole user journeys through the real UI | `npm run e2e` / `npm run e2e:smoke` |

## Finance close race drill

The CLI `--timeout` is a total wall-clock budget for both authentications, the barrier, close requests and bounded body reads; it is not a per-socket timeout.

This is a **manual scratch-only drill**, not a CI test or release gate. Never run it against a live/customer database. Use a disposable clone of the Odoo test template and bind the server only to loopback. Seed one company with the Saudi chart, an open fiscal year containing balanced posted activity, and a manager assigned `finance.closing.manage` (plus `finance.setup.manage`, as required by the close route).

1. From the Odoo environment, clone the local test template (substitute the actual template database name):

   ```sh
   createdb --template=liwan_test_template liwan_scratch_finance_race
   ```

2. Seed and commit the fixture through `odoo-bin shell` with the selected worktree addon path. Use a local seed script which creates the company, loads the chart, posts balanced entries dated within the open year, creates the manager, assigns the finance manager role, and confirms the year remains open:

   ```sh
   "$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" shell --no-http \\
     --addons-path="$ODOO_ROOT/odoo/addons,$ODOO_ROOT/addons,$WORKTREE/odoo-addons,$OCA_PATH" \\
     -d liwan_scratch_finance_race < /path/to/scratch-seed.py
   ```

3. Start Odoo on an available loopback port, with only the scratch DB and isolated data/log paths:

   ```sh
   "$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" \\
     --addons-path="$ODOO_ROOT/odoo/addons,$ODOO_ROOT/addons,$WORKTREE/odoo-addons,$OCA_PATH" \\
     -d liwan_scratch_finance_race --db-filter='^liwan_scratch_finance_race$' \\
     --data-dir="$SCRATCH_ROOT/data" --logfile="$SCRATCH_ROOT/logs/odoo.log" \\
     --http-interface=127.0.0.1 --http-port=8178 --workers=0 --max-cron-threads=0
   ```

4. Run the tool with the manager credentials; do not put them in scripts or logs:

   ```sh
   python3 tools/finance_close_race.py \\
     --base-url http://127.0.0.1:8178 --db liwan_scratch_finance_race \\
     --login finance_race_manager --password "$RACE_PASSWORD" --year 2025 \\
     --timeout 30 --json-out "$SCRATCH_ROOT/race-result.json"
   ```

   It authenticates two independent cookie sessions, synchronizes the close calls, and exits 0 only for one success plus one structured 422 `already_closed` refusal. Preserve result/logs as scratch evidence, stop the harness server afterward, and never point it at a live database.

## Node version

`.nvmrc` pins the Node version (the file is the single source; do not copy the number into other
documents). Select that
version with your Node version manager before installing dependencies or running
checks; confirm `node --version`. Local Claude Code's `SessionStart` hook reads
the major from `.nvmrc` and prepends the installed Homebrew major to `PATH` for
its Bash commands. It reports a missing installation; this hook alone does not
prove the exact active patch version.

Install dependencies independently in each worktree with `npm ci --ignore-scripts`
and regenerate both apps' Nuxt files with their `postinstall` scripts before
root tests/type checks. Do not share `node_modules` or `.nuxt` by symlink.
`npm run dev` loads the selected worktree's git-ignored `.env.worktree` automatically,
including its Nuxt/Odoo ports, scratch database and WebSocket URL. Main uses its
private apps/web/.env with the explicitly configured `liwan_dev` development
database. `liwan_dev` is never a test target (the Bash guard also refuses the legacy name `odoo19`); use scratch resources.

In a Claude Code cloud session (`CLAUDE_CODE_REMOTE=true`) the same hook fetches the full Git history (the clone is
shallow, and `tools/ui_policy.py` reads its baseline commit), runs `npm ci --ignore-scripts` when
`package-lock.json` changed and `nuxt prepare` in `apps/web` and `apps/vendor-admin`, so `npm test` and
`npm -w apps/web run lint` work at once; it also sets `NODE_OPTIONS=--max-old-space-size=12288`, because `vue-tsc`
runs out of Node's default heap there. The container's network policy blocks the Playwright browser download, so the
hook points `PLAYWRIGHT_BROWSERS_PATH` at `~/.cache/ms-playwright`, where the Chromium revisions the repo's
`playwright-core` expects are linked to the container's own `/opt/pw-browsers` builds. Odoo tests are not set up there: they run in the `ci` workflow or locally.
The Bash guard reads the upstream Odoo checkout from `LIWAN_ODOO_SRC` (default `~/code/odoo`).

## Fast local loop

This section owns the depth of local checks. For a pull request, GitHub Actions runs the required
tests and type checks before merge. A failed PR run costs a full CI round (tens of minutes), so the
goal before Ready is a PR that passes on its first run. For a routine change, review the actual
diff, run the applicable local Git and architecture policies, and run the focused checks of the
changed part only: `npm run check:fast` (it selects by changed layer), or the specific test files,
type check or `npm run test:odoo -- --addons <changed>` that cover the diff. These take minutes;
leave the broad suites (full `npm test`, every Odoo module, Playwright, RTL stories) to CI.

Before marking Ready, run focused local verification for changes to authentication, permissions,
tenant isolation, payments, migrations, or operations that can lose or corrupt persisted data.
Also verify locally when changing how CI selects or gates checks, when the selected PR stages
leave a material coverage gap, or when the task or layer rules require specific evidence. Select
checks that prove the affected behavior and relevant failure or refusal paths. Odoo checks use
isolated scratch databases. For local-only integration, verify the combined result locally
because there is no PR run.

Record which local checks ran and which coverage was left to CI. Reuse recorded local evidence
when it covers the candidate and the relevant inputs are unchanged. The orchestrator runs the
checks that depend on the combined candidate when earlier evidence cannot cover it. Run a broad
local suite only when focused checks cannot diagnose a failure or cover a material gap. GitHub
still requires successful `ci-result` for the current PR head. The push run on `main` runs all
thirteen stages plus contract recording and comparison on the merged result ("What each event runs").

| Command | What it does |
| --- | --- |
| `npm run check:fast` | Optional local shortcut: policy checks and checks for layers changed against `main` (`tools/check_fast.py`). Root `package.json`, `package-lock.json` or the CI workflow also select the full `npm test`. A change to `tools/api_surface.py`, `tools/contracts_jsonschema.mjs` or `docs/api/` also runs `tools/api_surface.py --check`. Use `-- --dry-run` to see the plan without running checks. |
| `python3 -B tools/arch_policy.py --base origin/main` | Architecture rules R1–R10 against the base: dependency direction, bridge limits and layers, `sudo()` documented cases, UI1/VA1, and any weakening of `tools/arch_layers.json` (a rank change or grown exemption needs the owner's `Architecture-approved-by:` trailer). Violations are counted in the shrink-only `tools/arch_baseline.json`. Also the pre-commit hook, and the `policies` part of the CI `static` stage. |
| `python3 -B tools/git_policy.py --base origin/main` | Commit subjects (`type(scope): subject`, at most 72 characters, with the type and area lists), branch names from the base to `HEAD`, and silent reverts of recent `main` commits (a change that undoes a recent `main` commit's own change without naming it with `Revert "..."` or a `Reverts: <sha>` trailer; the `commit-msg` hook runs the staged form of the same check locally). Runs in the `policies` part of the CI `static` stage. |
| `npm run test:odoo` | Odoo tests of the changed addons and their dependents on a scratch database cloned from a cached template (`tools/odoo_test.py`). Options: `--addons a,b`, `--all`, `--base`, `--dry-run`, `--keep-db`, `--shards N` (parallel clones, up to 4; details in `docs/agents/odoo-rules.md`). |
| `python3 -B tools/test_slot.py -- <command>` | Machine-wide test queue shared by every session and worktree: at most `LIWAN_TEST_SLOTS` (default 2) heavy checks run at once, the rest wait and print who holds the slots. `npm test`, `npm run test:odoo`, `npm run check:fast`, the `npm run e2e*` scripts and `npm -w apps/web run lint` already take a slot; wrap any other heavy command (a direct `odoo-bin` test run, `vitest`, Playwright, `vue-tsc`) in it. A command inside a held slot takes no second one. `--status` lists the holders. From a worktree that predates it, call it by the main checkout path. |
| `npm run wt -- lane add <name> [--holder X --orchestrator Y --task Z] [--no-install]` | Add a lane to the pool: a new permanent worktree from the fetched `origin/main` with its own `node_modules`/`.nuxt`, free ports and a scratch DB name in the git-ignored `.env.worktree`, or adopt an existing folder under `.worktrees/` in place (records its branch with the holder and orchestrator (the orchestrator is required when adopting), deletes its old lane/claim record files) (`tools/wt.py`, rules in `docs/parallel-work.md`). |
| `npm run wt -- take <branch> --holder <worker role(s)> --orchestrator <id> [--task <what>] [--lane <name>]` | Take the named or the first resting clean lane: fetch `origin/main`, create the branch from it (or switch to the existing local branch), record the holder and orchestrator, reinstall dependencies when `package-lock.json` changed, print the lane path. Refuses `main`/`HEAD` and an occupied or dirty lane (`tools/wt.py`). |
| `npm run wt -- done [--lane <name> | --orchestrator <id>] [--park]` | Needs a clean tree. `--orchestrator` returns every lane of that orchestrator under the same clean and merged conditions, continues past refused lanes and exits 1 if any lane remained; it is exclusive with `--lane`. Without `--park` the branch must be merged into `origin/main`: the lane detaches to `origin/main`, the local branch is deleted, the record is emptied. With `--park` the branch stays and the lane rests (`tools/wt.py`). |
| `npm run wt -- lane remove <name>` | Remove a resting, clean lane (a parked branch survives as a local branch and can be taken again): refuses an occupied, dirty, missing or in-use lane, removes the worktree and drops its scratch DB when nobody is connected (`tools/wt.py`). |
| `npm run wt -- check` | Read-only; exit 1 on a worktree that is neither the main checkout nor a lane, a lane on a branch other than its record, an occupied lane with no holder, an occupied lane with no orchestrator, or two lanes that both change the same addon's `migrations/` (`tools/wt.py`). |
| `npm run wt -- status` | Lanes (WORKTREE, BRANCH, then ORCHESTRATOR; occupied lanes sorted by orchestrator, main checkout and non-lane rows last) with holder, branch, ahead/behind, dirty state, ports and DB, then a "shared files" section listing files changed in two occupied lanes at once (`tools/wt.py`). |
| `npm run wt -- gc [--apply] [--branch <branch>]` | Dry run by default; cleans non-lane leftovers from before the pool and never removes a lane. Lists non-lane worktrees+branches merged into `main` with commits of their own, clean, and held by no process, plus the scratch databases of those worktrees that nobody is connected to (`liwan_scratch_e2e`, hand-named and `tools/odoo_test.py` databases are never touched). Removing a worktree also deletes its ignored files (`.env.worktree`, `.nuxt`, `node_modules`). `--apply` runs `git worktree remove`, `git branch -d` and `dropdb`, reports each failure and continues; unmerged, dirty, current, in-use and missing-folder worktrees are skipped. After a merge `--apply` falls under the standing authorization in `docs/agents/integration-rules.md`. `--branch` limits it to that branch's worktree and scratch database, says why a worktree is kept, and deletes the local branch when it has no worktree and is merged. |
| `npm run check:audit` | `npm audit` gate (`tools/npm_audit_gate.py`): fails on a high or critical advisory in production dependencies, or a critical one in any dependency. Advisories listed in `tools/npm-audit-ignore.txt` (`<GHSA id> <reason and review date>`) are tolerated, a package only when every source advisory at the failing level behind it is listed. A malformed or duplicate id, a missing reason, or a listed id no report mentions any more fails, so the list only shrinks. Needs registry access. The CI `static` stage runs it when a change touches `package.json` or `package-lock.json`; the daily `audit` workflow runs it on `main`. |
| `npm run check:semgrep` | Semgrep (`p/python`, `p/typescript`, `p/secrets`) on the source files changed against `main`, tests and generated files excluded (`tools/semgrep_gate.py`). ERROR and secrets findings fail; WARNING is listed only. The rulesets are pinned by sha256 in `tools/semgrep_rules.lock.json` and read from a verified cache (`~/.cache/liwan-semgrep-rules`, the Actions cache in CI) or the registry; a ruleset that changed upstream fails the gate until `python3 -B tools/semgrep_gate.py --update-lock` is reviewed and committed. Needs network when the cache lacks a ruleset, sends no usage data, exits 3 when semgrep or the registry is unavailable or a ruleset changed upstream. Also runs in the CI `static` stage. |
| `npm run review:jev -- --base <ref> --task "<what the change does>"` | Advisory Jev quality scores (score and confidence per dimension, plus priorities) for the diff against the base (`tools/jev_review.mjs`; `--diff <file>`, `--json`, `--previous <file>` for a before/after delta). Needs the local `~/code/jev-review` server and a key in `JEV_API_KEY` or `~/.config/jev-review/api-key`; refuses diffs that touch secret-bearing paths; always exits 0. Suspended by owner decision 2026-11-10 (see `REVIEW.md`): do not run it in reviews. |
| `npm run test:rtl` | Builds Storybook and opens every story in Arabic at 1280 px and 390 px: no page error, `dir=rtl`, no sideways page scroll (`apps/web/e2e-rtl`, config `apps/web/playwright.rtl.config.ts`). Stories that cannot render are listed with a reason in `KNOWN_BROKEN` and only that list may shrink. Runs in CI as the `rtl-stories` stage, a matrix of two shards (`RTL_STORIES_SHARDS` in `tools/ci_stage_cache.py`; `deploy/ci/rtl-stories.sh --shard k/N`, Playwright `--shard=k/N` over the story tests, each job building Storybook itself); `fullyParallel` in the config splits the one spec file per test. The last shard (or an unsharded run) then runs the Storybook behaviour specs in `apps/web/e2e` on the same build: `storybook-density`, `storybook-shell`, `storybook-templates`, `storybook-display-templates` and `my-tasks-visual`. |

Optional local git hooks: `npm run hooks:install` writes `pre-commit` (the lane guard of
`docs/parallel-work.md` first, then secret guard, docs and
architecture policy, plus ui policy and ruff for staged files) and `commit-msg` (the
`type(scope): subject` rule) into the shared `.git/hooks`, so every worktree gets them. It leaves
`core.hooksPath` and the existing Git LFS hooks alone, refuses to overwrite a hook that is not
its own, and `git commit --no-verify` still bypasses it. The `ci` workflow stays binding.

`tools/odoo_test.py` builds the template once from the base branch (Odoo commit, release
module list and the base `odoo-addons` tree form its name, so it is rebuilt when any of them
changes) and only ever creates, clones or drops `liwan_scratch_*` databases. Stale
`liwan_scratch_tpl_*` templates are small and can be dropped by hand.

## CI workflow

Integration uses a PR to `main`, following
[`agents/integration-rules.md`](agents/integration-rules.md). `ci` runs on PRs,
merge-queue entries (`merge_group`) and pushes to `main`, and can be started with
`workflow_dispatch` (select `full: true` to include every stage and contract checks in a manual run). The workflow file `.github/workflows/ci.yml` is the source for the
triggers. Each job runs its `deploy/ci` script and can be reproduced locally with
isolated resources. `ci-result` aggregates selected stages; its success is needed
before merge, but does not prove a full run or owner authorization.

`ci` remains read-only and deterministic. Keep a PR draft during local
preparation. A draft runs no stage; its aggregate is named `ci-draft`, ends green with a notice that no stage ran and never reports `ci-result`. Draft events use a separate
concurrency group so a delayed draft event cannot cancel a ready run or replace its required `ci-result`. Marking it
ready starts the run on the actual candidate and requests review. A newer push to the same PR cancels its older
run, and a newer push to `main` cancels the older `main` run: only the newest commit gets the full run. What that
covers is in [GitHub protection policy](agents/integration-rules.md#github-protection-policy-and-live-settings). A manual `workflow_dispatch` run is never cancelled by a push; within each manual concurrency group on
`main` one runs and one waits, and a third replaces the waiting one. The required
status-check policy is current-head `ci-result` only. It fails if a selected stage
was skipped or missing, or any stage failed/cancelled. Only unselected stages may
be skipped. The branch need not be up to date with `main` (merge `main` in only on a
conflict or a needed change, see `docs/agents/integration-rules.md`); resolve review
findings/conversations before enabling auto-merge. Recheck live GitHub rules;
source policy alone does not establish remote protection settings. CI does not
repair code, merge PRs, create tags or deploy.

The thirteen stages are `static`, `ai-service`, `control-plane`, `vendor-admin`, `odoo`,
`odoo-app-standalone`, `odoo-bridge`, `upgrade`, `restore-drill`, `image`, `e2e-mock`, `e2e-odoo` and
`rtl-stories`. They are the list `STAGES` in `tools/ci_scope.py`, what the `scope` job selects from. The workflow
has two more jobs, `contract-fixtures-record` (a matrix of four shards, `deploy/ci/contract-fixtures.sh --shard k/4`)
and `contract-fixtures` (downloads the four recordings, merges and compares them). They run on every push to
`main` and on manual dispatch with `full: true`, independently of scope selection. The aggregate verdict requires successful recording and comparison. A failed shard or a skipped comparison blocks it.

The `static` stage is one job with six matrix parts: `policies` (the policy scripts, the Node tests, the remaining Python unit
tests and the web type check, for which the workflow first adds a 12 GB swapfile), `deploy` (`deploy/test_*.py`, `deploy/environments`, `deploy/release` and `deploy/stack`),
`deploy-restore`, `deploy-restore-upgrade` and `deploy-slow` (the `deploy/test_*.py` files that take minutes) and `tests` (`npm -w packages/contracts run build` and `npm test`).
`deploy/ci/static.sh` lists the groups in `DEPLOY_RESTORE_TESTS` (a glob, so a new `deploy/test_workspace_restore_*.py` joins it unless its
next letter is `u`), `DEPLOY_RESTORE_UPGRADE_TESTS` (the copy upgrade file alone) and `DEPLOY_SLOW_TESTS`; `deploy` runs every other file of
`deploy/test_*.py`, so a new file needs no entry, and all the deploy parts fail when a listed file is gone or listed twice, or a listed glob
matches nothing. The workspace restore tests need PostgreSQL 16 programs and Node, the upgrade file also pgvector and the docker CLI:
without one of them they fail on CI and skip elsewhere.
Two serial lanes limit concurrency while other jobs, including the four contract recordings, compete for runners: `ai-service`, then `vendor-admin`,
then `control-plane`; and `upgrade`, then `restore-drill`, then `image`. A chained job runs when its predecessor
failed or was skipped (`!cancelled()`), but not when `scope` itself did not succeed.

The `ai-service` stage first runs `deploy/ci/lib/ai-service-audit.sh`, then installs `apps/ai-service` from its hashed lock
(`requirements-dev.txt`, `requirements-build.txt`; the image installs `requirements.txt`) and runs ruff and pytest. The audit
installs pip-audit from `requirements-audit.txt` and checks the pinned set against the PyPI advisory database. Any known
vulnerability fails, unless its advisory id is listed with a reason in `apps/ai-service/pip-audit-ignore.txt`. pip-audit is a CI
tool added with this gate, and it needs network access. Regenerating the locks is described in `apps/ai-service/README.md`.

Two jobs of the daily `audit` workflow check `main` without gating pull requests: `ai-service-audit` (the same script, so a new
advisory against an unchanged lock is reported there) and `secret-scan` (`python3 -B tools/secret_guard.py` over every tracked
file of the scanned roots). `npm run check:audit` runs there too. `tools/secret_guard.py` reads `deploy/`, `.github/`, `apps/`,
`packages/`, `odoo-addons/`, `tools/`, `e2e/` and the repository root. It judges credential fallbacks, provider token shapes,
private key blocks and config-file literals; the exact files exempted are listed with reasons in `LITERAL_EXCEPTIONS`. Plain
`NAME = 'literal'` assignments in application code, `docs/`, Markdown and git history are not scanned.

`daily-qa` (`.github/workflows/daily-qa.yml`) runs on `main` at 05:00 Riyadh and by hand: the suites covering onboarding,
the free applications, customer messages and CRM, plus bounded exploration proposed by Claude on the owner's
subscription. A proposed case that runs clean in two runs is kept in a tracking issue and replayed every day. Its scope,
evidence, issue rules and limits are in [e2e/daily-qa/README.md](../e2e/daily-qa/README.md). It is not release evidence.

### Test inventory

Every test file in the repository runs in a CI stage or is registered with a reason. `tools/test_test_inventory.py`
(inside the `python3 -B -m unittest discover -s tools -p 'test_*.py'` run) lists the tracked `test_*.py`, `*.test.mjs|js|ts`,
`*.spec.ts|mjs`, `*.e2e.ts` and `*.rtl.ts` files outside `odoo-addons/` (addon tests are covered by
`tools/test_addon_test_imports.py`) and fails on any file that no CI script executes and that is not in
`tools/ci_not_run.json`.

What counts as executed is read from the sources CI runs, not listed in the test: the `unittest`, `node --test`,
`pytest`, `vitest` and `playwright test` commands in `deploy/ci/**/*.sh` (and the deploy scripts they call), the
`package.json` scripts those commands start, the vitest `include`/`exclude` of each workspace, the Playwright spec lists
(`apps/web/e2e/ci-mock-specs.txt`, `ci-mock-long-list-specs.txt`, `REAL_ODOO_SPECS` in `deploy/ci/e2e-odoo.sh`) and the
`testDir`/`testMatch` of `apps/web/playwright.rtl.config.ts`. A new file under an existing glob, list or workspace needs nothing
else; a new runner is picked up when its command appears in a CI script. Vitest filters and Playwright `projects` are not
interpreted.

`tools/ci_not_run.json` is `{"not_run": [{"reason": "...", "files": ["..."]}]}`. It only shrinks: an entry whose file is
gone, or that a CI script runs after all, fails the test, as do a reason of fewer than five words or a placeholder (`TODO`,
`later`), the same reason in two groups, a file listed twice and an unsorted `files` list. To add a file to a stage, wire
its runner into a `deploy/ci` script and delete its entry in the same change. To keep a file out, say what keeps it out
(a missing service or built artifact, a guard variable no stage sets, a path pinned to one machine); a test that fails
because it is stale is registered with `stale: <what fails>` until the owner decides to repair or delete it.

### Review evidence

Review follows `REVIEW.md` using the selected available agent or a human.
Record the reviewed head, findings and evidence limits. There is no mandatory
model provider or automated AI review status. Recheck the actual combined diff
and affected tests when the base/head changes; CI evidence and owner authorization
remain separate from a review report.

### Change-scoped stages

A pull request runs only the stages its changed files can affect. The path-to-stage map is `RULES` in `tools/ci_scope.py`: the first matching rule wins and `static`
always runs. **An added or edited path with no rule fails the `scope` job**, whose log names the path and asks for a rule
in `RULES`, so a new tool, `deploy/` file or top-level folder gets its rule in the change that adds it. A deleted path with
no rule selects every stage. `tools/test_ci_scope.py` checks that every tracked file has a rule, that each file named
by a stage's scripts selects that stage, and that each outside file an addon test opens is mapped to that addon.
`--full` reads no diff and is not affected. A pull request is compared with the first parent of its merge commit.
Preview a selection, with the rule behind each changed path:

```sh
python3 -B tools/ci_scope.py --base main [--commit codex/<area>-<slug>] [--pull-request]
```

A pull request is narrower still (`--pull-request`, passed by the `scope` job only for the `pull_request`
and `merge_group` events; a merge-queue entry is selected from the queue base to the queued merge result):

- `restore-drill` never runs on a pull request. `upgrade` runs only when the change adds or edits a file under an addon's
  `migrations/` directory (`feeds_upgrade`; a manifest version bump must ship `migrations/<version>/`, so it is covered
  too; the control-plane `schema_*.sql` files are applied by the `control-plane` stage instead). `image` runs only when
  the change touches a file that decides how an image builds: a `Dockerfile`, a Compose file, `.dockerignore`, `deploy/ci/image.sh`,
  `deploy/odoo/requirements-python312-linux.txt`, or `apps/ai-service/requirements.txt` and `requirements-build.txt`
  (`feeds_image_build` in `tools/ci_scope.py`; the dev and audit locks are read by no Dockerfile). Otherwise the three
  run on the push to `main` and a full dispatch. The `ci-result` job names the deferred stages a run
  left out in its log and job summary, so a green result is not read as proof that they ran.
- `packages/contracts/` selects `control-plane`, `e2e-mock`, `e2e-odoo` and `rtl-stories`. Its files that addon tests open
  also select the Odoo stages for those addons alone (`ODOO_TEST_INPUTS`): `fixtures/events/` for `liwan_finance`,
  `liwan_integrations_sa` and `liwan_subscriptions`, and the golden files of `liwan_hr`, `liwan_pmo` and `liwan_tasks`.
- Two documents select more than `static`: `docs/migrations.md` the Odoo stages for `liwan_finance`, and
  `docs/operations/saas-commercial-runbook.md` the `control-plane` stage. Tests read both.
- `deploy/` is mapped by the stage that reads each file. `deploy/control-plane/`, `release/`, `backup/`, `restore/`,
  `environments/`, `stack/`, `shared/` and `catalog/` select `control-plane`. `deploy/ci/<stage>.sh` selects its own stage,
  except that each of `deploy/ci/odoo.sh`, `deploy/ci/odoo-app-standalone.sh` and `deploy/ci/odoo-bridge.sh` selects all
  three Odoo stages.
  The Odoo pins, `deploy/classification.py`, `deploy/oca-addons.json` and `deploy/catalog/solutions/` (the newest solution
  is the release list) select the Odoo stages with every module and `e2e-odoo`. Documents, examples and
  operator commands select only `static` (`STATIC_ONLY_DEPLOY`).
- `tools/` has a rule per tool: `tools/shared_saas_lifecycle/` and `tools/liwan_cli/` select `control-plane`,
  `tools/shared_isolation_acceptance/` selects `e2e-mock`, and the tools of `STATIC_ONLY_TOOLS` select only `static`.
  `vendor/odoo-addons/` selects the Odoo stages.
- `control-plane` runs for the web files its tests load: `apps/web/server/`, `apps/web/nuxt.config.ts`,
  `apps/web/package.json` and `apps/web/tsconfig.json`. Other web files do not select it. It also runs for
  `apps/vendor-admin/app/` and `apps/vendor-admin/server/`, which one of its tests scans.
- `e2e-odoo` runs before merge for addon changes, for `apps/web/server/`, `apps/web/e2e/` and the web code outside the
  presentation files (composables, utils, middleware, plugins, `nuxt.config.ts`, `package.json`, and TypeScript modules
  inside the UI trees, because composables import them), and when a shared input selects it through
  `tools/ci_scope.py`. The stage's seed and runner also select it. Changes limited to Vue templates (`*.vue`) under
  `apps/web/app/components`, `pages` and `layouts`, plus `assets`, locale JSON under `i18n` and `public`, select only
  `e2e-mock` and `rtl-stories` (`image` runs on the push to `main`, and so does the real-Odoo coverage of those
  templates). Storybook files and `apps/web/e2e-rtl` select `rtl-stories`; web unit tests and `apps/web/*.md`
  select nothing beyond `static`. The push to `main` runs every stage.
- An addon file selects `static`, the Odoo stages with affected modules, and `e2e-odoo`. The other stages in the
  addon rule run on the push to `main`. Three files also select `ai-service`, whose tests load them:
  `odoo-addons/liwan_platform/outbound_terms.py`, `odoo-addons/liwan_platform/outbound_scan.py` and
  `odoo-addons/liwan_platform/data/sensitive_terms.json`.
- A change limited to `apps/web/server/` does not select `rtl-stories`: the Storybook build imports no
  server file.
- The `odoo` stages reach only the affected release modules: the addons changed under `odoo-addons/<addon>/`
  plus every release addon that depends on them, directly or transitively (`depends` in each manifest). A
  changed path outside `odoo-addons/` that feeds an Odoo stage (`.github/`, `deploy/classification.py`,
  `tools/catalog_check.py`, `package.json`) affects all modules, except the files of `ODOO_TEST_INPUTS` above.
  `ci_scope.py --pull-request --modules` prints the list (empty means all).
- `odoo` still installs the whole release but runs only the affected modules' tests, split by test weight over
  as few shards as the weight and planning units need: one shard per twelfth of the release's total test weight, up to 12,
  dividing any module heavier than the mean shard by test file
  (`shard_count_for` and `shard_numbers` in `tools/odoo_shards.py`). The scope job passes the list to the shards as `ODOO_TEST_MODULES`
  (`ODOO_TEST_MODULES=a,b deploy/ci/odoo.sh --shard k/N`).
- `odoo-app-standalone` and `odoo-bridge` run only the applications and bridges among the affected modules
  (a bridge is affected through either side), and the applications get their share of the five jobs by weight. With none,
  the stage is not selected, and `ci-result` does not expect it.

Every push to `main` and every `workflow_dispatch` with `full: true` run all thirteen stages with all
twelve shards and every isolation group, so a cross-module regression the narrowed pull request could not see is
caught on `main`. Both also check the recorded API contracts. Every
run of the static policies part, pull requests included, also runs
`python3 -B tools/api_surface.py --check`: the branch that changes a route regenerates `docs/api` itself.

#### What each event runs

The event rules follow `.github/workflows/ci.yml`. "Stages" is the thirteen of the list above; the two contract-fixtures jobs are
counted on their own.

| Event | Stages that run | Modules, shards, groups | `contract-fixtures-record` and `contract-fixtures` | `main-alert` |
| --- | --- | --- | --- | --- |
| Pull request (not a draft; a draft runs no stage) | `static` plus what the changed paths select with `--pull-request`: `upgrade` and `image` only when the change feeds them, `restore-drill` never, the Odoo stages only when they have work; an added or edited path without a rule fails `scope` | the affected release modules; a job that already passed on the same inputs is omitted | skipped | skipped |
| Merge-queue entry (`merge_group`) | the same selection, from the queue base | the affected release modules; passed jobs omitted | skipped | skipped |
| Push to `main` | all thirteen (`ci_scope.py --full`) | every module, every shard and group; nothing omitted | runs | runs |
| `workflow_dispatch`, `full: false` (the default) | what the diff from `origin/main` to the dispatched commit selects, without the pull-request narrowing; a commit equal to `origin/main` selects `static` alone | every module; nothing omitted | skipped | skipped |
| `workflow_dispatch`, `full: true`, ordinary | all thirteen (`ci_scope.py --full`); on `main` the static policies compare with the commit's first parent, as on a push | every module, every shard and group; nothing omitted | runs | skipped |
| `workflow_dispatch`, `full: true`, `staging_web: true` on `main` | all thirteen using the [verified web tree and its isolated test checkouts](../deploy/release/README.md#independent-staging-web-source) | all modules and matrices for that tree, including its original lockfile | runs | skipped |

For the pinned web dispatch in the last row, match each logged `testCopy` to the exact
corrections and Git tree assigned to that job.

| Jobs | Checkout | Reviewed changes to tests |
| --- | --- | --- |
| `odoo`, `odoo-app-standalone`, `contract-fixtures-record` | `--test-copy` | Calendar tests from #1653 |
| `e2e-mock` only | `--test-browser` | Calendar tests from #1653 and cheque browser clock from #1624 |
| `static (tests)` only | `--test-cards` | Card readiness from #1538 |

Every other source job must omit `testCopy`, including the other static parts, fixture comparison
and image build. The canonical `source` and `checkoutCommit` must match across every source job.

Run `gh workflow run ci.yml --ref main -f full=true -f staging_web=true` for the pinned candidate.
The option defaults to false. A candidate request outside a full manual main dispatch fails before
source preparation. Its own concurrency group keeps ordinary runs separate. Verify the exact SHA
and `staging-web-result`, then follow the [two-verdict release rule](agents/integration-rules.md#independent-staging-web-checks-owner-decision-2027-01-01).

A documentation-only pull request runs only the `policies` part of `static`, plus the stages of the two documents named
above when it changes them. In every row the aggregate verdict runs last of
the stage jobs and fails when a selected stage is missing, skipped or red. Skipping the two contract jobs is
allowed only in the rows marked skipped. `main-alert` runs after `ci-result` and never feeds it.

#### The release-tag rule and the run it reads

Follow [Release numbers](agents/integration-rules.md#release-numbers), which also says how to get a complete run
of the release commit when a newer merge cancelled its push run. Inspect the newest push or manual run on `main`
for the exact SHA, including queued and running attempts. Check all expected jobs against the
full matrix for that checkout. A rerun can include earlier jobs with new IDs and a new attempt
number. Compare job start times with the attempt start as well.

Before tagging, use a clean checkout of the exact target, fetch `origin/main` with every release tag and
supply a read-only Actions credential through the operator environment. Run
`GITHUB_REPOSITORY=tariiq222/liwan deploy/ci/publish.sh verify-ci "$(git rev-parse HEAD)"`
with `GITHUB_TOKEN` already set. This command only checks evidence. A nonzero
exit blocks the tag. A successful exit still requires owner authorization.
The publisher independently checks the same evidence on the tag.

### Measure CI and publication time

Run from a checkout with Git history and an authenticated GitHub CLI. This reads
Actions metadata only. Store the report outside tracked files.

```sh
(
  set -e
  evidence=.scratch/liwan-prepared-release/evidence
  mkdir -p "$evidence"
  sample=$(mktemp -d "$evidence/sample.XXXXXXXX")
  python3 -B tools/release_timings.py --main-runs 20 --publish-attempts 10 > "$sample/timings.tmp"
  mv "$sample/timings.tmp" "$sample/timings.json"
  echo "$sample/timings.json"
)
```

Compare attempts by commit, event, run ID and attempt number. Separate queue
time from elapsed execution and cumulative runner time. Parallel jobs overlap.
A selective rerun can include earlier jobs under new IDs, so compare its own
work separately from a full run. Without a distinct request timestamp, a
rerun contributes no queue or request-to-verdict observation. Percentiles use
the nearest rank and exclude unknown values. Check sample sizes before comparing
outcomes or image platforms. Cache temperature requires separate evidence.

A successful staging notification measures delivery of the request only.
Use the operator timestamps for server startup, write and frontend downtime,
worker recovery and acceptance. Missing observations stay unknown. This report
never determines release eligibility or triggers a deployment.

### Documentation-only static checks

A pull request that only adds or edits ordinary Markdown under `docs/` or the root
instruction documents (`AGENTS.md`, `CLAUDE.md`, `DESIGN.md`, `README.md`, `REVIEW.md`) uses the
light static profile if the changed files are valid UTF-8 and at most 1 MiB each.
It checks new relative links in changed Markdown, the owning instruction
documents' references, Git and
architecture rules, tracked secrets and retired terms, without installing npm
dependencies or Chromium; only the `policies` part of `static` runs them. Deletions, renamed paths, binary files, changes in
`docs/api/` or `docs/design-system/`, and any mixed or unknown diff use the full
static profile. The job and required `ci-result` are the same. Pushes to `main`,
manual runs and merge groups always use the full static profile.

### CI job pass cache

In a pull request or merge-queue entry, an individual job that already passed on exactly the same inputs
is omitted from the next run. `static` always runs with six parallel parts
(`deploy/ci/static.sh policies|deploy|deploy-restore|deploy-restore-upgrade|deploy-slow|tests`; without an argument the script runs them all in order).
Every other stage job ends with `.github/actions/stage-pass`, which saves a key from
`python3 -B tools/ci_stage_cache.py key`: a hash of the tracked files the stage reads (the `RULES` of
`tools/ci_scope.py`) and its matrix entry. The `scope` job trusts keys from the same ref only.
It logs the reused jobs and sends GitHub the remaining matrix entries. A shard retains its original
number and total: if only shard 4 of 12 is still required, it runs as `4/12`. A shared input change invalidates
the keys of every job that reads it. When every job of a stage is reused, the stage is omitted.
A failed cache lookup reuses nothing. Pushes to `main` and manual runs execute every selected job.

### Red `main` alert

On a push to `main`, the `main-alert` job (`deploy/ci/main-alert.sh ci`) reads `ci-result`. A red
result opens one issue titled `CI is red on main` (label `ci-red`) or, when one is open, comments the run URL and the
failed jobs; a green result comments the green run URL on the open issue and closes it. `ci-result` does not depend on
it, and a failing issue call fails the job so a broken alert is seen. A superseded run raises no alert, so while
merges land faster than a full run the alert waits for the first complete run of a head commit.

The daily `image-scan` workflow raises the same kind of alert on `main` through its `scan-alert` job
(`deploy/ci/main-alert.sh image-scan`): one issue titled `Image scan is red on main` (label `image-scan-red`) with the
run URL and the vulnerability lines, or a note to read the run log when none was recorded (build or scanner failure).
A later green run closes it. It has no head-of-main check; the workflow runs one at a time per ref and scans the branch tip, also on a re-run.

### After the merge

Removing the merged task's worktree, branch and scratch database is `python3 -B tools/wt.py gc --apply`
(see "Fast local loop"), under the standing authorization in `docs/agents/integration-rules.md`.

### Stage notes

The `odoo` stage covers the release modules and is a matrix of twelve shards (a job still named `odoo` to
`ci-result`, so it stays one of the thirteen stages). Besides the release modules it tests `TESTED_DEPENDENCIES` in
`tools/odoo_shards.py` (the vendored `base_tier_validation`, whose security tests are ours), which the release installs as
a dependency. The lightest shard of the plan (shard 1 of a single-shard run; `tools/odoo_shards.py extras-shard N [--modules a,b]`) also tests `liwan_registry_probe` on a database of its own (it adds a capability and a feature to the
registries, so it never shares the release database or the release list) and the vendor addon `liwan_platform_center` (`vendor/odoo-addons/`, never in the release) the same way. Shard 1 (or a single-shard run) also runs `tools/test_odoo_override_signatures.py` against the pinned Odoo checkout (it skips in `static`, which has none) and `tools/test_odoo_shards.py` to verify the file-tag selector against Odoo's real `TagsSelector`: the signature test fails when the stock signature or body behind one of our private-method overrides of a stock model differs from `tools/odoo_override_signatures.json`, and the record is refreshed, reviewed in the diff, with `python3 -B tools/odoo_override_signatures.py --write`. Every shard installs the whole release module list on
its own Postgres service, runs only its share of the tests (`--test-tags`) so cross-module behaviour is exercised in
each, and prints Odoo's per-module test statistics (`odoo.tests.stats` lines) to the job log after each test run.
`tools/odoo_shards.py` weights modules and test files by their static `test_` method counts (each subclass's own
`test_` methods, plus methods inherited from resolved same-addon base classes only when the class sets, or inherits
from them, `allow_inherited_tests_method = True`, plus the suites of other modules that a file of `RERUN_SUITES` generates
again at import) times `COST_FACTOR` (measured seconds per static test
relative to the median module, from the `odoo.tests.stats` of seven full CI runs, fitted 2026-12-25 for modules with at least
20 static tests that differ from 1 by more than 1.4x; the comment in `tools/odoo_shards.py` records the runs and method; refit
the factors when the shard times drift apart, over several runs, because nearly the same tests took from 238 to 341 minutes in total
depending on the runners), planning each unit as
either a whole module or a test file (`<module>/tests/test_*.py`) of a split module. Any module heavier than the mean
shard weight (total weight divided by the shard count) with at least two test files is cut automatically into the
fewest balanced groups of whole test files that fit that mean (today `liwan_finance` and `liwan_inventory_sales`, whose
three delivery modes have a test file each; a single-shard run splits nothing), and those groups and remaining whole modules are assigned
greedily, heaviest first, to the lightest shard; `python3 -B tools/odoo_shards.py plan` shows the split and its
weights. A split module must collect its tests through `import_all_tests(__name__)` in `tests/__init__.py` with no
tests outside `tests/test_*.py`, or `tools/odoo_shards.py` refuses with an error naming the module. Run one shard
with `deploy/ci/odoo.sh --shard k/N`, all N shards in parallel locally with `python3 -B tools/odoo_shards.py run [N]`
(same environment as `deploy/ci/odoo.sh`; N is 6 by default, shard k uses `ODOO_PORT + k - 1` and its own scratch database), and the
unsharded full run with plain `deploy/ci/odoo.sh`. A template database does not help the shards: Odoo
runs the module tests during `-i`, so each shard has to install anyway. That install takes two to three minutes and the job
setup one more, which every shard repeats; shard 1 adds about half a minute and the extra runs about two and a half. The
shard count is `SHARD_COUNT` in `tools/odoo_shards.py`; a changed count changes the matrix and the
`--shard k/N` argument together.

`odoo-app-standalone` and `odoo-bridge` prove that each application works alone and each bridge works with
its two sides (owner decision 2026-10-20: a customer subscribing to one application is not affected by
another; a side is a ranked LiwanOS module or, for a bridge such as `liwan_api_account`, the one stock
module its `auto_install` names, owner decision D19 of 2026-11-13). Both are matrices built by
`tools/app_isolation.py` from the ranks in `tools/arch_layers.json`: the foundation, every rank-4
application and every rank-5 bridge, so a newly registered application or bridge joins them without a
workflow edit. `matrix` packs them into `GROUP_COUNT` jobs per stage (5 for applications, 3 for bridges,
split by test weight like the `odoo` shards); `deploy/ci/lib/isolation-group.sh` runs each module of its
job in turn and fails at the end naming every module that did not pass. An application heavier than the mean job (today
`liwan_finance`, in two parts) runs as parts `<module>:k/N` in different jobs: each installs the application alone, runs its share
of the test files and makes the same isolation check and route probe. The parts together run every file once, a new file
included. Each run installs only its part on
a disposable PostgreSQL database:

- `deploy/ci/odoo-app-standalone.sh liwan_api` installs the foundation alone (ranks 0-2, no shared service,
  application or bridge), runs the tests of every foundation module, and with the route probe also creates,
  disables and reactivates an account through `/api/v1/admin/users` with no HR employee in the payload (the
  account contract approved on 2026-10-20; it fails until the foundation stops requiring `employee_id`).
- `deploy/ci/odoo-app-standalone.sh <app>` installs the application alone (Odoo brings its declared
  foundation, shared-service and engine dependencies), runs its own tests, fails when another application
  or any bridge was installed (`tools/app_isolation.py check`), then runs the route probe with the
  application's features on.
- `deploy/ci/odoo-bridge.sh <bridge>` installs the bridge's two sides, requires the bridge to auto-install
  and its tests to pass, checks nothing else came along, runs the route probe with every feature on, and
  then once per LiwanOS side with the other LiwanOS side's features switched off (no retained read). A side
  with a rank in `tools/arch_layers.json` is LiwanOS; the other side of a bridge such as `liwan_api_account`
  is a stock Odoo module that the bridge's `auto_install` names, and it takes no switched-off probe of its own.

The route probe (`deploy/ci/odoo_route_probe.py`, run inside `odoo-bin shell`) calls every parameterless
`GET /api/v1` route of the probed modules through the real HTTP dispatch as a user holding every
assignable role. The entitlement features are switched on, and so are the tenant's own section switches of the
working company (`SECTION_SETTINGS` in the probe: the finance sections), so a route behind a section answers instead of
refusing with 403 `module_disabled`. An answering module's routes must return 2xx (400 or 422 when a route needs a query input
the probe does not invent) and it must serve at least one such route; the routes of a switched-off side must
refuse with 403 `feature_not_included`, and a module asked to answer needs at least one 2xx; a bridge's routes with one side off, and a shared service's routes
(gated by the keys applications register, so closed with the application side) may refuse but never fail
with a 5xx. A route with `auth='integration_key'` is for a key and never for a session: it must answer the probe user
404 in every case and does not count as an answer. It checks the route surface, not bridge-specific fields inside a side's
responses: those stay with the bridge's own tests. Run one locally with the environment of `deploy/ci/odoo.sh` plus `ISOLATION_PORT`, for example
`deploy/ci/odoo-app-standalone.sh liwan_hr` or `deploy/ci/odoo-bridge.sh liwan_tasks_pmo`. The
control-plane PostgreSQL suites run serially because they share their isolated scratch databases. The stage also runs
a Mailpit service (`LIWAN_MAILPIT_SMTP_PORT`, `LIWAN_MAILPIT_API_PORT`; locally
`docker run --rm -p 1025:1025 -p 8025:8025 axllent/mailpit:v1.27.10`) and fails when it is missing. Each vitest group writes a
JSON report and `deploy/control-plane/vitest_skip_gate.py` fails the stage on any skipped, pending or todo test. The plans acceptance suite needs a scratch Odoo tenant
and is out of the default run (`tools/ci_not_run.json`): `npm -w apps/control-plane run test:plans-acceptance`.
`vendor-admin` has its own prepare, types, tests and build checks, then runs its Playwright specs against that build and
the mock control service. The `image` stage builds every production image
(Odoo, web, vendor-admin, ai-service, proxy and guard) under owned `liwan-<name>:ci-<run id>` tags. It
installs the release in the Odoo image and checks it is hardened, starts web, vendor-admin, ai-service
and guard without external services (web answers `/login`, vendor-admin serves a built static asset because its pages need the control plane, ai-service `/healthz`, guard
denies an unknown host with 403 and passes its healthcheck) and asserts none runs as root, validates both
Caddyfiles with the proxy image and checks its rate-limit module (the official Caddy base keeps root), and
writes each image's tag, content digest and registry digest to the job summary (the CI images are built, never pushed, so the
registry digest reads `not published`). After the smoke checks it scans all nine
images with Trivy 0.75.0 (the official `aquasec/trivy` container, pinned by tag and digest, reading a `docker save`
tarball) for vulnerabilities that have a fix available: any CRITICAL finding fails the stage. HIGH findings also fail
it with `LIWAN_IMAGE_BLOCK_HIGH=1`, which the `publish` workflow (so nothing is pushed) and the daily `image-scan`
workflow set; without it, as in the `ci` image job, they are listed in the job log and counted in the summary without
failing. A scanner error (for example the vulnerability database download) fails the stage with a message instead of
passing. All images are scanned before the stage fails. The scan covers OS and language packages known to the Trivy
database at run time, not the application code, and it does not allowlist anything. The daily `image-scan` workflow
runs the same stage on `main`, so an advisory published against an unchanged base image fails there before a release
(see "Red `main` alert"). The stage also
writes a CycloneDX SBOM (packages and licenses, from the pinned Trivy) for each image into `LIWAN_SBOM_DIR`; both the `ci` image
job and the `image-scan` workflow upload them as the `image-sbom` artifact (30 days), and a generator error fails the stage.
This stage publishes nothing. The `publish` workflow (`.github/workflows/publish.yml`, `deploy/ci/publish.sh`) runs on `release/**` tags only, never on pull requests or pushes to `main`. It builds and gates the images for linux/amd64 and linux/arm64 in two parallel native jobs; each pushes its image tags (`<commit>`, `<commit>-arm64`) after its scan passes, and only after both the per-commit release document is pushed to private GHCR; `deploy/image_pins.py` fails on a broken pin
or a mistyped image name (owned images have the `released` status and no digest in the repository). A change under
`apps/web`, `apps/vendor-admin`, `apps/ai-service`, `packages/ui`, `packages/commercial-ui` or
`packages/commercial-contracts` selects the `image` stage on the push to `main` because those images build from them. Mock browser tests and RTL stories cover their listed flows, not every possible
real integration. No paid model calls are required.

The `upgrade` stage reports an explicit absence of a compatible release baseline when none exists. That
outcome is not evidence of an upgrade having been exercised. Migration rules are in
[`migrations.md`](migrations.md), and the pinned Odoo source commit is
[`deploy/odoo/ODOO_COMMIT`](../deploy/odoo/ODOO_COMMIT).

## Measured timings (dated 2026-10-13, 14-core Mac, warm caches, single runs)

These numbers are a dated snapshot; the module, test and story counts have grown since. Re-measure before quoting them.

| Step | Time |
| --- | --- |
| `npm test` chain plus web type check, step by step | about 50 s |
| `npm run check:fast` when only `tools/` changed | about 18 s |
| `npm ci --ignore-scripts --prefer-offline` | 4.7 s |
| `createdb -T` clone of the installed template | about 1.2 s |
| `npm run test:odoo -- --addons liwan_hr`, warm / cold template | 30 s / 43 s |
| CI `e2e-mock` locally on a busy machine (production build, then the spec files in 14 min, then the long-list tests in 25 s) | about 16 min |
| `npm run test:rtl` (Storybook build 7.6 s, every story x 2 viewports, 4 workers, unsharded) | about 2.4 min |
| Semgrep gate on a few changed files | about 7 s |

Not measured: the agentic e2e runner (needs model credentials) and the Odoo-backed e2e stack.

## 1. Odoo tests

Extend `LiwanApiCase` (or `LiwanPmoCase`) from `liwan_api/tests/common.py`. Every `test_*.py`
is collected by its addon `tests/__init__.py` (`import_all_tests(__name__)` from `liwan_core.testing`). Never run them against the dev `liwan_dev` database.

`tools/odoo_test.py` clones a template with every release module installed and runs `-u` of the
selected addons, so an `at_install` test of a low-rank addon sees a PARTIAL registry (later modules
such as `calendar` or `liwan_tasks_pmo` are not loaded yet) over a COMPLETE schema. Any test that
creates users or tasks, or touches rules or fields owned by later modules, must be tagged
`@tagged('post_install', '-at_install')` (examples: `liwan_core` `tests/test_access_models.py`,
`liwan_pmo` `tests/test_transition.py`).

## 2. Unit tests

`npm test` runs the policy checks, the contracts tests (including the database-free
`packages/commercial-contracts` tests, which compile the real `deploy/catalog` solution) and the web unit tests. Keep pure
logic in composables so it can be tested here without a browser.

### Contract fixtures (serializer to zod parity)

`packages/contracts/fixtures/manifest.json` lists routes (name, addon, route, status, zod schema
export). `LiwanApiCase.api()` records the real JSON response of each listed route while the Odoo
tests run, only when `LIWAN_CONTRACT_FIXTURES=<dir>` is set (the richest response wins, ids are
renumbered, timestamps pinned). The committed files in `packages/contracts/fixtures/<app>/` are
parsed with their strict schema by `src/fixtures.test.ts`, which runs in `npm test`.

- Add a route: add one manifest entry, then refresh.
- Refresh: `python3 -B tools/contract_fixtures.py` (runs the Odoo tests of the manifest addons on a
  scratch database, slow). Drift check: `python3 -B tools/contract_fixtures.py --check`. Neither is part
  of `npm test`.
- CI runs the drift check on a push to `main` and a manual dispatch with `full: true`, as
  two jobs. `contract-fixtures-record` is a matrix of four shards: each installs every release module, runs the tests
  of its share of the manifest addons (`deploy/ci/contract-fixtures.sh --shard k/4`, printing Odoo's
  `odoo.tests.stats` lines to the job log) with `LIWAN_CONTRACT_FIXTURES` set, marks the finished shard and uploads
  the recording. `contract-fixtures` downloads the four recordings and runs `tools/contract_fixtures.py --compare DIR [DIR ...]`,
  which merges them and judges the structure (key paths, JSON types, nullness) against the committed files. The compare
  fails closed: it needs exactly the N directories whose `shard.txt` markers name finished shards 1..N.
- `tools/contract_fixtures.py` owns the split: `--tags --shard k/N` prints the Odoo test tags of a shard using the same
  `odoo_shards.planning_units` split (so a heavy manifest addon such as `liwan_finance` is divided by test file here
  too), and `--mark k/N DIR` writes the marker. Sharding changes no result because the recorder keeps the largest
  response per route under a total order, `fixture_rank` in `odoo-addons/liwan_api/tests/common.py` (size, then the
  serialised text), the single source that the merge reuses; the maxima of the shards merged equal the single-run
  maximum. The recording must still stay apart from other addons' tests: mixing them changes the largest response
  (measured 2026-11-11: a mixed run of eight addons differed on eight routes), which is why the `odoo` shards do not
  check it. If comparison fails, investigate the recorded response, serializer and Zod schema.
  Correct unintended drift at its source. For an approved API change, update the schema in
  `packages/contracts/src`, refresh the fixtures locally, inspect the diff and run
  `npm -w packages/contracts run test`. Never regenerate fixtures automatically to clear a failure.

## 3. Playwright mock specs

Specs live in `apps/web/e2e` and talk to `apps/web/e2e/internal-ui-audit-mock.mjs`. They are
deterministic and free, and CI runs the list in `ci-mock-specs.txt`. Use them for page
states, navigation and regressions that need no judgement.

Every Playwright config sets `forbidOnly: !!process.env.CI` (GitHub Actions exports `CI`), so a committed `test.only` fails the
stage instead of silently running one test; vitest already refuses `.only` under CI by default.

How the stage runs (`deploy/ci/e2e-mock.sh`):

- One production build and one worker per job, the mock on `MOCK_PORT`. `e2e-mock` is a matrix of three jobs
  (`deploy/ci/e2e-mock.sh --shard k/N`, Playwright `--shard=k/N` over `ci-mock-specs.txt`); the long-list run below
  happens in the last shard only, and without `--shard` the script runs everything, as locally. The context menu starts folded, so a spec that reads the
  sidebar sets the `liwan-context-sidebar=open` cookie itself.
- The customer commercial flag is on for this server (`NUXT_CUSTOMER_COMMERCIAL_ENABLED` and its public twin), with the
  mock acting as the stub control plane for `/subscription` and `/invite/accept`.
- `ci-mock-long-list-specs.txt` runs on a second mock padded to 60 tasks (`MOCK_TASK_COUNT=60`, port `MOCK_PORT + 10`) and a
  second server from the same build (`WEB_PORT + 10`): the scroll-restoration and navigation specs need a list taller than a
  viewport, and every other spec keeps the four-task fixture its counts assume.
- A spec belongs in `ci-mock-specs.txt` only if it passes in that run. The gate is never edited to hide a failure.
- Tenant isolation on the built server runs in the first shard (at the end of an unsharded run), through
  `deploy/ci/lib/tenancy-isolation.sh`: it stops the servers, builds a second, shared-mode copy
  (`LIWAN_TENANCY_MODE=shared`, about two minutes on the runner) and runs `node --test` over three files:
  `tools/shared_isolation_acceptance/isolation-matrix.test.mjs` (ten tenants through the real guard, 90 directional
  pairs per surface), `tools/shared_isolation_acceptance/operational-ssr.test.mjs` (SSR payloads, browser hydration,
  entitlement revocation) and `tools/shared_isolation_acceptance/build-mode.test.mjs` (both builds refuse a
  mismatched, invalid or mutated tenancy mode). The upstream is synthetic, so real-Odoo isolation is not proven there.
  It stays out of the last shard, which already carries the long-list run.

A spec that signs in to Odoo and writes real data needs a scratch stack. Such a journey
either runs in the `e2e-odoo` stage below or is covered by an addon test plus a mock spec, in which case it is deleted.
The `E2E_REAL_ODOO` specs that have not yet passed on a scratch Odoo are named, with the reason, in
`deploy/ci/e2e-odoo.sh` and in the latest record under `docs/verification/`; they are in no CI list until one scratch run proves them.

### Real-Odoo specs (`e2e-odoo` stage)

`deploy/ci/e2e-odoo.sh` installs every release module on the scratch database `liwan_scratch_e2e`, seeds it through Odoo
(`tools/e2e_seed.py`, then `apps/web/e2e/fixtures/real-odoo-acceptance.py`, which writes the fixture ids to
`.superpowers/real-odoo/fixtures.json`), starts Odoo and a production Nuxt build on port 44300 and runs the specs named in
`REAL_ODOO_SPECS` (fourteen files, one per guarded `E2E_REAL_ODOO` spec) with `E2E_REAL_ODOO=1`. Every one of those files
signs in through `apps/web/e2e/support/realOdooSession.ts`, which finishes the mandatory two-step sign-in with the remembered
device the fixture seeds per account; no spec posts a single-step form and none carries its own credential fallback. Any
explicit exclusion belongs in `EXCLUDED_REAL_ODOO_SPECS` with its reason.
No model call or API key is involved, unlike `npm run e2e:odoo` (the agentic runner of "Isolated agentic e2e"), which stays the local exploration path. The stage
runs on pull requests according to the scope above, on pushes to `main` and in a full dispatch. A project starts with no optional tool enabled and finance stays off until a company enables it, so the finance journeys
create their project with `tool_preferences` and assert the tool answered as enabled — the same opt-in a customer performs.

### LiwanOS AI spec

`e2e/ai-mocked.spec.ts` is in `ci-mock-specs.txt`. Besides the audit mock it needs `e2e/ai-service-mock.mjs`, a
scripted stand-in for the AI service (no model; port `AI_MOCK_PORT`, 4499 in CI) that Nuxt reaches through
`NUXT_AI_SERVICE_URL`. Export that variable when starting the server (`nuxt dev` or `node .output/server/index.mjs`): it also switches on
`/ai` and is read at runtime, so the build needs none (CI builds without it on purpose). A built server also needs
`NUXT_AI_TOKEN_KEY` (any random value), or every conversation request answers 503. The audit mock serves `GET /api/v1/ai/tools` (the catalog: the draft tool is omitted for a
`mock_caps=reader` user) and records `POST /api/v1/ai/audit` rows, which the spec reads from
`GET /__mock/ai-audit`. The unavailable state is checked by answering 503 `ai_unavailable` from the browser
side (`page.route`), not by stopping the service. The 375px case checks the conversations disclosure below 768px
(toggle, new conversation, reopening, touch targets, no sideways scroll). Set `AI_SHOTS_DIR` to also save Arabic and English
desktop and mobile screenshots of `/ai` and the open disclosure at 375px.

### Running the my-tasks specs

The detail spec and the `tasmim6-my-tasks-*` specs run in the `e2e-mock` stage on the shared audit mock, whose
module-preview profile includes task capabilities. The standalone list and new specs still use `e2e/my-tasks-mock.mjs`,
behind the flag `E2E_MY_TASKS=1`; they fail there today and are registered as stale in `tools/ci_not_run.json`. Both paths supply
first-paint reads on the server, while `page.route` handles browser requests. The
wrapper listens on `MOCK_PORT`, starts the audit mock on `MOCK_PORT + 1000` (the upstream), adds the tasks
capabilities to `GET /api/v1/me`, and answers the first-paint reads of `/my-tasks/<id>` (the task, its
comments and attachments, and `convert-targets`) from `e2e/my-tasks-fixtures.mjs`, because the server
renders them where `page.route` cannot reach. Everything else is forwarded untouched, and each spec mocks
its later browser calls to `/api/v1/my-tasks` itself. Use free ports (never 3000, 8069 or the `liwan_dev`
database), point Nuxt at the wrapper port, and open Nuxt on `localhost`, not `127.0.0.1`:

```sh
MOCK_PORT=4501 node apps/web/e2e/my-tasks-mock.mjs   # wrapper 4501, upstream 5501
cd apps/web
NUXT_ODOO_URL=http://127.0.0.1:4501 NUXT_ODOO_DB=liwan_ui_mock_only \
  NUXT_PUBLIC_WS_URL=ws://127.0.0.1:4501/websocket npx nuxt dev --port 4401 --host 127.0.0.1
E2E_MY_TASKS=1 E2E_BASE_URL=http://localhost:4401 npx playwright test e2e/my-tasks-*.spec.ts
```

Warm `nuxt dev` (open `/login` once) before the first run: a cold compile can time out the login.
The specs use 60s test and 15s expect timeouts for a loaded machine.

The CI personal-task journey and account-invitation specs use `e2e/ssr-fixture.ts` to install
session-scoped first-paint data in the ordinary audit mock. Specs that install these fixtures import
its extended `test`, whose automatic fixture deletes each session's data after the test, including
when several spec files reuse one worker. Browser mutations synchronize confirmed successful writes
with the server snapshot, so a hard refresh sees the same record. The shared mock and dedicated
wrapper reuse `myTaskFixtureRead` from `e2e/my-tasks-fixtures.mjs`; their list fixtures retain their
respective contexts, and unknown record IDs return 404.

## 4. Agentic e2e

The runner is `e2e` (config: `e2e.config.ts`, models: `e2e/models.ts`, tests:
`e2e/tests/*.e2e.ts`).

The register of end-user scenarios, with the personas and the status of each scenario
(planned, manual, automated, failing, gap), is [e2e/scenarios](../e2e/scenarios/README.md).
A test that covers a scenario cites its ID in the title and updates its row in the same change.
`python3 -B tools/e2e_scenario_coverage.py` lists every page, Odoo route and capability that has no
scenario yet (`--check` exits 1 on a gap).

- `npm run e2e` runs all tests, `npm run e2e:smoke` runs the smoke test, and
  `npm run e2e -- e2e/tests/<file>.e2e.ts` runs one file. All args are forwarded to
  `e2e run`.
- The wrapper `tools/e2e_isolated.mjs` starts the mock API and a private Nuxt dev server,
  points the runner at them, and stops both afterwards (also on Ctrl-C). Logs go to
  `.e2e/logs/` (`mock.log`, `nuxt.log`); the report is `.e2e/report.json`.
- Default ports are 43388 (mock) and 43300 (Nuxt). Override with `E2E_MOCK_PORT` and
  `E2E_NUXT_PORT`. If a default port is busy a random one is used. The replay cache is
  keyed by the app origin, so a random port means a cache miss and live model calls.
- Model calls: the first run of an `agent.act` calls the configured model. Later runs
  replay the cached actions in a few seconds. `.e2e/cache/` is output; deleting it only
  slows the next run.
- `npm run e2e:explore -- 'goal' --max-steps 4` (mock) and `npm run e2e:odoo:explore -- ...` (scratch Odoo) run `e2e explore` through the same isolated wrapper (`E2E_COMMAND=explore`; args are forwarded to `e2e explore`).
- `npx e2e explore` hunts for bugs toward a goal without a test file.
  `npx e2e mcp` lets a coding agent drive and inspect the live app, then write a test
  from what it saw. Point both at the isolated stack (start it with the commands in
  `tools/e2e_isolated.mjs`, or set `E2E_BASE_URL` to its origin).
- `npm run e2e:odoo` (same wrapper with `E2E_STACK=odoo`) runs against a real scratch Odoo
  instead of the mock, for journeys that write data (`e2e/tests/pmo-journey.e2e.ts`, tag
  `journey`; it skips itself on the mock stack). The database is the fixed
  `liwan_scratch_e2e` (the wrapper refuses any other name and never uses `liwan_dev`), served
  from `/Users/tariq/code/odoo` (override `E2E_ODOO_ROOT`) with a generated config, data
  and logs under `.e2e/odoo/` and a `saas` classification fixture like CI. PostgreSQL comes
  from `PGHOST`/`PGPORT`/`PGUSER` (defaults `127.0.0.1`, `5432`, `tariq`); passwords only
  through `PGPASSWORD`.
  - First run creates the database: installs every release module, then
    `tools/e2e_seed.py` (through `odoo-bin shell`) opens the full entitlement policy
    (`pmo.enabled` and the other keys), creates the test accounts `e2e_admin` and
    `e2e_employee`, and builds the demo company with its role personas (`e2e_ceo`,
    `e2e_hr_manager`, `e2e_staff1`, ...; credentials declared in `e2e.config.ts`, override
    with `E2E_USER_<NAME>_PASSWORD`). Expect about 40 s on a warm machine, more on a cold one; a
    failed create drops the half-built database. Later runs reuse it (about 25 s of
    startup).
  - `E2E_ODOO_RESET=1` drops and recreates it; `E2E_ODOO_UPDATE=1` runs `-u` and re-seeds. `E2E_ODOO_SEED=1` only re-runs the seed on the existing database (the seed is idempotent).
    Tests must use unique names (timestamps), because the database persists between runs.
  - Ports: Odoo 43369 (`E2E_ODOO_PORT`), Nuxt 43300 (`E2E_NUXT_PORT`); 3000 and 8069 are
    refused. Odoo logs: `.e2e/odoo/logs/odoo.log` (server), `prepare.log` (create/seed).
- The default agent's judge is Jev (TypeSafe System One, `e2e/jev-judge.ts`): it gives the `assert` and `waitFor`
  verdicts from the text observation; `extract` and screenshot-only judgments fall back to `google/gemini-3.7-flash`.
  The key comes from `JEV_API_KEY` or `~/.config/jev-review/api-key`; the instruction and the accessibility tree of the
  page go to `api.typesafe.ai`, so test data only.
- The `ultrafast` agent (`e2e/jev-ultrafast.ts`) is an alternative brain for `agent.act` steps, a port of the
  [jev-ultrafast](https://github.com/browser-use/jev-ultrafast) policy. One request per turn lets Jev pick an operation
  (`CLICK`, `TYPE_TEXT`, `SELECT`, scroll, `WAIT`, `DONE`, `BLOCKED`) and an indexed element. Run it with
  `npm run e2e -- --agent ultrafast` (`--agent` is forwarded to `e2e run`). The TypeSafe key (`JEV_API_KEY` or
  `~/.config/jev-review/api-key`) is the only key it needs; it calls no other model. It never replays or records the
  cache and stops after three actions that change nothing.
  - Limitation: Jev cannot generate text, so `TYPE_TEXT` selects instead of generating. Code finds candidates in the
    step instruction (quoted text, then every run of up to four words), Jev selects one in the same request, and the
    code types it verbatim, or blocks with `AUTOMATION_UNSUPPORTED` when none fits. A value must appear literally in
    the instruction; generated or reformatted values are not possible.
  - A custom executor also receives `agent.assert`, which it blocks as `AUTOMATION_UNSUPPORTED`, so run tests that use
    `assert` with the default agent; `waitFor` and `extract` keep using the Jev judge.
  - The instruction and the accessibility text of the page go to `api.typesafe.ai`, so test data only.
- `npm run e2e:dev` runs the runner directly against an already-running dev server. Use
  it only deliberately and never for state-changing tests.

## Rules

- Never run tests against `:3000`, `:8069` or the `liwan_dev` database. The wrapper refuses
  an `E2E_BASE_URL` on those ports.
- Test data only. Agent steps send screenshots to the configured model provider, so the
  page must never show real customer data.
- One goal per `agent.act`, and pin the outcome with `expect`. Prefer exact steps
  (`screen`, `app`, `expect`) and use the agent only for what is hard to script.
- Every user journey of an application gets one e2e test once it has real flows.
- The mock API only knows today's applications. A new application's journey test needs
  either mock routes for that application or a scratch Odoo stack.
- CI does not run agentic e2e today because it needs model credentials. Tests that use
  only exact steps may join CI later (the cache runs `read-only` in CI).

## 5. Vendor admin app

`apps/vendor-admin` has its own checks. `npm test` runs its unit tests (CI step `vendor-admin` too); the type check, build and Playwright specs below are separate commands. Run `npx nuxt prepare` in
`apps/vendor-admin` first (the `postinstall` does it after a normal install).

| Command | Proves |
| --- | --- |
| `npm -w apps/vendor-admin run lint` | Type check (`vue-tsc --build --noEmit`); CI step `vendor-admin`. |
| `npm -w apps/vendor-admin run test` | Unit tests (vitest); CI step `vendor-admin`. |
| `npm -w apps/vendor-admin run e2e` | Playwright against the mock control service in `apps/vendor-admin/e2e`, on a production build (`apps/vendor-admin/e2e/live-control.spec.ts` excluded); CI step `vendor-admin`. |
| `PATH=/opt/homebrew/bin:$PATH node tools/vendor_admin_local_check.mjs` | Live proof: sign-in, enrollment and team management against the real control plane with real WebAuthn verification. Needs local Postgres; scratch database `liwan_control_scratch_p3live`. Details in `apps/vendor-admin/README.md`. Not a CI step. |

Local evidence only; it does not establish deployment readiness.

## Continuous release verification

The thirteen-stage pipeline remains unchanged in scope; the `ci` workflow selects from it as described under "Change-scoped stages". The static stage
runs the release command's unit discovery (`deploy/release`, in its `deploy` part) and the shared/dedicated guard regressions
(`deploy/shared/*.test.mjs`, in its `policies` part after dependency installation, which include
`deploy/shared/dedicated_guard.test.mjs` and `deploy/shared/release-assets.test.mjs`). Root deployment
tests run separately with `PYTHONPATH=deploy` for their existing top-level helper imports. No default unit test may connect to PostgreSQL or start
Docker/Odoo. Focused checks from the selected worktree:

```sh
python3 -B -m unittest discover -s deploy/release -t . -p 'test_*.py'
node --test deploy/shared/*.test.mjs
```

The earlier Python release engine (the folder deploy/releases/, plural) and its live acceptance lab
(tools/continuous_updates_acceptance/) were removed on 2026-11-24. They are not the release
command: `deploy/release/release.py` (`deploy/release/README.md`) is what runs on staging and
production, and the discovery above is its test suite.
The guard's release-routing side (`createReleaseLease` in `deploy/shared/guard.mjs`) stays until
its fate is decided (deploy-unification part 9).

The release fence (the maintenance 503 at the edge, the old proxy stopped before any candidate
service, the worker permit) is covered in three places, none of which needs a Linux host with
systemd:

- `deploy/release/test_*.py` (the `deploy` part of `static`) drives the release command through a fake
  docker, git, psql, systemctl, busctl and curl runner: the marker before the stop, the proxy stop
  before any candidate service, the `opening` probe, the worker drain, the permit, a reboot inside
  the run and a failed disk sync.
- `deploy/test_commercial_edge.py` (`CaddyMaintenance`, the `deploy-slow` part) runs the real Caddyfile in the
  pinned proxy image against recording upstreams: every site answers 503 with its headers and no
  upstream is reached while the marker exists. It skips when docker is unavailable.
- `apps/control-plane/src/__tests__/release-admission.test.ts` (the `control-plane` stage) covers
  the worker's fail-closed start, the drain after revocation and the 503 of a fenced internal effect.

They prove the code paths, not the fault matrix on a real host or the timings of a release window:
those are row A9.10 of the bring-up guide ([environment-bringup.md](operations/environment-bringup.md))
and are open.

Maintenance model/API checks use test tag `liwan_maintenance`: authorization,
company isolation, operator notices, immutable events, preference/booking CAS,
overlap serialization, scheduling policy and atomic claim duration. Contracts
and web tests cover Arabic/English, draft preservation and IANA/DST windows.
Actual translated-error tests verify PO runtime loading. A local check never
approves hosting, release, external provider quality or universal zero downtime.
