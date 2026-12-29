# Per-customer limits and switch-off warnings Implementation Plan

> **For agentic workers:** Use the subagent-driven-development skill, task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The team customer file's «الاشتراك والوحدات» card edits each customer's application limits and shows a module's own switch-off warning, with no per-application code.

**Architecture:** A limit override is a map on the subscription line (`limits`, limit key to integer) beside `options`. It travels in the snapshot to the control plane, which checks it against the application the line buys and merges it over `mapping.platform_limits` before the existing compiler runs. Labels and warnings are declared in the feature registry; the card renders from the platform read and the registry only.

**Tech Stack:** Odoo 19 (`liwan_subscriptions`, `liwan_platform`, `liwan_api`, vendor `liwan_platform_center`), zod contracts (`packages/contracts`, `packages/commercial-contracts`), control plane (TypeScript, vitest), Nuxt 4 vendor web layer.

**Spec:** docs/superpowers/specs/2026-12-29-team-module-limits-design.md

**Base:** read on `origin/codex/tools-integrate-liwan-admin` at `67393f1f1` (PR 1574). No task starts before PR 1574 is on `main`; see "Re-check once PR 1574 is on main". Once approved this plan lives at `docs/superpowers/plans/2026-12-29-team-module-limits.md`.

## Global Constraints

Four-check answers (every task brief carries them):
- Options as settings: each limit's number. Scope: the customer's subscription line. Default: empty. Editor: `subscriptions.manage`. Existing data: untouched; only edited lines change.
- Links between applications: no new link and no bridge. Same path as module choices: subscriptions, contracts, control plane, tenant policy.
- Base and modules: no new module or sub-feature.
- Architecture and clean code: one store (the line), one declaration (the registry and release), one card. A new limit or warning needs a declaration only. No parallel field, no component or condition that names an application.

Fixed names and values:
- Wire and stored key: `limits`, a map of limit key to whole number `0..1_000_000_000` (`MAX_ENTITLEMENT_LIMIT`). `0` means none allowed. At most 50 entries; a key matches the dotted catalog key pattern of `capacityMapSchema` (`dotted` in `packages/commercial-contracts/src/commercial/schemas.ts`: lower-case segments joined by dots, at least one dot) and is at most 64 characters, so `seats` is refused.
- Write contract on `lines[]`: omitted keeps the stored map; present replaces it; `{}` clears it; `null` is a bad shape (422 on `lines`).
- Served line and snapshot leave `limits` out when the map is empty. A line without overrides serializes exactly as today, and an upgrade changes no body and no `revision`.
- A change of `limits` always raises the revision (one bump per call) and writes one log row per line with the reason. `expected_lines` is unchanged: `expected_revision` is the review of limits.
- Registry fields: `label_ar`/`label_en` on a limit; `off_warning_ar`/`off_warning_en` on a module (a boolean with a parent). Each pair is both or neither.
- Control-plane refusals (hold `compile_refused`, issue detail `code` + `app` + `feature`): `limit_without_app`, `limit_derived`, `limit_of_other_app`, `limit_unknown`, `limit_conflict`. No new hold value, no control-plane schema migration, `COMPILER_VERSION` stays `commercial-compiler/5`.
- Out of scope, do not build: package limit numbers, per-limit prices, presets that set limits, explicit "unlimited", platform limits (users, storage, branches, AI) in the card, a customer-facing view, a new capability, any change to what a switched-off module does. Usage counters are not shown.
- Commercial only (R8): everything user-visible is in `vendor/`; `non_saas` shows nothing new. No new `sudo()`. No `expected_lines` change. The existing confirmation sentence (`platformCenterModules.confirmHint`) and the edit/save button labels stay as they are.
- Commit subjects `type(scope): subject`, at most 72 characters. Workers do not commit; the orchestrator commits each task's files.
- Sensitive path for all four PRs (schema, entitlements, cross-layer): worker, then a separate tester who re-runs the task checks and the refusal paths on the committed head, then a critical review (`odoo-reviewer` for addon, contract and composable diffs, `reviewer` otherwise) against `REVIEW.md` and the four checks, before any push.

## PR split and order

| PR | Branch | Tasks | Starts after | Why |
| --- | --- | --- | --- | --- |
| A | `cp-line-limits` | 1, 2, 3, 4 | PR 1574 on `main` | The control plane accepts `lines[].limits` first: `events/catalogue.ts` is strict, so an unknown key rejects every event and every pulled item. |
| B | `platform-limit-labels-module-warnings` | 5, 6 | PR 1574 on `main` | Declaration only. Shares no file with A, so A and B run in parallel. |
| C | `subscriptions-line-limits` | 7, 8, 9 | A merged | Liwan can send the key only after the receiver accepts it. C never merges before A. |
| D | `web-customer-module-limits` | 10 | A, B, C merged | The card needs the platform read (A), the warning fields (B) and the write contract (C). |

