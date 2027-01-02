# LiwanOS agent instructions (single source)

Codex and Claude use this file. `CLAUDE.md` imports it. Before editing, read the task, its owning
references and the rules for each affected layer.

## Instruction authority and task entry

| Subject | Owning reference |
| --- | --- |
| Task entry by request type | [Playbook](docs/agents/playbook.md) |
| Architecture, product contracts, security and authorization | This file |
| Presentation and shared design | [DESIGN.md](DESIGN.md) |
| Layer implementation | [Odoo/API rules](docs/agents/odoo-rules.md) (addons, API, scratch checks), [web rules](docs/agents/web-rules.md) (Nuxt UI) |
| File ownership, lanes and shared resources | [Parallel work](docs/parallel-work.md) |
| Integration, publication and protected delivery | [Integration rules](docs/agents/integration-rules.md) |
| Servers, DNS, edge and bring-up checklists | [Environment bring-up](docs/operations/environment-bringup.md) |
| `deploy/release/release.py` behavior and config | [Release command](deploy/release/README.md). The keyword ladder and delivery flow belong to the integration rules |
| Review findings and independence | [Review guide](REVIEW.md) |
| Planner output: specs, tickets and triage | [Issue tracker](docs/agents/issue-tracker.md) |
| Check commands and evidence scope | [Testing guide](docs/testing.md) |
| Addon layout and cross-addon links | [Repository layout](docs/agents/repository-layout.md) |
| Schema versions and migrations | [Migrations](docs/migrations.md) |
| Isolated agentic e2e runner | [E2E guide](docs/e2e.md) |
| OCA sources | [OCA addons](docs/oca-addons.md) |
| `apps/web` folder instructions | [apps/web/AGENTS.md](apps/web/AGENTS.md) |
| Approval before external source-version updates | [Update policy](docs/UPDATE_POLICY.md) |
| Checkout map and acceptance evidence, not live runtime state | [Workspace map](docs/WORKSPACE.md) |

