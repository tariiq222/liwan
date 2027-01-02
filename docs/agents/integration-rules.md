# Integration rules: preserve approved work through pull requests

This is the operational source for integration. `AGENTS.md` owns architecture and
product contracts; `REVIEW.md` owns review criteria; `docs/testing.md` owns check
commands. The former direct-push exception is superseded.

## Authorization and deterministic CI

The owner's 2026-10-24 reset keeps normal deterministic CI and removes the
model-driven review, repair, merge and release controllers. The required
status-check policy is **`ci-result` only**, on the current PR head. Review of the
actual diff still follows `REVIEW.md`; any selected available agent or a human
may perform it, without an exclusive model requirement or paid API fallback.

Keep a PR draft while local preparation is incomplete. Marking ready requests
CI and review; it does not by itself authorize a release.
A local commit, the push of the task branch, opening the PR, marking it ready and enabling auto-merge on it are covered by the
standing authorization below; release, deployment and the other excluded operations
need the owner's explicit words for their scope. Prior approved product, access and data decisions remain binding. New
changes require updated evidence and any authorization their scope needs.

The `ci` workflow reports checks; it does not repair code, merge PRs, create tags or deploy. The `publish` workflow runs only on `release/**` tags and calls the staging hook only after published-document admission on release tags as described in the flow below.
Task authorization, remote publication, merge, release, production deployment
and cleanup remain distinct operations. Local consolidation authority does not
authorize production deployment. Missing services, stale checks and failed
checks never justify bypassing branch protection.

### Standing authorization (owner decision 2026-11-11)

The owner authorizes every agent (Claude and Codex), in every session, to do the following
without asking each time, provided the evidence rules of this file hold:

- commit the task's work locally on its task branch (the orchestrator commits);
- push the task branch, open its pull request and mark it ready (owner decision 2026-11-23,
  replacing the requirement of explicit words for these steps), only after the independent reviewer
  returned no unresolved findings, the tester passed on sensitive work, the applicable local checks
  passed. Marking ready does not wait for CI: CI does not run on drafts, so a green current-head `ci-result`
  is a condition for the merge only;