A and C may ship in one release only when the Liwan instance shares the control plane's host (inside a release `control-api` starts before tenants open, `deploy/release/README.md` step 8). A separate Liwan host takes every release before any other pool (`deploy/release/README.md`, "Image sets and the upstream proof"), so there a release that contains A, and not C, must be served on the control host before a release that contains C reaches the Liwan host. Nothing sends `limits` until D is used, and D is last.

The platform read is strict (`limits` is required on each application, Task 1), so the vendor card is unavailable while the web of the Liwan host and the control plane run versions on either side of A. On a separate Liwan host that lasts from A's release there until the control host serves it. This is accepted: no optional key and no compatibility path.

Inside a PR: tasks 1 and 2 in parallel, then 3 and 4 in parallel (3 needs 1 and 2; 4 needs 1). Task 6 after 5. Tasks 7 and 8 in parallel, 9 after 8. `docs/api/openapi.json` is generated: the orchestrator regenerates it once at the end of PR B and of PR C (`python3 tools/api_surface.py`), no worker edits it.

## Review Focus

1. Input that is not a plain whole number (Arabic-Indic digits «١٠», `1.5`, `-1`, `1e3`, `1000000001`): the field shows its error, Save stays disabled, nothing is sent. Test in Task 10.
2. Two lines of one subscription map to the same application: the limits block is read-only with a note, so the card cannot create `limit_conflict`. Test in Task 10; the hold itself in Task 3.
3. A stored override whose key the published catalog no longer lists under that application: the card keeps it in the map it sends and shows it by key; the control plane holds with `limit_unknown` or `limit_of_other_app` naming the key and authors no release. Tests in Tasks 3 and 10.
4. The generic lines editor (`SubscriptionsLinesEditPanel`) saves lines without `limits`: stored overrides survive and the save bumps nothing on their account. Test in Task 8.
5. The registry cannot be read (`settings.company.read` missing or the request failed) while a channel module is removed: the confirmation lists the module by key with the general sentence and the existing `registryUnavailable` note, and invents no warning. Test in Task 10.

---

## PR A: control plane accepts and compiles line limits

### Task 1: Limit refusal class and limit keys in the platform read contract

Layer: shared commercial contract (`packages/commercial-contracts`). Capability and feature key: none. Schema change: none. Locale keys: none.

**Files:**
- Modify: `packages/commercial-contracts/src/commercial/entitlements.ts`
- Modify: `packages/commercial-contracts/src/platform/read/subscriptions.ts`
- Test: `packages/commercial-contracts/src/__tests__/commercial-entitlements.test.ts`, `packages/commercial-contracts/src/__tests__/platform-read-subscriptions.test.ts`

**Interfaces:**
- Produces: `type LimitChoiceRefusal = 'limit_without_app' | 'limit_derived' | 'limit_of_other_app' | 'limit_unknown' | 'limit_conflict'`; `class LimitChoiceError extends CommercialError { readonly fault: ModuleChoiceFault; constructor(code: LimitChoiceRefusal, fault: ModuleChoiceFault) }` (field `'limits'`), exported beside `ModuleChoiceError` (reaches `@liwan/commercial-contracts/server` through the existing `export *`).
- Produces: `platformSubscriptionApplicationSchema` gains required `limits: z.array(platformPolicyKeySchema)`.

- [ ] Step 1: failing tests. `LimitChoiceError('limit_derived', { app: 'inbox', feature: 'users.limit' })` is a `CommercialError` with `code === 'limit_derived'` and that `fault`. The application schema accepts `{ id, name_ar, name_en, modules: [], limits: ['inbox.channels'] }`, refuses an application without `limits`, and refuses `limits: ['Bad Key']`.
- [ ] Step 2: run `npm -w packages/commercial-contracts run test -- src/__tests__/commercial-entitlements.test.ts src/__tests__/platform-read-subscriptions.test.ts`; expected FAIL (missing export, missing key).
- [ ] Step 3: implement the class and the schema key. `compileEntitlements` is not edited.
- [ ] Step 4: same command; expected PASS.
- [ ] Step 5: commit `feat(cp): name line limit refusals and list limit keys per app`.

### Task 2: Snapshot schema, mapping carry and archive registry accept `limits`

Layer: control plane (`apps/control-plane`). Capability and feature key: none (machine feed). Schema change: none (the snapshot is `jsonb`; `SCHEMA_VERSION` in `billing-archive/registry.ts` is not touched). Locale keys: none.

**Files:**
- Modify: `apps/control-plane/src/events/catalogue.ts`, `apps/control-plane/src/billing-source/mapping.ts`, `apps/control-plane/src/billing-archive/registry.ts`
- Modify: `docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md` (one row `lines[].limits` under `lines[].options`, and the "every key is always present, except" sentence)
- Test: `apps/control-plane/src/events/__tests__/schemas.test.ts`, `apps/control-plane/src/billing-source/__tests__/mapping.test.ts`, `apps/control-plane/src/__tests__/billing-archive-registry.test.ts`

