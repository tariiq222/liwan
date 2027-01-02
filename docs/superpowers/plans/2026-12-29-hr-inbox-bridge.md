# HR and Customer Inbox Bridge Implementation Plan

> **For agentic workers:** Use the subagent-driven-development skill, task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** With HR, an inbox team can follow an HR department and an agent's working time comes from HR's roster; without HR the inbox behaves as today.

**Architecture:** `liwan_hr` gains the shift change request and model methods for roster reading. `liwan_inbox` renames its `department` to `team` and gains small seams. The rank-5 bridge `liwan_hr_inbox` holds the link fields, the sync, the user to employee mapping and its routes, and defines no model. The team's stored member list stays the single list that distribution and visibility read (approach A of the spec).

**Tech Stack:** Odoo 19 Community (Python), OCA `hr_employee_calendar_planning`, zod contracts, Nuxt 4 / Vue 3, vitest, Playwright mock specs. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-29-hr-inbox-bridge-design.md` (owner approved 2026-12-29; Task 1 adds it from the working copy `.scratch/hr-inbox-bridge/spec.md`). Read it with this plan; where an older sketch differs, the spec wins.

Path shorthands: `HR` = `odoo-addons/liwan_hr`, `INBOX` = `odoo-addons/liwan_inbox`, `BRIDGE` = `odoo-addons/liwan_hr_inbox`, `WEB` = `apps/web/app`, `CONTRACTS` = `packages/contracts/src`.

Verified on `origin/main` at `bd1f87a01` (2026-12-30): `liwan_hr` is `19.0.1.33.0` (PR 1 of this plan), `liwan_inbox` is `19.0.1.36.0`, the last release tag `release/19.0.1.0.30` carries `liwan_inbox` `19.0.1.34.0`. No branch or lane holds a `liwan_inbox` version above `19.0.1.36.0`, so `19.0.1.37.0` is free. The flow board is merged whole (PR 1580 and PR 1589). PR 2 and the web tasks of PR 3 and PR 4 below were re-read against that code.

## Delivery, order and the flow board

| PR | Branch | Tasks | Sensitive | Waits for | Why, and the colliding files |
| --- | --- | --- | --- | --- | --- |
| 1 | `hr-shift-requests` | 1 to 4 | yes (schema, authorization, routes) | merged (PR 1590) | Done. |
| 2 | `inbox-team-rename` | 5 to 7 | yes (schema, migration, cross-layer) | nothing: starts now, lane `flow-board` | The flow board is merged, so the rename has the inbox files alone. It touches 59 files of `INBOX/**`, two `liwan_api` test files, and about 80 files of `CONTRACTS/inbox/**`, the inbox web folders, `apps/web/i18n/locales/*/inbox.json`, `apps/web/e2e/inbox-*`, plus `e2e/scenarios/inbox.md` and `docs/api/*.json`. One open branch (`platform-limit-labels-module-warnings`) edits `INBOX/models/feature_registry.py` and a test; neither names a department. |
| 3 | `inbox-hr-shifts` | 8, 9 | yes (new addon, routes, authorization, elevation) | PR 2 | Written against `team`; mounts in `WEB/components/inbox/board/InboxBoardMemberHours.vue`, which serves the team panel and the distribution panel. |
| 4 | `inbox-hr-team-link` | 10 to 13 | yes (schema, authorization, visibility of conversations) | PR 3 | Same addon as PR 3 (`npm run wt -- check` refuses two lanes on one addon's `migrations/`); mounts in `board/panels/Team.vue` and `board/panels/General.vue`. |

One lane and one PR at a time. Inside a PR the tasks run in the order given unless a parallel group says otherwise. No other session should open an inbox branch while PR 2 is open: the rename edits most inbox files, and a branch cut before it conflicts line by line.

What the flow board already did, so PR 2 does not: every string of the interface says «فريق» / "team" (the locale values and the system note of `NOTE_DEPARTMENT`), DESIGN.md's lexicon has the «فريق» row, the `InboxDepartment*.vue` components and the `/settings/apps/inbox/departments` pages are gone, and the board's own helpers are already named `teamStop`, `teamIdOfStop` and `NEW_TEAM_STOP`. PR 2 changes names in code, on the wire and in links, and no string of the interface. What a user can still notice is listed under open point 7.

Every PR is sensitive: implementer, then `tester` re-verifies, then the critical reviewer (`odoo-reviewer` for addon, contract and composable diffs, `reviewer` for the rest), each brief naming the four checks beside `REVIEW.md`.

## Global Constraints

- Four checks. Options as settings: "include sub-departments" per team, default on, changed by `inbox.settings.manage`, applies at once; leaver conversations reuse `unavailable_release`; HR owning working time while HR shifts is on is a rule for every tenant; `agent_shifts_enabled` still says whether shifts count. Links: one bridge `liwan_hr_inbox`; department following needs `inbox.team` and `hr.enabled`, the shift part also `hr.shifts`; each route checks what it uses. Base and modules: the link belongs to `inbox.team`, the request to `hr.shifts`, departments are HR base; neither module requires the other. Architecture: request model and roster reading in `liwan_hr`; seams in `liwan_inbox`; link fields, sync, mapping and routes in the bridge; inbox web cards call bridge routes only, the HR request pages live in the HR folders; HR is the single source for department membership and working time.
- R3: `liwan_hr_inbox` is rank 5, `auto_install`, depends on exactly `liwan_hr` and `liwan_inbox`, defines no model (`_name` only inside `_inherit`), stays under 700 lines of Python outside `tests/` and `migrations/`, and every route checks the features of both sides. No import between the two applications in Odoo or in `apps/web`.
- R8: nothing here is commercial; every part behaves the same in `saas` and `non_saas`.
- HR and inbox ids are never merged: the mapping is `hr.employee.user_id`, unique per company; an employee may have no user.
- "Included" (`_liwan_feature_included`) decides ownership, following and the sync, so an unpaid tenant does not flip back. Only writes (link, request, apply, reject) need `operation='write'`.
- No automatic granting of inbox permissions from HR. The inbox never blocks an HR action. No second store of working time. Approved leave is not read. Department hours in the inbox are unchanged.
- Every list is `{items, total}`. Routes are `type='json2'`, `auth='user'`, `api_handler`, feature gate then capability gate, structured errors with a real status.
- Elevation: each new `sudo()` or `SUPERUSER_ID` site is recorded in `tools/arch_documented_sudo.json` with `kind` `required` and a reason that names the call and the blocking ACL or rule. Elevated reads return ids and names only.
- Version bump and migration directory in the same commit as the schema change. Check the next free version on `origin/main` when the task starts.
- Odoo tests only through `npm run test:odoo` on a scratch database, never `liwan_dev` or `odoo19`. It has no per-class filter: run the addon and read the named class in the output. Web type check only via `npm -w apps/web run lint`; vitest as `python3 -B tools/test_slot.py -- npm -w apps/web run test -- <filter>`.
- Arabic is the default locale. The receiving group is «فريق»; «قسم» in inbox strings means the HR department only. Exact copy from the spec: «اطلب تغيير الدوام».
- Commit subjects `type(scope): subject`, 72 characters at most, scope `hr`, `inbox`, `web` or `docs`. Implementers do not commit; the orchestrator commits each task.
- Every new Python file starts with the Odoo copyright header; `ruff check odoo-addons` stays clean.

## Decisions the spec left to this plan

1. Sync entry: `liwan.inbox.team._liwan_hr_sync(companies=None)` recomputes every following team of those companies as the system user. Hooks do not call it directly: they call `_liwan_hr_sync_later(companies)`, which collects company ids in `cr.precommit.data` and registers one precommit callback, so a bulk HR change syncs once. The callback runs the sync through `attempt()` of `liwan_inbox/models/batch.py` and logs a failure; it never raises.
2. Hooks sit on `hr.version` (create, write of `department_id`, `active`, `date_version`, unlink), `hr.employee` (create, write of `user_id`, `resource_id`, `active`), `hr.department` (write of `parent_id`, `active`), `res.users` (write of `active`) and `liwan.access.service._liwan_bump_policy`, the one funnel every role and membership change already calls. The daily `_liwan_run_maintenance` runs the sync for all companies, which covers a version whose date arrived and HR switched back on.
3. Stored beside the member list, on `liwan.inbox.team` through `_inherit` in the bridge: `hr_department_id`, `hr_include_children`, `hr_excluded_user_ids`, `hr_extra_user_ids`. Exclusions and extras are users. `member_ids` holds exactly who receives.
4. An extra member who later loses the reply permission stops receiving and stays listed as added by hand; one who regains it receives again.
5. The fence on the HR side: the bridge declares `department_id` on `hr.version` and `parent_id` on `hr.department` as approval fields, each counted only when the row feeds a following team before or after the change. The access log then records the HR change itself. Archiving an employee stays open to support because `liwan_hr` opens `active` there.
6. While a team follows, a direct member edit is refused (409 `members_follow_department`). While the link is kept but not applied (HR off, or the department archived), members are edited by hand, and the bridge records a hand-added user as an extra and a hand-removed user as excluded, so resuming keeps both.
7. An archived department pauses the link like HR off; only unlinking or deleting the department removes it.
8. The "no receiver" bell is an inbox kind, `inbox.team_unstaffed`, delivered by an inbox method the bridge calls. This keeps who manages inbox settings and the bell row's shape in `liwan_inbox` and the bridge under its size limit.
9. The request's bell title is read from the request when the row is dumped; nothing about the employee is copied at submit, because the requester may hold no HR read right.
10. Order of the two bridge halves: shifts first (it gives PR 1's requests their producer and creates the addon with its install hook), then the team link, which bumps the bridge to `19.0.1.1.0`.

## Review Focus

1. A moment at the edge of the local day: 21:30 UTC on Saturday is 00:30 Sunday in `Asia/Riyadh`, so Sunday's roster decides (Task 2, `test_the_local_day_of_the_calendar_decides`).
2. The sync fails inside an HR action: the HR write still succeeds, the failure is logged, the daily pass repairs (Task 11, `test_a_failing_sync_never_fails_the_hr_write`).
3. Someone leaves a followed department while holding that team's open conversations, or loses the reply permission altogether (Task 11, `test_losing_reply_always_releases_and_leaving_follows_the_setting`).
4. A database older than `19.0.1.35.0` upgrades through the rename: the `19.0.1.35.0` post script runs after the rename's pre script and reads the team table (Task 5: the existing `TestInboxModulesMigration.test_a_second_run_keeps_what_an_operator_changed` creates a team and runs that script on the renamed schema; the PR's CI `upgrade` stage runs the real path from `release/19.0.1.0.30`, which carries `19.0.1.34.0`).
5. A person who is an employee in one company and answers customers in another: ownership and membership are judged in each company alone (Task 8, `test_an_employee_of_another_company_keeps_inbox_shifts`; Task 11, `test_a_department_of_another_company_is_refused`).

---

## PR 1: shift change requests in HR (merged, PR 1590)

### Task 1: Add the design and this plan to the repository

**Layer:** docs. **Sensitive:** no. **Difficulty:** trivial. **Group:** 1A.

**Files:**
- Create: `docs/superpowers/specs/2026-12-29-hr-inbox-bridge-design.md` (the content of `.scratch/hr-inbox-bridge/spec.md`), `docs/superpowers/plans/2026-12-29-hr-inbox-bridge.md` (the content of `.scratch/hr-inbox-bridge/plan.md`)

- [ ] **Step 1:** Copy both files unchanged.
- [ ] **Step 2: Check.** `python3 -B tools/docs_policy.py && python3 -B tools/no_external_refs.py`. Expected: exit 0.
- [ ] **Step 3:** Report changed files (orchestrator commits: `docs(docs): add the HR and inbox bridge design and plan`).

### Task 2: Roster reading and shift planning as `liwan_hr` model methods

**Layer:** application addon `liwan_hr`. **Gates:** unchanged (`hr.enabled`, `hr.shifts`; `hr.shifts.read`, `hr.shifts.manage`). **Settings, schema, locale keys:** none. **Sensitive:** no (behaviour-preserving move plus one new read). **Difficulty:** ordinary. **Group:** 1B (after 1A).

**Files:**
- Create: `HR/models/resource_calendar.py`, `HR/models/hr_employee_calendar.py`
- Modify: `HR/models/__init__.py`, `HR/controllers/hr_work_schedule.py`, `HR/controllers/shifts/hr_shifts.py`, `HR/controllers/shifts/hr_roster.py`, `HR/serializers/shifts/hr_roster.py`
- Test: create `HR/tests/test_hr_shift_roster_model.py`; `test_hr_shifts.py`, `test_hr_shifts_roster.py` and the work schedule suites stay unchanged and green

**Interfaces (produces):**
- `resource.calendar._liwan_attendance_lines(self) -> dict[int, list[dict]]`: per calendar id its work-time lines (`dayofweek`, `day_period`, `hour_from`, `hour_to`, `week_type`), section rows left out. It replaces `attendance_lines(calendars)` of `controllers/hr_work_schedule.py`; the four callers use the method.
- On `hr.employee.calendar` (`@api.model`):
  - `_liwan_day_shifts(employees, company, days: list[date]) -> dict[int, dict[date, dict]]`, each day `{'row': <planning row or empty>, 'shifts': [{'hour_from', 'hour_to', 'day_period'}]}`. `_week_type` and `_covering_row` move here from `serializers/shifts/hr_roster.py`; `dump_roster_employee(employee, days)` takes this result.
  - `_liwan_on_shift(employees, company, at: datetime) -> dict[int, bool]`, `at` naive UTC.
  - `_liwan_reject_overlap(employee, date_start, date_end, exclude=None)` and `_liwan_plan(employee, schedule, date_start, date_end) -> hr.employee.calendar` (savepoint, room made in the open-ended row, overlap refusal, create). Both raise `LiwanHrRule('assignment_overlap', 'the employee already has a work schedule assigned in this period', field='date_start')`; `create_assignment` and `update_assignment` gain `@hr_rule_handler`.

`_liwan_on_shift` rule: the calendar decides the local date. For each planning row of `company` that could cover `at`, convert `at` to `row.calendar_id.tz`; the row counts when it covers that local date; the employee is on shift when a line of that local weekday and week type whose `day_period` is not `lunch` has `hour_from <= local hour < hour_to`. No counting row means off shift.

- [ ] **Step 1: Write the failing tests** `TestHrShiftRosterModel(LiwanHrCase)`, `post_install`. Fixture: schedule `tz='Asia/Riyadh'`, Sunday (`dayofweek '6'`) 09:00 to 12:00, `lunch` 12:00 to 13:00, 13:00 to 17:00, planned for `worker` with `_liwan_plan` from 2026-01-01, open-ended.

| Test | Assertions |
| --- | --- |
| `test_on_shift_follows_the_roster_in_the_calendar_timezone` | `2026-01-04 06:00` UTC is `True`; `14:00` UTC is `False` |
| `test_the_local_day_of_the_calendar_decides` | a second schedule Sunday 00:00 to 02:00: `2026-01-03 21:30` UTC is `True`; `2026-01-04 21:30` UTC is `False` |
| `test_a_break_and_an_unplanned_day_are_off` | `2026-01-04 09:30` UTC (12:30 local) is `False`; a row ended on 2026-01-03 gives `False` and `_liwan_day_shifts` returns `shifts == []` with an empty `row` for 2026-01-04 |
| `test_the_company_work_week_binds_an_employee_nobody_planned` | a new employee with no assignment is `True` inside a line of `company.resource_calendar_id` and `False` outside it |
| `test_a_two_week_calendar_reads_the_week_of_the_local_day` | a line of `week_type '1'` counts only on a week whose `_week_type` is `'1'` |
| `test_another_company_is_not_read` | an employee of `other_company` asked in `company` is `False` and has no days |
| `test_plan_cuts_the_open_row_and_refuses_a_dated_overlap` | `_liwan_plan` returns the new row and ends the open row the day before; a second period meeting it raises `LiwanHrRule` with `code == 'assignment_overlap'`, rows unchanged |

- [ ] **Step 2: Run.** `npm run test:odoo -- --addons liwan_hr --no-dependents`. Expected: FAIL in `TestHrShiftRosterModel` (`_liwan_on_shift` is not defined).
- [ ] **Step 3: Implement** the two model files and move the callers. Delete `attendance_lines`, `_week_rows`, `_make_room_for`, `_reject_overlap`, `_week_type`, `_covering_row` and `_shifts_of` from the controllers and the serializer; `_plan_week` stays in the roster controller.
- [ ] **Step 4: Check.** Same command. Expected: PASS, with `TestHrShiftRosterModel`, `TestHrShiftsRoster` and the `test_hr_shifts.py` classes in the log. `ruff check odoo-addons/liwan_hr` exits 0. `rg -n "def attendance_lines|def _make_room_for" odoo-addons/liwan_hr` prints nothing.
- [ ] **Step 5:** Report changed files (orchestrator commits: `refactor(hr): read the roster and plan shifts in the model`).

### Task 3: The shift change request

**Layer:** application addon `liwan_hr`, contracts namespace `hr`. **Gates:** `hr.enabled` and `hr.shifts`; read `hr.shifts.read`, decide `hr.shifts.manage`. **Settings:** none. **Schema:** new table, `liwan_hr` `19.0.1.33.0`, `migrations/19.0.1.33.0/README.md` (one sentence: new empty table, no data change). **Sensitive:** yes. **Difficulty:** hard. **Group:** 1C.

**Files:**
- Create: `HR/models/shift_request.py`, `HR/controllers/shifts/requests.py`, `HR/serializers/shifts/request.py`, `HR/migrations/19.0.1.33.0/README.md`
- Modify: `HR/__manifest__.py`, `HR/models/__init__.py`, `HR/controllers/shifts/__init__.py`, `HR/serializers/shifts/__init__.py`, `HR/models/notification_types.py`, `HR/models/mail_message.py`, `HR/models/tenant_export.py`, `HR/security/ir.model.access.csv`, `HR/security/hr_shift_rules.xml`, `HR/i18n/ar.po`, `CONTRACTS/hr/shifts.ts`, `CONTRACTS/hr/bell.ts`, `docs/api/openapi.json`, `docs/api/route-capabilities.json` (regenerated), `e2e/scenarios/hr.md` (rows for the four routes)
- Test: create `HR/tests/test_hr_shift_requests.py`; modify `HR/tests/test_company_isolation.py` (the record route and `EXPECTED_GET_RECORD_ROUTES` 36 to 37), `HR/tests/tenant_export_columns.py`, `CONTRACTS/hr/__tests__/shifts.test.ts`, `CONTRACTS/hr/__tests__/bell.test.ts`

**Interfaces (produces):**
- Model `liwan.hr.shift.request`, `_liwan_scope = 'company'`, newest first: `company_id` (required, cascade, default current), `employee_id` (`hr.employee`, required, cascade), `requested_by_id` (`res.users`, required, restrict), `date_start` (required), `date_end`, `note` (required), `state` (`pending` / `applied` / `rejected`, default `pending`), `decided_by_id`, `decided_at`, `rejection_reason`, `assignment_id` (`hr.employee.calendar`, set null). Constraints: `date_end` not before `date_start`; the employee belongs to the company; a pending row has no decision time; a rejected row has a reason.
- `_liwan_submit(employee_id: int, date_start: date, date_end: date | None, note: str)` (`@api.model`): creates the pending request for the current company with the caller as requester, then bells every holder of `hr.shifts.manage` in the company, but not the requester nor the employee concerned.
- `_liwan_apply(schedule)` and `_liwan_reject(reason: str)`: start with `_liwan_require_decider()`, lock the row, raise `LiwanHrRule('shift_request_decided', ..., status=409)` unless pending, raise `LiwanHrRule('shift_request_own_decision', ..., status=403)` when the caller raised the request or is the employee it concerns. Apply calls `_liwan_plan` and stores the assignment.
- Routes in `requests.py`, all `@requires_feature('hr.enabled', 'hr.shifts', operation=...)`, current company only: `GET /api/v1/hr/shifts/requests` (`?state=`, paged) and `GET /api/v1/hr/shifts/requests/<int:request_id>` with `hr.shifts.read`; `POST .../<int:request_id>/apply` body `{schedule_id}` and `POST .../<int:request_id>/reject` body `{reason}` (1 to 1000 characters) with `hr.shifts.manage` and `@hr_rule_handler`.
- Contracts: `HrShiftRequestSchema` strict `{id, employee: {id, name}, requested_by: {id, name}, date_start, date_end: string | null, note, state, rejection_reason: string | null, decided_by: {id, name} | null, decided_at: string | null, assignment_id: number | null, created_at}`; `HrShiftRequestListSchema` `{items, total}`; `HrShiftRequestApplySchema` strict `{schedule_id}`; `HrShiftRequestRejectSchema` strict `{reason}`; `HrShiftRequestBellKindSchema = z.literal('hr.shift_change_requested')`, `HrShiftRequestBellRowSchema` with `request_id` and `title` (the employee's name).
- Security: ACL `group_cap_hr_shifts_read` `1,0,0,0` and `group_cap_hr_shifts_manage` `1,1,0,0`. Rules in `hr_shift_rules.xml`: one global `[('company_id', 'in', company_ids)]`, and `[(1, '=', 1)]` for each of the two groups, so a requester-only rule added later by the bridge does not narrow a user who holds both.
- Notification kind `hr.shift_change_requested` (model `liwan.hr.shift.request`, `feature_key` `hr.shifts`), key `hr.shift_change_requested:<request id>:<partner id>`, visible to whoever may read the request. Export dataset `hr_shift_requests`.

- [ ] **Step 1: Write the failing tests** `TestHrShiftRequests(LiwanHrCase)`, fixtures as `test_hr_shifts_roster.py` plus a second manager. Requests are made with `_liwan_submit` in a `sudo()` environment of a third user: no group creates requests until the bridge adds the requester's ACL in Task 8.

| Test | Assertions |
| --- | --- |
| `test_apply_creates_the_assignment_and_closes_the_request` | 200; `state == 'applied'`; the assignment carries the request's dates and the chosen schedule; `decided_by` is the caller; `assignment_id` is set |
| `test_apply_refuses_an_overlapping_period` | 422 `assignment_overlap`; still `pending`; planning rows unchanged |
| `test_a_decided_request_cannot_be_decided_again` | apply or reject after either answers 409 `shift_request_decided` |
| `test_reject_needs_a_reason_and_records_it` | empty or missing reason 422 `invalid` field `reason`; with a reason 200 and `rejection_reason` stored |
| `test_the_requester_the_employee_and_support_decide_nothing` | the requester holding `hr.shifts.manage`: 403 `shift_request_own_decision`; the employee it concerns: 403 `shift_request_own_decision`; the vendor support account: 403 `support_cannot_decide`; the request stays `pending` each time |
| `test_reading_needs_the_capability_and_the_feature` | without `hr.shifts.read` 403 `forbidden`; `hr.shifts` off 403 `feature_not_included` on all four routes |
| `test_another_company_is_not_found` | the record route and both posts answer 404 for a request of `other_company`; the list leaves it out |
| `test_submit_rings_the_shift_managers_only` | one `hr.shift_change_requested` row per `hr.shifts.manage` holder of the company, none for the requester or a plain employee; the dumped row has `request_id` and the employee's name as `title` |

Contract tests: a pending request with every nullable field null parses; an unknown `state`, an extra key and an empty `reason` are rejected.

- [ ] **Step 2: Run.** `npm run test:odoo -- --addons liwan_hr --no-dependents` and `python3 -B tools/test_slot.py -- npm -w packages/contracts run test`. Expected: FAIL (model `liwan.hr.shift.request` does not exist; schemas missing).
- [ ] **Step 3: Implement** the model, the serializer `dump_shift_request(request) -> dict`, the controller, security, notification kind (selection value in `mail_message.py`, registry entry, visibility branch, dump), the export dataset, the Arabic strings and the contracts.
- [ ] **Step 4: Regenerate.** `python3 -B tools/api_surface.py`, then add the scenario rows.
- [ ] **Step 5: Check.** `npm run test:odoo -- --addons liwan_hr --no-dependents` PASS with `TestHrShiftRequests` in the log; `python3 -B tools/test_slot.py -- npm -w packages/contracts run test` PASS; `python3 -B tools/api_surface.py --check && python3 -B tools/route_gate_policy.py && python3 -B tools/arch_policy.py --base origin/main && python3 -B tools/sudo_gate.py --base origin/main` all exit 0 with no new `sudo()` case.
- [ ] **Step 6:** Report changed files (orchestrator commits: `feat(hr): take shift change requests`).

### Task 4: HR pages for the requests

**Layer:** `apps/web`, HR folders. **Gates:** route `/hr/shifts/**` already needs `hr.shifts.read`; the decision controls need `hr.shifts.manage`. **Storybook:** no new shared component. **Sensitive:** no. **Difficulty:** ordinary (`frontend-theme`). **Group:** 1D (after 1C).

**Files:**
- Create: `WEB/composables/useHrShiftRequests.ts`, `WEB/components/hr/shifts/ShiftRequestTable.vue`, `WEB/components/hr/shifts/ShiftRequestDecision.vue`, `WEB/pages/hr/shifts/requests.vue`, `WEB/pages/hr/shifts/requests/[requestId].vue`
- Modify: `WEB/pages/hr/shifts.vue` (a link to the requests beside the schedules and roster links), `WEB/modules/hr/manifest.ts` (bell kind), `WEB/modules/hr/bell.ts`, `apps/web/i18n/locales/{ar,en}/hr-shifts.json`, `apps/web/i18n/locales/{ar,en}/hr.json` (`hr.bell.shiftChangeRequested`), `apps/web/e2e/hr-areas-ui-preview-data.mjs` (the four routes), `e2e/scenarios/hr.md` (rows for the two pages)
- Test: create `WEB/components/hr/shifts/__tests__/ShiftRequestTable.test.ts`, `ShiftRequestDecision.test.ts`; extend the bell test under `WEB/modules/hr/__tests__/`

**Interfaces:** consumes Task 3's schemas. Produces `useHrShiftRequests(params)`, `useHrShiftRequest(id)`, `useApplyHrShiftRequest()`, `useRejectHrShiftRequest()`. Page pattern: `pages/hr/shifts/schedules.vue` with `schedules/[scheduleId].vue` (list parent, record child). The record page shows the request and, for a pending one, the decision form: a schedule picker from `useHrShiftSchedules` to apply, a reason to reject.

Locale keys under `hrShifts.requests` (ar / en): `title` طلبات تغيير الدوام / Schedule change requests; `empty` لا توجد طلبات / No requests; `emptyHint` تصل الطلبات من التطبيقات التي تسند دوام موظفيها إلى الموارد البشرية / Requests come from applications that hand working time to HR; `employee` الموظف / Employee; `requestedBy` صاحب الطلب / Requested by; `period` الفترة / Period; `note` الدوام المطلوب / Wanted hours; `state.pending` بانتظار القرار / Waiting; `state.applied` طُبّق / Applied; `state.rejected` مرفوض / Rejected; `apply` تطبيق / Apply; `reject` رفض / Reject; `schedule` جدول الدوام / Work schedule; `reason` سبب الرفض / Reason; `ownRequest` لا تقرر طلبًا رفعته أنت أو يخص دوامك / You cannot decide a request you raised or one about your own schedule; `decided` سبق البت في هذا الطلب / This request was already decided; `overlap` للموظف جدول آخر في هذه الفترة / The employee already has a schedule in this period. `hr.bell.shiftChangeRequested`: طلب تغيير دوام {employee} / Schedule change requested for {employee}.

- [ ] **Step 1: Write the failing tests.**
  - `ShiftRequestTable.test.ts`: `each row shows its state label and links to /hr/shifts/requests/<id>`; `shows the empty text without rows`.
  - `ShiftRequestDecision.test.ts`: `apply and reject render only with hr.shifts.manage and only for a pending request`; `apply is off until a schedule is chosen and reject until a reason is typed`; `a 409 shift_request_decided shows the decided text and refetches`; `a 403 shift_request_own_decision shows the own-request text`; `a 422 assignment_overlap shows the overlap text and keeps the form`; `controls are disabled before hydration`.
  - Bell: `a shift request row opens /hr/shifts/requests/<request_id> and is worded with the employee's name`.
- [ ] **Step 2: Run.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- components/hr/shifts modules/hr`. Expected: FAIL (components not found).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Check.** Same command PASS; `npm -w apps/web run lint && python3 -B tools/ui_policy.py && python3 -B tools/e2e_scenario_coverage.py --check` exit 0.
- [ ] **Step 5:** Report changed files (orchestrator commits: `feat(hr): list and decide shift change requests`).

---

## PR 2: rename the inbox department to team (starts now)

One name everywhere, replaced in place. Nothing is kept beside the new name: no alias route, no second key, no redirect of an old link.

| From | To |
| --- | --- |
| model `liwan.inbox.department`, class `LiwanInboxDepartment`, description `Customer Messages department` | `liwan.inbox.team`, `LiwanInboxTeam`, `Customer Messages team` |
| table `liwan_inbox_department` with its sequence; relation `liwan_inbox_department_user_rel(department_id, user_id)` | `liwan_inbox_team`; `liwan_inbox_team_user_rel(team_id, user_id)` |
| field `department_id` on `liwan.inbox.conversation`, `.conversation.cycle`, `.channel`, `.rule`, `.hours.range`, `.hours.holiday`, `.report.day` | `team_id` |
| `visibility_policy` value `department` (stored, the field's default, and on the wire); report breakdown `department` | `team` |
| routes `/api/v1/inbox/departments`, `.../<int:department_id>`, `.../working-hours` (six routes) | `/api/v1/inbox/teams`, `.../<int:team_id>`, `.../working-hours` |
| wire keys `department`, `department_id`, preset `departments` and rule `department`; the `department` column of the conversation CSV export | `team`, `team_id`, `teams`, `team`; `team` |
| error code `inbox_department_name_taken` and the English messages that say "department"; xml ids `access_liwan_inbox_department_*` (seven rows), `liwan_inbox_department_company_rule`; export dataset `inbox_departments`; `NOTE_DEPARTMENT`; helper `require_team_for_department` | `inbox_team_name_taken`; `access_liwan_inbox_team_*`, `liwan_inbox_team_company_rule`; `inbox_teams`; `NOTE_TEAM`; `require_team_module` |
| contracts `InboxDepartment`, `InboxDepartmentSchema`, `InboxDepartmentListSchema`, `InboxDepartmentWrite(Schema)`, `InboxDepartmentWorkingHoursSchema` | `InboxTeam`, `InboxTeamSchema`, `InboxTeamListSchema`, `InboxTeamWrite(Schema)`, `InboxTeamWorkingHoursSchema` |
| composables `useInboxDepartments`, `useSaveInboxDepartment`, `useDeleteInboxDepartment`, `useInboxDepartmentWorkingHours`, `useSaveInboxDepartmentWorkingHours`; query keys `inboxSettingsKeys.departments`, `inboxAutomationKeys.departmentHours` and the `departments` family of `inboxEventQueries.ts` | `useInboxTeams`, `useSaveInboxTeam`, `useDeleteInboxTeam`, `useInboxTeamWorkingHours`, `useSaveInboxTeamWorkingHours`; `teams`, `teamHours`, `teams` |
| board stops `department-<id>` and `department-new` (the value of `?node=`); page filter `?department_id=` on `/inbox` and `/inbox/reports`; settings part `departments` with its anchor and test id `inbox-departments-row` | `team-<id>`, `team-new`; `?team_id=`; `teams`, `inbox-teams-row` |
| locale keys named `department(s)` in `inbox.json` (20 in each locale, `errors.reasons.inbox_department_name_taken` among them); their values stay | `team(s)`; no new key collides with an existing one |

Unchanged: HR's `hr.department`, dated documents under `docs/superpowers/` and `docs/design-system/rollout-checklist.md`, `INBOX/migrations/19.0.1.30.0/README.md`, the access log's stored history, and the board layout rows (`liwan.inbox.board.node` stores the step `general`, never a team stop).

Already clean, so not in any file list: `INBOX/data/inbox_access_permissions.xml`, `INBOX/i18n/ar.po`, `odoo-addons/liwan_ai/data/help/{ar,en}/inbox.md`, `docs/design-system/components.md`, `DESIGN.md`, `apps/web/i18n/locales/*/inbox-board.json`, `apps/web/e2e/inbox-board.spec.ts`, and the shared mocks (`internal-ui-audit-mock.mjs`, `module-ui-preview-data.mjs`, `settings-navigation-mocked.spec.ts`), whose departments are HR's. `liwan_crm_inbox` and `liwan_helpdesk_inbox` name no department; they are tested because they depend on the addon.

### Task 5: Rename in Odoo with its migration

**Layer:** application addon `liwan_inbox` (plus two `liwan_api` test files that name the model). **Gates, capabilities, settings:** unchanged keys. **Schema:** `liwan_inbox` `19.0.1.37.0`, `migrations/19.0.1.37.0/pre-rename-department-to-team.py` and `README.md`. **Sensitive:** yes. **Difficulty:** hard. **Group:** 2A (in parallel with Task 6; disjoint files).

**Files:**
- Modify: the 59 files `rg -il department odoo-addons/liwan_inbox --glob '!**/migrations/19.0.1.30.0/**'` lists (9 controllers, 17 models, 3 serializers, `security/inbox_rules.xml`, `security/ir.model.access.csv`, 27 files under `tests/`, and `migrations/19.0.1.35.0/post-grant-channel-and-team-modules.py`), `INBOX/__manifest__.py`, `odoo-addons/liwan_api/tests/test_approval_settings_census.py`, `odoo-addons/liwan_api/tests/test_support_setup_walk.py`
- Create: `INBOX/migrations/19.0.1.37.0/pre-rename-department-to-team.py`, `README.md`, `INBOX/tests/test_team_rename_migration.py` (imported in `tests/__init__.py`)

Names the mapping does not settle: `team` is already the module flag of `_liwan_apply_preset(..., team=True)` and its two helpers in `models/settings.py`, so the flag keeps its name and a record there is never called `team`. A test whose name would say "team" twice is reworded (`test_a_new_department_link_needs_team` becomes `test_a_new_team_link_needs_the_module`).

**Migration decisions:**
- The pre script renames the table and its sequence, the relation table and its column, the seven `department_id` columns, and every index and constraint on `liwan_inbox_*` tables whose name contains `department`; it updates `liwan_inbox_settings.visibility_policy` from `department` to `team`. Each step is guarded (`table_exists`, `column_exists`), so a second run changes nothing. When both `liwan_inbox_department` and `liwan_inbox_team` exist it raises and names the two tables (`docs/migrations.md`, rule 4). It writes no Odoo metadata table: the module update creates the new model rows, and the end-of-update cleanup removes the old ones without touching the renamed table or columns, because the old model is no longer in the registry and the old column names no longer exist (`/Users/tariq/code/odoo/odoo/addons/base/models/ir_model.py:333-353` and `:864-879`; the README cites both). The constraints and indexes must be renamed with their tables and columns: the same cleanup drops whatever still carries a stale registered name (`IrModelConstraint.unlink`, `ir_model.py:1881-1931`), so a foreign key left as `..._department_id_fkey` on a renamed column can be dropped at the end of the update that had accepted it. `test_no_name_of_the_old_model_is_left` guards this.
- Ordering hazard. Odoo runs every pre script of an upgrade before any post script (`/Users/tariq/code/odoo/odoo/modules/migration.py:149`). A database at the last release (`19.0.1.34.0`) therefore runs this rename first and the `19.0.1.35.0` post script after it, and that script still reads `liwan_inbox_department` today. Its query changes to `liwan_inbox_team` in the same commit; `tests/test_modules_migration.py` already runs that script against the current schema, so it follows by the mapping (its `setUp` deletes from the renamed table) and proves the order. `19.0.1.36.0` has no script. No other migration script and no other addon names the table.
- Nothing else stored names the old model: no record rule domain (the visibility domain is built in `models/conversation.py`), no `noupdate` record, no attachment or message. The renamed rule and the seven access rows are module data: the update creates the new xml ids and the cleanup deletes the old records.

- [ ] **Step 1: Write the failing tests** in `test_team_rename_migration.py` (`TransactionCase`, script loaded with `importlib.util` as `test_modules_migration.py` does; `setUp` renames the new table, sequence, relation and columns back to the old names inside the transaction, and sets one company's policy to `department`).

| Test | Assertions |
| --- | --- |
| `test_rows_and_links_survive_the_rename` | after `migrate(cr, '19.0.1.36.0')`: the team, its members, a conversation's and a channel's `team_id` read through the ORM equal the rows seeded before |
| `test_no_name_of_the_old_model_is_left` | no relation (table, index or sequence), column or constraint of a `liwan_inbox_%` table contains `department` (`pg_class`, `information_schema.columns`, `pg_constraint`) |
| `test_the_visibility_policy_value_is_carried` | the seeded company reads `visibility_policy == 'team'` |
| `test_a_second_run_and_a_fresh_install_change_nothing` | running again raises nothing and changes nothing; `migrate(cr, False)` returns before any query |
| `test_both_tables_stop_the_upgrade` | with both tables present (an empty `liwan_inbox_team` created beside the old one), `migrate` raises and the message names both |

Existing suites are edited by the mapping only; `test_team_module.py` and `test_modules_migration.py` keep their cases under the new names.

- [ ] **Step 2: Run.** `npm run test:odoo -- --addons liwan_inbox,liwan_api --no-dependents`. Expected: FAIL (the migration file does not exist).
- [ ] **Step 3: Implement** the rename by the mapping table and the migration. Keep the file `models/lists.py`.
- [ ] **Step 4: Check.** `npm run test:odoo -- --addons liwan_inbox,liwan_api,liwan_crm_inbox,liwan_helpdesk_inbox --no-dependents` PASS, with `TestTeamRenameMigration` and `TestInboxModulesMigration` in the log. `rg -n -i department odoo-addons/liwan_inbox --glob '!**/migrations/19.0.1.30.0/**'` matches only `migrations/19.0.1.37.0/` and `tests/test_team_rename_migration.py`; `rg -n "inbox\.department|inbox/departments" odoo-addons --glob '!**/liwan_inbox/**'` prints nothing. `ruff check odoo-addons` and `python3 -B tools/sudo_gate.py --base origin/main` exit 0.
- [ ] **Step 5:** Report changed files (orchestrator commits: `refactor(inbox): rename the department model to team`).

### Task 6: Rename in the contracts and the web

**Layer:** contracts namespace `inbox`, `apps/web` inbox folders. **Storybook:** no component is added or renamed (no `.vue` file carries the old name), so the component catalog does not change. **Sensitive:** yes (coupled with Task 5 on the wire). **Difficulty:** ordinary: about 80 files, mechanical, half of the lines in tests and mocks. **Group:** 2A.

**Files:**
- Modify: `CONTRACTS/inbox/index.ts`, `CONTRACTS/inbox/reports.ts` and `CONTRACTS/inbox/__tests__/{schemas,flows,tiktok}.test.ts`; every file that `rg -il department` lists under `WEB/components/inbox` (the board, the reports and their tests included), `WEB/composables/inbox`, `WEB/pages/inbox`, `WEB/pages/settings/apps/inbox`, `WEB/pages/settings/apps/inbox.vue`, `WEB/modules/inbox`; `apps/web/i18n/locales/{ar,en}/inbox.json` (keys only); `apps/web/stories/inbox/InboxPolicyCard.stories.ts`; `apps/web/e2e/inbox-ui-preview-data.mjs`, `inbox-reports-preview-data.mjs`, `inbox-feature-gates.spec.ts`
- Inbox names outside the inbox folders: `WEB/utils/inboxKpis.ts` and `WEB/utils/__tests__/inboxKpis.test.ts` (the `department_id` list filter), `WEB/composables/__tests__/realtimeRequests.test.ts` (the two query keys), `apps/web/stories/crm/opportunity/CrmOpportunityConversations.stories.ts` (the `department` key of a conversation fixture)

- [ ] **Step 1: Change the tests first** by the mapping (contract tests, `inboxBoardNodes.test.ts` and `board/__tests__/InboxBoardTeam.test.ts` for `team-4` and `team-new`, `inboxListRoute.test.ts` and `inboxReportRoute.test.ts` for `?team_id=`, `inboxMockContract.test.ts`, `board/__tests__/boardHarness.ts`, the settings component tests).
- [ ] **Step 2: Run.** `python3 -B tools/test_slot.py -- npm -w packages/contracts run test` and `python3 -B tools/test_slot.py -- npm -w apps/web run test -- inbox realtimeRequests`. Expected: FAIL on the renamed names.
- [ ] **Step 3: Implement** the rename; remove locale keys that lose their last reference.
- [ ] **Step 4: Check.** Both commands PASS; `npm -w apps/web run lint && python3 -B tools/ui_policy.py` exit 0. `rg -n -i department packages/contracts/src/inbox apps/web/app/components/inbox apps/web/app/composables/inbox apps/web/app/pages/inbox apps/web/app/pages/settings/apps/inbox apps/web/app/pages/settings/apps/inbox.vue apps/web/app/modules/inbox apps/web/app/utils/inboxKpis.ts apps/web/stories/inbox apps/web/i18n/locales/ar/inbox.json apps/web/i18n/locales/en/inbox.json apps/web/e2e/inbox-ui-preview-data.mjs apps/web/e2e/inbox-reports-preview-data.mjs apps/web/e2e/inbox-feature-gates.spec.ts` prints nothing.
- [ ] **Step 5:** Report changed files (orchestrator commits: `refactor(web): call the inbox team by one name`).

### Task 7: Generated files and documents

**Layer:** docs and generated API files. **Sensitive:** no. **Difficulty:** trivial. **Group:** 2B (after 5 and 6).

**Files:** `docs/api/openapi.json`, `docs/api/route-capabilities.json` (regenerated), `e2e/scenarios/inbox.md` (the section heading, the Covers tokens of the six routes, `?node=team-new`, the `team_id` filter), `docs/agents/repository-layout.md` (the `inbox.team` line).

- [ ] **Step 1:** `python3 -B tools/api_surface.py`; rename the route tokens in the scenario rows and the wording in the two documents.
- [ ] **Step 2: Check.** `python3 -B tools/api_surface.py --check && python3 -B tools/e2e_scenario_coverage.py --check && python3 -B tools/docs_policy.py && python3 -B tools/route_gate_policy.py && python3 -B tools/arch_policy.py --base origin/main && npm test`. Expected: all exit 0. `rg -n "inbox/departments|inbox_department|InboxDepartment" docs/api e2e/scenarios apps packages odoo-addons --glob '!**/migrations/**' --glob '!**/test_team_rename_migration.py'` prints nothing. The PR adds a file under `migrations/`, so its CI runs the `upgrade` stage from `release/19.0.1.0.30`; that run is the upgrade proof and must be green before ready.
- [ ] **Step 3:** Report changed files (orchestrator commits: `docs(inbox): rename the team routes in the generated files`).

---

## PR 3: the bridge and agents' working time from HR

### Task 8: Bridge `liwan_hr_inbox`, shift ownership and the request route

**Layer:** seam in `liwan_inbox`; bridge addon (rank 5); contracts namespace `inbox`. **Gates:** `inbox.enabled`, `inbox.team`, `hr.enabled`, `hr.shifts` on every bridge route; capability `inbox.settings.manage`. **Settings:** none new (`agent_shifts_enabled` still decides whether shifts count). **Schema:** bridge `19.0.1.0.0`, and `liwan_hr` `19.0.1.35.0` (column `schedule_id`, one pending request per employee, migration directory). **Sensitive:** yes. **Difficulty:** hard. **Group:** 3A.

**Amendment 2027-01-01** (replaces the matching text below, steps 3 to 7 included):
- `liwan_hr`: `_liwan_submit` requires `hr.enabled` and `hr.shifts` and answers 409 `shift_request_pending` from the unique index `(employee_id) WHERE state = 'pending'`; the applied request keeps `schedule_id` (restrict), shown in its dump and export; `_liwan_decision_bell_kind(requester)` is the outcome bell's seam.
- Ownership is keyed on the feature being included (`inbox.team` off gives `{}` and the purge deletes nothing), never on whether teams act.
- The bridge's `_liwan_request_hr_shift_change` is the single caller of `_liwan_submit`. Every route also requires the capability in the working company.
- A fourth route, `POST /api/v1/inbox/agents/<int:user_id>/shift-requests/<int:request_id>/withdraw` (empty body). The request shape adds state `withdrawn` and `can_withdraw`.
- A requester without `hr.shifts.read` who holds `inbox.settings.manage` gets the outcome as `inbox.shift_request_decided` (bridge `models/shift_request.py` and the notification models).
- `_liwan_submit` refuses vendor support (403 `support_cannot_decide`). `shift-source` adds `can_request`: true when HR owns the agent and the caller is not vendor support.
- `shift-source` and the withdraw route find the caller's own request by company and requester and match the person through `_liwan_hr_agent_user_ids`, so an archived employee or someone who no longer replies keeps `{managed_by: 'inbox', week: [], request, can_request: false}` for the requester; anyone else gets 404 for a person who does not reply.
- `hr.employee.calendar._liwan_require_plannable` refuses dates outside 1900-01-01 to 2999-12-31 (422 `invalid` on the field) for a request and for a new assignment.

**Files:**
- Modify: `INBOX/models/agent.py` (seam only), `HR/models/ir_rule.py` (the read fence of the shift request), `CONTRACTS/inbox/index.ts` (one export line), `tools/arch_layers.json` (`"liwan_hr_inbox": 5`), `tools/arch_documented_sudo.json`, the seven files of `RELEASE_COPIES` (through `python3 -B tools/catalog_check.py --sync-release-copies`), `docs/agents/repository-layout.md`, `docs/api/*.json` (regenerated), `e2e/scenarios/inbox.md`
- Create: `BRIDGE/__manifest__.py` (`19.0.1.0.0`, `depends: ['liwan_hr', 'liwan_inbox']`, `auto_install: True`, `post_init_hook`), `BRIDGE/__init__.py`, `hooks.py`, `models/__init__.py`, `models/agent.py`, `models/conversation.py`, `controllers/__init__.py`, `controllers/agent_shifts.py`, `security/ir.model.access.csv`, `security/shift_request_rules.xml`, `CONTRACTS/inbox/bridges.ts`
- Test: create `BRIDGE/tests/__init__.py`, `common.py`, `test_agent_shifts.py`, `test_shift_requests.py`, `test_company_isolation.py`, `CONTRACTS/inbox/__tests__/bridges.test.ts`

**Interfaces:**
- Consumes: `hr.employee.calendar._liwan_on_shift` and `_liwan_day_shifts` (Task 2), `liwan.hr.shift.request._liwan_submit` (Task 3), `clock()` of `liwan_inbox/models/working_hours.py`.
- Seam in `liwan.inbox.agent`: `_liwan_in_shift(users, company, at) -> dict[int, bool]`, the stored-range reading taken out of `_liwan_availability`, which calls it only while `agent_shifts_enabled` and the team module is included.
- Bridge on `liwan.inbox.agent`: `_liwan_hr_shift_owner(users, company) -> dict[int, int]` (user id to employee id of the active employees of that company; `{}` unless `_liwan_feature_included` holds for `hr.enabled`, `hr.shifts` and `inbox.team`); `_liwan_in_shift` answers the owned users from HR and the rest from `super()`; `_liwan_write_shifts` raises `LiwanAccessRule('shifts_managed_by_hr', ..., status=409)` for an owned user; `_liwan_purge_hr_owned_shifts() -> int` deletes the stored ranges of owned agents in every company and keeps the agent row and its status. `models/conversation.py` adds the purge to `_liwan_run_maintenance`; `hooks.post_init_hook` runs it once.
- One elevated handle in `models/agent.py`: `self.env['hr.employee.calendar'].sudo()`, from which the employee search and both roster reads run. Registry entry: `count` 1, `kind` `required`; the reason names that call, the HR capability groups that alone hold the `hr.employee` ACL rows of `liwan_hr/security/ir.model.access.csv`, the callers (availability for inbox agents, the inbound hook identity, the settings manager's week) and that only user ids, employee ids, booleans and times leave it.
- Routes in `agent_shifts.py`, each `@requires_feature('inbox.enabled', 'inbox.team', 'hr.enabled', 'hr.shifts', operation=...)` and `@requires_capability(MANAGE_SETTINGS)`:
  - `GET /api/v1/inbox/agents/<int:user_id>/shift-source` returns `{managed_by: 'inbox' | 'hr', week: [{date, shifts: [{from, to}]}], request}`. `week` is seven days from the caller's today with breaks left out, `[]` when `managed_by` is `inbox`; `request` is the caller's latest request for that employee or null.
  - `POST /api/v1/inbox/agents/<int:user_id>/shift-requests` body `{date_start, date_end?, note}` (note 1 to 1000 characters) returns 201 with the request; 422 `agent_not_employee` for an agent HR does not own; 422 `invalid` field `date_end` when it precedes the start.
  - `GET /api/v1/inbox/hr/shift-ownership` returns `{agents, managed_by_hr}`: the company's reply agents and how many of them HR owns.
- Contracts in `bridges.ts`: `InboxShiftRequestSchema` strict `{id, date_start, date_end: string | null, note, state: 'pending' | 'applied' | 'rejected' | 'withdrawn', rejection_reason: string | null, can_withdraw: boolean, created_at}`; `InboxAgentShiftSourceSchema`; `InboxShiftRequestCreateSchema`; `InboxShiftOwnershipSchema`.
- Security: ACL on `liwan_hr.model_liwan_hr_shift_request` for `liwan_inbox.group_cap_inbox_settings_manage` `1,0,1,0`; rule for that group `[('requested_by_id', '=', user.id)]`.
- Security, per-company read fence: groups are held in every company at once, so the `(1, '=', 1)` rule of the shifts groups would let someone with `hr.shifts.read` in company A and only `inbox.settings.manage` in company B read every request of B. `HR/models/ir_rule.py` fences reads of `liwan.hr.shift.request` in `_liwan_fresh_company_domain`, as it does for insurance: the company is in `_liwan_operation_capability_company_ids('hr.shifts.read')`, or `requested_by_id` is the caller.
- `_liwan_submit` checks the two HR features and no capability; the route gates and parses, and the create ACL goes to the inbox settings group alone.

- [ ] **Step 1: Write the failing tests** on `HrInboxCase(LiwanInboxCase)` in `tests/common.py`: `self.agent` gets an employee and a schedule Sunday 09:00 to 17:00 `Asia/Riyadh` planned open-ended; `agent_shifts_enabled` on; the three features on.

| Test | Assertions |
| --- | --- |
| `test_hr_roster_decides_in_shift_and_inbox_write_is_refused` | a stored inbox range of 00:00 to 24:00 is ignored: `_liwan_availability` is in shift at `2026-01-04 06:00` UTC and out at `14:00` UTC; `PUT /agents/<id>/shifts` answers 409 `shifts_managed_by_hr` |
| `test_ownership_needs_the_three_modules_and_an_active_employee` (subTest: `hr.shifts` off, `hr.enabled` off, no employee, archived employee) | `PUT` is 200 and availability follows the inbox rows; with `inbox.team` off `PUT` is 403 `feature_not_included` and everyone is in shift |
| `test_an_employee_of_another_company_keeps_inbox_shifts` | an agent whose only employee is in a second company is inbox-owned in the working company |
| `test_an_unpaid_tenant_stays_on_hr` | tenant suspended for non-payment as `test_team_module.py` does: `_liwan_in_shift` still follows HR; the request `POST` is refused by the write gate and no request is stored |
| `test_shifts_do_not_count_while_the_company_setting_is_off` | `agent_shifts_enabled` off: in shift at both moments |
| `test_install_and_maintenance_delete_only_owned_ranges` | after `_liwan_run_maintenance()` the owned agent has no ranges and keeps `available`; a non-employee agent keeps theirs; with `hr.shifts` off nothing is deleted; `post_init_hook` does the same |
| `test_switching_hr_shifts_off_returns_an_empty_inbox_editor` | after a purge, `hr.shifts` off: `GET /agents/<id>/shifts` is `{'ranges': []}` and the agent is always in shift |
| `test_the_week_has_days_and_times_only` | seven days; Sunday has `[{'from': '09:00', 'to': '17:00'}]`; keys of a day are exactly `date` and `shifts` |
| `test_a_request_reaches_hr_as_pending` | 201; `liwan.hr.shift.request` pending with that employee, the caller and the dates; `shift-source` returns it; the HR managers got the bell |
| `test_only_a_settings_manager_raises_and_reads_their_own` | an agent role: 403; a second settings manager's `shift-source` has `request: null`; an ORM read of another's request raises `AccessError` |
| `test_shift_requests_are_read_per_company` | a user with `hr.shifts.read` in company A and only `inbox.settings.manage` in company B, both companies allowed: an ORM search finds A's requests and, in B, only the ones they raised; another person's request in B is not readable, and a bell row pointing at it is not in `GET /api/v1/notifications` while working in B |
| `test_each_of_the_four_features_closes_the_routes` (subTest per key) | the four routes answer 403 `feature_not_included` |
| `test_an_agent_without_an_employee_cannot_be_requested` | 422 `agent_not_employee`; `shift-source` answers `managed_by: 'inbox'`, `week: []` |
| `test_ownership_counts_the_agents_hr_owns` | `{'agents': 2, 'managed_by_hr': 1}` |

`test_company_isolation.py` covers `shift-source` (an agent of another company is 404) and pins the bridge's GET record route count with `assert_isolation_discovery`.

- [ ] **Step 2: Run.** Create the manifest and empty packages, then `npm run test:odoo -- --addons liwan_hr_inbox --no-dependents`. Expected: FAIL (no behaviour yet).
- [ ] **Step 3: Seam first.** Extract `_liwan_in_shift`; `npm run test:odoo -- --addons liwan_inbox --no-dependents` stays PASS.
- [ ] **Step 4: Implement** the bridge models, hook, security, routes and contracts.
- [ ] **Step 5: Register.** Rank in `arch_layers.json`, the sudo case, `python3 -B tools/catalog_check.py --sync-release-copies`, the bridge's entry in `repository-layout.md`, `python3 -B tools/api_surface.py`, scenario rows.
- [ ] **Step 6: Check.** `npm run test:odoo -- --addons liwan_hr_inbox,liwan_inbox,liwan_hr --no-dependents` PASS. `python3 -B tools/arch_policy.py --base origin/main && python3 -B tools/sudo_gate.py --base origin/main && python3 -B tools/route_gate_policy.py && python3 -B tools/api_surface.py --check && python3 -B tools/e2e_scenario_coverage.py --check && npm test` all exit 0. `python3 -B tools/catalog_check.py --release-modules | tr ',' '\n' | grep -c '^liwan_hr_inbox$'` prints `1`.
- [ ] **Step 7:** Report changed files (orchestrator commits: `feat(inbox): take agent working time from HR`).

### Task 9: The inbox card for HR-owned working time

**Layer:** `apps/web`, inbox folders, bridge routes only. **Gates:** the card shows at read level of `hr.enabled`, `hr.shifts` and `inbox.team`; send and withdraw need write level of those and `inbox.enabled`; the user holds `inbox.settings.manage`. **Sensitive:** no. **Difficulty:** ordinary (`frontend-theme`). **Group:** 3B.

**Amendment 2027-01-01:** a pending request offers withdraw when `can_withdraw` and writable, and the form returns after apply, reject or withdraw; a 409 `shift_request_pending` shows that a request is already waiting and reads the source again; dates use `SharedDateField`; the inbox manifest declares the outcome bell (`modules/inbox/bell.ts`), which opens `/inbox/rules?member=<user id>`; the HR request page shows the applied schedule apart from the assignment link.

**Files** (names as merged on `origin/main` at `bd1f87a01`):
- Create: `WEB/composables/useInboxAgentHrShifts.ts` (top level, as `useInboxChannelOpportunityMode.ts`), `WEB/components/inbox/InboxAgentHrShifts.vue`, `WEB/components/inbox/__tests__/InboxAgentHrShifts.test.ts`
- Modify: `WEB/components/inbox/board/InboxBoardMemberHours.vue`, `board/__tests__/InboxBoardTeam.test.ts` (its `teams on the board` and `distribution` groups) and `board/__tests__/boardHarness.ts` (the three bridge routes of the test server), `apps/web/i18n/locales/{ar,en}/inbox-board.json`, `docs/design-system/components.md` (the new component's path in the inbox settings row; `tools/ui_policy.py` refuses an unlisted `.vue` file), `apps/web/e2e/inbox-ui-preview-data.mjs`, `WEB/composables/inbox/__tests__/inboxMockContract.test.ts`

**Interfaces:** consumes Task 8's schemas; imports nothing from `components/hr` or `composables/useHr*`. Produces `useHrOwnsAgentShifts()` (the three features), `useInboxAgentShiftSource(userId, enabled)`, `useRaiseInboxShiftRequest(userId)`, `useInboxShiftOwnership(enabled)`.

Behaviour: `InboxBoardMemberHours` is the one place where a person's hours are opened. `board/panels/Team.vue` mounts it for the members of a team and `board/panels/Distribution.vue` for the agents who are in no team, so both get the card without a change of their own. When the three features are on, opening a person reads `shift-source` first. For `managed_by: 'inbox'` the existing `InboxWorkingHoursEditor` stays. For `managed_by: 'hr'` it mounts `InboxAgentHrShifts`: the read-only week, the state of the caller's latest request and the request form (start date, optional end date, required note); the inbox shift is not read and no entry is made in the panel's `shifts` draft (`agentShiftDrafts`), so the panel's Save sends no `PUT .../shifts` for that person. Sending a request is its own request and leaves the panel's draft as it is. Beside the `agent_shifts_enabled` switch (`inbox-team-member-hours`) it shows how many agents follow HR and the warning.

Locale keys under `inboxBoard.team.hrHours`, beside `inboxBoard.team.memberHours` (ar / en): `managed` دوام هذا الموظف تديره الموارد البشرية / HR manages this employee's working time; `request` اطلب تغيير الدوام / Request a change; `from` من تاريخ / From; `to` إلى تاريخ (اختياري) / To (optional); `note` الدوام المطلوب / Wanted hours; `send` إرسال الطلب / Send request; `off` خارج الدوام / Off; `state.pending` بانتظار الموارد البشرية / Waiting for HR; `state.applied` طُبّق / Applied; `state.rejected` مرفوض: {reason} / Rejected: {reason}; `followers` {count} من {total} يتبعون دوام الموارد البشرية / {count} of {total} follow HR's roster; `followersHint` من لم يكن له دوام هنا صار يتبع أسبوع العمل المعتمد في الموارد البشرية / An agent with no shift here now follows HR's work week.

- [ ] **Step 1: Write the failing tests.** `InboxAgentHrShifts.test.ts`: `an HR-owned agent gets seven read-only days and the request control`; `a pending request shows its state and a rejected one its reason`; `send is off until a start date and a note are given`. `InboxBoardTeam.test.ts`: `with the three features on an HR-owned member's hours are the HR card and an inbox-owned one's the editor`; `an HR-owned member adds nothing to the panel's Save`; `a 409 shifts_managed_by_hr from a shift save shows the managed text and reads the source again`; `an agent in no team gets the same card on the distribution panel`; `the member-hours switch shows how many follow HR`.
- [ ] **Step 2: Run.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- InboxAgentHrShifts InboxBoardTeam`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Check.** Same command plus `inboxMockContract` PASS; `npm -w apps/web run lint && python3 -B tools/arch_policy.py --base origin/main && python3 -B tools/ui_policy.py` exit 0 with no R3 finding.
- [ ] **Step 5:** Report changed files (orchestrator commits: `feat(inbox): show HR's roster and request a change`).

---

## PR 4: teams that follow an HR department

### Task 10: Seams in the two applications

**Layer:** `liwan_hr` and `liwan_inbox`, each inside its own addon; `apps/web` inbox manifest for the bell. **Gates:** unchanged; the new bell kind carries `feature_key` `inbox.team`. **Schema:** none. **Sensitive:** yes (member list writer, conversation release). **Difficulty:** ordinary. **Group:** 4A.

**Files:**
- Modify: `HR/models/hr_department.py`; `INBOX/models/lists.py`, `INBOX/models/agent.py`, `INBOX/models/notification_types.py`, `INBOX/models/mail_message.py`, `INBOX/controllers/settings.py`; `WEB/modules/inbox/manifest.ts`, `apps/web/i18n/locales/{ar,en}/inbox.json`
- Test: create `HR/tests/test_hr_department_staff.py`, `INBOX/tests/test_team_seams.py`; extend `WEB/modules/inbox/__tests__/manifest.test.ts`

**Interfaces (produces):**
- `hr.department._liwan_staff(include_children: bool) -> hr.employee`: active employees of the department's company whose current department is this one, or one below it when asked.
- `liwan.inbox.team._liwan_set_members(users)`: the one writer of a hand edit of `member_ids`; `create_team` and `patch_team` call it.
- `liwan.inbox.agent._liwan_release(user, company, team=None, note=NOTE_RELEASED)`: with `team` only that team's open and pending conversations; `note` is the system note's template. New constant `NOTE_LEFT_TEAM = 'أُلغي إسناد المحادثة من %s لأنه لم يعد في الفريق'`.
- `liwan.inbox.team._liwan_alert_without_receiver()`: one bell per holder of `inbox.settings.manage` in the team's company, kind `inbox.team_unstaffed`, key `inbox.team_unstaffed:<team id>:<partner id>` with `replace=True`, `subject` the team's name. Visible to a caller who holds `inbox.settings.manage` in the team's company; dumped as `{id, kind, team_id, title, created_at, is_read}`.
- Web: bell kind `inbox.team_unstaffed` opens `/inbox/rules?node=team-<team_id>`, worded by `inbox.bell.teamUnstaffed` (فريق «{team}» بلا مستقبل، ورسائله توزَّع على كل من يستطيع الرد / Team "{team}" has no receiver; its messages go to everyone who can reply); `inbox.settings.manage` joins the manifest's bell capabilities.

- [ ] **Step 1: Write the failing tests.**
  - `test_hr_department_staff.py`: `test_sub_departments_count_only_when_asked`; `test_archived_and_other_company_employees_are_left_out`; `test_a_move_dated_tomorrow_does_not_count_today` (a version made with `create_version` dated tomorrow).
  - `test_team_seams.py`: `test_release_with_a_team_touches_only_that_team` (two conversations of one agent in two teams: one unassigned, with the given note); `test_the_unstaffed_bell_rings_each_settings_manager_once` (a second call leaves one row each; a manager of another company gets none; an agent gets none); `test_a_hand_edit_still_goes_through_the_one_writer` (PATCH members answers 200 with the new list).
- [ ] **Step 2: Run.** `npm run test:odoo -- --addons liwan_hr,liwan_inbox --no-dependents`. Expected: FAIL (methods not defined).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Check.** Same command PASS; `python3 -B tools/test_slot.py -- npm -w apps/web run test -- modules/inbox` PASS; `npm -w apps/web run lint` exits 0.
- [ ] **Step 5:** Report changed files (orchestrator commits: `refactor(inbox): open the team seams the HR bridge uses`).

### Task 11: Link, sync and routes in the bridge

**Layer:** bridge addon. **Gates:** `inbox.enabled`, `inbox.team`, `hr.enabled` on every route (reads `operation='read'`); capability `inbox.settings.manage`. **Settings:** `hr_include_children` per team, default on, changed by `inbox.settings.manage`, affects membership at once. **Schema:** four fields on `liwan.inbox.team`; bridge `19.0.1.1.0` with `migrations/19.0.1.1.0/README.md` (new columns and two relation tables, no data change). **Sensitive:** yes. **Difficulty:** hard. **Group:** 4B.

**Files:**
- Create: `BRIDGE/models/team.py`, `BRIDGE/models/hr_sources.py`, `BRIDGE/models/access_service.py`, `BRIDGE/controllers/team_links.py`, `BRIDGE/migrations/19.0.1.1.0/README.md`
- Modify: `BRIDGE/__manifest__.py`, `BRIDGE/models/__init__.py`, `BRIDGE/models/conversation.py` (maintenance also runs the sync), `BRIDGE/controllers/__init__.py`, `CONTRACTS/inbox/bridges.ts`, `tools/arch_documented_sudo.json`, `docs/api/*.json`, `e2e/scenarios/inbox.md`
- Test: create `BRIDGE/tests/test_team_link.py`, `test_team_sync.py`, `test_team_support_fence.py`, `tenant_export_columns.py`, `test_tenant_export.py`; extend `BRIDGE/tests/test_company_isolation.py`, `CONTRACTS/inbox/__tests__/bridges.test.ts`

**Interfaces:**
- Consumes Task 10's four methods, `REPLY` and `MANAGE_SETTINGS` of `liwan_inbox/models/access_service.py`, `attempt` of `liwan_inbox/models/batch.py`.
- Fields on `liwan.inbox.team`: `hr_department_id` (`hr.department`, set null, indexed), `hr_include_children` (default `True`), `hr_excluded_user_ids` (relation `liwan_inbox_team_hr_excluded_rel`), `hr_extra_user_ids` (relation `liwan_inbox_team_hr_extra_rel`). All four join `_liwan_approval_fields`. The department belongs to the team's company.
- Methods on `liwan.inbox.team`: `_liwan_hr_follows() -> bool` (a department that is set and active, with `hr.enabled` and `inbox.team` included); `_liwan_hr_roster() -> dict` (`receiving`, `not_receiving` as `(employee, reason)` with reason `no_account`, `no_reply_permission` or `excluded`, `extra`); `_liwan_hr_link(department, include_children)`; `_liwan_hr_unlink()`; `_liwan_hr_adjust(include_children=None, excluded=None, extra=None)`; `_liwan_hr_sync(companies=None)` and `_liwan_hr_sync_later(companies)` (both `@api.model`); override of `_liwan_set_members` per decision 6.
- Sync rule, for each team that follows: the target is the users of `_liwan_staff(hr_include_children)` plus `hr_extra_user_ids`, kept when active and holding `REPLY` in the team's company, minus `hr_excluded_user_ids`. `member_ids` is written only when it differs. A user who left is released from that team's conversations with `NOTE_LEFT_TEAM` when they can no longer reply in the company, or when `unavailable_release` is `release`. When the target becomes empty from non-empty, `_liwan_alert_without_receiver()` runs. A team whose department is gone loses its exclusions and extras and keeps its members. A team that does not follow is left untouched.
- Link rule: refused with 422 `department_without_receivers` when the department's own target is empty, whatever the extras; current members outside the department who can reply become extras, the others are dropped by the sync; the team's name is not changed.
- Elevation, two sites in `models/team.py`: `sudo()` for the names and accounts a settings manager reads (`hr.department` and `hr.employee`, which `liwan_hr` closes to callers without `hr.departments.read` or `hr.employees.read`), and the system environment (`SUPERUSER_ID`) under which the sync writes `member_ids`, releases conversations and delivers the bell, because HR and access actors hold no inbox ACL and the approval fence must see the system, not the actor. Both `kind` `required`.
- `hr_sources.py`: the hooks of decision 2, and the fence declarations of decision 5 with `_liwan_approval_matters` on `hr.version` and `hr.department`.
- Routes in `team_links.py`:
  - `GET /api/v1/inbox/hr/departments` (`?q=`, paged) returns `{items: [{id, name, parent_id}], total}` of the current company's active departments.
  - `GET /api/v1/inbox/teams/<int:team_id>/hr-link` returns `InboxTeamHrLinkSchema`: `{department: {id, name} | null, include_children, follows, receiving: [{id, name}], not_receiving: [{employee_id, name, user_id: number | null, reason}], extra: [{id, name, receiving}]}`.
  - `PUT .../hr-link` body `{department_id, include_children}`; `PATCH .../hr-link` body any of `{include_children, excluded_user_ids, extra_user_ids}` (409 `team_not_linked` without a link; 422 `invalid` field `extra_user_ids` for a user who cannot reply); `DELETE .../hr-link` answers 204 and leaves the members.
  - `POST /api/v1/inbox/hr/teams` body `{department_id, include_children}` creates a team named after the department and links it in one transaction: 201 `{team, link}`; 422 `inbox_team_name_taken` or `department_without_receivers`.

- [ ] **Step 1: Write the failing tests** on `HrInboxCase`: an HR department `Complaints` with a child `Escalations`; `self.agent` and `self.agent2` employed in `Complaints`; one employee without an account; one with an account and no reply permission. After an HR or access change a model test calls `self.env.cr.precommit.run()` before asserting.

`test_team_link.py` (routes):

| Test | Assertions |
| --- | --- |
| `test_link_fills_the_team_and_names_who_does_not_receive` | `receiving` is the two agents; `not_receiving` has the two others with `no_account` and `no_reply_permission`; `member_ids` equals `receiving` |
| `test_a_department_nobody_can_answer_for_is_refused` (subTest: empty department; nobody eligible; with a capable extra already on the team) | 422 `department_without_receivers`; no field stored |
| `test_linking_an_existing_team_keeps_capable_outsiders_and_drops_the_rest` | an outside agent is in `extra`; a member without the reply permission is gone; the team's name is unchanged |
| `test_a_team_made_from_a_department_takes_its_name_once` | 201 named `Complaints`; renaming the department later leaves the team's name |
| `test_one_department_feeds_two_teams` | both teams hold the same receivers |
| `test_exclude_and_add_by_hand` | an excluded agent leaves `receiving` and shows `excluded`; an extra who cannot reply is 422 `invalid` field `extra_user_ids`; a capable extra is in `member_ids` |
| `test_a_direct_member_edit_is_refused_while_following` | `PATCH /inbox/teams/<id>` with `member_ids` answers 409 `members_follow_department` |
| `test_unlink_leaves_a_manual_team` | 204; members unchanged; the four fields empty; a direct member edit is 200 again |
| `test_the_manager_reads_names_only_without_hr_rights` | a settings manager without any HR capability gets 200; a department item has exactly `id`, `name`, `parent_id`; `GET /api/v1/hr/departments` is still 403 for them |
| `test_a_department_of_another_company_is_refused` | `PUT` with a department of a second company is 422 `invalid` field `department_id`; the list never names it |
| `test_inbox_team_or_hr_off_closes_the_routes_and_hr_shifts_off_does_not` | 403 `feature_not_included` for `inbox.team` and `hr.enabled`; 200 with `hr.shifts` off |
| `test_only_a_settings_manager_links` | an agent and a supervisor get 403 `forbidden` |

`test_team_sync.py` (model):

| Test | Assertions |
| --- | --- |
| `test_a_joiner_enters_and_a_leaver_exits_at_once` | moving an employee in or out through `hr.employee.write({'department_id': ...})` changes `member_ids` after the precommit run |
| `test_sub_departments_follow_the_switch` | an `Escalations` employee receives while the switch is on, not after `_liwan_hr_adjust(include_children=False)`; re-parenting `Escalations` elsewhere removes them |
| `test_an_account_and_the_reply_role_start_receiving_without_a_manual_step` | linking a user, then assigning the agent role, adds them |
| `test_losing_reply_always_releases_and_leaving_follows_the_setting` | role removed: their open conversations of the team are unassigned whatever the setting; department move with `keep`: still assigned; with `release`: unassigned with `NOTE_LEFT_TEAM`; conversations of another team stay |
| `test_an_excluded_person_stays_out_after_coming_back` | exclude, move out, move back: not in `member_ids` |
| `test_the_last_receiver_leaving_rings_once_and_messages_reach_every_agent` | `member_ids` empty; each settings manager has one `inbox.team_unstaffed` row after two syncs; `_liwan_agents()` of a conversation of the team is every reply agent |
| `test_hr_off_pauses_and_back_on_resumes_with_the_hand_edits` | with `hr.enabled` off an HR move changes nothing, a hand-added agent and a hand-removed one are stored; with it on again the next sync keeps the first and leaves the second out |
| `test_an_archived_department_pauses_and_a_deleted_one_leaves_a_manual_team` | archive: link kept, `_liwan_hr_follows()` false; delete: link and lists cleared, members kept |
| `test_a_move_dated_in_the_future_waits_for_its_day` | a version dated tomorrow changes nothing now; with the date moved to today, `_liwan_run_maintenance()` applies it |
| `test_a_failing_sync_never_fails_the_hr_write` | with `_liwan_hr_sync` patched to raise, the employee write and the commit path succeed and one warning is logged |
| `test_an_unpaid_tenant_keeps_following` | tenant suspended for non-payment: a move still changes `member_ids`; `PUT .../hr-link` is refused by the write gate and the link is unchanged |

`test_team_support_fence.py` (with `SupportSettingsMixin` fixtures of `liwan_api/tests/support_settings.py`):

| Test | Assertions |
| --- | --- |
| `test_support_moving_staff_of_a_followed_department_waits_for_the_switch` | switch off: the move is refused in the ORM and `member_ids` is unchanged; switch on: it goes through, one `support.approval_settings_changed` entry names `hr.version`, none names the team, and `member_ids` follows |
| `test_support_moving_staff_of_an_unfollowed_department_is_open` | no refusal and no entry |
| `test_support_links_a_team_only_with_the_switch` | `PUT .../hr-link` as support: 403 `forbidden` off, 200 and logged on |

`tenant_export_columns.py` pins `ADDED = {'inbox_teams': ('hr_department_id', 'hr_include_children', 'hr_excluded_user_ids', 'hr_extra_user_ids')}`.

- [ ] **Step 2: Run.** `npm run test:odoo -- --addons liwan_hr_inbox --no-dependents`. Expected: FAIL (fields and routes missing).
- [ ] **Step 3: Implement** `team.py`, then `hr_sources.py` and `access_service.py`, then the routes and contracts. Measure the bridge: `find odoo-addons/liwan_hr_inbox -name '*.py' -not -path '*/tests/*' -not -path '*/migrations/*' | xargs wc -l` stays under 700; if it does not, move reading logic into the owning application, never raise the limit.
- [ ] **Step 4: Regenerate and register.** `python3 -B tools/api_surface.py`, the two sudo cases, scenario rows.
- [ ] **Step 5: Check.** `npm run test:odoo -- --addons liwan_hr_inbox,liwan_inbox,liwan_hr,liwan_api --no-dependents` PASS (the `liwan_api` census suites included). `python3 -B tools/arch_policy.py --base origin/main && python3 -B tools/sudo_gate.py --base origin/main && python3 -B tools/route_gate_policy.py && python3 -B tools/api_surface.py --check && python3 -B tools/e2e_scenario_coverage.py --check` all exit 0, with no `bridge-model` or `bridge-size` finding.
- [ ] **Step 6:** Report changed files (orchestrator commits: `feat(inbox): let a team follow an HR department`).

### Task 12: The team panel's HR block

**Layer:** `apps/web`, inbox folders, bridge routes only. **Gates:** shown when `hr.enabled` and `inbox.team` are on and the user holds `inbox.settings.manage`. **Sensitive:** no. **Difficulty:** ordinary (`frontend-theme`). **Group:** 4C.

**Files** (names as merged on `origin/main` at `bd1f87a01`):
- Create: `WEB/composables/useInboxTeamHrLink.ts` (top level), `WEB/components/inbox/InboxTeamHrLink.vue`, `WEB/components/inbox/InboxTeamFromDepartment.vue`, `WEB/components/inbox/__tests__/InboxTeamHrLink.test.ts`
- Modify: `WEB/components/inbox/board/panels/Team.vue` (it knows the team's id and owns the `InboxBoardTeamMembers` mount), `board/panels/General.vue` (the teams list with its "add team" button), `board/__tests__/InboxBoardTeam.test.ts`, `board/__tests__/boardHarness.ts`, `apps/web/i18n/locales/{ar,en}/inbox-board.json`, `docs/design-system/components.md` (the two new components), `apps/web/e2e/inbox-ui-preview-data.mjs`, `WEB/composables/inbox/__tests__/inboxMockContract.test.ts`. `board/InboxBoardTeamMembers.vue` stays a plain picker.

**Interfaces:** consumes Task 11's schemas. Produces `useInboxHrDepartments(q)`, `useInboxTeamHrLink(teamId, enabled)`, `useSaveInboxTeamHrLink(teamId)`, `usePatchInboxTeamHrLink(teamId)`, `useDeleteInboxTeamHrLink(teamId)`, `useCreateInboxTeamFromDepartment()`.

Behaviour: `panels/Team.vue` mounts `InboxTeamHrLink` for a saved team (a new team, stop `team-new`, has no id yet). An unlinked team offers "follow an HR department" (department picker, the sub-departments switch on by default). A following team shows the spec's four lines: the department with the switch, who receives with an exclude action, who does not with the reason and "include again" for an excluded person, and those added by hand with an add action; `InboxBoardTeamMembers` is not drawn. A kept but unapplied link shows the paused notice and the plain picker. "Stop following" asks inline. The panel keeps one draft and one Save for the name, the members, the policy and the hours; every link action is its own request, outside that draft, and on success it reads the teams list again (`inboxSettingsKeys.teams`) so the draft's `member_ids` follow the server. While the team follows, the panel's Save sends no `member_ids`. For vendor support whose approval switch is off (`supportReason`) the block's actions are closed, as the picker is. `panels/General.vue`, the panel of the last step, offers "team from an HR department" beside "add team" and selects the created team with `teamStop(id)`.

Locale keys under `inboxBoard.team.hrLink` (ar / en): `follow` اتبع قسمًا من الموارد البشرية / Follow an HR department; `follows` يتبع قسم {name} من الموارد البشرية / Follows department {name} from HR; `includeChildren` يشمل الأقسام الفرعية / Include sub-departments; `receiving` يستقبلون ({count}) / Receiving ({count}); `notReceiving` لا يستقبلون ({count}) / Not receiving ({count}); `reason.no_account` بلا حساب / no account; `reason.no_reply_permission` بلا صلاحية الرد / no reply permission; `reason.excluded` مستبعد / excluded; `exclude` استبعاد / Exclude; `include` إعادة / Include again; `extra` مضافون يدويًا / Added by hand; `add` إضافة / Add; `stop` إيقاف المتابعة / Stop following; `paused` المتابعة متوقفة حتى يعود القسم أو تطبيق الموارد البشرية / Following is paused until the department or HR is back; `fromDepartment` فريق من قسم في الموارد البشرية / Team from an HR department; `errors.noReceivers` لا أحد في هذا القسم يستطيع الرد. أعطِ موظفًا واحدًا على الأقل حسابًا وصلاحية الرد ثم أعد المحاولة / Nobody in this department can reply. Give at least one employee an account and the reply permission, then try again; `errors.membersFollow` أعضاء هذا الفريق يتبعون القسم. استعمل الاستبعاد أو الإضافة اليدوية / This team's members follow the department. Use exclude or add by hand.

- [ ] **Step 1: Write the failing tests.** `InboxTeamHrLink.test.ts`: `an unlinked team offers the department picker with sub-departments on`; `a following team shows the four lines and hides the member picker`; `exclude and include again send the full excluded list`; `adding by hand sends the full extra list`; `a 422 department_without_receivers shows the clear message and stores nothing`; `a paused link shows the notice and the member picker`; `stop following asks inline, then deletes`. `InboxBoardTeam.test.ts`: `with hr.enabled off or without inbox.settings.manage the HR block is not drawn and no bridge route is called`; `the end node offers a team from a department and selects the created team`.
- [ ] **Step 2: Run.** `python3 -B tools/test_slot.py -- npm -w apps/web run test -- InboxTeamHrLink InboxBoardTeam`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Check.** Same command plus `inboxMockContract` PASS; `npm -w apps/web run lint && python3 -B tools/arch_policy.py --base origin/main && python3 -B tools/ui_policy.py` exit 0 with no R3 finding.
- [ ] **Step 5:** Report changed files (orchestrator commits: `feat(inbox): manage a team's HR department on the board`).

### Task 13: Documents and the closing checks

**Layer:** docs. **Sensitive:** no. **Difficulty:** trivial. **Group:** 4D.

**Files:** `docs/agents/repository-layout.md` (the bridge's entry covers both halves), `odoo-addons/liwan_ai/data/help/{ar,en}/inbox.md` (a team that follows a department; working time from HR), `odoo-addons/liwan_ai/data/help/{ar,en}/hr.md` (schedule change requests), `e2e/scenarios/inbox.md` and `e2e/scenarios/hr.md` (journey rows for the four states of the spec's table).

- [ ] **Step 1:** Write the entries.
- [ ] **Step 2: Check.** `python3 -B tools/docs_policy.py && python3 -B tools/e2e_scenario_coverage.py --check && npm run test:odoo -- --addons liwan_ai --no-dependents && npm test`. Expected: all exit 0.
- [ ] **Step 3:** Report changed files (orchestrator commits: `docs(inbox): describe HR departments and working time`).

---

## Open points for the owner (the plan follows each default)

1. Excluded people. The spec's screen has no place to undo an exclusion. Default: they appear under "not receiving" with the reason "excluded" and an "include again" action.
2. Hand edits of a following team. Default: refused while it follows; allowed while the link is paused, and kept when it resumes (decision 6).
3. An archived HR department. Default: pauses the link like HR off; only delete or unlink removes it (decision 7).
4. The HR requests page lands in PR 1, before anything can raise a request. Default: ship it with its empty text. Alternative: hold Task 4 until PR 3.
5. Closed by the merged flow board: member hours are on the team panel, and the distribution panel lists the agents who are in no team with the same control, so every agent has a place where a change can be requested.
6. HR switched back on. Default: following resumes at the next HR or access change or the daily pass, not at the switch itself.
7. What a user can notice of the rename (PR 2). A saved link with `?node=department-<id>` or `?department_id=` opens the board or the list without its selection or filter, and the conversation CSV export names its column `team` instead of `department`. Default: rename them with everything else and keep no alias, as the clean-codebase rule says and because there is no live tenant. Alternative: keep the old link parameters readable for a while, which the plan does not do.

## Self-review

- Spec coverage: behaviour table (Tasks 8 and 11 feature subTests); team decisions 1 to 12 (Task 11 tests, Task 12 screen); vendor support and the fence (Task 11); wording and rename with its sequencing (Tasks 5 to 7, delivery table); working time from HR, the default work week and the follower count (Tasks 2, 8, 9); the request model, its rules and bells (Tasks 3, 4, 8); four checks (Global Constraints); the items left to the planner (decisions 1 to 10, Task 2).
- Types: `_liwan_on_shift` and `_liwan_day_shifts` (Task 2) are what Task 8 calls; `_liwan_submit` (Task 3) is what Task 8's POST calls; `_liwan_staff`, `_liwan_set_members`, `_liwan_release(team=, note=)` and `_liwan_alert_without_receiver` (Task 10) are what Task 11 uses; the contract names of Tasks 3, 8 and 11 are the ones Tasks 4, 9 and 12 import.
- Review Focus: each of the five lines names its test and task.
