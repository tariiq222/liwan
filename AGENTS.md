# LiwanOS agent instructions (single source)

This file is the single source of repository instructions for every coding agent
(Codex and Claude). `CLAUDE.md` imports it. Rules that apply only to one layer live in
`docs/agents/odoo-rules.md` (Odoo addons, API, scratch-database checks) and
`docs/agents/web-rules.md` (Nuxt UI): read the one that matches the files you change.

واجهة العميل: [DESIGN.md](DESIGN.md) هو نقطة البداية وسياسة التصميم الوحيدة، وفيه روابط الفهرس والمرجع التقني.
هذا الملف يملك المعمارية والعقود والأمن والبيانات. [أرشيف الواجهة](docs/archive/ui/README.md) والتقارير لا يغيّران هذه القواعد.

## Instruction authority and task entry

`CLAUDE.md` is an import adapter, not a second policy. Use one owning reference per subject:

| Subject | Owning reference |
| --- | --- |
| Task entry gate by request type | [Playbook](docs/agents/playbook.md) |
| Architecture, product contracts, security and authorization boundaries | This file |
| Presentation and shared design | [DESIGN.md](DESIGN.md) |
| Layer-specific implementation | [Odoo/API rules](docs/agents/odoo-rules.md), [web rules](docs/agents/web-rules.md) |
| File ownership, worktree isolation and shared resources | [Parallel work](docs/parallel-work.md) |
| Integration, publication and protected delivery | [Integration rules](docs/agents/integration-rules.md) |
| Environments, bring-up checklists and the release command | [Environment bring-up](docs/operations/environment-bringup.md) (servers, DNS, edge, checklists); [Release command](deploy/release/README.md) (what `deploy/release/release.py` does and its config). The keyword ladder and the flow stay in the integration rules |
| Review findings and reviewer independence | [Review guide](REVIEW.md) |
| Where planner-skill output lives (specs, tickets, triage) | [Issue tracker](docs/agents/issue-tracker.md) |
| Verification commands and evidence scope | [Testing guide](docs/testing.md) |
| Addon-by-addon layout and cross-addon links | [Repository layout](docs/agents/repository-layout.md) |
| Schema versions and migrations | [Migrations](docs/migrations.md) |
| Isolated agentic e2e runner | [E2E guide](docs/e2e.md) |
| OCA addon sources | [OCA addons](docs/oca-addons.md) |
| `apps/web` folder-level instructions | [apps/web/AGENTS.md](apps/web/AGENTS.md) |
| Approval before updating external source versions | [Update policy](docs/UPDATE_POLICY.md) |
| Checkout map and evidence entry points, not live runtime state | [Workspace map](docs/WORKSPACE.md) |

Read the current task and the references for its scope before editing. A task-specific owner decision must state its scope; do not turn a bounded exception into a permanent policy change. If active references conflict or the decision source is unclear, report the exact conflict before changing the affected behavior. Errors, stale text and dead code inside the task's own scope are fixed or deleted without asking; a user-visible behavior change or reversing a recorded owner decision goes to the owner as options with a recommended default ([integration-rules.md](docs/agents/integration-rules.md#standing-authorization-owner-decision-2026-11-11)). Plans, archived documents, old worktree instructions and reports do not silently supersede active policy.

Keep three claims separate: an approved requirement, implementation present in a named branch/SHA, and behavior verified by a recorded check. Neither a document update nor green checks authorize a release tag, production deployment or any operation excluded in [integration-rules.md](docs/agents/integration-rules.md). Change the owning reference and update its summaries together; do not copy a policy into another instruction file.

## تعريف المنتج المعتمد — 2026-09-30

ليوان منصة عربية موحّدة لتشغيل الشركات، والأساس المشترك لجميع تطبيقاتها، ببيانات
وإجراءات وصلاحيات مترابطة في نظام واحد. رؤيتها شاملة لوظائف الشركة، مثل أودو في
اتساع النطاق، بدل الاشتراك في أنظمة متعددة معزولة، بهدف خفض التكلفة الإجمالية
للاشتراكات والتكامل والتشغيل. المشاريع والمهام والموارد البشرية وغيرها من التطبيقات الأولية
داخل المنصة، وليست تعريف المنتج الكامل أو حدّه النهائي. المرجع التفصيلي هو
[تعريف المنتج](apps/web/PRODUCT.md).

ميّز دائمًا بين هذه الرؤية والقدرات المنفّذة والمتحققة حاليًا. المجالات المؤجلة
هي حدود مرحلة تنفيذ، وليست استبعادًا دائمًا من رؤية ليوان. توسيع التعريف لا يجيز
تنفيذ وحدات جديدة تلقائيًا أو الادعاء بجاهزيتها، وخفض التكلفة هدف يحتاج قياسًا.