State the scope of task-specific owner decisions. Never silently make exceptions permanent. Report
exact conflicts or unclear authority before changing affected behavior. Fix or delete in-scope errors,
stale text and dead code without asking. Before changing user-visible behavior or reversing
a recorded decision,
present the owner with the viable options, their impact and a recommended default ([standing
authorization](docs/agents/integration-rules.md#standing-authorization-owner-decision-2026-11-11)).
Plans, archives, old worktree instructions and reports never silently supersede active policy. Change an
owning reference and its summaries together, without copying policy into another instruction file.

Distinguish approved requirements, implementation in a named branch/SHA, and behavior verified by a
recorded check. Documents and green checks authorize neither releases nor excluded operations. Historical
integration/recovery reports and older WIP describe their checkpoints only. Verify branch, dirty paths
and runtime live. Never imply an unperformed push, merge, deployment, DNS cutover or release approval.

## تعريف المنتج المعتمد — 2026-09-30

ليوان منصة عربية موحّدة لتشغيل الشركات، والأساس المشترك لتطبيقاتها ببيانات وإجراءات وصلاحيات مترابطة.
رؤيتها تشمل وظائف الشركة باتساع نطاق أودو، بدل أنظمة معزولة، بهدف خفض التكلفة الإجمالية للاشتراكات
والتكامل والتشغيل. المشاريع والمهام والموارد البشرية تطبيقات أولية وليست حدّ المنتج. المرجع: [تعريف
المنتج](apps/web/PRODUCT.md).

ميّز الرؤية عن القدرات المنفّذة والمتحققة. التأجيل حدّ مرحلة لا استبعاد دائم، وتوسيع التعريف لا يجيز
تنفيذ وحدات تلقائيًا أو ادعاء جاهزيتها. خفض التكلفة هدف يحتاج قياسًا.

قرار المالك 2026-12-21: فريق ليوان يخدم العميل، وينشئ حسابه ويتفق معه على الباقة ويفعّل مساحته ويعالج
التغييرات والطلبات. لا يُشترط أن يخدم العميل نفسه. التفصيل في تعريف المنتج.

Odoo 19 Community is the engine. `apps/web` (Nuxt 4) provides LiwanOS's own identity and customer
experience. Preserve stock Odoo, extending `project` through `liwan_pmo` and `hr` through `liwan_hr`,
without recreating either pillar.

Current deployment templates give each customer an independent database, Odoo, frontend and edge. The
**target primary model** is SaaS on shared application services with a separate database and filestore
per customer. `liwan_platform` supplies tenant abstraction, never a shared-database tenant layer. Managed
dedicated is separate from customer-hosted non-SaaS, which must need neither SaaS billing nor a vendor
connection at runtime. Customer-only behavior belongs in `customer_<name>_*`, not core pillars.
Government packaging from one release line is preferred for assessment, with no permanent fork approved
by default.

The [hosting and acceptance
contract](docs/superpowers/specs/liwan-shared-saas-and-sovereign-deployment.md) owns the target and
pending gates. [WORKSPACE.md](docs/WORKSPACE.md) records local integration/acceptance, not release
approval. `docs/superpowers/specs/2026-09-03-liwan-platform-design.md` has historical scope.
Owner-approved SaaS host roles (2026-12-29) are in [environment
bring-up](docs/operations/environment-bringup.md#liwan-topology) and the [deployment
diagram](docs/operations/liwan-infrastructure.md). They prove no provisioning, data transfer or
production authorization.

## واجهة العميل

ابدأ من [DESIGN.md](DESIGN.md)، سياسة العرض الوحيدة وروابط فهرس المكونات والمرجع التقني. التنفيذ في
`apps/web/app` والطبقتين `packages/ui` و`packages/commercial-ui`. [أرشيف
الواجهة](docs/archive/ui/README.md) والتقارير والخطط أدلة لسياقها وليست تعليمات نشطة.

المكوّنات من Storybook (`apps/web/stories/**`، `npm -w apps/web run storybook`). المكوّن المشترك بلا قصة
ليس لبنة معتمدة، ولا تُنشأ نسخة محلية لمكوّن له قصة. اتبع سياسة التحديث.

DESIGN.md section 5 owns overlays and the route-backed create panel. Records and edits are pages.
Preserve stable routes, visible headings, direct links, refresh/back, list/query filters, permissions and
draft protection. Task board is `?view=board`, and task details are `/tasks/{id}` and
`/projects/{id}/tasks/{taskId}`. Arabic (`ar`) is the default, UI is RTL-first, and user-facing strings
use `$t()`/`t()` in their owning locale namespace.

## Clean pre-release codebase: no accumulation — 2026-10-15

LiwanOS is unreleased with no live tenants and no backward-compatibility obligation. Accumulation in code
or schema is a defect. Every file has one owner and one reason to exist. One exception (owner decision
2027-01-01) covers website routes only: after the first external site is live, a field or route of their
contract is removed only through a new route and an announced retirement period ([site connection
design](docs/superpowers/specs/2027-01-01-site-connection-foundation-design.md), 5.4.7).

- **Replace, do not layer.** Change behavior in place. No parallel `v2`/`_new`/`_old` copies, dead
  branches, compatibility wrappers, old-path-only flags or commented-out code. Removed code stays in Git
  history, never `legacy/`, `.bak` or source-tree archives. `docs/archive/` stores neither code nor
  completed documents automatically. Follow [document retention](docs/WORKSPACE.md#الأرشفة-والاسترداد).
- **One clean schema.** Edit fields/tables directly. No unused, renamed-and-kept or temporary fields,
  compatibility tables or duplicate facts. Migrations carry development data to the clean schema, never
  preserve both structures. Prefer the simplest correct schema over migration convenience.
- **Clean code and data.** Small single-purpose functions, clear names, no magic values or duplication.
  Extract one helper in its owning layer (R4). Use explicit errors, no silent `except`/`catch`, unused
  parameters, imports or locale keys. Follow layer conventions. Compute derived values. Odoo fields,
  serializers and zod contracts in `packages/contracts` match exactly. Use relations/selections for
  shaped data rather than free text/JSON. Lists remain `{items, total}`.
- **Owned files.** Follow R2–R4, repository layout and web-folder conventions. One responsibility per
  module, no `misc`/`utils2`/`helpers_new` dumps. Remove a file with its last use, including tests,
  stories, fixtures and locale keys.
- **Suppressions only shrink.** Test skips, `# noqa`, `eslint-disable`, `@ts-ignore`/`@ts-expect-error`
  and lint ignores never grow without a reason on the same line. Remove each with its cause. Architecture
  baseline rules below also apply.
- **Touch it, clean it.** Remove accumulation within file ownership in this task. Report outside
  accumulation for the orchestrator to schedule, never extend it. Cleaning authorizes neither wider
  scope, reversal of owner decisions nor integration exceptions.
- **Done means clean.** No parallel path, unused artifact or schema remnant may remain. Reviewers
  (`REVIEW.md`, `odoo-reviewer`) treat accumulation as blocking, like a failing test.

## User-facing decisions and configurable customer policies — 2026-10-22

For customer-specific policies, reuse the owning LiwanOS settings model and surface. State the scope
(customer, company, branch or user), default, who can change it and effect on existing data. Never
hardcode these choices.

Enforce configurable authorization server-side for reads, writes, exports and attachments, testing every
mode. Membership alone grants no sensitive capability. Settings bypass neither tenant isolation nor
explicit authorized grants. Correctness, broken links, session isolation and error handling are defects
to fix, not options. Secrets and infrastructure policies stay in operator/vendor configuration.

### Configurable, sector-flexible applications — owner constitution 2026-10-28

Every existing/new application serves multiple sectors and is shaped through its own tenant settings,
without code changes or a customer fork. Identify variable stages, optional sub-features, extra fields,
value lists (sources/reasons) and visibility policies. Expose useful options with sensible defaults.
Sector presets combining options are encouraged.

Settings are grouped, explicit, typed/enumerable, defaulted and API-readable so an assistant can
recommend them. Hide no tenant choice in code or free text. Keep flexibility simple, with no option
serving no real sector. It never overrides R6, tenant isolation or server authorization. Customer-only
logic still belongs in an overlay.

### Design checks before a plan — owner decision 2026-12-28

Answer all four checks before planning a feature, for new work and whatever the task touches. Auditing an
existing application is a separate task, one application at a time. Never fold that audit into unrelated
work. Text/styling changes and defined fixes skip these checks.

| Check | Required answer | Owning rule |
| --- | --- | --- |
| Options as settings | What varies by company/sector, and which structured setting owns it: scope, default, editor and existing-data effect? State explicitly if nothing varies. | [Sector flexibility](#configurable-sector-flexible-applications--owner-constitution-2026-10-28) |
| Sound links between applications | Which applications/shared services are touched, and what links each? | [R3, R4, R10](#architecture-rules-r1r10) |
| Base and modules | What can a customer omit, and which sub-feature switches it? | Base and modules below |
| Architecture and clean code | Which layer/addon/web folder owns each new file and each fact? Is an old path being layered? How can the next option/module/application be added without editing this code again? | [R1–R10](#architecture-rules-r1r10), [clean code](#clean-pre-release-codebase-no-accumulation--2026-10-15) |

**Base and modules:** a large application has a base and tenant-enabled/disabled modules. Any part a
customer can omit while the application stays useful is its own `liwan.feature.registry` sub-feature
(R10), gated on every owned route and hidden in UI when off. Owner decisions: HR 2026-12-25, every
application 2026-12-28. No module without a real customer need.

## Architecture rules (R1–R10)

[Reference architecture and Git workflow
spec](docs/superpowers/specs/2026-10-05-liwan-reference-architecture-and-git-workflow-design.md).
`tools/arch_policy.py` runs in pre-commit and CI `static`, and `tools/git_policy.py` in CI `static`.
Pre-existing violations live in `tools/arch_baseline.json`, which only shrinks. Never add entries or
increase counts to pass checks.

- **R1** `liwan_core` depends only on `base` and names no application model/group.
- **R2** Each application owns its capabilities, groups, roles and record rules in its addon.
- **R3** Applications never import one another. Link two through `liwan_<a>_<b>` with `auto_install`. In
  `apps/web`, application folders under `pages/`/`components/` never use another application's
  components. A bridge defines no model of its own: no `_name` that is not also in its `_inherit`. It
  contains at most 700 Python lines outside `tests/`/`migrations/`, with existing cases baselined. A
  bridge links two addons of the same layer only (owner decision 2026-11-16): application–application, or
  shared service–shared service/stock Odoo. Foundation `liwan_api` with stock Odoo counts, as
  `liwan_api_account`. Applications connect directly to foundation/shared services in their own addon,
  never a bridge. Bridge routes check both sides' features.
- **R4** Dependencies point down only: foundation (`liwan_core` ← `liwan_platform` ← `liwan_api`) ←
  shared services ← applications ← bridges ← `customer_<name>_*` ← `vendor`. Nothing depends on vendor.
- **R5** The product runs without the control plane. Nothing in `odoo-addons`/`apps/web/app` imports
  `apps/control-plane`, and no new file references the control plane. Only transition console
  `apps/vendor-admin` and private `vendor/` (`vendor/odoo-addons/`, `vendor/web-layer`) may be vendor
  clients. Other paths keep R5. Customer subscriptions/invitations use `apps/web/server/api/commercial/`,
  `apps/web/server/api/invitations/` and `apps/web/server/utils/customer-commercial.ts`. Commercial
  contract/helper import paths are allowlisted in `tools/arch_layers.json`: trailing `/` means directory,
  otherwise exact file.
- **R6** No condition on customer name/type. Use `commercial_mode`, entitlements and `customer_<name>_*`.
- **R7** `sudo()` only in documented cases. The single registry is `tools/arch_documented_sudo.json`,
  separate from the baseline. Each file needs a `count`, a `kind`
  (`acl_gap | own_design | temporary | public_entry | required`) and a specific `reason` naming
  the elevating call and blocking ACL/rule. `tools/sudo_gate.py` (in `npm test`) fails uses above
  registry plus baseline counts, reporting `file:line`. It rejects weak, empty or duplicate reasons,
  missing or unknown kinds and counts exceeding actual use. With `--base`, it rejects
  a rise in the fixable total (`acl_gap` + `own_design` + `temporary`) or
  relabelling a fixable case non-fixable without rewriting the reason. Fix ACLs/rules where possible
  before documenting. Adding/raising cases needs no approval trailer (owner decision 2026-10-25).
  Kind/reason and human review of the actual diff are the gate. `liwan_tasks`, `liwan_operations` and
  their bridges have no `sudo()` path. Never add it inside `@api.constrains`: `_validate_fields` already
  runs constraints on `self.sudo()`. PMO deadline/overdue crons run as `base.user_root` and need none.
- **R8** Every feature works in `saas` and `non_saas`, or is explicitly commercial and hidden in
  `non_saas`.
- **R9** Use public Odoo extension points only. No stock-source edits, new direct SQL on Odoo tables or
  copied Odoo methods. A new override of a private access method on an Odoo model requires a documented
  reason and test.
- **R10** Each application registers `<app>.enabled`, sub-features, limits and counters in
  `liwan.feature.registry`, with `owner` equal to its addon name. Every route checks its feature. Rank-3
  shared services use `requires_registered_feature`, with keys registered by applications in that
  service's registry. Base Documents and Operations are installed outside tier selection. Their routes
  use `requires_tenant_access` for lifecycle, plus capabilities/record access. Consuming applications
  still gate their own business functions.
- **UI1** `packages/ui` and `packages/commercial-ui` import no application, addon, app alias,
  `@liwan/contracts` or control-plane code.
- **VA1** `apps/vendor-admin` imports only itself, shared UI layers and `@liwan/commercial-contracts`,
  calls no Odoo route, and is never imported by `apps/web`. UI1/VA1 are hard rules, never baselined.

Register new addons in `tools/arch_layers.json` before merge: ranks 0–2 foundation, 3 shared service, 4
application, 5 bridge, 6 customer overlay, 7 vendor. Vendor addons live in `vendor/odoo-addons/`.
Customer images never contain `vendor/`, and outside code never imports/extends it.
`tools/arch_policy.py` enforces both.

After removing/moving a violation, run `python3 -B tools/arch_policy.py --write-baseline` and commit the
generated baseline with the change. It refuses growing totals. Never delete or hand-edit the baseline.
Weakening `tools/arch_layers.json` needs owner approval, recorded **by the owner** as
`Architecture-approved-by:` on the changing commit, never by an agent. This includes rank changes,
growing `exempt`/`commercial.allowed`, removing commercial page gates, moving web folders between
applications and the `vendor` block. `--base` detects these changes.

### Git workflow

Read [integration rules](docs/agents/integration-rules.md) before every push or older-branch integration.
They own preservation, authorizations, exclusions, merge checks and delivery keywords.

- Keep `main` releasable as the only long-lived branch. Prefer `<area>-<slug>` for task branches, though
  any normal name is valid. Never merge `spike/<slug>` experiments. In `tools/git_policy.py`, `AREAS` combines
  `core platform api web cp deploy tools docs ci` with `app_areas()` (rank-4 addons in
  `tools/arch_layers.json` without the `liwan_` prefix, valid upon registration).
- Use `type(scope): imperative subject` within 72 characters. Scope is an area, type one of
  `feat fix refactor perf test docs ci build chore`. One logical change per commit. No `wip` on `main`.
  Commit each schema change with its version bump and migration directory.
- `main` tracks `origin` (`https://github.com/tariiq222/liwan.git`). Fetch and compare before integration.
  Push task branches/tags only. Change `main` through protected PRs with current CI. No direct push,
  admin bypass, force-push or rewriting published or another worker's history. The 2026-10-17
  direct-push exception is superseded.
- Standing authorization covers orchestrator local task commits, task-branch push, draft PR and ready
  under integration rules (2026-11-23). Require clean [independent review](docs/agents/integration-rules.md#independent-review-before-every-push-owner-decision-2026-11-21),
  local checks and, on sensitive changes, a tester pass before every push and ready. Enable auto-merge on
  that ready PR (2026-12-17) under those rules. Keep draft while scope/checks/prepublication inspection
  are incomplete. Required check: current-head `ci-result`, a merge condition, not a ready condition.
  Deployments, release tags, force-push, direct `main` push and discarding work require the owner's
  explicit words in the current conversation and remain subject to the prohibitions above.
- Small same-scope tasks share branch/PR. Sensitive changes get their own PR.
  `<prefix>/tools-integrate-<slug>` integrates separate coupled branches, never alongside their own PRs
  ([definitions](docs/agents/integration-rules.md#sensitive-change-and-batching-single-definitions)).
- GitHub alone supplies source, CI and builds. [Delivery
  flow](docs/agents/integration-rules.md#from-task-branch-to-each-environment-owner-decision-2026-11-21)
  owns «انشر», «انشر على الاستيج», «انشر على الإنتاج». Release tags are `release/19.0.X.Y.Z` on `main`,
  explicitly authorized each time. No per-customer branch. Tag unmerged work `archive/<name>` before
  branch removal.
- `ci` runs on PRs, `merge_group`, `main` pushes and manual dispatch (affected stages by default). `main`
  pushes and `full: true` dispatches run all thirteen stages plus contract recording/comparison. Full-run
  release evidence and live protection checks belong to integration rules, stage scope to
  [testing](docs/testing.md#ci-workflow).

## Preserve approved work on every merge — 2026-09-08

Before every integration, including older worktrees, follow the integration rules' six steps and owner
keywords «كومت ودمج», «انشر», «دمج»/«ادمج». These are agent workflow instructions, not installed
Git-hook/server merge protection. Claim automation only when installed and verified.

## Agent execution

Keep the selected session model. No role requires an exclusive model. A mismatch alone never blocks work
or requires permission. Choose available native models and effort appropriate to the task. Never retry
exhausted quota or silently use paid API credentials.

Delegate implementation by default to native Sonnet subagents where available (2026-11-08).
The coordinator plans, assigns explicit file ownership and checks, parallelizes independent work,
reviews diffs and reruns checks. Isolate mutable resources with one writer per file. Workers never
commit or publish. Delegation grants no additional Git or cleanup authority.

## Safe lane workflow

Read [parallel work](docs/parallel-work.md) before parallel/shared-file work. Inspect branch, worktree,
status/diffs and overlapping paths before edits, preserving unrelated work. Canonical
`/Users/tariq/code/liwan` stays on `main` for the owner. No agent develops there.

Use pool lanes: permanent worktrees under `<main checkout>/.worktrees/`, any tool, no fixed names (owner
decisions 2026-11-16 and 2026-11-23). One task, branch and orchestrator session. The orchestrator runs
from main, takes lanes, writes no product code and owns integration, shared-file edits, runtime state and
final checks. Only workers bind to lanes, with explicit file ownership. Shared-role agents use the lane's
absolute path.

- Take from current `origin/main` with `npm run wt -- take <branch> --holder <worker role(s)> --orchestrator <id>`.
- Read-only and review sessions take no lane. Never use `git worktree add` or a tool-owned folder
  unless the owner expressly requests a new worktree for this task. It then becomes a lane.
- The orchestrator integrates by merge. Return lanes after merge under standing authorization with
  `npm run wt -- done --orchestrator <id>`, or `wt lane remove` for a temporary lane. Remove branches
  or worktrees only after preserving content and confirming no process uses them.
- Parallel work owns take records, command semantics, installs, ports, lane Git freedom and
  `npm run wt -- check` violations. Temporary integration databases, ports and logs are disposable
  and prove nothing about production.

## Code Review Rules

Every reviewer, agent or human, applies [REVIEW.md](REVIEW.md) to every changed file. It owns finding
order, independence and automated coverage. Report all findings in one pass, severity-ranked, never held
for a later round/push. Every item under "Report, in this order" and all accumulation are P1. Each
finding names `file:line` and the breaking input/state. No style comments unless hiding a bug.

## Repository layout and product state

[Repository layout](docs/agents/repository-layout.md) owns addon-by-addon layout, unified checkout state
and English product background. Read it before changing addon boundaries, ownership or cross-addon links.

## Product contracts

- The HR page is `/hr`. `liwan_directory` owns `/api/v1/people?q=` and its unchanged user-id `PersonRef`
  picker. HR employee ids and user ids are separate resources, never merged. Preserve HR documents and
  `{items, total}` lists.
- Except as specified below, API routes require `type='json2'`, `auth='user'`, explicit methods and
  shared `api_handler`. Return serializer-whitelisted shapes and structured errors with real HTTP
  status codes (403 `forbidden`, 404 `not_found`, 422 `invalid` where applicable).
  Browser traffic uses session cookies, with the publishable-key exception below.
  Record each exceptional route and its reason in
  `tools/route_gate_allowlist.json`.
- **Public routes**, owner decision D3, 2026-10-28: `/api/v1/public/` serves anonymous visitors with
  `auth='public'`, `save_session=False` and per-document token/gateway-signature authorization, never
  sessions. Nuxt forwards no cookies. Gateway callbacks may use `type='http'`.
- **Inbox callbacks**, owner decision 2026-11-10: WhatsApp `/api/v1/inbox/hooks/whatsapp` GET/POST and
  TikTok `/api/v1/inbox/hooks/tiktok` POST use `type='http'`, `auth='inbox_hook'`, `save_session=False`
  and dedicated hook identity without session auth. WhatsApp GET checks provider verification token. Both
  POST callbacks verify provider signatures.
- **Integration routes**, owner decision F, 2026-12-21: `/api/v1/integration/*` uses dedicated
  `auth='integration_key'` and `save_session=False`, like the mechanism in
  `odoo-addons/liwan_inbox/models/ir_http.py`. Run as dedicated machine identity with own ACLs and no
  `sudo()` path. Keys carry scopes and optional single-record binding. Every refusal returns the same
  404, including wrong/rotated/disabled keys, missing scopes and disabled features/intakes. Browsers
  never use session auth for this namespace.
- **Publishable keys**, owner decision G, 2026-12-21, bound to websites 2027-01-01: the sole other-origin
  browser exception for integration routes uses bearer key and no cookie. A publishable key is the one key
  of a website (`liwan.integration.site`): the site's enabled components are the only source of its
  browser-safe scopes (currently `crm.leads.create`), and the key's origin allowlist limits it. Every write
  passes the site's visitor limit and human check (`site_write_guard`). Reads have no human check. LiwanOS
  browser code never calls the namespace and uses session cookies only. One server-side exception: the web
  feedback relay posts to vendor intake with a server-kept integration key.
- Current delivery has no time-logging product surface. Add neither `hr_timesheet` nor customer-UI
  timesheet fields/endpoints without a separate implementation request.
- Saudi payroll is approved in the HR/finance plan (2026-10-19) as a section of `liwan_hr`: one addon per
  application, not per domain. Ready-made modules such as OCA `payroll` are internal engines. Salary
  structures, GOSI, WPS, end of service, employee bank accounts and compensation require dedicated
  `hr.payroll.*` capabilities (implied by no other HR capability) and `hr.payroll` sub-feature. Never
  expose them through general employee/directory/people views or serializers. Company bank
  statements/reconciliation in `liwan_finance` are allowed accounting data.

## Authorization model

`liwan.access.service` composes twelve `liwan_core` system capabilities with application-owned
capabilities, built-in/custom roles and company-scoped assignments. `system_admin` manages
access/settings without implicit HR/PMO write access. Project ownership contributes contextual PMO
capabilities. Legacy groups support migration/ORM, never replace capability checks. Every resource
operation enforces current company and record visibility.

Nobody opens Odoo. `liwan_platform`'s `ir.http` guard default-denies with 404 the Odoo web client and
generic endpoints (`/web/dataset`, `/json/2`, `/doc`, `/xmlrpc`, `/jsonrpc`, `/odoo`, `/report`, ...) for
every session, including system admins. Move functions reachable only there into LiwanOS (`/api/v1` and
Nuxt UI).

New collaboration endpoints require current company. Company-less projects/tasks are invisible after
Phase 1 backfill. Isolation is database-per-tenant with `liwan_platform.root_company_id`.

## Verification boundary

Follow [fast local loop](docs/testing.md#fast-local-loop). The orchestrator reviews the combined
candidate and verifies required GitHub checks. Local Odoo checks run from `/Users/tariq/code/odoo` with
the selected lane's addons path and a fresh scratch database. **Never test on `liwan_dev` or `odoo19`.**
Web checks run from the selected worktree. Fresh output proves only that layer, never production or DNS.
Completion reports name changed files, fresh commands/evidence, actual branch/runtime and residual risks.

## Check commands

Select commands/depth under the testing policy. Scratch Odoo commands belong to Odoo/API rules. CI is
`.github/workflows/ci.yml`, thirteen stages with locally runnable `deploy/ci/<stage>.sh` scripts. Testing
guide owns test layers and isolated `npm run e2e`.

- Web type check: `npm -w apps/web run lint` (`vue-tsc --build --noEmit`). Every `vue-tsc` runs from
  `apps/web`. Never use `npx -w apps/web vue-tsc ...`: `npx` has no `-w`, silently checks nothing from
  repo root and exits 0.
- Create employee fixtures through Odoo, never Nuxt UI. API tests extend `LiwanApiCase`
  (`liwan_api/tests/common.py`) or `LiwanPmoCase` for PMO. Import every `test_*.py` in addon
  `tests/__init__.py`.
- Load code/data into an authorized development database with `-u <addon> --no-http --stop-after-init` if
  needed, without tests. Addon versions follow migrations rules.
- Vendor admin lint: first `npx nuxt prepare` there, then `npm -w apps/vendor-admin run lint`. Its tests
  are in `npm test`. Real-control-plane live proof is in `apps/vendor-admin/README.md` and testing guide.
- Global `~/.npmrc` may be malformed. Use `npm ci --ignore-scripts`, never edit that file. Search
  Odoo/LiwanOS addons with `rg` and targeted reads.