**Interfaces:**
- Produces: snapshot line key `limits: z.record(z.string(), z.int().min(0).max(MAX_ENTITLEMENT_LIMIT)).optional()`.
- Produces: `LineChoice = { app: string | null; options: readonly string[] | undefined; limits: Readonly<Record<string, number>> | undefined }`; `mapLines` takes `Pick<Line, 'product_code' | 'quantity' | 'options' | 'limits'>` and carries `limits` as it came.
- Produces: `SOURCE_SNAPSHOT.lines` gains `limits: true`.

- [ ] Step 1: failing tests. Schema: a line with `limits: { 'inbox.channels': 2 }` and one with `{}` parse; a snapshot without the key parses and its line has no `limits` property; each of `null`, `[]`, `{ 'inbox.channels': -1 }`, `{ 'inbox.channels': 1.5 }`, `{ 'inbox.channels': 1_000_000_001 }`, `{ 'inbox.channels': '2' }` is refused. Mapping: `mapLines` over an `APP-INBOX` line with `limits: { 'inbox.channels': 2 }` and a `USERS-EXTRA` line returns choices `{ app: 'inbox', options: undefined, limits: { 'inbox.channels': 2 } }` and `{ app: null, options: undefined, limits: undefined }`. Archive: a stored snapshot line with `limits` keeps the key through the tree filter.
- [ ] Step 2: run `npm -w apps/control-plane run test -- src/events/__tests__/schemas.test.ts src/billing-source/__tests__/mapping.test.ts src/__tests__/billing-archive-registry.test.ts`; expected FAIL.
- [ ] Step 3: implement the three edits and the contract row.
- [ ] Step 4: same command; expected PASS. Existing `mapping.test.ts` expectations gain `limits: undefined`.
- [ ] Step 5: commit `feat(cp): accept and carry lines[].limits of a subscription`.

### Task 3: Merge line limits into the compiled release, hold what cannot be granted

Layer: control plane. Depends on Tasks 1 and 2.

**Files:**
- Modify: `apps/control-plane/src/billing-source/release-compiler.ts`, `apps/control-plane/src/billing-source/evaluate.ts`, `apps/control-plane/src/billing-source/README.md`
- Test: `apps/control-plane/src/billing-source/__tests__/release-compiler.test.ts`, `apps/control-plane/src/billing-source/__tests__/snapshot-evaluation.live.test.ts`

**Interfaces:**
- Consumes: `LineChoice.limits` (Task 2), `LimitChoiceError` and `DERIVED_LIMIT_KEYS` (Task 1, existing).
- Produces: `lineLimits(release: CatalogRelease, lines: readonly LineChoice[]): CapacityMap` in `release-compiler.ts`; `compileRelease` passes `limits: { ...mapping.platform_limits, ...lineLimits(release, mapped.choices) }`.

Rules of `lineLimits`, in this order per key of a non-empty map: line with `app === null` throws `limit_without_app` `{ feature }`; key in `DERIVED_LIMIT_KEYS` throws `limit_derived` `{ app, feature }`; key not a `kind: 'limit'` feature of that application throws `limit_of_other_app` when another application of the release has it as a limit, else `limit_unknown`; the same key with two different numbers on lines of one application throws `limit_conflict` `{ app, feature }`. An empty map is the same as no map. This check runs before the merge because the compiler itself accepts any platform key in `limits`.

- [ ] Step 1: failing tests in `release-compiler.test.ts` (mapping fixture gains `'APP-TELEPHONY'`/`'APP-PROJECTS'` if absent):
  - `delivers the three inbox limits as overridden, default and closed`: `APP-INBOX` alone gives `inbox.channels`, `inbox.messages_out`, `inbox.campaign_recipients` all `null`; with `limits: { 'inbox.channels': 2, 'inbox.messages_out': 1000, 'inbox.campaign_recipients': 500 }` gives `2`, `1000`, `500`; the line without the key again gives `null` and the same `digest` as the first compile; `APP-CRM` alone gives `0` for all three.
  - `keeps zero apart from no override`: `{ 'inbox.channels': 0 }` gives `0`.
  - `leaves the platform limits of the mapping as they are`: `ai.messages.monthly` stays `500` with and without line limits.
  - refusals, each asserting `code` and `fault`: `users.limit` on `APP-INBOX` is `limit_derived`; `projects.max_projects` on `APP-INBOX` is `limit_of_other_app` `{ app: 'inbox', feature: 'projects.max_projects' }`; `ai.messages.monthly` on `APP-INBOX` is `limit_of_other_app`; `inbox.nothing` is `limit_unknown`; a limit on `USERS-EXTRA` is `limit_without_app`; two inbox lines with `inbox.channels` 2 and 3 is `limit_conflict`; the same two lines both with 2 compile.
