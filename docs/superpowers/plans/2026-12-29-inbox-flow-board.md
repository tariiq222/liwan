# Inbox Auto-Reply Flow Board Implementation Plan

> **For agentic workers:** Use the subagent-driven-development skill, task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/inbox/rules` becomes one board that shows and edits the whole incoming-message journey, built on a shared flow-board pattern that replaces `SharedFlowTree`.

**Architecture:** A presentational `SharedFlowBoard` in `packages/ui` (pan, zoom, free placement, system-drawn connectors, docked panel slot) knows nothing of the inbox. `liwan_inbox` gains one typed table and three routes for node positions (layout only). The inbox board in `apps/web` is a node registry plus one content component and one panel per node kind; every existing endpoint and the rule engine stay as they are.

**Tech Stack:** Odoo 19 (`liwan_inbox`), zod contracts (`packages/contracts`), Nuxt 4 + Nuxt UI (`apps/web`, `packages/ui`), vitest, Playwright mock specs. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-29-inbox-flow-board-design.md` (owner approved 2026-12-29). Mockup, tab "الهجين": a throwaway working file outside the repository (`.scratch/inbox-canvas/mockup.html`), interaction reference only.

Path shorthands: `WEB` = `apps/web/app`, `ADDON` = `odoo-addons/liwan_inbox`, `UI` = `packages/ui`.

## Global Constraints