قرار المالك 2026-12-21: فريق ليوان يخدم العميل. ينشئ الفريق حساب العميل ويتفق معه
على الباقة ويفعّل مساحته ويعالج التغييرات والطلبات، ولا يُشترط أن يخدم العميل نفسه.
التفصيل في [تعريف المنتج](apps/web/PRODUCT.md).

## واجهة العميل

ابدأ من [DESIGN.md](DESIGN.md): سياسة الواجهة الوحيدة وروابط فهرس المكونات والمرجع التقني.
التنفيذ في `apps/web/app` مع الطبقتين المشتركتين `packages/ui` و`packages/commercial-ui`. [الأرشيف](docs/archive/ui/README.md) والتقارير وخطط التنفيذ أدلة لسياقها، لا تعليمات واجهة نشطة.
مكوّنات الواجهة تؤخذ من Storybook (`apps/web/stories/**`، `npm -w apps/web run storybook`)؛ مكوّن مشترك بلا قصة ليس لبنة معتمدة، ولا نسخة محلية من مكوّن له قصة.
اتبع [UPDATE_POLICY.md](docs/UPDATE_POLICY.md).

Read `docs/parallel-work.md` before parallel work or changing shared files.

- Verify the current branch, worktree, and dirty paths before editing. The
  canonical local development checkout is `/Users/tariq/code/liwan` on `main`.
- Develop in a lane from the pool under `.worktrees/` (owner decisions 2026-11-16 and 2026-11-23): one task,
  one branch, one orchestrator session that runs from the main checkout, takes the lanes with
  `npm run wt -- take <branch> --holder <worker role(s)> --orchestrator <id>` and writes no product code;
  only workers are bound to a lane, shared role agents work in it by absolute path. The branch starts from
  current `origin/main` (any normal branch name). The main checkout stays on `main` for
  the owner; no agent develops in it. Give each worker explicit file ownership. The orchestrator owns
  Git integration, shared-file edits, runtime changes, and final checks.
- Preserve stock Odoo source. Extend `project` through `liwan_pmo` and `hr`
  through `liwan_hr`. Do not recreate either pillar.
- The HR page is `/hr`; `/api/v1/people` remains the user-id picker (owned by `liwan_directory`). Preserve
  HR documents and the `{items, total}` list envelopes.
- Presentation follows DESIGN.md, and DESIGN.md section 5 owns the list of overlays and
  the route-backed create panel. Records and edits are pages. Task board view is
  `?view=board`. Keep direct links, refresh/back, filters, permissions and draft protection.
- Read `docs/WORKSPACE.md` for the checkout map and links to acceptance evidence.
  Verify branch and dirty state live. Dated integration/recovery reports and
  older WIP describe their own checkpoints, not the current source state.
- When reviewing a diff, follow `REVIEW.md` (what to report and what is already automated).
- Never run tests on `liwan_dev` or `odoo19`. A local commit on the task branch and returning the lane
  after a merge (`wt done --orchestrator <id>`, or `wt lane remove` for a temporary lane) fall under the standing
  authorization in [integration-rules.md](docs/agents/integration-rules.md), as do the push of the task branch,
  opening the PR and marking it ready once the conditions in the standing authorization hold (clean independent review,
  tester on sensitive work, local checks; owner decision 2026-11-23), and enabling auto-merge on that ready PR
  (owner decision 2026-12-17). Current-head `ci-result` is a condition for the merge, not for ready. Deploying, release
  tags, force-push, direct push to `main` and discarding work each need the owner's explicit words in the current
  conversation.
- Local verification does not prove production deployment. Report fresh test
  evidence and the actual branch/runtime state.

Odoo 19 Community is the engine and `apps/web` (Nuxt 4) is the customer UI,
with LiwanOS's own identity and experience. The current
deployment templates run an independent database, Odoo instance, frontend, and
edge per customer. The **target primary model** is SaaS on shared
application services, retaining a separate database and filestore per customer;
local integration and acceptance boundaries are recorded in
[WORKSPACE.md](docs/WORKSPACE.md); they do not establish release approval.
Managed dedicated remains
separate from customer-hosted non-SaaS, which must not require SaaS billing or a
vendor connection at runtime. LiwanOS has a tenant abstraction through
`liwan_platform`, but tenant isolation remains database-per-tenant. There is no
shared-database tenant layer. Customer-specific behavior belongs in a
`customer_<name>_*` overlay, never in the core pillars. See the new
[hosting and acceptance contract](docs/superpowers/specs/liwan-shared-saas-and-sovereign-deployment.md)
for the target and its pending gates; the older
`docs/superpowers/specs/2026-09-03-liwan-platform-design.md` describes its own
historical scope. Government packaging from one release line is preferred for
assessment; a permanent fork is not approved by default.