- [ ] Step 2: failing live test `holds a subscription whose line carries another application's limit and frees it at the next revision`: revision 2 with `limits: { 'projects.max_projects': 5 }` on the inbox line leaves `hold: 'compile_refused'`, issue detail `{ hold: 'compile_refused', code: 'limit_of_other_app', app: 'inbox', feature: 'projects.max_projects' }` and no new release; revision 3 without the key clears the hold and the issue.
- [ ] Step 3: run `npm -w apps/control-plane run test -- src/billing-source/__tests__/release-compiler.test.ts src/billing-source/__tests__/snapshot-evaluation.live.test.ts`; expected FAIL. The live file needs the control-plane scratch Postgres of `docs/testing.md` ("control-plane" stage).
- [ ] Step 4: implement `lineLimits`, the merge, and in `compileOrHold` read `fault` from `ModuleChoiceError` or `LimitChoiceError`. README: item 6 of the gaps list (the key, the revision bump on first send, `{}`/absent meaning), the five codes beside the module codes, and the rule that clearing is allowed (unlike `options`).
- [ ] Step 5: same command; expected PASS. Then `npm -w apps/control-plane run build`; expected exit 0.
- [ ] Step 6: commit `feat(cp): compile line limits and hold what a line cannot set`.

### Task 4: Platform read lists each application's limit keys

Layer: control plane. Capability: `workspaces.read` (existing route `subscriptions.state`). Depends on Task 1. Parallel with Task 3.

**Files:**
- Modify: `apps/control-plane/src/platform/read/subscriptions.ts`
- Test: `apps/control-plane/src/platform/read/__tests__/subscriptions.test.ts`

**Interfaces:**
- Produces: `module_catalog.applications[].limits: string[]`, the keys of the application's `kind: 'limit'` features that are not in `DERIVED_LIMIT_KEYS`, in catalog order.

- [ ] Step 1: failing test: the fixture application (it already has `${id}.extra.limit`) answers `limits: ['<id>.extra.limit']`; an application without a limit answers `limits: []`; `modules` is unchanged.
- [ ] Step 2: run `npm -w apps/control-plane run test -- src/platform/read/__tests__/subscriptions.test.ts`; expected FAIL.
- [ ] Step 3: implement in `moduleCatalog`.
- [ ] Step 4: same command; expected PASS. PR A closes with `npm run test:commercial`; expected PASS with no skipped test.
- [ ] Step 5: commit `feat(cp): list an application's limit keys in the subscription read`.

---

## PR B: declaration of limit labels and switch-off warnings

### Task 5: Registry validator, features serializer and contract carry the warning pair

Layer: foundation (`liwan_platform` registry, `liwan_api` serializer) and `packages/contracts`. Capability: `settings.company.read` (existing route `GET /api/v1/platform/features`). Feature key: none. Schema change: none, so no version bump and no migration (`docs/migrations.md`: pure code). Locale: one new `ar.po` message per new validator error.

**Files:**
- Modify: `odoo-addons/liwan_platform/models/feature_registry.py`, `odoo-addons/liwan_platform/i18n/ar.po`
- Modify: `odoo-addons/liwan_api/serializers/platform_features.py`
- Modify: `packages/contracts/src/common/platformFeatures.ts`
- Test: `odoo-addons/liwan_platform/tests/test_feature_hierarchy.py`, `odoo-addons/liwan_api/tests/test_platform_features.py`
- Create: `packages/contracts/src/common/__tests__/platformFeatures.test.ts`

**Interfaces:**
- Produces: registry definition keys `off_warning_ar`, `off_warning_en` (text, both or neither, only on a feature with `parent`); a limit's `label_ar`/`label_en` are both or neither.
- Produces: every item of `dump_features` carries `off_warning_ar` and `off_warning_en` (`None` when not declared); `PlatformFeatureSchema` gains both as `z.string().nullable()`.

- [ ] Step 1: failing tests. Registry: a module with both warnings validates; with one of them it is refused (`needs both off_warning_ar and off_warning_en`); a root boolean or a limit with a warning is refused; a limit with only `label_ar` is refused; a limit with both labels validates. Serializer: the probe module answers its two warnings, the root and a limit answer `null` for both, and a labelled limit answers its labels. Contract: an item with both warning keys parses; an item missing them fails (strict).
- [ ] Step 2: run `npm run test:odoo -- --addons liwan_platform,liwan_api` and `npm -w packages/contracts run test -- src/common/__tests__/platformFeatures.test.ts`; expected FAIL.
- [ ] Step 3: implement `_liwan_validate_warnings(key, item)` and `_liwan_validate_limit_labels(key, item)` called from `_liwan_validate_definitions`, the two serializer keys, the two schema keys.
- [ ] Step 4: same commands; expected PASS.
- [ ] Step 5: commit `feat(platform): let a module declare its switch-off warning`. Orchestrator then runs `python3 tools/api_surface.py` and `python3 -B tools/api_surface.py --check` (expected exit 0) and commits `docs(api): regenerate the surface for feature warnings`.