- Four checks. Options as settings: nothing new varies; the board edits existing settings; node positions are layout, per company. Links: one, the opportunity node of the `liwan_crm_inbox` bridge, drawn only when `crm.enabled` and `inbox.enabled` are both on, through the bridge's existing web precedent (component in `WEB/components/inbox/`, top-level composable `WEB/composables/useInboxChannelOpportunityMode.ts`, bridge routes only); no CRM import (R3). Base and modules: a node follows the module that owns it (table in Task 3); a node whose module is off is not drawn and its routes stay gated on the server. Architecture: board in `packages/ui` (UI1: no app, contract or addon import), node content and panels in `WEB/components/inbox/board/`, positions in `liwan_inbox`; replaced pages are deleted with tests, stories and unused locale keys; a new node kind is one registry entry, one content component and one panel.
- No change to rule evaluation: order, `stop`, conditions, working hours and auto-assignment keep their meaning. Positions never reach the engine.
- No free wiring, no agent step, no other application, no HR-department link and no HR-owned working time (later `liwan_hr_inbox` bridge). No model rename (`liwan.inbox.department` stays; the modules split owns it).
- Every write goes through today's routes and capabilities. This plan widens no capability; the only new routes are the three layout routes of Task 2.
- A user who cannot read a node's data (its read route needs a capability they lack) sees the node as a locked title with no panel; a user who can read but not manage sees a read-only panel and cannot drag that node.
- Visible Arabic term: «فريق» for the group that receives conversations, «الصندوق العام» for the end node. Nav and page title: «الرد الآلي» (the approved mockup's header).
- DESIGN.md: logical CSS only, tokens only, no `<style>` block, no overlay beyond section 5's list (the panel is docked, not `UModal`/`USlideover`), `useHydrated()` on first-click controls, `$t()` strings, `SharedInlineConfirm` for deletes, `SharedUnsavedChanges` for drafts.
- Odoo: `type='json2'`, `auth='user'`, `api_handler`, `{items, total}` lists, structured errors, no `sudo()`, current company only; tests on a scratch database through `npm run test:odoo`, never `liwan_dev` or `odoo19`.
- Heavy commands outside the npm scripts run through `python3 -B tools/test_slot.py -- <command>`. Web type check is `npm -w apps/web run lint`.
- Commit subjects `type(scope): subject`, 72 characters at most; implementers do not commit, the orchestrator does.

## Delivery, order and the modules split

| PR | Branch | Tasks | Size and path | Wait for the `inbox-modules` split? |
| --- | --- | --- | --- | --- |
| A | `web-inbox-flow-board` | 1 | Ordinary | No. It touches only `packages/ui`, one story, `tools/ui_policy.py`, DESIGN.md sections 5 and 6 and `docs/design-system/components.md`; the split edits none of them. The branch also carries the design and this plan. |
| B | `inbox-board-layout` | 2 | Sensitive (schema, authorization, isolation): worker, tester, critical reviewer; own PR | Yes. The split holds `ADDON/__manifest__.py` at `19.0.1.35.0` with `migrations/19.0.1.35.0/` uncommitted in its lane (`npm run wt -- check` refuses two lanes on one addon's `migrations/`), and it edits `security/ir.model.access.csv`, `security/inbox_rules.xml` and `docs/api/*.json`. |
| C | `inbox-flow-board` | 3 to 8 | Ordinary, large; one PR, one commit per task | Yes, and for PRs A and B. The split edits the same files (`modules/inbox/manifest.ts`, `InboxRuleForm.vue`, `InboxDepartmentForm.vue`, `InboxPolicyCard.vue`, `working-hours.vue`, `channels/[id]/index.vue`, `InboxChannelTabs.vue`, `inbox.json`, the inbox mock) and defines the keys the node gates read (`inbox.team`, `inbox.tiktok`). |

A and B can run in parallel with each other (disjoint files). Tasks 3 to 8 run one after another: each edits the same shared test and registry files (`writableControls.test.ts`, `InboxSettingsLists.test.ts`, `manifest.ts` and its tests, `settings/apps/inbox.vue`, the two board locale files), and each leaves the app working. If the split's second PR (HR bridge, its Task 8C) merges before Task 6, Task 6 carries `InboxAgentHrShifts` into `InboxBoardMemberHours`; otherwise that session mounts it there.

## Decisions the spec left to this plan

1. Positions: one table `liwan.inbox.board.node`; a fixed node is a row with `key`, a rule group is a row with `rule_id`. The server stores keys without knowing node kinds, so the web registry stays the single list of nodes. Coordinates are logical integers: `x` is the offset of the node's centre from the board axis, positive toward the inline end; `y` is the top edge. The board mirrors `x` by direction, so Arabic and English see mirrored drawings.
2. Who opens the board and who writes positions: see open question 3; the plan follows its default.
3. Welcome, away and survey belong to `inbox.automation` after the split (the split's ownership table gives it "rules, channel automation").
4. Creating a rule is `POST /rules` then `POST /rules/reorder` with the new id placed after `after`; no server change.
5. TikTok shortcuts keep their per-item save (each item is its own audited request); every other panel is one draft with Save and Cancel, the opportunity mode included.
6. The team panel leaves no placeholder element for HR: members and member hours are their own small components, which the later bridge task wraps or replaces.

## Review Focus

1. Another manager deletes or reorders a rule while the board is open: a reorder that the server refuses (`ids must list every rule exactly once`) refetches the rules, redraws, and tells the user; nothing is lost silently (Task 3).
2. A deep link to a node that is absent, hidden by the channel picker, gated off or not readable (`?node=rule-999.when`, `?node=department-4` with team off, unknown `?channel=`): the board opens with no panel and the query is cleaned with `replace`; no error page (Task 3).
3. An unsaved panel draft meets a selection change, a drag, a port reorder, a channel change or browser Back: each asks first; switching between the three tabs of the same rule does not ask (Tasks 1, 3, 4).
4. Rule create succeeds but the reorder call fails: the saved rule is selected, the user is told the position was not applied, and a second Save sends a PATCH, never a second POST (Task 4).
5. A stored position for a node that is no longer drawn, or two managers moving different nodes at once: unknown keys are ignored when drawing and when fitting the view; a PATCH of one node leaves every other row untouched (Tasks 1, 2).

---

### Task 1: Shared flow board, DESIGN.md pattern, removal of `SharedFlowTree`

**PR A. Layer:** shared UI (`packages/ui`). **Size:** ordinary. **Gates, settings, schema:** none. **Waits:** nothing.

**Files:**
- Create: `UI/app/components/shared/data/FlowBoard.vue`, `UI/app/utils/flowBoard.ts`, `UI/app/composables/useFlowBoardView.ts`, `apps/web/stories/shared/FlowBoard.stories.ts`
- Test: create `UI/app/utils/__tests__/flowBoard.test.ts`, `UI/test/flowBoard.test.ts`; modify `UI/app/components/shared/form/__tests__/UnsavedChanges.test.ts`
- Modify: `UI/app/components/shared/form/UnsavedChanges.vue`, `UI/app/assets/css/components.css` (board geometry classes), `UI/i18n/locales/{ar,en}/ui.json` (zoom in, zoom out, fit, arrange, add step, port hint), `tools/ui_policy.py` (both lists that name `FlowTree` name `FlowBoard`), `DESIGN.md` (sections 5 and 6 only), `docs/design-system/components.md` (the `FlowTree` row becomes the `FlowBoard` row)
- Delete: `UI/app/components/shared/data/FlowTree.vue`, `UI/test/flowTree.test.ts`, `apps/web/stories/shared/FlowTree.stories.ts`

**Interfaces (produces):**
- `FlowBoardNode { id: string; kind: string; label: string; fixed?: boolean; muted?: boolean; port?: boolean; target?: boolean }` (`fixed`: not draggable; `port`: has a lower port to drag from; `target`: accepts a port drop). Array order is the keyboard order.
- `FlowBoardEdge { from: string; to: string; label?: string; addLabel?: string }` (`addLabel` draws the plus button on that connection). `FlowBoardPoint { x: number; y: number }` as in decision 1.
- Props: `nodes`, `edges`, `positions: Record<string, FlowBoardPoint>`, `label: string`, `readonly?: boolean`, `highlighted?: readonly string[] | null`. Model: `v-model:selected: string | null`, controlled: a caller that refuses leaves the value and the board keeps focus where it was.
- Emits: `move: [id: string, point: FlowBoardPoint]` (once, on drop), `connect: [from: string, to: string]`, `add: [edge: { from: string; to: string }]`, `arrange: []`. Exposes `fit(): void`.
- Slots: `node { node, selected: string | null, highlighted: boolean, stop: (id: string) => Record<string, unknown> }` (bind `stop(id)` on any element that should be a focus stop and open a panel; a node with no `stop` call is one stop itself), `panel { close: () => void }` (rendered docked while `selected` is set), `toolbar`, `bar`, `empty`.
- `UI/app/utils/flowBoard.ts`: `resolvePositions(order: readonly string[], sizes: Readonly<Record<string, FlowBoardSize>>, stored: Readonly<Record<string, FlowBoardPoint>>, gap?: number): Record<string, FlowBoardPoint>`; `connectorPath(from: FlowBoardRect, to: FlowBoardRect): string`; `fitView(rects: readonly FlowBoardRect[], viewport: FlowBoardSize, panelWidth: number): FlowBoardView`; `zoomAt(view: FlowBoardView, factor: number, at: FlowBoardPoint): FlowBoardView`; `toPhysicalX(x: number, direction: 'rtl' | 'ltr'): number`. Constants from the mockup: `FLOW_BOARD_GAP = 64`, `FLOW_BOARD_DRAG_THRESHOLD = 4`, `FLOW_BOARD_MIN_ZOOM = 0.4`, `FLOW_BOARD_MAX_ZOOM = 1.6`.
- `SharedUnsavedChanges`: new prop `sameDraft?: (to, from) => boolean` (a same-path update it accepts is not a departure) and exposed `confirmDiscard(): Promise<boolean>` (true at once when clean; otherwise the reader's choice in the same dialog).

**Behaviour the tests pin:** pointer events (mouse, touch, pen) with capture; wheel pans, ctrl or meta wheel and two-pointer pinch zoom; background drag pans; an unplaced node hangs under its predecessor in `nodes` order, centred on it; below 768px `stored` is ignored and the panel takes the full width; reduced motion removes transitions.

- [ ] **Step 1: Write the failing util tests** in `UI/app/utils/__tests__/flowBoard.test.ts`:
  - `places unplaced nodes in one column`: order `a,b,c`, heights 40, no stored → `y` of `0, 104, 208`, every `x` is `0`.
  - `hangs an unplaced node under a stored predecessor`: stored `b = {x: 300, y: 500}` → `c = {x: 300, y: 604}`.
  - `ignores a stored position whose node is not drawn`: a stored key outside `order` is absent from the result.
  - `mirrors x by direction`: `toPhysicalX(120, 'rtl') === -120`, `toPhysicalX(120, 'ltr') === 120`.
  - `clamps zoom`: `zoomAt` never leaves `0.4..1.6`; `fitView` never returns a scale above `1` and frames only the given rects.
- [ ] **Step 2: Write the failing component tests** in `UI/test/flowBoard.test.ts` (host renderer, as the deleted tree suite did):
  - `is one named region with a single tab stop that walks the stops in node order`.
  - `Enter or Space on a stop asks to select it, and a refusing caller keeps selection and focus`.
  - `Escape closes the panel and returns focus to the stop that opened it`.
  - `a pointer move under 4px is a click; past it emits move once with rounded logical coordinates and selects nothing`.
  - `a drag from a port onto a target emits connect; a drop anywhere else emits nothing`.
  - `the plus on an edge emits add with that edge`.
  - `readonly: no drag, no port, no plus, and stops still open the panel`.
  - `below 768px stored positions are ignored and the panel is full width`.
  - `nothing is draggable and every button is disabled before hydration`.
  - `highlighted dims every node outside the set`.
  - In `UnsavedChanges.test.ts`: `a same-path update the caller names the same draft is not a departure`; `confirmDiscard resolves true when clean and with the reader's choice when dirty`.
- [ ] **Step 3: Run them.** `python3 -B tools/test_slot.py -- npm -w packages/ui run test -- flowBoard UnsavedChanges`. Expected: FAIL, modules not found.
- [ ] **Step 4: Implement** the utils, `useFlowBoardView(viewport: Ref<HTMLElement | null>): { view: Ref<FlowBoardView>; fit: () => void; zoomBy: (factor: number) => void }`, the component and the two `SharedUnsavedChanges` additions. Node placement uses `transform`, sizes come from one `ResizeObserver`, connectors are one SVG layer.
- [ ] **Step 5: Story and registration.** `FlowBoard.stories.ts` with `storyContext('unused', …)` and five stories: default Arabic, panel open, readonly, highlighted path, phone width. Replace `FlowTree` by `FlowBoard` in both `tools/ui_policy.py` lists.
- [ ] **Step 6: DESIGN.md and the index.** Section 5: replace the `SharedFlowTree` exception with the named pattern «لوحة المسار»: a step is edited in a panel docked inside the board, not an overlay, with explicit Save and Cancel, draft protection and a `?node=` link. Section 6: replace the «المخطط» bullet: when a page uses the board (a page that shows what the system does automatically, step by step), free placement with system-drawn connections, zoom range, column layout under 768px, keyboard rules, no graph library. Update the `components.md` row with the props, events and slots above.
- [ ] **Step 7: Delete** the three `FlowTree` files.
- [ ] **Step 8: Check.** `npm -w packages/ui run test && python3 -B tools/ui_policy.py && npm -w apps/web run lint`. Expected: all exit 0, the `flowBoard` suites pass, no `flowTree` suite exists, `rg -n "FlowTree" DESIGN.md docs tools packages apps/web --glob '!node_modules' --glob '!docs/superpowers/**'` prints nothing. `apps/vendor-admin` lint and the RTL story run are left to CI.
- [ ] **Step 9: Commit.** `feat(web): add the shared flow board and remove the flow tree`

---

### Task 2: Node position storage and API

**PR B. Layer:** application addon `liwan_inbox`, contracts namespace `inbox`. **Size:** sensitive. **Waits:** the split's modules PR merged into `main`.

**Files:**
- Create: `ADDON/models/board_node.py`, `ADDON/controllers/board.py`, `ADDON/serializers/board.py`, `ADDON/migrations/<version>/README.md`, `packages/contracts/src/inbox/board.ts`
- Test: create `ADDON/tests/test_board_layout.py`, `packages/contracts/src/inbox/__tests__/board.test.ts`; modify `ADDON/tests/test_demo_read_only.py` and `ADDON/tests/test_company_isolation.py` (their route tables gain the three routes)
- Modify: `ADDON/__manifest__.py`, `ADDON/models/__init__.py`, `ADDON/controllers/__init__.py`, `ADDON/security/ir.model.access.csv`, `ADDON/security/inbox_rules.xml`, `ADDON/models/tenant_export.py` (the model joins the technical models: layout, not tenant data), `packages/contracts/src/inbox/index.ts` (one export line), `docs/api/openapi.json` and `docs/api/route-capabilities.json` (regenerated), `e2e/scenarios/inbox.md` (rows for the three routes)

**Schema.** Version: the addon's version on `main` plus one in Y (`19.0.1.36.0` when the split merged as `19.0.1.35.0`). A new table only, so `migrations/<version>/README.md` is one sentence saying no existing data changes. Model `liwan.inbox.board.node`, `_liwan_scope = 'company'`:

| Field | Type | Rule |
| --- | --- | --- |
| `company_id` | Many2one `res.company`, required, indexed, cascade | default current company |
| `key` | Char | fixed node; matches `^[a-z][a-z0-9_]{0,31}$` |
| `rule_id` | Many2one `liwan.inbox.rule`, indexed, cascade | rule group; same company as the row |
| `x`, `y` | Integer, required | each within `-20000..20000` |

Constraints: exactly one of `key` and `rule_id`; unique `(company_id, key)` where `key` is set; unique `rule_id` where set; at most 64 keyed rows per company. ACL: full rights for `group_cap_inbox_automation_manage`, `group_cap_inbox_settings_manage`, `group_cap_inbox_channels_manage`; one multi-company record rule like the rule model's.

**Interfaces (produces):**
- `GET /api/v1/inbox/board/layout` → `{items: InboxBoardNode[], total}`. `PATCH /api/v1/inbox/board/layout` with `{nodes: InboxBoardNode[]}` (1 to 100) upserts those nodes only and returns the whole layout. `DELETE /api/v1/inbox/board/layout` → 204, removes the current company's rows.
- Gates: `inbox.enabled` (`read` for GET, `write` for the other two) and any of `inbox.automation.manage`, `inbox.settings.manage`, `inbox.channels.manage`. Refusals: 403 `forbidden`, 403 `feature_not_included`, 422 `invalid` with `field`. A `rule_id` the caller cannot read, in this or another company, is the same 422 as a missing one.
- `packages/contracts/src/inbox/board.ts`: `InboxBoardNodeSchema` = strict `{ key: string | null, rule_id: Id | null, x: int, y: int }` with the key pattern, the bounds and "exactly one of key and rule_id"; `InboxBoardLayoutSchema = list(InboxBoardNodeSchema)`; `InboxBoardLayoutPatchSchema` = strict `{ nodes: InboxBoardNodeSchema[] }` (1..100); types `InboxBoardNode`, `InboxBoardLayout`, `InboxBoardLayoutPatch`.

- [ ] **Step 1: Write the failing Odoo tests** in `tests/test_board_layout.py` (`AutomationCase`, `post_install`):
  - `test_layout_is_empty_until_a_node_moves`: GET → `{'items': [], 'total': 0}`.
  - `test_patch_upserts_and_returns_the_whole_layout`: PATCH `hours` and one rule → 200 with both; a second PATCH of `hours` alone keeps one `hours` row with the new point and leaves the rule row unchanged.
  - `test_deleting_a_rule_deletes_its_position`.
  - `test_delete_clears_only_the_current_company`: rows of a second company survive.
  - `test_invalid_nodes_are_refused`: key `Hours!`, `x = 20001`, both owners, neither owner, 101 nodes, a 65th keyed row → each 422 `invalid`, nothing written.
  - `test_a_rule_of_another_company_is_refused_like_a_missing_one`: same status and code for both.
  - `test_a_reader_without_a_manage_capability_is_forbidden`: an agent with `inbox.conversations.read` gets 403 on all three.
  - `test_each_manage_capability_may_write`: one user per capability, each PATCH is 200.
  - `test_positions_never_change_the_rule_order_or_the_dry_run`: after a PATCH that reverses the rules' `y`, `GET /rules` order and `POST /rules/test` output are identical to before.
  - `test_inbox_off_refuses`: with `inbox.enabled` off, 403 `feature_not_included`.
- [ ] **Step 2: Write the failing contract test** `board.test.ts`: accepts `{key:'hours',rule_id:null,x:0,y:0}` and `{key:null,rule_id:12,x:-5,y:9}`; rejects both owners, neither, `key: 'Rule-1'`, `x: 20001`, an extra field, an empty `nodes`.
- [ ] **Step 3: Run.** `npm run test:odoo -- --addons liwan_inbox` and `npm -w packages/contracts run test`. Expected: the new tests FAIL (404 on the routes, missing module).
- [ ] **Step 4: Implement** the model, `dump_board_node(node) -> dict`, the controller (parsing with the addon's `check_fields` and `reject`), the ACL and rule rows, the contract file, the technical-model entry and the two route tables.
- [ ] **Step 5: Regenerate.** `python3 tools/api_surface.py`, then add the scenario rows.
- [ ] **Step 6: Check.** `npm run test:odoo -- --addons liwan_inbox && npm -w packages/contracts run test && python3 tools/api_surface.py --check && python3 -B tools/arch_policy.py --base origin/main`. Expected: 0 failures, exit 0 each, no new `sudo()` case and no baseline change.
- [ ] **Step 7: Commit.** `feat(inbox): store flow board node positions`

---

### Task 3: Board foundation and page

**PR C. Layer:** `apps/web`, inbox folders. **Size:** ordinary. **Waits:** PRs A and B and the split merged.

**Files:**
- Create: `WEB/composables/inbox/inboxBoardNodes.ts`, `inboxBoardOrder.ts`, `useInboxBoardLayout.ts`; `WEB/components/inbox/board/InboxBoard.vue`, `InboxBoardPanelFrame.vue`, `InboxBoardNodeTitle.vue`; `apps/web/i18n/locales/{ar,en}/inbox-board.json` (top key `inboxBoard`, as `hr-payroll.json` does)
- Test: create `WEB/composables/inbox/__tests__/inboxBoardNodes.test.ts`, `inboxBoardOrder.test.ts`, `WEB/components/inbox/board/__tests__/InboxBoard.test.ts`; modify `WEB/modules/inbox/__tests__/manifest.test.ts`, `sidebar.test.ts`, `WEB/components/inbox/__tests__/writableControls.test.ts`, `InboxAutomationScripts.test.ts` (the rules-section cases go), `WEB/composables/inbox/__tests__/inboxMockContract.test.ts` (the mock's layout routes parse with `InboxBoardLayoutSchema`)
- Modify: `WEB/pages/inbox/rules/index.vue` (the board), `WEB/modules/inbox/manifest.ts`, `WEB/modules/inbox/sidebar.ts`, `apps/web/e2e/inbox-ui-preview-data.mjs` (the three layout routes), `apps/web/stories/shared/FlowBoard.stories.ts` (`storyContext` names the page)
- Delete: `WEB/pages/inbox/rules/new.vue`, `WEB/pages/inbox/rules/[id].vue`, `WEB/components/inbox/InboxRulesSection.vue`

**Node registry (`inboxBoardNodes.ts`), in drawing order.** Read the final keys from `main`; the table states the split's spec.

| Unit id (also the layout `key`) | Stops (`?node=`) | Drawn when | Read needs | Manage needs |
| --- | --- | --- | --- | --- |
| `start` | `start` | always | channel list | `inbox.channels.manage` (channel's default team, with `inbox.team`) |
| `tiktok` | `tiktok` | channel kind `tiktok` and `inbox.tiktok` | `inbox.channels.manage` | same |
| `opportunity` | `opportunity` | `crm.enabled`, a channel is picked | `inbox.channels.manage` and `crm.settings.manage` | same |
| `hours` | `hours`, `welcome`, `away` | hours: any of `inbox.automation`, `inbox.campaigns`, `inbox.team`; `welcome`, `away`: `inbox.automation` and a channel | hours: `inbox.automation.manage` or `inbox.settings.manage`; messages: `inbox.automation.manage` | same |
| `rule-<id>` (layout `rule_id`) | `rule-<id>.when`, `.then`, `.after` | `inbox.automation`; rule has no channel or the picked one | `inbox.automation.manage` | same |
| `new` (never stored) | `new` with `after=<rule id>`, absent = first | while a draft exists | | `inbox.automation.manage` |
| `distribution` | `distribution` | `inbox.team` | `inbox.settings.manage` | same |
| `general` | `general`, `department-<id>`, `department-new` | always; team stops need `inbox.team` | team list: any inbox reader | `inbox.settings.manage` |
| `alert` | `alert` | `inbox.automation` | `inbox.settings.manage` | same |
| `autoclose` | `autoclose` | always | `inbox.settings.manage` | same |
| `survey` | `survey` | `inbox.automation` and a channel | `inbox.automation.manage` | same |

**Interfaces (produces):**
- `InboxBoardContext { features: (key: string) => boolean; can: (capability: string) => boolean; channel: InboxChannelWork | null; rules: readonly InboxRule[]; draftAfter: number | null | undefined }` (`undefined`: no draft).
- `boardUnits(ctx: InboxBoardContext): InboxBoardUnit[]` where `InboxBoardUnit extends FlowBoardNode { stops: readonly string[]; state: 'open' | 'readonly' | 'locked'; component: string }`; `boardEdges(units, ctx): FlowBoardEdge[]` (plus button after `hours` and after every rule when rules are manageable; the edge under a rule is labelled by its `stop`); `unitOfStop(stop: string): string`; `parseNodeQuery(query: LocationQuery, units): { stop: string | null; after: number | null; channelId: number | null }`.
- `inboxBoardOrder.ts`: `connectOrder(ids: readonly number[], from: number | 'hours', to: number | 'distribution'): number[] | null` (rule `to` moves right after `from`; `from: 'hours'` makes it first; `to: 'distribution'` makes `from` last; `null` when nothing changes); `insertAfter(ids: readonly number[], id: number, after: number | null): number[]`. Both work on every rule of the company, hidden ones included.
- `useInboxBoardLayout()`: `{ positions: ComputedRef<Record<string, FlowBoardPoint>>, move(unitId, point), arrange(), isPending }` over the Task 2 routes (unit `rule-12` maps to `{rule_id: 12}`), optimistic with rollback.
- Component convention: `InboxBoard.vue` resolves a unit's content from `WEB/components/inbox/board/nodes/<component>.vue` and a stop's panel from `WEB/components/inbox/board/panels/<component>.vue` through `import.meta.glob`; a missing content file or a `locked` unit renders `InboxBoardNodeTitle` (title and condition line from the registry). Content props: `{ unit, channelId, highlighted, stop }`. Panel props: `{ stop: string; channelId: number | null; readonly: boolean }`, emits `update:dirty` and `close`, and renders inside `InboxBoardPanelFrame` (props `title`, `readonly`, `dirty`, `pending`, `canSave`; slots default, `header`, `footer-start`; emits `save`, `cancel`, `close`).
- Page: the channel picker sits in the board's `toolbar` slot and writes `?channel=<id>` (absent: the first channel of `GET /api/v1/inbox/channels/work`, or of `GET /api/v1/inbox/channels` for a user who holds only `inbox.channels.manage`; no channel: channel nodes are not drawn and the tester is off), `?node=`, `?after=`. Selection is a route push; `SharedUnsavedChanges` runs with `guard-route-updates` and `sameDraft` = same unit; `move`, `connect`, `arrange` and a channel change call `confirmDiscard()` first.
- Manifest: `/inbox/rules` needs `inbox.enabled` and any of the three manage capabilities (nav, context link, landing, `routeCapabilities`); no automation sub-feature on the route.

- [ ] **Step 1: Write the failing tests.**
  - `inboxBoardNodes.test.ts`: `draws the units in engine order for a WhatsApp channel` (ids exactly `start, opportunity, hours, rule-1, rule-2, distribution, general, alert, autoclose, survey` with everything on); `adds tiktok only for a TikTok channel`; `hides a rule bound to another channel and keeps channel-less rules`; `drops every unit whose module is off` (one case per row of the table); `marks a unit readonly without its manage capability and locked without its read capability`; `parses rule-12.when, department-4, new with after, and returns no stop for an absent, hidden or gated node`.
  - `inboxBoardOrder.test.ts`: `connectOrder([1,2,3], 1, 3)` → `[1,3,2]`; `([1,2,3], 'hours', 3)` → `[3,1,2]`; `([1,2,3], 1, 'distribution')` → `[2,3,1]`; `([1,2,3], 1, 2)` → `null`; `insertAfter([1,2,3], 9, 1)` → `[1,9,2,3]`; `insertAfter([1,2,3], 9, null)` → `[9,1,2,3]`.
  - `InboxBoard.test.ts`: `a drop writes the position at once and rolls back on error`; `a port drop sends every rule id, hidden ones included`; `a refused reorder refetches the rules and shows the error` (Review Focus 1); `a link to a missing node opens no panel and cleans the query` (Review Focus 2); `with a dirty panel a drag, a port drop, arrange and a channel change ask first` (Review Focus 3); `a readonly unit is not draggable`.
  - `manifest.test.ts`: `/inbox/rules` opens for a settings manager with automation off and stays closed for an agent; `/inbox/rules/new` and `/inbox/rules/4` are no longer routes.
- [ ] **Step 2: Run.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- inboxBoard InboxBoard modules/inbox`. Expected: FAIL.
- [ ] **Step 3: Implement** the three composables, the three components, the page, the manifest and sidebar entries, the mock routes and the locale file (board chrome, every unit's title and condition line, the locked hint).
- [ ] **Step 4: Delete** the two pages and `InboxRulesSection.vue`; drop their rows from `writableControls.test.ts`.
- [ ] **Step 5: Check.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- inboxBoard InboxBoard modules/inbox writableControls && npm -w apps/web run lint`. Expected: PASS, exit 0.
- [ ] **Step 6: Commit.** `feat(inbox): open the message journey as one board`

---

### Task 4: Rule groups, the rule panel and the tester

**PR C. Size:** ordinary. **Gates:** `inbox.automation` + `inbox.automation.manage`; the inline new tag needs `inbox.settings.manage` (its route's capability).

**Files:**
- Create: `WEB/components/inbox/board/nodes/Rule.vue`, `panels/Rule.vue`, `InboxBoardRuleWhen.vue`, `InboxBoardRuleThen.vue`, `InboxBoardRuleAfter.vue`, `InboxBoardTester.vue`, `InboxTagCreate.vue` (in `WEB/components/inbox/`, used here and by `InboxTagsSection.vue`), `WEB/composables/inbox/inboxBoardTest.ts`
- Move into them, then delete: `WEB/components/inbox/InboxRuleForm.vue`, `InboxRuleTester.vue` and `__tests__/InboxRuleForm.test.ts`
- Test: create `WEB/components/inbox/board/__tests__/InboxBoardRule.test.ts`, `InboxBoardTester.test.ts`, `WEB/composables/inbox/__tests__/inboxBoardTest.test.ts`; modify `writableControls.test.ts`, `InboxAutomationScripts.test.ts` (the tester cases move to `InboxBoardTester.test.ts`)
- Modify: `InboxBoard.vue` (tester in the `bar` slot, highlights), `InboxTagsSection.vue` (uses `InboxTagCreate`), `inbox-board.json`

**Interfaces:** consumes Task 3's panel and content contracts, `insertAfter`, `moveRuleId` (existing). Produces `testHighlights(result: InboxRuleTestResult, rules: readonly InboxRule[]): string[]` (`start`, `hours`, `welcome` or `away` per `auto_message`, every matched `rule-<id>`, then `distribution` and `general` unless a matched rule set a team).

- [ ] **Step 1: Write the failing tests.**
  - `InboxBoardRule.test.ts`: `the group shows when, then, after and a team card; an empty card opens the then tab`; `one draft across the three tabs: switching tabs keeps edits and asks nothing`; `Save is off until the draft has a condition and one action`; `a new rule posts once, then reorders with its id right after "after"`; `when the reorder fails the saved rule is selected, the user is told, and the next Save is a PATCH` (Review Focus 4); `move up and move down send the full id list`; `delete asks inline and closes the panel`; `the new-tag field shows only with inbox.settings.manage and selects the created tag`; `readonly shows every field disabled and no Save`.
  - `inboxBoardTest.test.ts`: `lights welcome inside hours and away outside`; `lights matched rules only`; `ends at general unless a matched rule moved the conversation`.
  - `InboxBoardTester.test.ts`: `keeps the three modes`; `sends the board's channel, and "at" as null by default or the picked moment in UTC`; `is off without a channel`.
- [ ] **Step 2: Run.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- InboxBoardRule InboxBoardTester inboxBoardTest`. Expected: FAIL.
- [ ] **Step 3: Implement** by moving the form's sections into the three tab components and the tester into the bar; the panel header holds name, active switch and channel, the footer delete and the two move actions.
- [ ] **Step 4: Check.** Same command plus `InboxSettingsLists writableControls`, then `npm -w apps/web run lint`. Expected: PASS, exit 0; `rg -n "InboxRuleForm|InboxRuleTester" apps/web` prints nothing.
- [ ] **Step 5: Commit.** `feat(inbox): edit and test rules on the board`

---

### Task 5: Working hours, welcome, away and survey

**PR C. Size:** ordinary. **Gates:** as the registry rows `hours` and `survey`.

**Files:**
- Create: `board/nodes/Hours.vue`, `nodes/Survey.vue`, `panels/Hours.vue`, `panels/AutoMessage.vue` (welcome and away), `panels/Survey.vue`
- Move into them, then delete: `InboxWorkingHoursForm.vue`, `InboxChannelAutomationForm.vue`, `InboxAutoMessagesSection.vue`, `__tests__/InboxChannelAutomationForm.test.ts`, `__tests__/InboxAutomationScripts.test.ts` (its last cases move to `InboxBoardHours.test.ts`); pages `settings/apps/inbox/working-hours.vue`, `auto-messages/[id].vue`, `channels/[id]/automation.vue`
- Test: create `board/__tests__/InboxBoardHours.test.ts`; modify `writableControls.test.ts`, `InboxSettingsLists.test.ts`, `WEB/pages/__tests__/inboxReadLookups.test.ts`, `messagingSettingsPage.test.ts`, `manifest.test.ts`, `sidebar.test.ts`
- Modify: `manifest.ts` (parts `working-hours` and `auto-messages` become link-outs to `/inbox/rules?node=hours` and `?node=welcome`; the `…/automation` route capability goes), `WEB/pages/settings/apps/inbox.vue` (two nav rows to the board, sub-page pattern loses both paths), `WEB/pages/settings/messaging/index.vue`, `InboxChannelsSection.vue` and `channels/[id]/index.vue` (links become `/inbox/rules?channel=<id>&node=welcome`), `InboxChannelTabs.vue` and `WEB/composables/inbox/inboxChannelKind.ts` (no `automation` tab), `inbox-board.json`

Kept as they are: `InboxWorkingHoursEditor.vue`, `InboxAutoContentEditor.vue`. The hours node states both conditions in words as `models/automation.py` sends them. On a TikTok channel the away part applies and the welcome part says TikTok shows it (the engine sends no welcome there).

- [ ] **Step 1: Write the failing tests** in `InboxBoardHours.test.ts`: `the node shows the week summary and the two parts with their conditions`; `welcome and away each save only their own block of the channel's automation`; `an enabled message without content cannot be saved`; `on a TikTok channel welcome is marked as shown by TikTok and away stays editable`; `without a channel the two parts and the survey are not drawn`; `the survey panel saves the question and three labels`; `a settings manager edits company hours and sees the messages locked`.
- [ ] **Step 2: Run.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- InboxBoardHours`. Expected: FAIL.
- [ ] **Step 3: Implement**, repoint the links, delete the old files and their test rows.
- [ ] **Step 4: Check.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- InboxBoardHours components/inbox modules/inbox pages/__tests__ && npm -w apps/web run lint`. Expected: PASS, exit 0; `rg -n "inbox/working-hours|inbox/auto-messages|/automation\`" apps/web/app` prints nothing.
- [ ] **Step 5: Commit.** `feat(inbox): move hours and automatic messages onto the board`

---

### Task 6: Teams, the end node, the start node and distribution

**PR C. Size:** ordinary. **Gates:** `inbox.team` + `inbox.settings.manage`; a team's own hours need `inbox.automation` + `inbox.automation.manage` as well; the channel's default team needs `inbox.channels.manage`.

**Files:**
- Create: `board/nodes/Start.vue`, `nodes/General.vue`, `nodes/Distribution.vue`, `panels/Start.vue`, `panels/General.vue` (landing place, team list, add team), `panels/Team.vue`, `panels/Distribution.vue`, `board/InboxBoardTeamCard.vue` (the card on a rule group), `InboxBoardTeamMembers.vue`, `InboxBoardMemberHours.vue`
- Move into them, then delete: `InboxDepartmentForm.vue`, `InboxDepartmentHours.vue`, `InboxDepartmentsSection.vue`, `InboxAgentShiftsForm.vue`; pages `settings/apps/inbox/departments/new.vue`, `departments/[id]/edit.vue`
- Test: create `board/__tests__/InboxBoardTeam.test.ts`; modify `InboxSettingsLists.test.ts`, `InboxSettingsCards.test.ts`, `InboxAgentsSection.test.ts`, `writableControls.test.ts`, `manifest.test.ts`
- Modify: `nodes/Rule.vue` (mounts the team card), `InboxPolicyCard.vue` (loses `assignment_policy`, `unavailable_release`, `agent_shifts_enabled`), `InboxAgentsSection.vue` (loses the shift editor and its button), `manifest.ts` (part `departments` links to `/inbox/rules?node=general`; the two department route capabilities go), `WEB/pages/settings/apps/inbox.vue`, `apps/web/stories/inbox/InboxPolicyCard.stories.ts`, `inbox-board.json`

The team panel follows open question 2's default: the switch for member hours is the company setting `agent_shifts_enabled` and says it applies to every team; each member opens the existing weekly shift editor; the help text says a member with no shift is always in shift and that shifts decide automatic distribution only.

- [ ] **Step 1: Write the failing tests** in `InboxBoardTeam.test.ts`: `the end node names the channel's team with its members, and «الصندوق العام» when it has none or team is off`; `the rule's team card opens department-<id>`; `the team panel saves name, members and its own policy in one Save`; `own hours appear only with automation on and save through the team hours route`; `the member-hours switch writes agent_shifts_enabled and each member saves a weekly shift`; `department-new creates a team and selects it`; `delete asks inline`; `the start panel changes the channel's default team only with inbox.channels.manage`; `distribution saves assignment_policy and unavailable_release and honours the support approval lock`; `with inbox.team off no team stop, card or distribution unit is drawn`.
- [ ] **Step 2: Run.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- InboxBoardTeam`. Expected: FAIL.
- [ ] **Step 3: Implement**, delete the old files and their test rows.
- [ ] **Step 4: Check.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- InboxBoardTeam components/inbox modules/inbox && npm -w apps/web run lint`. Expected: PASS, exit 0; `rg -n "inbox/departments" apps/web/app` prints nothing.
- [ ] **Step 5: Commit.** `feat(inbox): manage teams and distribution on the board`

---

### Task 7: First-reply alert, auto-close, TikTok questions and the opportunity node

**PR C. Size:** ordinary. **Gates:** as the registry rows `alert`, `autoclose`, `tiktok`, `opportunity`.

**Files:**
- Create: `board/nodes/Alert.vue`, `nodes/Autoclose.vue`, `nodes/Tiktok.vue`, `nodes/Opportunity.vue`, `panels/Alert.vue`, `panels/Autoclose.vue`, `panels/Tiktok.vue`, `panels/Opportunity.vue`
- Move into them, then delete: `InboxTikTokShortcuts.vue`, `InboxChannelOpportunityMode.vue`, `__tests__/InboxChannelOpportunityMode.test.ts`, `apps/web/stories/inbox/InboxChannelOpportunityMode.stories.ts`; page `settings/apps/inbox/channels/[id]/shortcuts.vue`
- Test: create `board/__tests__/InboxBoardPolicy.test.ts`, `InboxBoardBridgeNodes.test.ts`; modify `InboxSettingsCards.test.ts`, `writableControls.test.ts`, `manifest.test.ts`, `WEB/composables/inbox/__tests__/inboxTikTokSettings.test.ts`
- Modify: `InboxPolicyCard.vue` (loses `first_response_alert_minutes`, `auto_close_hours`; keeps visibility and the retention fields), `apps/web/stories/inbox/InboxPolicyCard.stories.ts`, `channels/[id]/index.vue` (no opportunity card), `InboxChannelTabs.vue` and `inboxChannelKind.ts` (no `shortcuts` tab; a TikTok channel links to `/inbox/rules?channel=<id>&node=tiktok`), `inbox-board.json`

The opportunity files import only `WEB/composables/useInboxChannelOpportunityMode.ts` and `@liwan/contracts`; nothing from `components/crm` or `composables/crm`.

- [ ] **Step 1: Write the failing tests.**
  - `InboxBoardPolicy.test.ts`: `alert saves first_response_alert_minutes and shows 0 as off`; `auto-close saves auto_close_hours and shows 0 as never`; `both honour the support approval lock`; `the policy card no longer renders the four moved fields`.
  - `InboxBoardBridgeNodes.test.ts`: `the opportunity unit is absent without crm.enabled and locked without both capabilities`; `the mode is a draft saved with Save, not on change`; `the TikTok panel lists questions (3 at most) and prompts (6 at most), each with its on/off and its own save`; `the TikTok unit is absent for a WhatsApp channel and when inbox.tiktok is off`.
- [ ] **Step 2: Run.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- InboxBoardPolicy InboxBoardBridgeNodes`. Expected: FAIL.
- [ ] **Step 3: Implement**, delete the old files and their test rows.
- [ ] **Step 4: Check.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- InboxBoardPolicy InboxBoardBridgeNodes components/inbox modules/inbox composables/inbox && npm -w apps/web run lint && python3 -B tools/arch_policy.py --base origin/main`. Expected: PASS, exit 0, no R3 finding.
- [ ] **Step 5: Commit.** `feat(inbox): move alerts, TikTok questions and the opportunity mode onto the board`

---

### Task 8: Wording, leftovers, documents and browser checks

**PR C. Size:** ordinary. **Reviewer:** `odoo-reviewer` for the addon strings, `reviewer` for the rest.

**Files:**
- Modify: `apps/web/i18n/locales/{ar,en}/inbox.json`, `inbox-board.json`, `ADDON/models/automation.py` (`NOTE_DEPARTMENT`, `NOTE_UNASSIGNED_TRANSFER`), `ADDON/data/inbox_access_permissions.xml` (two Arabic descriptions; updatable data, no version bump), `odoo-addons/liwan_ai/data/help/{ar,en}/inbox.md`, `DESIGN.md` (lexicon row only), `docs/design-system/components.md` (inbox rows), `e2e/scenarios/inbox.md`, `apps/web/e2e/inbox-feature-gates.spec.ts`, `inbox-channel-access.spec.ts`, `apps/web/e2e/ci-mock-specs.txt`
- Create: `apps/web/e2e/inbox-board.spec.ts`

- [ ] **Step 1: Rename the term.** In `ar/inbox.json` every string that names the conversation group says «فريق» / «الفرق», and `en/inbox.json` says "team". Keys keep their names. These stay «قسم» because they mean a section: `inbox.channelTabs.label`, `inbox.composer.interactive.*Section*`, `inbox.settings.groups.label`, `inbox.reports.navLabel`, `inbox.catalog.picker.*`. Same rename in the two Python notes, the two capability descriptions and the Arabic help guide. `inbox.automation.rules.title` becomes «الرد الآلي».
- [ ] **Step 2: Lexicon.** Add one row to the DESIGN.md Arabic lexicon: the group that receives customer conversations is «فريق» (plural «الفرق») and the journey's end is «الصندوق العام»; «قسم» is refused there because it is the HR department.
- [ ] **Step 3: Remove unused keys.** For every key under `inbox.automation.flow`, `inbox.automation.rules`, `inbox.automation.hours`, `inbox.automation.messages`, `inbox.automation.test`, `inbox.settings.departments`, `inbox.settings.policy`, `inbox.channelTabs`, `inbox.opportunity.mode` and the TikTok shortcut groups, keep it only if `rg` finds a reference in `apps/web/app`; remove the rest from both locales.
- [ ] **Step 4: Help guide.** The "working hours" and "add a team" sections point to `page: /inbox/rules` (the guide's `PAGE_PATH` takes no query) and describe the board steps.
- [ ] **Step 5: Write the mock spec** `inbox-board.spec.ts` and add it to `ci-mock-specs.txt`:
  - `edits a rule in the panel and sees the group change`.
  - `reorders by the panel's move actions and keeps the order after reload`.
  - `runs the tester and lights the matched path`.
  - `a direct link to ?node=hours opens the hours panel, and Back closes it`.
  - `with inbox.automation off the board opens without rule groups, tester or message nodes` (cookie `mock_feature_off`).
  - `at 390px the board is one column and the panel is full width`.
  Update the two existing specs that open removed pages.
- [ ] **Step 6: Documents.** `components.md` rows for the removed and new inbox components; `e2e/scenarios/inbox.md` rows for the board and without the removed pages.
- [ ] **Step 7: Check.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- inbox && npm -w apps/web run lint && python3 -B tools/ui_policy.py && npm run test:odoo -- --addons liwan_inbox,liwan_ai && python3 -B tools/e2e_scenario_coverage.py --check`. Expected: all exit 0. `rg -n "قسم|أقسام" apps/web/i18n/locales/ar/inbox.json apps/web/i18n/locales/ar/inbox-board.json` lists only the section keys of Step 1. The mock spec runs in the CI `e2e-mock` stage.
- [ ] **Step 8: Commit.** `refactor(inbox): say team, drop replaced pages' leftovers`

---

## Carried from the Task 1 reviews

Found while reviewing Task 1 and left for the task that first needs each one. Each gets a test in that task.

| Finding | Where | Task |
| --- | --- | --- |
| A step added and selected in the same tick is never revealed: the new stop has no measured size when the watcher runs, so it can sit under the panel or below the fold. Keep a pending reveal id and run it when the node's rect arrives. | `UI/app/components/shared/data/FlowBoard.vue` (selection watcher, `reveal()`) | 4 |
| Escape closes the docked panel, or raises the unsaved question, while a popup whose focus stays inside the panel is open (`UInputMenu`, a tooltip trigger). Return early when the event target or an ancestor inside the panel has `aria-expanded="true"` or `data-state="open"`. | `FlowBoard.vue` (Escape handler on the stage) | 4 |
| `pointing` stays true after a press released outside the viewport, and after a right-click on macOS, so arrow-key focus stops revealing the focused node. Reveal only when the focus target matches `:focus-visible`, or set the flag for button 0 only and clear it in the `buttons === 0` branch. | `FlowBoard.vue` (`onPress`) | 3 |
| A stale `sizes` entry for a removed node id makes `fit()` frame the old box when the id returns. Delete the entry when the node is removed. | `FlowBoard.vue` (`keepNode`) | 3 |
| `SharedUnsavedChanges` overwrites the remembered focus element when a second question replaces an open one (browser Back while the dialog is open). Remember focus only when no question is open. | `UI/app/components/shared/form/UnsavedChanges.vue` | 3 |
| The zoom, fit and arrange group is named with `states.view`. Give it its own key. | `FlowBoard.vue`, `UI/i18n/locales/{ar,en}/ui.json` | 8 |
| A stop bound to a real `<button>` inside the `#node` slot does not pan, because buttons are excluded from panning. Bind stops to non-button elements. | inbox node content components | 3 |
| `confirmDiscard()` returns only the reader's answer. The caller clears its draft before pushing a route, or the route guard asks a second time. | inbox board page | 3 |

Not part of this plan: the default-size icon-only segment of `SharedSegmentedControl` may sit about 2px off centre on touch. It predates this work and affects every list page's view switch; it is its own small task.

## Deleted in this work (one list)

- Shared: `FlowTree.vue`, `flowTree.test.ts`, `FlowTree.stories.ts`, its DESIGN.md text and `components.md` row.
- Pages: `inbox/rules/new.vue`, `inbox/rules/[id].vue`, `settings/apps/inbox/working-hours.vue`, `auto-messages/[id].vue`, `channels/[id]/automation.vue`, `channels/[id]/shortcuts.vue`, `departments/new.vue`, `departments/[id]/edit.vue`.
- Components: `InboxRulesSection`, `InboxRuleForm`, `InboxRuleTester`, `InboxWorkingHoursForm`, `InboxChannelAutomationForm`, `InboxAutoMessagesSection`, `InboxDepartmentForm`, `InboxDepartmentHours`, `InboxDepartmentsSection`, `InboxAgentShiftsForm`, `InboxTikTokShortcuts`, `InboxChannelOpportunityMode`.
- Tests and stories: `InboxRuleForm.test.ts`, `InboxChannelAutomationForm.test.ts`, `InboxAutomationScripts.test.ts`, `InboxChannelOpportunityMode.test.ts`, `InboxChannelOpportunityMode.stories.ts`, and the rows for the removed pages in `writableControls.test.ts`, `InboxSettingsLists.test.ts`, `manifest.test.ts`, `sidebar.test.ts`, `inboxReadLookups.test.ts`.
- Kept and trimmed: `InboxPolicyCard` (visibility and retention), `InboxTagsSection`, `InboxAgentsSection` (availability), `InboxWorkingHoursEditor`, `InboxAutoContentEditor`.

## Links repointed to the board

| From | To |
| --- | --- |
| `manifest.ts` parts `working-hours`, `auto-messages`, `departments`; rows in `settings/apps/inbox.vue` | `/inbox/rules?node=hours`, `?node=welcome`, `?node=general` |
| `settings/messaging/index.vue` working-hours and auto-messages rows | `/inbox/rules?node=hours`, `/inbox/rules?node=welcome` |
| `InboxChannelsSection.vue` and `channels/[id]/index.vue` "automatic messages" buttons | `/inbox/rules?channel=<id>&node=welcome` |
| TikTok channel tabs `automation`, `shortcuts` | `/inbox/rules?channel=<id>&node=welcome`, `&node=tiktok` |
| "add rule" and rule edit links | `/inbox/rules?node=new&after=<id>`, `/inbox/rules?node=rule-<id>.when` |
| Department list and edit links | `/inbox/rules?node=general`, `?node=department-<id>` |
| `liwan_ai` help pages, `inbox-feature-gates.spec.ts`, `inbox-channel-access.spec.ts` | `/inbox/rules` |

## Open questions for the owner (the plan follows each default)
Owner, 2026-12-29: the plan is approved with the three defaults below (1a, 2a, 3a).

1. **Creating a tag.** The spec moves "new tag" into the rule's action tab and leaves the tags section with rename and delete only. Tags also serve conversations and campaigns, and creating one needs `inbox.settings.manage`, not the rule capability. (a) Default: the tags section keeps "add", and the rule tab offers the same small form to settings managers. (b) As written: create only from a rule; a tenant without automation cannot add a tag. (c) Let rule managers create tags (an authorization change, its own sensitive task).
2. **Member hours.** The spec shows a per-team switch and says a member without hours follows the team. The engine has one company-wide switch (`agent_shifts_enabled`), one weekly shift per agent, "no shift means always in shift", and shifts decide automatic distribution only. (a) Default: the panel edits what exists and says so. (b) Make members inherit team hours: a new engine behaviour, a separate design.
3. **Who opens and arranges the board.** The spec says both "opens with `inbox.enabled`" and "with `inbox.automation` off the page is not reachable". (a) Default: it opens with `inbox.enabled` for anyone holding `inbox.automation.manage`, `inbox.settings.manage` or `inbox.channels.manage`, and those three may write positions; without this, teams, hours, distribution and TikTok questions would have no page when automation is off. (b) Automation only, and those pages stay as they are.

## Self-review

- Spec coverage: board and nodes (Tasks 3 to 7), six extra steps (4, 6, 7), interaction and keyboard (1, 3, 4), links and removed pages (3 to 8, the two lists), who sees what (registry table, question 3), backend (2), shared component and one pattern (1), wording (8), dependencies (delivery table). Team-to-HR link and HR-owned hours are out of scope by the spec.
- Types: `FlowBoardNode`, `FlowBoardEdge`, `FlowBoardPoint` (Task 1) are the ones Task 3 extends; `InboxBoardNode` (Task 2) is the one `useInboxBoardLayout` maps; panel and content contracts are defined once in Task 3 and used by 4 to 7.
- Review Focus: each of the five lines has a named test in its owning task.