- enable auto-merge on that ready PR (owner decision 2026-12-17, «نعتمد هذي الاليه بشكل تلقائي», replacing the
  requirement of explicit words for merging and auto-merge), under the conditions of
  [Keep the PR loop short](#keep-the-pr-loop-short). Where the client can follow a PR, also turn on its automatic fixing
  of CI failures, conflicts and review comments (a fix it makes follows the same rules: disable auto-merge, review the
  fix, push, then enable it again), and turn off archiving the session on merge, so that step 6 still runs;
- resolve a review thread after verifying the fix in the code;
- after a merge, return the lanes with `python3 -B tools/wt.py done --orchestrator <id>`, or remove a temporary
  lane with `python3 -B tools/wt.py lane remove <name>`, once the content is preserved and no
  process uses the worktree (step 6).

An owner's word to hold a PR or to merge it later wins over this authorization. The owner keywords below are
explicit words for the steps they name. Words given for one branch, one PR or one conversation do not carry to the next.

Also excluded, and needing the owner's explicit words each time: a `release/19.0.X.Y.Z`
tag («انشر على الاستيج»), deploying to production («انشر على الإنتاج»), deploying to any other server by hand, a DNS cutover, force-push or history rewrite, a direct push to `main`,
bypassing branch protection or a failing check, and merging unrelated worktrees.
Changes to external source versions still follow [UPDATE_POLICY.md](../UPDATE_POLICY.md).
Missing, stale or failing checks never widen this authorization.

Fix-alone scope: within its task an agent fixes or deletes errors, stale text and
dead code without asking. A change in behavior the user can see, or reversing a
recorded owner decision, goes to the owner as options with a recommended default.

Owner keywords:

- «كومت ودمج» means: commit the requested work and prepare its integration against
  the latest remote `main`, preserving previously approved behavior and adding the
  requested changes, then follow the six steps. It does not authorize undoing an
  earlier decision, merging unrelated worktrees or deleting recovery material.
- «انشر» means: merge the ready PR after current-head `ci-result` is green, and return the lanes (`wt done --orchestrator <id>`, or `wt lane remove` for a temporary lane). When the PR does not exist yet, it first runs the automatic steps (commit, checks, independent review and its fixes, push, PR, ready, auto-merge). It also covers a PR where auto-merge is off. It never means a direct push to `main`,
  a release tag, or a deployment to staging or production. Nothing follows `main` by itself: a merge
  updates no environment (see [the flow](#from-task-branch-to-each-environment-owner-decision-2026-11-21)).
- «دمج» or «ادمج» means: merge the work the owner is pointing at into `main` through its PR,
  following the six steps.
  When that work has no PR yet, the automatic steps (independent review, push, PR, ready, auto-merge) run first. It never means a direct push to `main`, a release tag, or a deployment to staging or production (a merge updates no environment, as under «انشر»).
- «انشر على الاستيج» means: create and push the tag `release/19.0.X.Y.Z` on a `main` commit that passed the release checks below, so that the staging environment updates through its hook. It
  needs that commit to be on `main` already; with the work still on a branch, «انشر» comes first. It never
  means production.
- «انشر على الإنتاج» means: release to production the tag that staging already served and passed, by starting
  the production job from Openship. If `main` is ahead of the staged tag, the answer says so; it does not
  stage silently. «انشر» alone never reaches staging or production.

### Review-approval constraint on `protect-main` (recorded 2026-10-24)

The active `protect-main` ruleset requires `ci-result` on the current head, blocks
force-pushes and deletions, and requires every review conversation resolved, but
sets `required_approving_review_count` to `0`. The repository has a single human
account, and GitHub does not let an author approve their own pull request, so any
higher count or `require_last_push_approval` would block every merge, including
the owner's own. The owner therefore keeps the count at `0` and accepts that a
PR author can merge their own PR once current-head `ci-result` is green.

This is a recorded gap, not an approval of self-merge quality. Raising the count
becomes possible as soon as a second collaborator exists; until then, the
independent review below is a rule of this file and does not gate the merge
mechanically. Do not describe the repository as review-protected while the
count stays at `0`.

### Independent review before every push (owner decision 2026-11-21)

Every push of a task branch, and so every publication, is preceded by an independent
review of that branch. It applies to ordinary and [sensitive](#sensitive-change-and-batching-single-definitions) changes alike.

- When: after the local commit and the applicable local checks, before the push.
- Who: an independent reviewer as [REVIEW.md](../../REVIEW.md#review-evidence-and-authorization)
  defines it. Each tool picks its reviewer under its own routing; the step and the
  reviewer's independence are mandatory, a model or provider is not.
- What: the whole branch diff against current `origin/main`. The reviewer opens the code
  the diff touches and follows `REVIEW.md`.
- Evidence: the reviewer checks each finding in the code before reporting it, with
  `file:line` and the input or state that breaks it. A guess is not a finding.
- Outcome: confirmed findings are fixed, or explicitly accepted by the owner, before the
  push. After a fix, repeat the affected checks and review the fix and the behavior it
  affects before pushing; name the reviewed head in the PR.

Push, PR and ready follow automatically once this review has no unresolved findings
(see the standing authorization above), and so does auto-merge; a release still needs the owner's explicit words.

## Sensitive change and batching (single definitions)

These two definitions are the only ones; other files link here and do not restate them.

**Sensitive change** (owner list, 2026-11-21): a change to money, authorization (authentication included), schema
or migrations, security, tenant isolation, or the CI rules that decide what must pass, or a change coupled across
layers. A sensitive change gets its own task branch and its own PR, so it does not hold other work back, and its
pre-push review also focuses on those boundaries (see "Keep the PR loop short").

**Batching.** Small tasks that share a scope (one session or one area) are commits on one task branch and go in
one PR: it stays draft until the batch is complete, then goes ready once (one CI run, one review). A change that
needs an owner decision, or a sensitive change, is not part of that batch. The branch
`<prefix>/tools-integrate-<slug>` is only for integrating branches that are already separate, coupled and must
land together: it merges only those agreed branches with merge commits and goes in one PR to `main`.

## Six integration steps

1. **Record the live baseline.** Read the canonical checkout's current policy
   and compare it with the latest committed remote policy. Inspect both
   worktrees' dirty paths and owners. Fetch `origin` without resetting a checkout
   or pruning refs; record local `main`, remote `main`, incoming branch/head,
   PR state and lane holders. Remote `main` is the publication baseline; local
   `main` can be stale. Resolve policy conflicts with the current owner decision.
2. **Prepare one candidate.** Work in a lane taken with `wt take` ([parallel-work.md](../parallel-work.md#lane-pool)). Bring the
   latest remote `main` into the candidate without rebasing another owner's
   branch. Batching and sensitive changes follow the
   [single definitions](#sensitive-change-and-batching-single-definitions): small tasks are commits on one task
   branch and one PR; a sensitive change gets its own PR; `<prefix>/tools-integrate-<slug>` integrates separate
   coupled branches only, with merge
   commits and one PR to `main`. Preserve incoming commits and approved behavior;
   do not replace entire files, use blanket `ours`/`theirs`, reset `main` to an
   incoming tree or treat ancestry as proof behavior survives. Never `git reset --soft origin/main` to update or
   squash a branch: use `git rebase origin/main`, or squash only down to `$(git merge-base origin/main HEAD)`,
   because a soft reset moves HEAD without the tree and stages the inverse of every commit merged since the
   branch started. `tools/git_policy.py` and the `commit-msg` hook refuse such a silent revert of a recent
   `main` commit unless the message acknowledges it with `Revert "..."` or a `Reverts: <sha>` trailer.
   The same check fires when a deliberate cleanup restores a recently added line or file to its exact
   pre-commit state; name the commit it removes with `git revert` or `Reverts: <sha>` there too, as the
   error message explains.
   Generated API files follow the rule in [parallel-work.md](../parallel-work.md#generated-api-files): the branch that changes a route
   regenerates and commits both, and PR CI checks them. Two PRs that both regenerate can merge textually clean and
   leave `main` stale; the next PR then regenerates them (the check names the fix), so nothing stays broken.
3. **Review the complete delta.** Compare the candidate with the recorded
   remote baseline, including deletions, shared UI, navigation, permissions,
   contracts, migrations and regression tests. Review the actual diff following
   `REVIEW.md`; addon/contract changes need Odoo-aware review. Before every push
   this is the [independent review](#independent-review-before-every-push-owner-decision-2026-11-21). Keep compatible
   prior decisions. If the request conflicts with one, preserve it and ask for
   that specific decision; general merge authorization does not reverse it.
4. **Verify the combined result.** Run the Git and architecture policies against
   the recorded baseline and follow the [local verification policy](../testing.md#fast-local-loop)
   for any additional local checks. Record commands, commit, environment, results,
   and coverage left to CI in the PR. Retain baseline regression requirements.
   Disclose any reproduced baseline failure. After local preparation and
   publication, the PR is marked ready automatically (standing authorization) and CI runs on it.
   The merge requires successful current-head `ci-result` and every selected stage; inspect
   skipped stages and scope. An old green head, local checks or a conflict check
   alone does not establish readiness for protected remote integration.
5. **Merge the candidate.** GitHub merges it through auto-merge. Before enabling that (or before merging by hand where it is
   off), recheck the current base/head, resolved review findings and conversations, and that the standing
   authorization or the owner's words cover this merge and no owner hold applies.
   Fix failures in the owned scope and repeat affected checks after a change.
   When the head moves, update its evidence before merging. A moved base alone
   is not a reason to merge `main` into a branch: that cancels and restarts its
   CI. Bring `main` in only when GitHub reports a conflict or the branch needs a
   change that just merged. Use the normal protected PR merge; do not force-push, bypass
   protection, relax a test or assume a green check grants permission. The merge command must not
   delete branches: the lane is kept for step 6, which returns it with `tools/wt.py done`. Quota or
   service exhaustion is a blocker to report, never a reason for a paid fallback.
6. **Verify and synchronize.** Confirm the PR is merged and record its actual
   merge SHA and post-merge CI result; when a newer merge cancelled that run, record the result of the newest
   `main` run that contains the merge. Contract fixtures are compared only on pushes to `main` and full runs, with the
   files committed in that tree, so the first complete run after a burst of merges names every fixture that differs: the
   session that lands PRs reads the `contract-fixtures` job of each completed `main` run and reports a difference before the
   next landing, and the release owner reads it on the candidate's run before a tag. A completed `main` run compares
   everything since the last run whose `contract-fixtures` job reached a verdict, not only its head: the reader writes down
   that range (both commits and the PRs in `git log --merges --first-parent <last>..<head>`), reports a difference against
   the range, and notes each cancelled `main` run in it (run id and commit), so what was not checked on its own stays
   visible. To attribute a difference over more than one landing, record the affected addon on the older commit and on the
   head (`LIWAN_CONTRACT_FIXTURES=<absolute dir> npm run test:odoo -- --addons <addon> --no-dependents`, a separate
   directory per commit) and compare the two recordings of the named routes, instead of re-running the whole workflow.
   Finding no difference this way is not proof: CI records several addons together, and another addon's tests may have
   produced the response. Fetch and compare local/remote `main`.
   Fast-forward local `main` only when behind without divergence and clean,
   or after proving every dirty/untracked path is disjoint from the incoming
   changes (including directory collisions), saving a byte-level snapshot of
   those paths, and verifying it unchanged afterward. If that cannot be proved,
   leave the checkout intact and report it. Never auto-stash, reset, force-push
   or discard edits to synchronize. Release and deployment need their own
   authorization and evidence. Cleanup is a separate action: ancestry alone
   does not preserve uncommitted, untracked or ignored files, scratch data or
   runtime state. Inspect ownership, preservation and process use, then return the
   lane with `tools/wt.py done`, or use `tools/wt.py lane remove` for a temporary lane.

## From task branch to each environment (owner decision 2026-11-21)

GitHub is the only system for source, CI, image build and release; no other git host or registry is part of
the path. The keyword ladder is the owner's decision of 2026-11-18 and 2026-11-20; this section records the one flow that reaches
the two server environments, staging and production.

Owner decision 2026-11-21: the development server environment is
cancelled. LiwanOS has two server environments, staging and production. «انشر» ends at `main` and nothing follows `main` by itself.
«انشر على الاستيج» and «انشر على الإنتاج» are unchanged. The workflow `.github/workflows/publish.yml`,
the release command and the server setup are described in `deploy/release/README.md`,
[environment-bringup.md](../operations/environment-bringup.md) and
[tooling-server.md](../operations/tooling-server.md).

| Step | Who says it | Who acts | What happens |
| --- | --- | --- | --- |
| 1. Lane and branch | none | the orchestrator | `npm run wt -- take <branch> --holder <worker role(s)> --orchestrator <id>` starts the branch from current `origin/main`. |
| 2. Local commit | none (standing authorization) | the orchestrator | Commit on the task branch with the applicable local checks. |
| 3. Independent review | none | an independent reviewer | The [review before every push](#independent-review-before-every-push-owner-decision-2026-11-21); confirmed findings are fixed first. |
| 4. Push, PR, ready | none (standing authorization, owner decision 2026-11-23) | the orchestrator | Push the task branch, open the PR as a draft, and mark it ready once step 3 is clean, the tester passed on sensitive work and the applicable local checks passed (the conditions in the standing authorization above). Enable auto-merge on it (owner decision 2026-12-17) under the conditions of [Keep the PR loop short](#keep-the-pr-loop-short). CI then runs, GitHub merges the PR on a green current-head `ci-result`, and the orchestrator returns the lanes (steps 5 and 6 above). |
| 4a. «انشر» | the owner | the orchestrator | Finish whatever is left of steps 1 to 4 for the named work, including a PR where auto-merge is off, until it is on `main`. |
| 5. Push to `main` | nobody | `.github/workflows/publish.yml` | A merge to `main` runs CI only. The CI image job builds and tests images locally on the runner. No images or release document are published, no hook is called and no server is updated. |
| 6. «انشر على الاستيج» | the owner | the coordinator | After verifying the exact commit under [Release numbers](#release-numbers), the coordinator creates and pushes `release/19.0.X.Y.Z` on it. The publish workflow runs only on a `release/**` tag. On the tag push it checks that the commit is on `main`, builds the image targets registered in `deploy/production-images.json` for amd64 and arm64 in two parallel native jobs (`ubuntu-24.04`, `ubuntu-24.04-arm`), which push them as `<commit>` and `<commit>-arm64` tags to private GHCR after each scan passes. The release document needs both builds: a failed build means no document and no staging call. After fresh publication or an already-final document, `notify-staging` independently reads the actual GHCR document for the exact SHA before its secret-bearing send step. Only an explicitly reviewed online release affecting exactly `web`, with no module upgrade/install, all compatibility flags and old-write compatibility proven in its evidence, real reviewed web files, both platforms, and the exact supported customer image set may notify staging; private vendor twins are refused. The triggering tag must still be the current highest remote release tag for that SHA. Generated `infrastructure_maintenance` documents remain published but held, including on retry. This owner-approved notification gate (2026-12-30) supersedes unconditional notification. The staging job must preserve active 24-hour demos. Confirm the staging destination and check for active sessions before the tag. Wait for expiry and safe cleanup if the release would interrupt a visitor. The [approved host roles](../operations/environment-bringup.md#liwan-topology) keep the staging x86 test services separate from the primary company ARM host and customer x86 production. Coordinator verification on 2026-12-30 places the OpenShip 1.0.1 panel (`openship.liwanos.com`) on the Jeddah ARM management host, whose local host-control is disabled; its local CLI runs there only. Both x86 hosts are REMOTE SSH targets using `ubuntu`, separate management-address-restricted keys and key-specific Docker sudo, each retaining its own `openship-edge` for 80/443. The former production-to-staging SSH path was removed. The staging project is named `staging.liwanos.com` but its domains remain `stg.liwanos.com` and `*.stg.liwanos.com`, with no project deployment. Separate enabled status-only and release hooks target that same staging server; only the release hook belongs to this release flow. The job `liwan-staging-release` names staging. Use one release tag per commit: the image tags are `<commit>` and `<commit>-arm64`, so a second tag on the same commit could overwrite them. A staging host that is stopped when unused is started through OCI and reachable before the tag is pushed, because the hook calls it. A tag that fails on staging is never promoted; the fix takes the next number. |
| 7. «انشر على الإنتاج» | the owner, after testing staging | the owner starts the job from Openship; the coordinator prepares and verifies | The job `liwan-production-release` has no hook and no credential on GitHub. It is started with an explicit tag (`release.py run --environment production --tag release/19.0.X.Y.Z`) and never picks the highest tag by itself (owner decision 2026-11-21). It takes only a tag that staging served: production's release config names the staging proof URL and the staging public key, so the run fetches `/_liwan/release-proof/<commit>.json` over HTTPS and refuses with `staging_proof_missing` or `staging_proof_invalid` before anything stops, with no flag that skips it; the pair is required by its `LIWAN_RELEASE_TAG_POLICY=explicit`, so a config without it is `invalid_config` instead of an ungated release ([release/README.md](../../deploy/release/README.md), row A4.7a of [environment-bringup.md](../operations/environment-bringup.md)). That proof establishes that staging served the tag, commit and release document; it does not establish that staging passed its checks, so the owner and the coordinator still confirm that before «انشر على الإنتاج». Staging is x86_64 like production, so staging serving and passing a tag also proves the amd64 images production runs. The x86_64 production host `liwanos-prod-x86` is the host for it (no production release has been deployed there yet, owner decision 2026-12-19), and the job `liwan-production-release` does not exist yet. Owner decision in principle, 2026-11-21, on who starts the production and rollback jobs: «نستخدم الايجنت الموجود في اوبن شيب ونضع اليه سليمه له مع ربطه معنا هنا». It is not built: the Openship assistant is still disabled on the panel, which now runs on the Jeddah ARM management host, and no agent exists. The hosts `liwanos-prod` and `liwanos-staging` were registered in the panel on 2026-11-21, when it ran on `liwanos-staging`; the 2026-12-17 placement on production is historical. By coordinator verification on 2026-12-30 the panel runs on ARM management and both x86 hosts are REMOTE SSH targets, with no production release job. The earlier record that the Contabo tooling host reaches neither Oracle host is historical, not fresh connectivity evidence. Until that mechanism is designed and approved, the owner starts the production job from Openship himself. |

### Coordinated production release (owner decision 2026-12-31)

For Liwan product releases, step 7 covers a coordinated production window in Saudi Arabia (customer
platform) and Germany (public demo and website on OVH). Confirm the explicit tag and both destinations
with the owner. Keep the company ARM operation separately authorized. Staging acceptance can prepare a
candidate for testing but cannot switch public admissions. Require the signed staging and company proofs
for the identical tag, commit and release document, the separate staging acceptance record, and a pinned
website commit and build digest. A website-only content change does not authorize a product release.

Prepare the two production targets in parallel. Check both current readiness receipts, including available
demo capacity, before dispatching either switch. Dispatch both switches together. Finish only after verifying
the Saudi customer version, German new-trial version and website build. Existing trials expire in place.
If a target fails or its reply is lost, record partial or unknown status and reconcile both targets before
retrying. Never repeat a migration on timeout or restore customer data automatically. Hold new trials on a
version mismatch. See [environment acceptance](../operations/environment-bringup.md#e-moving-the-liwan-workspace-to-its-own-host-plan-part-v5).

This decision defines the intended production process. It neither installs host jobs nor authorizes a
release. The staging hook, local customer proof checks and existing authorization boundaries remain in force.

Rules of the flow:

- Every server runs the same release command, `deploy/release/release.py run --environment <env>`. It trusts
  GitHub and verifies exactly this: the candidate is a `release/19.0.X.Y.Z` tag whose commit is on
  `main`; the release document's commit matches; the document covers the server's own platform; and every digest
  points into `ghcr.io/tariiq222`. Servers pull from private GHCR with a read-only credential; nothing on GitHub
  or on a runner holds a production credential.
- Residual risk, stated plainly: the release document is not signed. Anyone with write access to the repository
  (a pushed branch or a `release/**` tag carrying a changed workflow) could publish a document for a `main`
  commit; fork pull requests cannot. The mitigation is owner-side and not done: a GitHub tag ruleset protecting
  `release/**`, and write access to the repository kept to the owner (row A0.2 of environment-bringup.md).
  Attestation may be revisited later.
- The staging proof narrows that gap and does not close it. It binds a tag, its commit and the exact release-document
  digest to a signature made on the signing host with a key that never leaves it, so a document swapped in the registry
  after staging served the release no longer passes. An attacker who can publish a `release/**` tag and a document for an
  unreviewed `main` commit is still served by staging, which then signs it, so write access stays the same owner-side
  control. The fetch itself trusts HTTPS with the system CA store and follows no redirect; pinning a private CA is
  deferred. The gate follows the environment's tag policy, never its name: `explicit` (production) refuses
  `invalid_config` without the pair and so has no ungated state, while `highest` (staging) may release without verifying
  and says so in one log line.
- Notification admission is a registry-document check, not host qualification or independent proof of a human review. Its
  reviewer identity, reference, narrow reviewed web paths and compatibility flags remain claims trusted through the registry
  writer; it does not manufacture evidence or change the conservative document the publisher emits. It does not establish
  unchanged non-web runtime images, live capacity, session/drain safety or compatibility of the old serving driver. A fresh
  highest-tag read refuses an already-obsolete tag, but a new tag or registry change after admission can still race the
  highest-only staging job. Keep operator coordination and the active-session and serving-driver gates in force.
- Historical tag workflow reruns execute historical workflow code and do not gain this gate. Direct/manual OpenShip
  release-job invocations also lack this publisher gate. Never trigger either to work around a held notification. A send
  failure after admission requires inspecting the matching job receipt; do not manually start the release as a retry.
- Publish runs for one commit are serialized (the concurrency group is keyed on the commit), and the workflow runs only on a
  `release/**` tag, so a release document exists only for a tagged commit.
- A pull request never triggers the publish workflow, so pull-request code never reaches the registry or a hook.
- Packages in GHCR stay private always, also while the repository is public. The mechanism: the publish workflow
  refuses to push unless each of the ten packages already exists and is private; it never creates one (owner-side
  pre-creation: row A0.1 of environment-bringup.md). The repository is public for now
  and turns private on the owner's word; the build then moves to a self-hosted runner and servers also need a
  read token for the source (checked on 2026-11-21 in `docs/operations/environment-bringup.md`).
- Each owner word covers its own step only: «انشر» alone ends at `main`; staging and production
  each need their own words.

## Local-only integration

An explicit request to consolidate into local `main` may authorize local commits
and merges without authorizing publication. Preserve all source work and dirty
paths, prepare the combined result in an isolated candidate, and run the
applicable combined checks and review before updating local `main`. Record that
there is no remote PR/CI evidence for this local-only action. The protected PR
procedure above remains required for subsequent remote publication.

## Keep the PR loop short

Enable auto-merge (`gh pr merge <n> --auto --merge`) on every PR when marking it ready (owner decision 2026-12-17).
GitHub then merges the PR the moment the current-head `ci-result` is
green, without waiting for an agent to come back. Auto-merge never bypasses protection: it waits
for the required check and for resolved conversations. Disable it (`gh pr merge <n> --disable-auto`)
before pushing further changes to that PR, and enable it again once they are reviewed. Do not enable it on a PR that needs an owner
decision or a separate authorization, or on a [sensitive change](#sensitive-change-and-batching-single-definitions) before the
boundary-focused review described below has passed on its exact head. Inspect the selected and skipped stages before
enabling it. Step 6 (verify and synchronize) still runs after the merge.

Keep the PR in draft while its diff, applicable local checks and review notes are
being prepared. Mark it ready once the candidate is stable, and batch related
review fixes before pushing again. If a selected check fails, read that job
first and reproduce the failure locally when needed to diagnose or verify the fix.

CI reruns (owner decision 2026-11-21, from PR #799): when a check fails and no code change is needed (a flaky or
infrastructure failure), rerun only the failed jobs with `gh run rerun <run-id> --failed`, without rerunning successful jobs for ordinary PR feedback. For release evidence on `main`, see the full-attempt requirement in [Release numbers](#release-numbers).
When a fix commit is needed, say before pushing which stages will repeat, and make it one push that carries all the fixes.

For a [sensitive change](#sensitive-change-and-batching-single-definitions), the pre-push review also focuses on
those boundaries. Include evidence for the relevant refusal or failure paths and name
the exact head reviewed. For coupled PRs, review the combined candidate and
verify it under step 4. GitHub requires the green check and resolved threads;
it does not enforce an independent approval on this repository.

## PR handoff

Use the repository PR template. Name one bounded outcome, included branches and
prerequisites; record baseline/head, verification evidence, review findings and
unverified areas. Dependent branches declare the prerequisite and stay draft
until tested against the intended combined result. When the parent merges,
update and retest the child against current `main`; do not deliver inherited
changes twice. A clean merge simulation proves textual compatibility only.

## GitHub protection policy and live settings

Publish through a PR with current-head `ci-result` from GitHub Actions,
resolved conversations and normal merge commits. The branch need not be up to
date with `main` (owner decision 2026-10-27: the strict policy restarted CI on
every concurrent merge); the `ci` run of the newest `main` commit catches a semantic
conflict between two green PRs. A newer merge cancels the run before it. The checks of the whole tree lose nothing,
because the newest commit contains every earlier merge. The checks that compare with a base (migration guard, git
policy, architecture and `sudo()` ratchets, Semgrep, dependency audit) compare only with the previous head of `main`,
so what only a cancelled run would have compared was covered by the PR's own run alone, against an older base. Of these,
only migration versions are checked again, against every earlier release tag before a new one
([Release numbers](#release-numbers)). Do not merge `main` into a running or green PR
only because `main` moved (step 5). Merge PRs that turn green together where
possible. No protection
bypass, force updates or branch deletion is permitted. A mandatory second-account
or model-provider approval is not part of the owner's reset.

Inspect actual rulesets and required checks before remote delivery. A source
change does not modify GitHub settings or prove the live rules match this policy.
Report mismatches and obtain any required settings authorization; do not add a
required context whose producer no longer exists or bypass a stale gate.

### Independent staging web checks (owner decision 2027-01-01)

The first web release is limited to a reviewed presentation change on the served 30 base for one
verified internal staging tenant. The existing whole-release tag ladder, production, other tenants,
demos and restores retain their current behavior. The web delivery needs a separate signed image,
a dedicated OpenShip job, tenant-specific permission and verified reversal before routing. No
maintenance approval follows from a web release.

For the same protected main commit, run the [pinned web check](../testing.md#what-each-event-runs)
and then a fresh ordinary full main check. Both attempts must pass completely. The pinned check uses
a different tree, so its `staging-web-result` cannot satisfy the ordinary `ci-result` requirement.
As the latest dispatch it deliberately blocks whole-release evidence until a newer complete ordinary
run succeeds. Never relabel a check, launch the full-stack tag to deliver a web change, or substitute
a lab receipt. See [the source check](../../deploy/release/README.md#independent-staging-web-source)
for the operational boundary.

The owner approved [isolated test checkouts](../../deploy/release/README.md#independent-staging-web-source)
for release 30. The four [designated jobs](../testing.md#what-each-event-runs) keep the three
calendar corrections approved on 2027-01-01. On 2027-01-02 the owner approved the app card
readiness correction for `static (tests)` alone and the cheque clock correction from #1624
for `e2e-mock` alone. Each checkout starts from the canonical candidate and admits exactly the
corrections assigned to that job. Missing, additional or different corrections block the check.
The approved source, image build and signed receipt stay unchanged. All jobs and both complete
verdicts remain required.

The independent image publisher is a separate manual action on protected `main`, after
the two check runs above, in that order, on the same controller SHA. Neither run grants
permission to launch. A full-release tag, a pull request, a scheduled job and a push to
`main` cannot launch this workflow. The authorizing operator supplies the reviewed controller
SHA and the exact tree from the pinned source receipt. Only the [dedicated staging job](../operations/environment-bringup.md#internal-staging-web-job)
may consume its signal. Keep the previous web generation available until every old connection,
asset and session can safely finish. Never substitute the maintenance driver or a different
tenant when verification, isolation or recovery is uncertain.

## Release numbers

Publishing a `release/19.0.X.Y.Z` tag requires explicit owner authorization. Under the
approved release plan (2026-12-20), amended so that a manual full run on the exact commit is release evidence (owner
decision 2026-12-25), use the newest `.github/workflows/ci.yml` **push run or manual full run on `main`** of the exact
commit. Require a single completed, successful attempt with `scope`, all thirteen stage
groups, every expected matrix entry, all four `contract-fixtures-record` shards, the
`contract-fixtures` comparison and `ci-result`. The gate permits `main-alert`
to be absent from the job list. It still requires GitHub to report overall success,
so a workflow failure caused solely by `main-alert` also blocks release.

Check the evidence before creating the tag. The publisher repeats the check before
building. Both also run `tools/migration_guard.py` against every earlier release tag (each `release/19.0.*` tag before
the commit, served or not), so the checkout that runs `verify-ci` needs every release tag (`git fetch origin --tags`). Wait for an active run and refuse missing, duplicate, skipped, cancelled,
failed or mixed-attempt evidence. A PR run, a merge-queue run, a partial dispatch (`full: false`) or an older
green run cannot supply missing evidence. If a selective retry reused earlier jobs, obtain a complete
rerun of the same run before release. Fix actual failures at their source.

A newer merge cancels the push run of the commit before it (owner decision 2026-12-25, replacing the rule of 2026-10-29
that a running `main` run is left to finish), and a cancelled run is not evidence. To get a complete run of a candidate,
dispatch one while the candidate is the head of `main`, then confirm its commit:

```sh
gh workflow run ci.yml --ref main -f full=true
gh run list --workflow ci.yml --event workflow_dispatch --json databaseId,headSha,status,conclusion --limit 3
```

`headSha` must equal the candidate. The run stays on that commit and later merges do not cancel it, so landings need not
pause. The newest run by creation time decides, and a re-run keeps its original time: a later `full: false` dispatch
on the same commit blocks the release until a complete full run follows.

`--ref` takes a branch or tag name, not a SHA, and the run must be on `main`, so dispatch while the candidate is the
head. A commit that is no longer the head and has no complete run is not released: take the current head. Do not re-run
an older `main` push run while another one is queued or in progress: it joins the same concurrency group and cancels that
run, and a cancelled head run can open a `ci-red` alert.

A release that changes the catalog file's bytes needs this check on each environment's control plane, before it reaches
that environment (before pushing the tag, which starts staging, and before the production job is started):

- no workspace reserved under an earlier catalog version has unfinished provisioning, listed by
  `SELECT o.request_id, t.catalog_version, o.stage FROM shared_onboardings o JOIN tenants t ON t.id = o.control_tenant_id WHERE o.stage <> 'active';`;
- no paid order still waits for its workspace, and no open new-subscription order or quote is priced on an earlier release.

Right after the release, rebuild the bundles for sale on it, including add-ons made by hand, before accepting new orders;
`catalog-sync` does not move them.

Otherwise the provisioning job fails after the release: `catalog_source_unavailable` on shared; a dedicated create job
shows `worker_error` and the workspace becomes `needs_intervention`.

Inspect the immutable tags before choosing the next final numeric component.
Release tags do not alter addon schema
versions or authorize production deployment; those retain their own checks and
authorization.

## Delivery flow

```mermaid
flowchart TD
    A[Isolated candidate and local checks] --> B[Independent review of the branch diff]
    B --> C[Push and PR publication]
    C --> D[Current-head deterministic CI]
    D --> E{Checks pass and merge allowed?}
    E -->|Failure or missing evidence| F[Fix owned scope or report blocker]
    F --> B
    E -->|Yes| G[Normal protected PR merge]
    G --> H[Verify main and post-merge CI]
    H --> I[Full main CI for release]
    I --> J[Explicitly authorized immutable release tag]
    J --> K[Separately authorized production deployment]
```