### Task 6: Applications declare their limit labels and the two channel warnings

Layer: applications `liwan_inbox`, `liwan_pmo`, `liwan_telephony` (each edits only its own registry file, R2/R10). Depends on Task 5. Schema change: none.

**Files:**
- Modify: `odoo-addons/liwan_inbox/models/feature_registry.py`, `odoo-addons/liwan_pmo/models/feature_registry.py`, `odoo-addons/liwan_telephony/models/feature_registry.py`
- Create: `odoo-addons/liwan_inbox/tests/test_feature_declarations.py`, `odoo-addons/liwan_pmo/tests/test_feature_declarations.py`, `odoo-addons/liwan_telephony/tests/test_feature_declarations.py`

Exact copy (entries stay literal dicts; `tools/catalog_check.py` reads them from source):

| Key | `label_ar` | `label_en` |
| --- | --- | --- |
| `inbox.channels` | عدد القنوات | Channels |
| `inbox.messages_out` | الرسائل الصادرة في الشهر | Outbound messages per month |
| `inbox.campaign_recipients` | مستلمو الحملات في الشهر | Campaign recipients per month |
| `projects.max_projects` | عدد المشاريع | Projects |
| `telephony.extensions` | عدد التحويلات | Extensions |

`inbox.whatsapp` declares `off_warning_ar` «تتوقف القناة في الاتجاهين. رسائل العملاء التي تصل أثناء الإيقاف لا تُحفظ، وقد لا يمكن استرجاعها. تبقى المحادثات السابقة قابلة للقراءة.» and `off_warning_en` "The channel stops in both directions. Customer messages that arrive while it is off are not stored and may not be recoverable. Earlier conversations stay readable."

`inbox.tiktok` declares `off_warning_ar` «يتوقف استقبال الرسائل والرد من ليوان، وما يصل أثناء الإيقاف لا يُحفظ. بعد إعادة التشغيل يمكن استيراد جزء منه (محادثات آخر 90 يومًا، وأحدث 20 رسالة في كل محادثة). الرسائل التلقائية التي يرسلها تيك توك، مثل الترحيب، تستمر ما لم توقفها قبل إيقاف الوحدة. تبقى المحادثات السابقة قابلة للقراءة.» and `off_warning_en` "Receiving and replying from LiwanOS stops, and messages that arrive while it is off are not stored. After switching it back on, part of them can be imported (conversations of the last 90 days, the 20 newest messages of each). Automatic messages that TikTok sends itself, such as the welcome, continue unless you turn them off before switching the module off. Earlier conversations stay readable."

- [ ] Step 1: failing tests, one per addon: the feature map gives each key of the table its two labels; in inbox, `inbox.whatsapp` and `inbox.tiktok` carry both warnings and no other inbox module carries one.
- [ ] Step 2: run `npm run test:odoo -- --addons liwan_inbox,liwan_pmo,liwan_telephony`; expected FAIL on the new tests only.
- [ ] Step 3: add the keys to the existing entries.
- [ ] Step 4: same command; expected PASS. Then `python3 -B -m unittest discover -s tools -p 'test_*.py'`; expected OK (the tools tests load addon registry files).
- [ ] Step 5: commit `feat(inbox): label the limits and warn before a channel goes off`, `feat(pmo): label the projects limit`, `feat(telephony): label the extensions limit`.

---

## PR C: Liwan stores, checks and sends line limits (after PR A is merged)

### Task 7: Subscription contracts carry `limits`

Layer: `packages/contracts` (subscriptions). Parallel with Task 8.

**Files:**
- Modify: `packages/contracts/src/subscriptions/index.ts`
- Test: `packages/contracts/src/subscriptions/__tests__/schemas.test.ts`

**Interfaces:**
- Produces: `SUBSCRIPTION_LIMITS` gains `limitValue: 1_000_000_000` and `limits: 50`; `SubscriptionLineLimitsSchema` (record of key, the dotted key rule of `capacityMapSchema`, max 64 characters, to `int` `0..limitValue`, at most `limits` entries); optional `limits` on `SnapshotLineSchema`, `SubscriptionLineSchema` and `SubscriptionLineWriteSchema`. `SubscriptionReviewedLineSchema` is unchanged.