For the owner-approved 2026-12-29 SaaS host roles and the distinction between target and deployed state,
see [environment bring-up](docs/operations/environment-bringup.md#liwan-topology) and the
[deployment diagram](docs/operations/liwan-infrastructure.md). Do not infer a provisioned host, a data transfer
or production authorization from that decision.

## Clean pre-release codebase: no accumulation — 2026-10-15

LiwanOS has not been released and has no live tenants, so there is nothing to stay
backward compatible with. The product must ship sound and clean: clean code, correct data
structures, and a file architecture where every file has one owner and one reason to exist.
Accumulation in code or in the database schema is a defect, not technical debt to schedule.

- **Replace, do not layer.** When behavior changes, change the code in place. No parallel
  `v2`/`_new`/`_old` copies, no dead branches kept "just in case", no compatibility wrappers,
  no feature flags whose only purpose is to keep an old path alive, no commented-out code.
  Removed code lives in Git history, never in `legacy/`, `.bak` or archived copies inside the
  source tree. `docs/archive/` is never a code store or an automatic destination for completed documents; document retention follows [WORKSPACE.md](docs/WORKSPACE.md#الأرشفة-والاسترداد).
- **One schema, no remnants.** A model change edits the field or table directly. No unused
  or renamed-and-kept columns, no "temporary" fields, no compatibility tables, no duplicate
  store of the same fact. Migrations follow [docs/migrations.md](docs/migrations.md) only to
  carry existing development data forward to the clean schema; they never preserve the old
  structure next to the new one, and the simplest correct schema wins over a migration-friendly
  one.
- **Clean code.** Small functions with one purpose, names that state what a thing is, no magic
  values, no duplication (extract one helper in the owning layer per R4), explicit errors (no
  silent `except`/`catch`), no unused parameters, imports or locale keys, and the existing
  conventions of the layer (`docs/agents/odoo-rules.md`, `docs/agents/web-rules.md`).
- **Sound data structures.** One source of truth per fact; derived values are computed, not
  stored twice; Odoo field types, serializers and the zod contracts in `packages/contracts`
  match exactly; relations and selections instead of free-text or JSON blobs when the data has
  a shape; list envelopes stay `{items, total}`.
- **Files where they belong.** Every file sits in the folder its application and layer own
  (R2–R4, [repository layout](docs/agents/repository-layout.md), the `apps/web` folder
  conventions in `docs/agents/web-rules.md`). One module per responsibility; no `misc`/`utils2`/`helpers_new`
  dumping grounds. When a file's last use goes, the file goes, together with its tests,
  stories, fixtures and locale keys.
- **Suppressions only shrink.** Like `tools/arch_baseline.json`, the set of test skips,
  `# noqa`, `eslint-disable`, `@ts-ignore`/`@ts-expect-error` and lint ignores never grows
  without a reason on the same line, and each is removed with its cause.
- **Touch it, clean it.** A task that meets accumulation inside its own file ownership removes
  it in the same task. Accumulation outside that ownership is reported in the task's result so
  the orchestrator schedules it; it is never extended. Cleaning is not a licence to widen scope,
  reverse an approved decision, or merge outside the authorization in
  [integration-rules.md](docs/agents/integration-rules.md).
- **Done means clean.** Work is not complete while it leaves a parallel path, an unused
  artifact, or a schema remnant behind. Reviewers (`REVIEW.md`, `odoo-reviewer`) report
  accumulation as a blocking finding, in the same class as a failing test.

## User-facing decisions and configurable customer policies — 2026-10-22

- Before changing user-visible behavior with materially different valid outcomes,
  present the owner with the options, user impact and a recommended default.
- Legitimate policies that vary across customers must have an explicit setting
  in the owning LiwanOS settings surface. State its scope (customer, company,
  branch or user), default, who may change it and how it affects existing data.
  Reuse the owning configuration model; do not hardcode customer-specific behavior.
- Configurable authorization policies must enforce the selected policy on the
  server for reads, writes, exports and attachments, with tests for each supported
  mode. Membership alone never grants a sensitive capability. No setting may
  bypass tenant isolation or expose data without an explicit authorized grant.
- Correctness, broken links, session isolation and error handling are defects to
  fix, not customer options to preserve faulty behavior. Deployment secrets and
  infrastructure policies remain in their owning operator/vendor configuration.

### Configurable, sector-flexible applications — owner constitution 2026-10-28

Every application, existing and new, serves many sectors and lets each tenant shape
it from that application's own settings section, so a tenant gets the options that
fit it without code changes or a per-customer fork.

- When designing or changing an application, identify the behavior that varies by
  sector or tenant (stages, optional sub-features, extra fields, value lists such as
  sources or reasons, visibility policies) and expose it as a setting with a sensible
  default, under the rules above. Sector presets that set several options at once
  are encouraged.
- Settings are explicit and structured (enumerable options, typed values, stated
  defaults) and readable through the API, because an assistant will recommend
  settings to each tenant. Do not hide a tenant choice in code or free text.
- Flexibility stays simple: good defaults, grouped settings, no option that serves
  no real sector. It never overrides R6 (no customer-name or customer-type
  condition), tenant isolation or server-enforced authorization; logic for one
  customer only still belongs in a `customer_<name>_*` overlay.

### Design checks before a plan — owner decision 2026-12-28

Every feature design answers four checks before a plan is written, so these choices are
settled while they are still cheap to change. The checks apply to new work and to whatever
a task touches. Auditing an existing application against them is a separate task, one
application at a time, never folded into an unrelated change. A text change, a styling
change or a defined fix skips them.

| Check | Question it answers | Owning rule |
| --- | --- | --- |
| Options as settings | What differs between companies or sectors, and which structured setting holds it (scope, default, who may change it, effect on existing data)? "Nothing varies" is a valid answer and is stated. | [Configurable, sector-flexible applications](#configurable-sector-flexible-applications--owner-constitution-2026-10-28) |
| Sound links between applications | Which applications or shared services does the feature touch, and what is the link for each? | [R3, R4, R10](#architecture-rules-r1r10) |
| Base and modules | Which parts can a customer do without, and which sub-feature switches each one? | Base and modules, below |
| Architecture and clean code | Which layer and addon or web folder owns each new file, where is the single source of truth for each fact, is anything layered beside the old path, and how is the next option, module or application added without editing this code again? | [R1–R10](#architecture-rules-r1r10), [Clean pre-release codebase](#clean-pre-release-codebase-no-accumulation--2026-10-15) |

Base and modules (every application): a large application is a base plus modules that are
enabled or disabled per tenant. A part a customer can do without while the application stays
useful is its own module: a sub-feature registered in `liwan.feature.registry` (R10), gated
on every route it owns and hidden in the UI when off. The owner decided this for HR on
2026-12-25 and for every application on 2026-12-28. "Flexibility stays simple" above still
holds: no module that serves no real customer need.

## Architecture rules (R1–R10)

Spec: [reference architecture and Git workflow](docs/superpowers/specs/2026-10-05-liwan-reference-architecture-and-git-workflow-design.md).
`tools/arch_policy.py` (the pre-commit hook and the CI `static` step) and `tools/git_policy.py` (CI `static` step) enforce these
rules. Violations that predate them are recorded in `tools/arch_baseline.json`. That baseline only shrinks:
never add an entry or raise a count to make a check pass.

- **R1** `liwan_core` depends on `base` only and names no application model or group.
- **R2** Each application owns its capabilities, groups, roles and record rules inside its own addon.
- **R3** No application imports another application. Two applications are linked by a bridge addon
  `liwan_<a>_<b>` with `auto_install`. The same holds in `apps/web`: an application folder under
  `pages/` or `components/` does not use another application's components.
  A bridge stays a bridge: it defines no model of its own (a `_name` that is not also in its `_inherit`) and holds
  at most 700 lines of Python outside `tests/` and `migrations/`; existing cases are recorded in the baseline.
  A bridge links two addons of the same layer only (owner decision 2026-11-16): application with application, or
  shared service with shared service or a stock Odoo module (the foundation `liwan_api` with a stock module counts,
  as `liwan_api_account`). An application connects to a foundation or shared-service addon from inside its own
  addon, never through a bridge. A bridge checks the feature of both sides on every route it adds.
- **R4** Dependencies point down only: foundation (`liwan_core` ← `liwan_platform` ← `liwan_api`) ← shared
  services ← applications ← bridges ← `customer_<name>_*` ← `vendor` (the top: nothing depends on it).
- **R5** The product runs without the control plane. Nothing in `odoo-addons` or `apps/web/app` imports
  from `apps/control-plane`; no new file references the control plane. The only vendor clients allowed are the transition console
  `apps/vendor-admin` and the private vendor layer under `vendor/` (`vendor/odoo-addons/`, `vendor/web-layer`).
  Every other path keeps R5 as written. Customer subscriptions and invitations use the commercial integration
  through `apps/web/server/api/commercial/`, `apps/web/server/api/invitations/`, and
  `apps/web/server/utils/customer-commercial.ts`. The allowed paths for commercial contract and helper
  imports are listed in `tools/arch_layers.json`; a directory entry ends in `/`, and a file entry matches exactly.
- **R6** No condition on a customer name or customer type. Differences come from `commercial_mode`,
  entitlements and `customer_<name>_*` addons.
- **R7** No new `sudo()` outside the documented cases. `tools/arch_documented_sudo.json` is the single
  registry of them, per file, outside the shrink-only baseline: each entry carries its `count`, a `kind`
  (`acl_gap | own_design | temporary | public_entry | required`) and a `reason`. `tools/sudo_gate.py`
  (inside `npm test`) fails a `sudo()` site beyond its file's documented cases and
  `tools/arch_baseline.json` count, naming `file:line`, and requires every documented case to carry a
  non-boilerplate reason that names the elevating call and the blocking ACL or rule (empty and duplicated
  reasons are rejected), and a missing or unknown `kind` fails. A documented count that the code no
  longer reaches fails as stale. With `--base` the gate also rejects a rise in the fixable total
  (`acl_gap` + `own_design` + `temporary`) above the base ref, and relabelling an existing fixable case
  to a non-fixable kind without rewriting its reason. Adding a case needs no approval trailer (owner
  decision 2026-10-25); the `kind` and the reason are the record, and review of the actual diff is the
  human gate on both. Document a case only after fixing ACLs/rules where possible.
- **R8** Every feature works in `saas` and `non_saas`, or is explicitly commercial and hidden in `non_saas`.
- **R9** Customise Odoo through its public extension points only: no edits to Odoo source, no new direct
  SQL on Odoo tables, no new override of a private access method on an Odoo model without a documented
  reason and a test, no copied Odoo methods.
- **R10** Each application registers its `<app>.enabled` feature, sub-features, limits and counters in
  `liwan.feature.registry` with `owner` set to its addon name, and every route checks its feature. A
  shared service (rank 3) gates its routes with `requires_registered_feature`, whose keys the
  applications register in that service's registry.
  The base Documents and Operations applications are installed outside tier selection. Their routes
  use `requires_tenant_access` to enforce tenant lifecycle and still enforce capabilities and record
  access. Features of consuming applications still gate their own business functions.

- **UI1** The shared UI layers `packages/ui` and `packages/commercial-ui` import no
  application, addon, app alias, `@liwan/contracts` or control-plane code.
- **VA1** `apps/vendor-admin` imports only itself, the shared UI layers and `@liwan/commercial-contracts`, calls no
  Odoo route, and `apps/web` never imports it. UI1 and VA1 are hard rules, never baselined.

A new addon is registered in `tools/arch_layers.json` with its rank (0–2 foundation, 3 shared service,
4 application, 5 bridge, 6 customer overlay, 7 vendor) before it is merged. A vendor addon lives in
`vendor/odoo-addons/`. Customer images never contain `vendor/`, and nothing outside `vendor/` imports or extends it
(`tools/arch_policy.py` enforces both). The `vendor` block of `tools/arch_layers.json` is owner-gated like the other
weakenings below (`Architecture-approved-by:`). After removing or moving a violation,
run `python3 -B tools/arch_policy.py --write-baseline` and commit the updated baseline with the change; the
command refuses any rule whose total grows. Never delete or hand-edit `tools/arch_baseline.json`. Weakening `tools/arch_layers.json` (changing a
rank, growing `exempt` or `commercial.allowed`, removing a commercial page gate, moving a web folder to
another application) needs the owner's approval, recorded by the owner as an
`Architecture-approved-by:` trailer on the commit that changes it; agents never add that trailer.
`--base` detects all of these.

### Git workflow

- `main` is the only long-lived branch and is always releasable. Any normal task branch
  name is accepted (a descriptive `<area>-<slug>` is recommended, not required);
  throwaway experiments are `spike/<slug>` and are never merged.
  `<area>` is one of the fixed areas `core platform api web cp deploy tools docs ci` or an application area;
  `tools/git_policy.py` (`app_areas()`) derives the application areas from the rank-4 addons in `tools/arch_layers.json`
  (the addon name without `liwan_`); `AREAS` in that file is the exact list. A new application's id becomes a valid area when it is registered there.
- Commit subjects are `type(scope): imperative subject`, at most 72 characters, with `type` in
  `feat fix refactor perf test docs ci build chore` and `scope` from the `<area>` list. One logical change
  per commit. No `wip` commit reaches `main`. A schema change carries its version bump and migration
  directory in the same commit.
- `main` is protected on GitHub with PR and current CI requirements and no admin bypass.
  Integration uses a pull request; direct pushes and protection bypasses are prohibited. The
  preservation procedure, the standing authorization (local commit, push, PR, ready and auto-merge after a clean review,
  lane return after a merge), the steps that need the owner's explicit words (release tags, deployment), the independent review that precedes
  every push ([section](docs/agents/integration-rules.md#independent-review-before-every-push-owner-decision-2026-11-21)),
  the exclusions and the merge checklist have one
  owner: [integration-rules.md](docs/agents/integration-rules.md). Read it before any push and before integrating an
  older branch. The 2026-10-17 direct-push exception is superseded by this PR workflow.
- Small tasks that share a scope are commits on one task branch and one PR; a sensitive change gets its own PR;
  `<prefix>/tools-integrate-<slug>` only integrates separate coupled branches, never together with those branches'
  own PRs ([definitions](docs/agents/integration-rules.md#sensitive-change-and-batching-single-definitions)).
- A PR stays **draft** while scope, applicable local checks or prepublication inspection are incomplete.
  The required status-check policy is current-head `ci-result` only; review follows `REVIEW.md`.
- The flow from a task branch to staging and production (keywords «انشر»,
  «انشر على الاستيج», «انشر على الإنتاج»; GitHub is the only source, CI and build system) is in
  [integration-rules.md](docs/agents/integration-rules.md#from-task-branch-to-each-environment-owner-decision-2026-11-21).
- The `ci` workflow runs on PRs, on merge-queue entries (`merge_group`), on pushes to `main` and in a manual
  dispatch (the default selects affected stages). Pushes to `main` and manual runs with `full: true`
  run all thirteen stages plus contract recording and comparison. Release tags, the full-run requirement and the live-protection checks are in
  [integration-rules.md](docs/agents/integration-rules.md); check scope is in
  [testing.md](docs/testing.md#ci-workflow).
- Only task branches and tags are pushed; `main` changes only through a merged PR.
  `release/19.0.X.Y.Z` tags on `main` are the releases (owner's explicit authorization each time);
  there is no per-customer branch. Unmerged work is tagged `archive/<name>` before its branch is removed.


## Preserve approved work on every merge — 2026-09-08

Before every integration, including from an older worktree, follow the six steps and the
owner keywords («كومت ودمج», «انشر», «دمج»/«ادمج») in
[integration-rules.md](docs/agents/integration-rules.md), which own them. These are agent workflow
instructions, not a Git hook or server-enforced branch protection; do not claim automated merge
protection exists unless it has actually been installed and verified.

## Agent execution

Use the model selected for the current session. No exclusive model is required
for the coordinator, workers or reviewers. Choose available native models and
supported effort appropriate to the task; a model-name mismatch does not block
work or require permission. Never retry exhausted quota or use paid API
credentials as a hidden fallback.

Implementation is delegated by default to native Sonnet subagents (owner decision 2026-11-08):
the coordinator plans, writes the brief with explicit file ownership and checks, splits independent
work across parallel agents, reviews the returned patch and re-runs the checks. Scopes stay
explicit and mutable resources isolated: one writer per file, per `docs/parallel-work.md`. Delegation
does not change who may commit, push, merge or clean up (the orchestrator commits and publishes, workers never do); that is in
[integration-rules.md](docs/agents/integration-rules.md).

## Code Review Rules

Every reviewer of a pull request, agent or human, applies this section. What to report, in what
order and what the automated tools already cover is owned by [REVIEW.md](REVIEW.md); apply it to
every changed file.

- Report every finding in one review pass, ranked by severity. Do not hold findings back for a
  later round or a later push.
- Classify as P1 every item REVIEW.md lists under "Report, in this order" and any accumulation as
  defined in "Clean pre-release codebase" above.
- Each finding names `file:line` and the input or state that breaks it. No style comments unless
  they hide a bug.

## Repository layout and product state

The addon-by-addon layout, the unified checkout state and the English product background are in
`docs/agents/repository-layout.md`. Read it before changing addon boundaries, ownership or
cross-addon links.

## Product contracts

- Presentation follows DESIGN.md (overlays and the create panel are in its section 5). Keep
  stable routes, visible headings, direct-link/refresh support, and back navigation that
  preserves list filters. Task board view is `?view=board`.
- Arabic (`ar`) is the default locale and the UI is RTL-first. User-facing
  strings use `$t()`/`t()` and the owning locale namespace.
- API routes use `type='json2'`, `auth='user'`, explicit methods, and the
  shared `api_handler`. The public namespace `/api/v1/public/` is a documented exception (owner decision
  D3, 2026-10-28): routes for anonymous visitors, `auth='public'` and `save_session=False`, authorized by a
  per-document access token or a gateway signature, never by a session (the Nuxt proxy forwards them
  without cookies); gateway callbacks there may be `type='http'`. Each is listed with its reason in
  `tools/route_gate_allowlist.json`. The existing Inbox callbacks are a separate exception (owner
  decision 2026-11-10). `GET` and `POST` on `/api/v1/inbox/hooks/whatsapp` and `POST` on
  `/api/v1/inbox/hooks/tiktok` use `type='http'`, `auth='inbox_hook'` and `save_session=False`.
  WhatsApp `GET` checks the provider verification token. Both `POST` operations verify the
  provider signature. These callbacks use the dedicated hook identity without session
  authentication and are listed in `tools/route_gate_allowlist.json`. The integration namespace
  `/api/v1/integration/*` is a documented exception (owner decision F, 2026-12-21): its routes authenticate
  with an integration key through the dedicated auth method `auth='integration_key'` (the same mechanism as
  `auth='inbox_hook'` in `odoo-addons/liwan_inbox/models/ir_http.py`) with `save_session=False`. They run as
  a dedicated machine identity with its own ACLs and have no `sudo()` path. A key carries scopes and may be
  bound to one record. Every refusal (wrong, rotated or disabled key, missing scope, disabled feature or
  intake) is the same 404. Each route is listed with its reason in `tools/route_gate_allowlist.json`, and the
  browser never calls this namespace with a session. A publishable key (owner decision G, 2026-12-21) is the
  one case where a browser on another origin calls this namespace: it sends the key as a bearer token and no
  cookie, and the key is limited to browser-safe scopes (today `crm.leads.create`), to the intake's origin
  allowlist and to the intake's human-check setting. The LiwanOS web app's browser code never calls this
  namespace and uses the session cookie only. One server-side exception: the web server's feedback relay posts
  to the vendor's intake with an integration key kept on the server.
  Return serializer-whitelisted shapes and structured
  errors with a real HTTP status: 403 `forbidden`, 404 `not_found`, and 422
  `invalid` where applicable. Browser traffic uses the session cookie, not a
  bearer token; the publishable key above is the one exception.
- Keep `/api/v1/people?q=` and its user-id `PersonRef` contract unchanged.
  HR employee ids and user ids are distinct resources and must not be merged.
- `sudo()` is allowed only in the documented cases. `tools/arch_documented_sudo.json` is their single
  source: per file, a `count`, a `kind` (`acl_gap | own_design | temporary | public_entry | required`) and
  a reason that names the elevating call and the blocking ACL or record rule. `tools/sudo_gate.py` (inside
  `npm test`) fails any site beyond that registry plus the `tools/arch_baseline.json` count, any weak or
  duplicated reason, any missing or unknown `kind`, and any documented count the code no longer reaches;
  with `--base` it also rejects a rise in the fixable total (`acl_gap` + `own_design` + `temporary`) and
  relabelling a fixable case to a non-fixable kind with its reason unchanged. Do not add a case without
  documenting it and fixing ACLs/rules where possible.
  Adding or raising one needs no approval trailer (owner decision 2026-10-25): the `kind` and the reason
  are the record, and review of the actual diff is the human gate on both. Weakening `tools/arch_layers.json` still
  needs the owner's `Architecture-approved-by:` trailer; agents never add that trailer.
  `liwan_tasks`, `liwan_operations` and their bridges have no `sudo()` path. Never write `sudo()` inside
  an `@api.constrains` method: Odoo's `_validate_fields` already runs constraints on `self.sudo()`, so
  it changes nothing and is noise. The PMO deadline and overdue crons run as `base.user_root` and need none.
- The current delivery scope has no time logging product surface: do not add `hr_timesheet`
  or timesheet fields/endpoints to the customer UI; adding them requires a separately scoped
  implementation request. Payroll is approved (owner decision 2026-10-19) as the Saudi payroll
  phase of the HR and finance plan:
  payroll is a section of the HR application `liwan_hr` (owner decision 2026-10-19: one addon per
  application, not one addon per domain; ready-made modules such as OCA `payroll` are internal
  engines under it). Salary structures, GOSI, WPS, end of service, employee bank accounts and
  compensation data sit behind dedicated `hr.payroll.*` capabilities that no other HR capability
  implies, and behind the `hr.payroll` sub-feature; they never appear in general employee,
  directory or people views or serializers. The company's own bank statements and reconciliation in
  `liwan_finance` are accounting data and are allowed.
- Task detail routes are `/tasks/{id}` and `/projects/{id}/tasks/{taskId}`.
  Presentation follows DESIGN.md. Preserve URL query filters when returning.

## Safe lane workflow

Work happens in a pool of lanes: permanent worktrees in `<main checkout>/.worktrees/`, any tool, no fixed
names; one task, one branch, one orchestrator, with only workers bound to a lane. Take one with
`npm run wt -- take <branch> --holder <worker role(s)> --orchestrator <id>`, return it after the merge with
`npm run wt -- done --orchestrator <id>`, and
never create another worktree (`git worktree add` or a tool-owned folder) unless the owner asks for one
in words for that task; it then becomes a lane. Read-only and review sessions take no lane. Never run
tests against `liwan_dev` or `odoo19`; use a scratch database. Temporary integration databases,
ports and logs are disposable and are not production evidence.
The take record, command semantics, install and port rules, git freedom inside a lane, and the
violation list (`npm run wt -- check`) are owned by `docs/parallel-work.md` ("Lane pool").

The LiwanOS Git remote is `origin` (`https://github.com/tariiq222/liwan.git`), tracked by `main`.
Fetch and compare `main` with `origin/main` before integration work. Do not force-push or
rewrite published history. Do not imply a push, merge, deployment, DNS cutover, or release
approval that did not happen. Preserve unrelated user changes and inspect status/diffs before
editing overlapping files.

## Authorization model


Authorization uses the capability catalog composed by `liwan.access.service` (the twelve
`liwan_core` system capabilities plus each application's own), built-in and
custom roles, and company-scoped assignments. `system_admin` manages access
and settings without implicitly granting HR/PMO write access. Project ownership
contributes contextual PMO capabilities. Legacy groups are migration/ORM support,
not a substitute for capability checks. Every resource operation also enforces
current-company and record visibility. Customers do not open Odoo.
Nobody does: the Odoo web client and Odoo's generic endpoints (`/web/dataset`, `/json/2`,
`/doc`, `/xmlrpc`, `/jsonrpc`, `/odoo`, `/report`, ...) are closed by the `ir.http` guard in
`liwan_platform` (default-deny, 404) for every session including system admins. A function that
was only reachable there moves into LiwanOS (`/api/v1` and the Nuxt UI).


## Verification boundary

Follow the [local verification policy](docs/testing.md#fast-local-loop).
The orchestrator reviews the combined candidate and verifies its required GitHub checks.
Local Odoo addon checks run from
`/Users/tariq/code/odoo` against a fresh scratch database with the selected
LiwanOS worktree's addons path. Web checks run from the selected worktree. Fresh
test output proves that checked layer only; it is not production or DNS proof.
Before claiming completion, report changed files, fresh command evidence, and
any residual risk.

Integration is a merge operation owned by the orchestrator. Do not rewrite
history on another worker's branch. Remove branches or
worktrees only after their content is preserved and no process is using them.

## Check commands

Select any local commands under the verification policy in
[`docs/testing.md`](docs/testing.md#fast-local-loop).

The Odoo scratch-database command block is in `docs/agents/odoo-rules.md`. CI is the GitHub Actions `ci` workflow
(`.github/workflows/ci.yml`, thirteen stages, each a `deploy/ci/<stage>.sh` script runnable locally).
See `docs/testing.md` for the test commands. The web type check runs via
`npm -w apps/web run lint` (`vue-tsc --build --noEmit`). Do not type-check with
`npx -w apps/web vue-tsc ...`: `npx` has no `-w` flag, so it silently runs
from the repo root, checks nothing, and exits 0. Every `vue-tsc` invocation
runs from `apps/web`. Employee fixtures are created through Odoo, never through the
Nuxt UI. API tests extend `LiwanApiCase` from `liwan_api/tests/common.py` or
`LiwanPmoCase` for PMO fixtures; every `test_*.py` must be imported by its
addon `tests/__init__.py`. Loading a code/data change into an authorized
development database may use `-u <addon> --no-http --stop-after-init`; never
run tests against `liwan_dev` or `odoo19`.

`apps/vendor-admin` has its own lint (run `npx nuxt prepare` there first):
`npm -w apps/vendor-admin run lint`; its tests are in `npm test`, and the live proof
against the real control plane is in `apps/vendor-admin/README.md` and `docs/testing.md`.

Test layers and the isolated agentic e2e runner (`npm run e2e`) are described in
[`docs/testing.md`](docs/testing.md).

The global `~/.npmrc` may be malformed. Use `npm ci --ignore-scripts` and never
edit that file. Use `rg` and targeted file reads for code search across Odoo and LiwanOS addons.

New collaboration endpoints require the current company. Company-less
projects and tasks are not visible after the Phase 1 backfill; isolation is
database-per-tenant with `liwan_platform.root_company_id`. Addon versions follow
[`docs/migrations.md`](docs/migrations.md).