- [ ] Step 1: failing tests: the three schemas keep `limits: { 'inbox.channels': 2 }` and `{}` after parse and parse a line without the key; the write schema refuses `null`, `-1`, `1.5`, `1_000_000_001`, a key with a space around it and 51 entries; `expected_lines` with a `limits` key is refused (strict).
- [ ] Step 2: run `npm -w packages/contracts run test -- src/subscriptions/__tests__/schemas.test.ts`; expected FAIL.
- [ ] Step 3: implement.
- [ ] Step 4: same command; expected PASS.
- [ ] Step 5: commit `feat(subscriptions): add limits to the line contracts`.

### Task 8: `liwan.subscription.line.limits`, the write, the snapshot

Layer: application `liwan_subscriptions` (rank 4). Capability: `subscriptions.manage` on the existing create and lines routes; feature key `subscriptions.enabled` (existing gates, no new route). **Schema change:** new stored column; bump `19.0.1.7.0` to `19.0.1.8.0` and add `migrations/19.0.1.8.0/README.md` in the same commit (no data change: the `-u` load creates an empty column, null means no override, no body and no revision changes).

**Files:**
- Modify: `odoo-addons/liwan_subscriptions/models/subscription_line.py`, `models/subscription_actions.py`, `serializers/parsing.py`, `serializers/subscription.py`, `serializers/snapshot.py`, `__manifest__.py`, `README.md`, `tests/common.py`
- Create: `odoo-addons/liwan_subscriptions/migrations/19.0.1.8.0/README.md`, `odoo-addons/liwan_subscriptions/tests/test_subscription_line_limits.py`

**Interfaces:**
- Produces: field `limits = fields.Json()` (null when there is no override; a JSON map like `options`, because its keys are registry keys and not records, and a child table would add ACLs, rules and a gate for nothing that is queried).
- Produces: `LIMIT_VALUE_MAX = 1_000_000_000`, `LIMITS_MAX = 50`, `check_limits(limits)` (422 on `lines`) in `subscription_line.py`, with an `@api.constrains('limits')` that calls it; `dump_limits(line) -> dict` in `serializers/subscription.py`, used by `dump_line` and `dump_snapshot`.
- Produces: hook `_liwan_check_line_limits(self, variant, limits)` on `liwan.subscription`, called before anything is written for each line whose map is set or changed to a non-empty one, in create and in `_liwan_set_lines`. Here it refuses every map: `invalid('lines', 'setting limits for a line needs the platform extension')`.
- Behaviour in `_liwan_set_lines`: `limits` joins the revision-bumping names; a change of `options` and/or `limits` alone is not stopped by an invoiced first charge; one log row per changed line, `"<code>: limits <old> -> <new>"`, a map shown as sorted `key=value` pairs and an empty one as `default`.

- [ ] Step 1: failing tests in `test_subscription_line_limits.py` (class on `SubscriptionEventsCase`, hook patched open as `common.py` does for options):
  - `test_a_line_without_limits_serves_and_snapshots_as_before`: no `limits` key in `dump_subscription` lines nor in `dump_snapshot` lines; the snapshot dict equals the one built before any limits code path ran (same keys, same values).
  - `test_the_upgrade_changes_no_revision_and_sends_nothing`.
  - `test_a_map_is_stored_served_and_sent`: `{'inbox.channels': 2}` is stored, served and in the snapshot; revision +1; one event.
  - `test_limits_left_out_keep_the_map_and_given_replace_it`, through the route: a lines body without `limits` keeps the map with no bump; a new map replaces it; `{}` clears it, the key leaves both bodies and the revision rises once.
  - `test_zero_is_kept_apart_from_no_override`.
  - `test_a_bad_map_is_refused_and_nothing_is_saved`: `null`, a list, `{'k': -1}`, `{'k': 1.5}`, `{'k': True}`, `{'k': 1_000_000_001}`, `{' k': 1}`, `{'seats': 1}` (no dot), 51 entries: each 422 on `lines`, revision, events and log unchanged.
  - `test_limits_are_refused_without_an_extension` (hook not patched): 422, nothing saved.
  - `test_a_change_of_limits_is_one_log_row_with_the_reason` and `test_a_change_of_limits_needs_a_reason`.
  - `test_an_open_first_invoice_does_not_stop_a_change_of_limits_alone`.
  - `test_a_suspended_or_ended_subscription_keeps_its_limits` (409 `not_editable`).
  - `test_the_machine_identity_does_not_write_limits`.
  - `test_a_removed_line_forgets_its_limits_and_an_added_one_takes_them`.
- [ ] Step 2: run `npm run test:odoo -- --addons liwan_subscriptions`; expected FAIL on the new file only.
- [ ] Step 3: implement field, checks, parsing (`refuse_unknown` gains `'limits'` in `parse_line` only), actions, serializers, version bump, migration README, and a README section "The limits of a line" beside "The modules of a line".
- [ ] Step 4: same command; expected PASS, the existing options tests untouched.
- [ ] Step 5: commit `feat(subscriptions): store and send per-line limit overrides`.

### Task 9: The platform extension accepts registered limits

Layer: vendor addon `vendor/odoo-addons/liwan_platform_center` (rank 7). Depends on Task 8. Schema change: none.

**Files:**
- Modify: `vendor/odoo-addons/liwan_platform_center/models/subscription.py`
- Create: `vendor/odoo-addons/liwan_platform_center/tests/test_subscription_line_limits.py`

**Interfaces:**
- Consumes: hook `_liwan_check_line_limits(self, variant, limits)` (Task 8).
- Produces: the override, without `super()`: a key missing from the registry is 422 `limit_unknown`; a registered boolean is 422 `feature_not_limit`; a registered limit passes. Which application the product sells is not judged here (Odoo holds no such link; the control plane judges it, Task 3).

- [ ] Step 1: failing tests with the probe registry of the options test (`probe.seats` is its limit): `{'probe.seats': 3}` is saved and sent; `{'probe.nothing': 1}` is 422 `limit_unknown`; `{'probe.staff': 1}` is 422 `feature_not_limit`; a refusal leaves revision, events, log and the stored map unchanged; a user without `subscriptions.manage` is refused 403.
- [ ] Step 2: run `npm run test:odoo -- --addons liwan_platform_center`; expected FAIL.
- [ ] Step 3: implement.
- [ ] Step 4: same command; expected PASS. Orchestrator then regenerates `docs/api` (`python3 tools/api_surface.py`, then `--check`, expected exit 0), runs `python3 -B tools/sudo_gate.py` (expected no new site) and `python3 -B tools/arch_policy.py --base origin/main` (expected clean).
- [ ] Step 5: commit `feat(platform): accept registered limits on a subscription line`, then `docs(api): regenerate the surface for line limits`.

---

## PR D: the card (after A, B and C are merged)

### Task 10: Limits block and switch-off warnings in the customer modules card

Layer: vendor web layer (`vendor/web-layer`, folder `platform-center/customers`), implemented by `frontend-theme`. Capability: `subscriptions.manage` to edit (existing), `settings.company.read` for labels and warnings (existing registry read). No new route, no new shared component (so no story), no application named anywhere.

**Files:**
- Create: `vendor/web-layer/app/components/platform-center/customers/moduleLimits.ts`, `vendor/web-layer/app/components/platform-center/customers/CustomerModuleLimits.vue`, `vendor/web-layer/tests/moduleLimits.test.ts`
- Modify: `CustomerModules.vue`, `CustomerModuleLine.vue`, `moduleChoices.ts` (same folder), `vendor/web-layer/i18n/locales/ar/platformCenterModules.json`, `vendor/web-layer/i18n/locales/en/platformCenterModules.json`
- Modify: `vendor/web-layer/app/components/platform-center/customers/profile.ts`; `profileDeliveryConfirmed` must compare the applied policy with each line's `limits` as well as `options`, with a test in `vendor/web-layer/tests/profile.test.ts`.
- Test: `vendor/web-layer/tests/moduleChoices.test.ts`, `vendor/web-layer/tests/moduleRender.test.ts`, `vendor/web-layer/tests/profile.test.ts`

**Interfaces:**
- Consumes: `module_catalog.applications[].limits` (Task 4); `PlatformFeature.off_warning_ar/en` and limit labels (Tasks 5, 6); `SubscriptionLineSchema.limits`, `SubscriptionLineWriteSchema.limits`, `SUBSCRIPTION_LIMITS.limitValue` (Task 7); `state.applied.features` for the number the workspace runs now.
- Produces in `moduleLimits.ts`: `parseLimitInput(text: string): { ok: true; value: number | null } | { ok: false }` (empty is `null`, the override removed; only `/^\d+$/` up to `limitValue` is a number); `limitRows(application, line, delivered, registry)` returning `{ key, label: { ar, en } | null, stored: number | null, current: number | null | undefined, known: boolean }[]` (catalog keys first, then stored keys the catalog does not list, `known: false`); `limitsDraft(stored, edits): Record<string, number>` (the full replacement map); `limitsAmbiguous(entries, applicationId): boolean` (more than one line maps to the application).
- Produces in `moduleChoices.ts`: `moduleDraftLines(lines, changes, limitChanges)` adds `limits` only to a line whose map changed; `moduleContractSupported` also probes `limits` `{}` and `{ 'limit.probe': 1 }` on the read and write schemas; `moduleRegistry` also returns `warnings: Record<string, { ar: string; en: string }>`.
- Locale keys under `platformCenterModules` (ar / en): `limits.title` «الحدود» / "Limits"; `limits.default` «الافتراضي» / "Default"; `limits.current` «المطبّق الآن: {value}» / "Running now: {value}"; `limits.unlimited` «بلا حد» / "Unlimited"; `limits.invalid` «أدخل عددًا صحيحًا من 0 إلى {max}، أو اترك الحقل فارغًا للافتراضي.» / "Enter a whole number from 0 to {max}, or leave it empty for the default."; `limits.ambiguous` «أكثر من بند يشتري هذا التطبيق، فلا تُعدَّل حدوده من هنا.» / "More than one line buys this application, so its limits are not edited here."; `limits.unknown` «حد {key}» / "Limit {key}". No other key changes.

Behaviour the tests pin: the block shows under an application line when the application lists limits, also while its modules are off; a row shows the registry label, or its key when there is none; the field is empty with placeholder «الافتراضي» when there is no override; a stored number survives switching a module off in the same save; limits save through the same button, reason, re-read and `SubscriptionSetLinesSchema` body as modules; lowering a limit asks for no confirmation; the card stays editable when an application has limits and no modules (today's `modules` read-only reason no longer applies then); the removal confirmation lists each removed module and, under it, its warning in the current locale.

- [ ] Step 1: failing unit tests in `moduleLimits.test.ts`: `parseLimitInput` gives `{ ok: true, value: null }` for `''`, `0` for `'0'`, `1000000000` for `'1000000000'`, and `{ ok: false }` for `'١٠'`, `'1.5'`, `'-1'`, `'1e3'`, `' 5 '`, `'1000000001'`; `limitRows` builds rows from data only (an application `x` with `limits: ['x.seats']` and no registry label is labelled by key; no application id appears in the source); a stored `{ 'x.gone': 4 }` appears with `known: false`; `limitsDraft({ a: 1, gone: 4 }, new Map([['a', null], ['b', 0]]))` is `{ b: 0, gone: 4 }`; `limitsAmbiguous` is true for two lines of one application.
- [ ] Step 2: failing tests in `moduleChoices.test.ts`: `moduleDraftLines` leaves `limits` off unchanged lines and sends the full map on a changed one (`{}` when the last override is cleared); `moduleContractSupported` is false with a write schema that strips `limits`; `moduleRegistry` returns the warning of a module that declares one and none otherwise.
- [ ] Step 3: failing render tests in `moduleRender.test.ts`, Arabic locale and `dir="rtl"`: one input per limit row with the number input `dir="ltr"`; no input (text only) when `editing` is false or the user lacks `subscriptions.manage`; the ambiguous note and no input for two lines of one application; the confirmation of a removed `inbox.whatsapp` shows its Arabic warning under the module name; with an empty registry it shows the key and no warning text.
- [ ] Step 4: run `npm -w vendor/web-layer run test`; expected FAIL on the new cases.
- [ ] Step 5: implement `moduleLimits.ts`, `CustomerModuleLimits.vue` (inside the line's `SharedSubCard`, existing `UFormField`/`UInput`, logical spacing classes only), the wiring in `CustomerModuleLine.vue` and `CustomerModules.vue` (a `limitChanges` map beside `changes`, included in `dirty`, `preview`, `close` and the save body), and the locale keys in both files.
- [ ] Step 6: run `npm -w vendor/web-layer run test && npm -w vendor/web-layer run lint`; expected PASS and exit 0. Then `python3 -B tools/ui_policy.py`; expected clean.
- [ ] Step 7: commit `feat(web): edit customer limits and show module warnings`.

---

## Re-check once PR 1574 is on main

- `odoo-addons/liwan_subscriptions/__manifest__.py`: `main` is at `19.0.1.6.0` today and PR 1574 brings `19.0.1.7.0`. Task 8 takes the next free number; if it is not `19.0.1.8.0`, rename the migration directory to match. `npm run wt -- check` must show no second lane changing that addon's `migrations/`.
- No control-plane migration is planned: confirm the newest `apps/control-plane/src/migrations/schema_*.sql` still matches `SCHEMA_VERSION` in `billing-archive/registry.ts` and that `billing_source_subscriptions.snapshot` is still `jsonb`.
- `COMPILER_VERSION` is still `commercial-compiler/5` and `compileEntitlements` still accepts an application's own limit keys in `limits` (`limitScopes`).
- Paths and names this plan edits still exist as read: `vendor/web-layer/app/components/platform-center/customers/{CustomerModules.vue,CustomerModuleLine.vue,moduleChoices.ts}`, `moduleContractSupported`, `platformSubscriptionApplicationSchema`, `_liwan_check_line_options` in `liwan_subscriptions` and its override in `vendor/odoo-addons/liwan_platform_center/models/subscription.py`, `tests/common.py` hook patch.
- The five limit keys and the `inbox.whatsapp`/`inbox.tiktok` modules are still declared as read (`liwan_inbox`, `liwan_pmo`, `liwan_telephony` registries) and still in `deploy/catalog/solutions/platform_v5.json` with no ceiling.
- `docs/api/openapi.json` is regenerated against the new `main`, never merged by hand.
- `python3 -B tools/arch_policy.py --base origin/main` and `python3 -B tools/git_policy.py --base origin/main` are clean on each branch before its push.
