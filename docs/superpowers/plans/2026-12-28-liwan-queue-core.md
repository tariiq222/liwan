# Walk-in Queue Core (`liwan_queue`) Implementation Plan

> **For agentic workers:** Use the subagent-driven-development skill (recommended), or execute the plan directly in the session, task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the Odoo application `liwan_queue` whole: tickets issued, called, served and reported per branch, with every staff and public route and the zod contracts, usable with no device and no other application.

**Architecture:** A rank-4 addon that depends on `liwan_api` and `liwan_notify` and names no application. One abstract service (`liwan.queue.service`) is the only writer of tickets, steps and links; ordering, the board and reports are computed on read from the steps. Session-less callers enter through one guest service, the addon's single documented `sudo()`.

**Tech Stack:** Odoo 19 Community (Python), PostgreSQL, zod 4 in `packages/contracts`.

**Spec:** `docs/superpowers/specs/2026-12-28-liwan-queue-design.md`. The frozen names, wire shapes, route tables and consumer contract are in `docs/superpowers/plans/2026-12-28-liwan-queue-roadmap.md` (cited below as "roadmap §N"). Executors read all three; a task brief carries the roadmap sections it names.

## Global Constraints

- Four design checks. Options as settings: every row of spec section 9 is a stored, typed setting on the branch row or the service, changed by `queue.settings.manage`, readable through the API, with the spec's default. Links: none to an application; `liwan_notify` from inside the addon; consumers through `liwan.queue.links` hooks only. Base and modules: base is `queue.enabled`; `queue.kiosk`, `queue.display`, `queue.mobile` are sub-features, each checked on every route it owns. Architecture: files as listed under "File structure"; one stored fact each; a new call order extends `CALL_ORDERS` and one branch of `liwan.queue.ordering`; a new consumer adds a bridge.
- R6: no condition on sector or customer. R7: exactly one `sudo()`, in `models/guest_service.py`, documented as `public_entry`. R9: SQL only in `liwan.queue.counter._liwan_next`, on the addon's own table. R8: nothing commercial.
- Routes: `type='json2'`, decorator order `route`, `api_handler`, `requires_feature`, `requires_capability` (`docs/agents/odoo-rules.md`), serializers whitelist fields, every write returns the full shape, records are looked up inside `request.env.company`.
- Every Python file starts with the Odoo header; manifest `LGPL-3`, author `Tariq Alwalidi`, version `19.0.1.0.0`. Every concrete model sets `_liwan_scope = 'company'`, every abstract one `'global'`.
- Schema: the addon is new, so it stays at `19.0.1.0.0` with no `migrations/` directory as long as plan A lands as one PR. If a part merges first, each later schema change bumps the version with its migration (`docs/migrations.md`).
- Three facts about a step stay apart. State: `'service_started'` fires once on every transition into `serving`, by the agent or by a consumer. Timing: `started_at` is the queue's own measurement, written by the agent's start and empty after a consumer's answer; only reports and the wait estimate read it. Outcome: a ticket was served when a step left with outcome `served` (`ticket._liwan_was_served()`).
- Ownership of a step is the link kind `_liwan_service_owner(step)` returns, asked on every read and never stored. Refusals: 409 `service_owner_mismatch`, 409 `link_conflict`.
- Issuing is idempotent by `request_key` (roadmap §4): required on the public issuing routes, optional for staff, stored on the ticket for its day, never serialized or exported.
- No file outside `tests/` names a consumer, and no test needs another application: the suite passes with `liwan_queue` installed alone.
- A ticket stores no person and no phone. `display_label` leaves the server on a public route only when `display_identity` is `label`, and is erased when the ticket closes.
- Tests: `LiwanApiCase` for HTTP, `@tagged('post_install', '-at_install', 'liwan')`, files discovered by `import_all_tests`. Only scratch databases, through `npm run test:odoo`. Never `liwan_dev` or `odoo19`.
- Commits: `feat(queue): ...` (the scope is valid from task 1's registration commit, because `tools/git_policy.py:19-25` reads the rank-4 addons from the checked tree). The one earlier commit uses `refactor(api): ...`. The orchestrator commits; workers do not. Branch `queue-core`, one PR.

## Review Focus

1. A ticket taken at 00:30 branch time while the server clock (UTC) still shows yesterday: it belongs to today's numbering and today's board. Pinned in tasks 2 and 3.
2. A manager archives a service, or changes its prefix, while tickets of that service are open today: refused with 409, nothing changes. Pinned in task 9.
3. An agent goes home with the point open and a ticket called: the day end closes the ticket and releases the point, so the next morning starts clean. Pinned in task 6.
4. A manager types the pairing code in lowercase or with a space: it binds. Pinned in task 11.
5. A kiosk or display whose services were all archived: it gets an empty list, not an error, and issues nothing. Pinned in task 12.

## Execution

| Task | Class | Reason | Sensitive |
| --- | --- | --- | --- |
| 1 Scaffold and registration | ordinary | scaffold-driven, many small registrations | the role and capability grants |
| 2 Configuration models | ordinary | plain models and constraints | yes: ACL rows and company rules |
| 3 Tickets and numbering | hard | atomic counter under concurrent issuers | yes: concurrency |
| 4 Transitions | hard | twelve-row state machine with locks and events | no |
| 5 Ordering and next | hard | five orders, row locks, two-agent race | yes: concurrency |
| 6 Day end and long-wait bell | ordinary | cron and one notification kind | no |
| 7 Zod contracts | ordinary | transcription of roadmap §3 | no |
| 8 Configuration routes | ordinary | CRUD on a known pattern | yes: route gates, company isolation |
| 9 Ticket, point and board routes | ordinary | many routes, logic already in the service | yes: route gates, company isolation |
| 10 Reports | ordinary | read-time aggregation | no |
| 11 Devices, pairing, guest service | hard | token design and the only elevation | yes: public entry, the `sudo()` case |
| 12 Public device and visitor routes | ordinary | thin routes over tasks 9 and 11, tight brief | yes: public entry |
| 13 Export, strings, API documents | ordinary | registrations and generated files | no |

Order: 1, then the spine 2 → 3 → 4 → 5 → 6, then 9 → 10 → 11 → 12 → 13. In parallel with the spine: task 7 from the start (it owns only `packages/contracts/src/queue/**`), and task 8 once task 2 is done (it owns only `controllers/`, `serializers/` and its two test files, which the spine does not touch). Task 8 and the spine run the same addon's tests in one lane, so the orchestrator serializes their check runs. Everything else is sequential because the tasks share `models/__init__.py`, `controllers/__init__.py`, `security/ir.model.access.csv` and the manifest.

A sensitive task goes implementer, then a separate tester who reruns its tests and adds the refusal cases it finds missing. The branch gets one critical review before the push, in place of the ordinary one.

## File structure

```
odoo-addons/liwan_queue/
  models/  access_service.py feature_registry.py ai_agent.py            task 1 (ai_agent tool: task 9)
           queue_settings.py queue_queue.py queue_point.py
           queue_priority.py queue_hours.py                             task 2 (archive guards: task 9)
           queue_ticket.py queue_ticket_step.py queue_ticket_link.py
           queue_counter.py queue_links.py queue_service.py             task 3
           queue_transitions.py                                         task 4  (_inherit liwan.queue.service)
           queue_ordering.py queue_calling.py                           task 5
           queue_day.py mail_message.py notification_types.py           task 6
           queue_board.py                                               task 9 (public dumps: task 12)
           queue_report.py                                              task 10
           queue_device.py guest_service.py                             task 11
           tenant_export.py                                             task 13
  controllers/  queue_config.py queue_settings.py                       task 8
                queue_tickets.py queue_point_actions.py queue_board.py  task 9
                queue_reports.py                                        task 10
                queue_devices.py public_common.py public_pairing.py     task 11
                public_devices.py public_visitors.py                    task 12
  serializers/  payload.py queue_config.py queue_settings.py (8), queue_ticket.py queue_board.py (9),
                queue_report.py (10), queue_device.py (11), queue_public.py (12)
  security/  queue_capability_groups.xml (1), queue_rules.xml and ir.model.access.csv (2, 3, 11)
  data/  queue_access_permissions.xml (1), queue_cron.xml (6)      i18n/ar.po (13)
packages/contracts/src/queue/  shared config settings tickets board reports devices public index (.ts), __tests__/
```

ACL rows (group `group_cap_queue_<capability>`; r read, w write, c create, u unlink). Each model also gets one global rule `[('company_id', 'in', company_ids)]`; the device rule also admits rows with no company (a pending pairing).

| Model | board.read | tickets.issue | tickets.call | reports.read | settings.manage |
| --- | --- | --- | --- | --- | --- |
| settings | r | | | | r w c |
| queue, priority | r | | | r | r w c |
| hours | r | | | | r w c u |
| point | r | | r w | r | r w c |
| ticket, ticket.step, ticket.link | r | r w c | r w c | r | |
| counter | | | | | r |
| device | | | | | r w u |

---

### Task 1: Scaffold and registration

Layer: application `liwan_queue` plus the registration files of roadmap §7. No route, no schema of its own yet.

**Files:**
- Modify: `odoo-addons/liwan_payments/models/payment_transaction.py:293-296` (rename the local `queue` to `reserve`)
- Create (by `tools/new_app.py`): `odoo-addons/liwan_queue/**`, `packages/contracts/src/queue/**`, `apps/web/app/modules/queue/manifest.ts`, `apps/web/app/pages/queue/index.vue`, `apps/web/i18n/locales/{ar,en}/queue.json`
- Delete after the scaffold: `controllers/queue_records.py`, `models/queue_record.py`, `serializers/queue_record.py`, `tests/test_queue_records.py`, `packages/contracts/src/queue/__tests__/schemas.test.ts`
- Modify: the generated `__manifest__.py`, `models/access_service.py`, `models/feature_registry.py`, `models/ai_agent.py`, `data/queue_access_permissions.xml`, `security/queue_capability_groups.xml`, `security/queue_rules.xml`, `security/ir.model.access.csv`, `tests/common.py`, `tests/test_queue_access_composition.py`, `tests/test_ai_agent.py`, the three `__init__.py`, `packages/contracts/src/queue/index.ts`, the web manifest
- Modify (registration): `tools/arch_layers.json`, `deploy/catalog/solutions/platform_v5.json` and the synced copies, `packages/contracts/src/index.ts`, `packages/commercial-contracts/src/commercial/catalog.ts:27`, `apps/vendor-admin/i18n/locales/{ar,en}/vendor.json`, `apps/web/i18n/locales/{ar,en}/access.json` and `common.json`, `tools/test_managed_policy.py:60`, `tools/test_liwan_cli_operator.py:970`, `apps/control-plane/src/shared/catalog-features.test.ts:67-71`, `apps/control-plane/src/__tests__/worker-catalog-policy.test.ts:86`, `docs/agents/repository-layout.md`
- Test: `odoo-addons/liwan_queue/tests/test_queue_access_composition.py`, `tests/test_queue_features.py`

**Interfaces:**
- Produces: the names of roadmap §2; xml ids `liwan_queue.role_queue_agent`, `liwan_queue.role_queue_manager`, `liwan_queue.group_cap_queue_{board_read,tickets_issue,tickets_call,reports_read,settings_manage}`; `LiwanQueueCase` in `tests/common.py` with users `cls.manager` (role manager), `cls.agent` (role agent), `cls.outsider`.

- [ ] **Step 1: Free the id.** `python3 -B tools/new_app.py queue --name-ar "صفوف الانتظار" --name-en "Queue" --dry-run` prints `NEW_APP_REFUSED 'queue' collides ...` because registering `liwan_queue` makes `queue.` an R2 token (`tools/arch_policy.py:181-193`) and a shared-service file uses a local of that name. Rename that local to `reserve` in the three lines, run `ruff check odoo-addons/liwan_payments`, commit `refactor(api): rename a local in the payment reconcile loop`.

- [ ] **Step 2: Scaffold.** Run the command without `--dry-run`. Expected: 26 `CREATED`, 3 `EDITED`, 7 `SYNCED` lines and the catalog warning.

- [ ] **Step 3: Write the failing tests** (replace the generated bodies).

```python
# tests/test_queue_access_composition.py
KEYS = {'queue.board.read', 'queue.tickets.issue', 'queue.tickets.call', 'queue.reports.read', 'queue.settings.manage'}
def test_capability_catalog_is_the_five_queue_keys(self):      # owner == 'liwan_queue' -> KEYS
def test_agent_role_grants_board_issue_call_only(self):         # KEYS - {'queue.reports.read', 'queue.settings.manage'}
def test_manager_and_vendor_support_hold_all_five(self):
def test_employee_role_grants_no_queue_capability(self):        # role_employee keys & KEYS == set()
def test_issue_and_call_require_board_read(self):               # dependencies of both == {'queue.board.read'}
# tests/test_queue_features.py
def test_registry_declares_enabled_and_three_child_modules(self):
    # 'queue.kiosk', 'queue.display', 'queue.mobile': type boolean, owner liwan_queue, parent 'queue.enabled'
# tests/test_ai_agent.py
def test_agent_is_registered_with_no_tool_yet(self):            # agent key 'queue', feature 'queue.enabled'
```

- [ ] **Step 4: Run** `npm run test:odoo -- --addons liwan_queue --no-dependents`. Expected: FAIL, the new tests name missing keys and roles.

- [ ] **Step 5: Replace the placeholders.** Capabilities, dependencies and grants as roadmap §2, on the pattern of `odoo-addons/liwan_appointments/models/access_service.py:17-41` (no employee grant, vendor support gets all five). Features on the pattern of `odoo-addons/liwan_telephony/models/feature_registry.py:15-58`, labels `جهاز إصدار التذاكر`/`Kiosk`, `شاشة النداء`/`Display`, `التذكرة على الجوال`/`Mobile ticket`. Manifest `depends: ['liwan_api', 'liwan_notify']`. Remove the record model, route, serializer and their ACL and rule rows; leave `queue/index.ts` as `export {}`; set the web manifest's capability strings to `queue.board.read`.

- [ ] **Step 6: Finish the registration.** `web_apps.queue` and the catalog tier exactly as roadmap §7 (tier features: the four `boolean:` keys, `feature_modules` giving the three children the parent, as the `telephony` tier does), then `python3 -B tools/catalog_check.py --sync-release-copies`. Add `queue: ['صفوف الانتظار', 'Queue']`, the vendor keys `vendor.catalog.tiers.queue` and `vendor.pricing.keys.queue_{enabled,kiosk,display,mobile}`, `access.roles.domains.queue`, `access.roles.descriptions.queue_{agent,manager}`, `launcher.apps.queue.description`, the `queue` tier and one more module in the four pinned tests, and a `liwan_queue` paragraph in the repository layout.

- [ ] **Step 7: Run the checks.**

```
npm run test:odoo -- --addons liwan_queue,liwan_payments --no-dependents     # 0 failed, 0 error(s)
python3 -B tools/arch_policy.py --base origin/main                           # exit 0
python3 -B tools/catalog_check.py                                            # CATALOG_OK solutions=1
python3 -B -m unittest discover -s tools -p 'test_managed_policy.py'         # OK
python3 -B -m unittest discover -s tools -p 'test_liwan_cli_operator.py'     # OK
npm -w packages/commercial-contracts run test                                # pass
npm -w apps/control-plane run test -- src/shared/catalog-features.test.ts src/__tests__/worker-catalog-policy.test.ts   # pass
npm -w apps/vendor-admin run test                                            # pass
npm -w apps/web run test -- app/modules && npm -w apps/web run lint          # pass
ruff check odoo-addons/liwan_queue                                           # clean
```

- [ ] **Step 8: Commit** `feat(queue): add the application with its capabilities and roles`.

### Task 2: Configuration models

Layer: `liwan_queue` models and security. Settings added: every branch and service row of spec section 9 except the bridge rows. Schema: five new tables at `19.0.1.0.0`.

**Files:**
- Create: `models/queue_settings.py`, `queue_queue.py`, `queue_point.py`, `queue_priority.py`, `queue_hours.py`
- Modify: `models/__init__.py`, `security/ir.model.access.csv`, `security/queue_rules.xml`, `tests/common.py`
- Test: `tests/test_queue_config_models.py`, `tests/test_queue_orm_access.py`

**Interfaces:**
- Produces, on `liwan.queue.settings` (one row per company, `UNIQUE(company_id)`, `revision`, `public_token`, the fields of `QueueSettings` in roadmap §3):
  - `DEFAULTS`, `INTEGER_RANGES`, `POINT_WORDS = {'window': ('شباك', 'Window'), 'clinic': ('عيادة', 'Clinic'), 'room': ('غرفة', 'Room'), 'desk': ('مكتب', 'Desk'), 'counter': ('كاونتر', 'Counter')}`, `DEFAULT_TIMEZONE = 'Asia/Riyadh'`
  - `_liwan_for(company) -> settings` (empty before the first save), `_liwan_value(company, name)` (stored or default)
  - `_liwan_timezone(company) -> str` (stored, else `company.partner_id.tz`, else the default)
  - `_liwan_today(company, now=None) -> date`, `_liwan_numbering_mode(company, day) -> 'daily' | 'never'`
- On `liwan.queue.queue` (fields of `QueueService`; `UNIQUE(company_id, prefix)`, prefix `[A-Z]{1,3}`; `CALL_ORDERS`): `_liwan_point_word() -> (ar, en)`.
- On `liwan.queue.point` (`label`, `queue_ids`, `operator_id`, `opened_at`, `active`): `_liwan_destination(queue) -> {'ar', 'en'}`.
- On `liwan.queue.priority`: `name_ar`, `name_en`, `weight`, `kiosk_selectable`, `active`.
- On `liwan.queue.hours` (`company_id`, `queue_id`, `weekday`, `from_minute`, `to_minute`): `_liwan_issuing_open(queue, now=None) -> bool`, `_liwan_closed_for_today(queue, now=None) -> bool` (rows apply today and the last one has ended).
- `tests/common.py` gains `cls.queue_a` (prefix `A`), `cls.queue_b` (prefix `B`), `cls.point_1`, `cls.point_2` (both serve A and B), `cls.other_company` with its own service.

- [ ] **Step 1: Write the failing tests.**

```python
def test_prefix_is_unique_in_a_company_archived_included(self):   # archive A, create prefix 'A' -> IntegrityError
def test_default_point_word_is_window_and_a_service_inherits(self):
    self.assertEqual(self.point_1._liwan_destination(self.queue_a), {'ar': 'شباك 1', 'en': 'Window 1'})
def test_a_service_word_overrides_the_branch(self):               # queue_a.point_word='clinic' -> 'عيادة 1'
def test_custom_point_word_needs_both_languages(self):            # ValidationError
def test_no_hours_rows_means_always_open(self):
def test_service_hours_replace_branch_hours_for_that_service(self):
def test_hours_must_end_after_they_start(self):                   # from 1200, to 120 -> IntegrityError
def test_timezone_falls_back_to_the_company_partner_then_riyadh(self):
    # no row and no partner tz -> 'Asia/Riyadh'; partner tz 'Asia/Dubai' -> that; a stored value wins
def test_today_is_the_branch_date_not_utc(self):
    self.assertEqual(Settings._liwan_today(company, datetime(2026, 1, 1, 21, 30)), date(2026, 1, 2))
def test_numbering_reset_change_applies_from_the_next_day(self):
    # write 'never' on day D -> mode(D) == 'daily', mode(D + 1) == 'never'
def test_setting_out_of_range_is_refused(self):                   # recall_limit 6, booked_ratio 11, window 121
def test_agent_reads_config_and_cannot_write_it(self)
def test_manager_writes_config_and_outsider_reads_nothing(self)
def test_config_of_another_company_is_invisible(self)
```

- [ ] **Step 2: Run** `npm run test:odoo -- --addons liwan_queue --no-dependents`. Expected: FAIL, `KeyError: 'liwan.queue.settings'`.

- [ ] **Step 3: Implement the five models, the ACL rows and the rules of "File structure".** Ranges are database CHECKs read from `INTEGER_RANGES`, as `odoo-addons/liwan_appointments/models/appointment_settings.py:55-57` does. `numbering_reset` is stored with `numbering_reset_from`: the stored value applies from that branch day, the other value before it. A night interval is two rows.

- [ ] **Step 4: Run** the same command. Expected: `0 failed, 0 error(s)`.

- [ ] **Step 5: Commit** `feat(queue): add services, points, priorities, hours and settings`.

### Task 3: Tickets, steps, links and numbering

Layer: `liwan_queue` models. Sensitive: concurrency. Schema: four tables.

**Files:**
- Create: `models/queue_ticket.py`, `queue_ticket_step.py`, `queue_ticket_link.py`, `queue_counter.py`, `queue_links.py`, `queue_service.py`
- Modify: `models/__init__.py`, `security/ir.model.access.csv`, `security/queue_rules.xml`, `tests/common.py`
- Test: `tests/fake_consumer.py` (helper), `tests/test_queue_issue.py`, `tests/test_queue_links.py`, `tests/test_queue_numbering_race.py`

**Interfaces:**
- Consumes: `_liwan_today`, `_liwan_numbering_mode`, `_liwan_for` (task 2).
- Produces:
  - `liwan.queue.ticket`: `company_id`, `number`, `day`, `priority_class`, `priority_id`, `display_label`, `source`, `access_token`, `request_key`, `state`, `step_ids`, `link_ids`; `UNIQUE(company_id, day, number)`; unique index on `(company_id, day, request_key)` where `request_key IS NOT NULL`; `_liwan_was_served() -> bool`.
  - `liwan.queue.ticket.step`: the fields of spec section 5 plus `state`; index on `(queue_id, entered_at)` (the cursor of tasks 9 and 12 reads the day's steps through it); unique index on `point_id` where `state IN ('called', 'serving')`; `CHECK(called_at IS NULL OR (point_id IS NULL) <> (destination_label IS NULL))`.
  - `liwan.queue.ticket.link`: `ticket_id`, `kind`, `ref`, stored related `ticket_state`; unique index on `(kind, ref)` where `ticket_state = 'open'`.
  - `liwan.queue.counter`: `queue_id`, `day`, `last`, `UNIQUE(queue_id, day)`; `NEVER_DAY = date(1970, 1, 1)`; `_liwan_next(queue, day) -> int`.
  - `liwan.queue.links`: the six hooks of roadmap §6 with their defaults, and `EVENTS = ('issued', 'called', 'service_started', 'step_left', 'ticket_closed')`.
  - `liwan.queue.service`: `_liwan_issue(queue, *, source, priority_class='walk_in', priority=None, display_label=None, links=(), issuer=None, request_key=None) -> ticket` (`issuer` is `'user-<id>'`, `'device-<id>'` or `'entry-<company id>'`), `_liwan_ensure_ticket(queue, links, priority_class, display_label=None) -> ticket`, `_liwan_ticket_for(link) -> ticket`, `_liwan_writing()` (context manager), `_liwan_emit(step, event)`.
  - `tests/common.py` gains `self.issue(queue=None, **kwargs) -> ticket` and `self.at(dt)` (frozen clock).
  - `tests/fake_consumer.py`: `FakeConsumer(case, kind, owns=False)`, a test-only consumer that patches the six hooks on the registry class of `liwan.queue.links`, each wrapping the implementation before it as a bridge's `super()` would, so two can be stacked. Attributes: `enabled` (false makes every hook answer as if the consumer were not installed), `events` (the `(step id, event)` pairs it received), `promised` (ticket id to datetime). It changes no file outside `tests/`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_numbers_run_per_service_and_day(self):
    # A-001, A-002, B-001 today; tomorrow A-001 again
def test_never_reset_keeps_counting_across_days(self):            # A-001 today, A-002 tomorrow
def test_issue_opens_one_waiting_step(self):
    # step.state == 'waiting', entered_at == queued_at, call_count == 0, ticket.state == 'open'
def test_ticket_day_is_the_branch_date(self):                     # issued at 21:30 UTC -> day is tomorrow, number '-001'
def test_special_needs_a_priority_and_other_classes_refuse_one(self)
def test_issue_refuses_an_archived_or_foreign_service(self)
def test_token_is_random_and_at_least_32_characters(self)
def test_same_key_and_issuer_on_the_same_day_answer_the_first_ticket(self):
    # issue twice with issuer 'device-5', key K -> same id and number, counter.last == 1
def test_two_keys_give_two_numbers(self)
def test_the_same_key_from_another_issuer_or_on_the_next_day_is_a_new_ticket(self)
def test_a_key_without_an_issuer_is_a_programming_error(self):    # ValueError
def test_ensure_ticket_returns_the_open_ticket_of_any_link(self):
    # FakeConsumer('test.kind'): two calls with ('test.kind', '7') -> same ticket, one step
def test_ensure_ticket_adds_the_links_the_ticket_lacks(self)
def test_links_of_two_open_tickets_are_409_link_conflict(self):   # details.ticket_ids names both; nothing merged
def test_ensure_ticket_refuses_an_unregistered_kind(self):        # ValueError
def test_was_served_follows_the_outcome(self):                    # False while open; set by a step left 'served'
def test_a_closed_ticket_frees_its_link(self)
def test_direct_write_outside_the_service_is_refused(self):       # agent env: step.write({...}) -> AccessError
def test_issued_event_reaches_the_links_hook(self)
# tests/test_queue_numbering_race.py (BaseCase, committed fixtures, scratch database only)
def test_concurrent_issuers_get_distinct_consecutive_numbers(self):
    # 20 rounds: two cursors issue in one service; the second waits for the first commit, then returns or
    # raises a serialization failure that the test replays once in a new transaction, as Odoo's request retry does
    self.assertEqual(sorted(numbers), ['A-%03d' % n for n in range(1, 41)])
def test_concurrent_duplicates_of_one_key_give_one_ticket(self):
    # two cursors issue with the same issuer and key; the loser fails on the counter row or the key index,
    # the test replays it once, and the replay returns the winner's ticket: one row, one number
```

- [ ] **Step 2: Run** `npm run test:odoo -- --addons liwan_queue --no-dependents`. Expected: FAIL, unknown models.

- [ ] **Step 3: Implement.** `_liwan_next` is one statement in the caller's transaction, the technique of `odoo-addons/liwan_api/models/public_limit.py:44-56`:

```sql
INSERT INTO liwan_queue_counter (queue_id, day, last) VALUES (%s, %s, 1)
ON CONFLICT (queue_id, day) DO UPDATE SET last = liwan_queue_counter.last + 1 RETURNING last
```

The day key is the ticket's day, or `NEVER_DAY` when the numbering mode of that day is `never`. The number is `'%s-%03d' % (prefix, last)`. Tickets, steps and links refuse `create`, `write` and `unlink` unless a cursor-level marker set by `_liwan_writing()` is present (precommit data as in `odoo-addons/liwan_core/models/protected_write.py:13-27`, never the context). The race tests follow `odoo-addons/liwan_appointments/tests/test_appointment_race.py:17-33`, including the hard gate on a `liwan_scratch_` database.

Request key: `_liwan_issue` first looks for today's ticket of the company whose `request_key` is `'<issuer>:<key>'` and returns it; otherwise it issues and stores that value. The unique index is the guarantee. A `UniqueViolation` on it is re-raised as `odoo.exceptions.ConcurrencyError`, which Odoo's request retry replays like the counter's serialization failure, and the replay takes the lookup path. `_liwan_ensure_ticket` takes no key: the link is its key.

- [ ] **Step 4: Run** the same command. Expected: `0 failed, 0 error(s)`.

- [ ] **Step 5: Commit** `feat(queue): issue tickets with per-service numbering`.

### Task 4: Transitions

Layer: `liwan_queue` service. No schema change.

**Files:**
- Create: `models/queue_transitions.py` (`_inherit = 'liwan.queue.service'`)
- Modify: `models/__init__.py`, `tests/common.py`
- Test: `tests/test_queue_transitions.py`, `tests/test_queue_consumer_contract.py`

**Interfaces:**
- Consumes: task 3's models, `_liwan_writing`, `_liwan_emit`; settings `recall_limit`, `transfer_position`; service field `no_show_action`.
- Produces: `_liwan_mark_called(step, *, point=None, destination_label=None) -> step` (the waiting to called write: `called_at`, `call_count` 1, `called_by_id`, the destination, the `'called'` event; task 5 chooses and locks the step, then calls this); `_liwan_recall(step)`, `_liwan_postpone(step)`, `_liwan_start(step)`, `_liwan_finish(step)`, `_liwan_no_show(step)`, `_liwan_transfer(step, queue)`, `_liwan_cancel(ticket)`, `_liwan_answer(link)`, `_liwan_close(link, outcome)`, each returning the ticket's current step (or the ticket for cancel and close); `_liwan_locked_step(step, states) -> step`; `_liwan_allowed_actions(step) -> frozenset[str]` (state, recall limit and `_liwan_service_owner` only, no capability); `_liwan_notify_operators(queues)`. `tests/common.py` gains `self.call(ticket, point=None) -> step` over `_liwan_mark_called`.

- [ ] **Step 1: Write the failing tests** (one per row of the state table in spec section 5).

```python
def test_mark_called_needs_exactly_one_of_point_and_destination_label(self)
def test_recall_counts_up_to_the_limit_then_conflicts(self):      # limit 3: call_count 1, 2, 3, then ApiError 409
def test_postpone_requeues_at_now_and_marks_sent_back(self):      # queued_at moves, entered_at stays, point freed
def test_start_sets_started_at_and_fires_service_started_once(self)
def test_answer_fires_service_started_once_and_leaves_started_at_empty(self)
def test_finish_serves_closes_the_ticket_and_erases_the_label(self)
def test_no_show_close_closes_the_ticket(self)
def test_no_show_back_of_line_opens_a_sent_back_step_with_the_same_number(self)
def test_transfer_keeps_the_number(self):                         # old step left/transferred, new waiting in B
def test_transfer_position_keep_time_copies_queued_at_and_end_uses_now(self)
def test_transfer_refuses_the_same_an_archived_or_a_foreign_service(self)   # ApiError 422, field 'queue_id'
def test_cancel_closes_from_waiting_or_called_and_conflicts_from_serving(self)
def test_answer_moves_waiting_or_called_to_serving(self)
def test_close_by_link_leaves_served_or_cancelled(self)
def test_every_action_from_a_wrong_state_is_409_and_changes_nothing(self)   # table-driven over all nine
def test_allowed_actions_follow_state_limit_and_service_ownership(self):
    # called: {recall, postpone, start, no_show, transfer, cancel}; at the limit no 'recall';
    # serving: {finish, transfer}; a service-owned step never offers 'start' or 'finish'
def test_events_reach_the_links_hook_in_order(self):              # called, service_started, step_left, ticket_closed
def test_a_change_notifies_the_operators_of_open_points(self):    # bus 'liwan/queue', {company_id, queue_ids}
# tests/test_queue_consumer_contract.py (FakeConsumer only; no other application is installed)
def test_a_test_only_consumer_registers_a_kind_and_drives_a_ticket(self):
    # visit = FakeConsumer(self, 'test.visit', owns=True): ensure -> answer -> close 'served' through its link;
    # visit.events == issued, service_started, step_left, ticket_closed
def test_a_consumer_answered_and_closed_ticket_was_served_without_started_at(self):
    # step.started_at is False, step.outcome == 'served', ticket._liwan_was_served() is True
def test_a_no_show_or_cancelled_ticket_was_not_served(self)
def test_another_consumers_answer_or_close_on_an_owned_step_is_refused(self):   # ApiError 409 'service_owner_mismatch'
def test_agent_start_and_finish_on_an_owned_step_are_refused(self):             # same code
def test_on_a_queue_owned_step_a_consumer_may_only_cancel(self):
    # booking = FakeConsumer(self, 'test.booking'): answer and close 'served' -> 409; close 'cancelled' while waiting works
def test_two_consumers_on_one_ticket_keep_the_served_outcome(self):
    # links test.booking and test.visit (owner); the visit answers and closes; both consumers get ticket_closed
    # with _liwan_was_served() True, and the booking consumer got service_started once
def test_a_consumer_switched_off_hands_its_steps_back_to_the_queue(self):
    # visit.enabled = False on a step it answered: allowed actions are {'finish', 'transfer'}, the agent finishes,
    # the link dumps as {'kind': 'test.visit'}, the ticket was served
def test_queues_without_links_work_while_a_consumer_is_switched_off(self)   # issue, next, start, finish
```

- [ ] **Step 2: Run** `npm run test:odoo -- --addons liwan_queue --no-dependents`. Expected: FAIL, missing methods.

- [ ] **Step 3: Implement.** Every transition calls `_liwan_locked_step` first: `step.lock_for_update()` then a state re-read. Odoo's lock does not wait; it raises `LockError` when another transaction holds the row (`/Users/tariq/code/odoo/odoo/orm/models.py:5587-5595`), and `api_handler` would answer that as 422, so the helper turns `LockError` and a wrong state into `ApiError(409, 'conflict', ...)`. A ticket closes when its last step is left and no new step opens. `'service_started'` is emitted in the one place that writes `state = 'serving'`; only `_liwan_start` also writes `started_at`. Ownership is decided by one helper that asks `_liwan_service_owner(step)` each time: `_liwan_answer` and `_liwan_close(link, 'served')` need the link's kind to be the owner; `_liwan_close(link, 'cancelled')` also works on a waiting or called step the queue owns; `_liwan_start` and `_liwan_finish` need no owner. Every other combination is `ApiError(409, 'service_owner_mismatch', ...)`. The bus send follows `odoo-addons/liwan_chat/models/chat_service.py:320-322`.

- [ ] **Step 4: Run** the same command. Expected: `0 failed, 0 error(s)`.

- [ ] **Step 5: Commit** `feat(queue): add the ticket state machine`.

### Task 5: Ordering and next

Layer: `liwan_queue` service. Sensitive: concurrency. No schema change.

**Files:**
- Create: `models/queue_ordering.py` (`liwan.queue.ordering`), `models/queue_calling.py` (`_inherit = 'liwan.queue.service'`)
- Modify: `models/__init__.py`
- Test: `tests/test_queue_ordering.py`, `tests/test_queue_next.py`, `tests/test_queue_next_race.py`

**Interfaces:**
- Consumes: `_liwan_promised_times` (task 3), `_liwan_mark_called` (task 4).
- Produces: `liwan.queue.ordering._liwan_ordered_waiting(queues, now, pick=None) -> list[int]` (step ids); `_liwan_call_next(queues, point=None, destination_label=None, pick=None) -> step` (empty when nobody waits); `_liwan_open_point(point)`, `_liwan_close_point(point)`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_special_goes_first_by_weight_then_queued_at(self)
def test_promised_time_puts_in_window_booked_ahead_by_appointment_time(self):
    # windows 15/15: a booked ticket that arrived 10 minutes before its time precedes an earlier walk-in;
    # two such tickets order by appointment time; one that arrived 40 minutes early is ordinary
def test_promised_time_without_a_consumer_equals_arrival(self)
def test_a_sent_back_booked_step_is_ordinary(self)
def test_arrival_ignores_the_class(self)
def test_booked_first(self)
def test_ratio_two_booked_per_walk_in(self):                      # calls come out B, B, W, B, B, W
def test_ratio_calls_what_waits_when_one_class_is_empty(self)
def test_separate_pick_narrows_to_one_class_and_no_pick_is_arrival(self)
def test_a_point_of_two_services_takes_special_first_then_the_oldest(self)
def test_next_calls_the_first_step_to_the_point(self):
    # state 'called', call_count 1, called_by the agent, destination {'ar': 'شباك 1', 'en': 'Window 1'}
def test_next_on_an_occupied_point_is_409(self)
def test_next_by_someone_who_is_not_the_operator_is_forbidden(self)
def test_next_with_nobody_waiting_returns_nothing(self)
def test_consumer_next_takes_a_destination_label_and_no_point(self)
def test_a_user_operates_one_point_and_a_taken_point_is_409(self)
def test_close_point_refuses_while_a_ticket_is_called_or_serving(self)
# tests/test_queue_next_race.py (BaseCase, committed fixtures)
def test_two_agents_get_different_tickets(self):   # two points, both call next before either commits
def test_two_presses_on_one_point_leave_one_called_step(self):    # the second is ApiError 409
```

- [ ] **Step 2: Run** `npm run test:odoo -- --addons liwan_queue --no-dependents`. Expected: FAIL, missing model and methods.

- [ ] **Step 3: Implement.** Ordering rules the tests do not fully determine:
  - Special steps first, by `priority_id.weight` descending, then `queued_at`.
  - `promised_time`: a step is "in window" when it is booked, not `sent_back`, has a promised time `p`, and `p - before <= entered_at <= p + after`. In-window steps go next, by `p` then `queued_at`; the rest by `queued_at`.
  - `ratio`: with `b` and `w` the booked and walk-in steps of that service called today (special excluded), the next is a walk-in when `b >= booked_ratio * (w + 1)` and one waits, else a booked one, else whoever waits.
  - Several services: take the first candidate of each, special first, then the smallest `queued_at`.

  `_liwan_call_next` in one transaction: lock the point (`LockError` becomes 409), refuse 409 when the point has a `called` or `serving` step, then `Step.browse(ordered_ids).try_lock_for_update(limit=1)`, which keeps the given order and skips rows another transaction holds (`/Users/tariq/code/odoo/odoo/orm/models.py:5598-5628`, `/Users/tariq/code/odoo/odoo/tools/query.py:230-253`). A point is opened by one user, and a user holds one point.

- [ ] **Step 4: Run** the same command. Expected: `0 failed, 0 error(s)`.

- [ ] **Step 5: Commit** `feat(queue): order waiting tickets and call the next one`.

### Task 6: Day end, closing policy and the long-wait bell

Layer: `liwan_queue` service, cron, notification type registered inside the addon. Schema: one selection value on `mail.message`.

**Files:**
- Create: `models/queue_day.py`, `models/mail_message.py`, `models/notification_types.py`, `data/queue_cron.xml`
- Modify: `models/__init__.py`, `__manifest__.py`
- Test: `tests/test_queue_day.py`, `tests/test_queue_notifications.py`

**Interfaces:**
- Consumes: transitions (task 4), `_liwan_close_point` (task 5), `_liwan_closed_for_today` (task 2), `liwan.notify.service._liwan_deliver` (`odoo-addons/liwan_notify/models/notify_service.py:47`), `liwan.access.service._liwan_users_with_capability` (`odoo-addons/liwan_core/models/access_service.py:464`).
- Produces: `liwan.queue.service._liwan_tick(now=None)`; kind `queue.long_wait`; bell row `{id, kind, queue_id, title, created_at, is_read, href: '/queue/board'}`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_day_end_cancels_waiting_and_called_and_serves_serving(self):
    # yesterday's steps: waiting, called -> left/cancelled; serving -> left/served, auto_closed; tickets closed
def test_day_end_releases_every_point(self):                      # operator_id and opened_at cleared
def test_serve_remaining_keeps_waiting_steps_after_hours(self)
def test_cancel_at_close_cancels_waiting_steps_after_the_last_interval(self)
def test_long_wait_bells_each_manager_once_per_step(self):        # long_wait_minutes 10, two ticks -> one row each
def test_long_wait_zero_sends_nothing(self)
def test_bell_text_names_the_service_and_no_ticket(self)
def test_bell_row_is_listed_only_for_a_settings_manager(self)
def test_tick_with_nothing_to_do_writes_nothing(self)
```

- [ ] **Step 2: Run** `npm run test:odoo -- --addons liwan_queue --no-dependents`. Expected: FAIL.

- [ ] **Step 3: Implement.** One cron every 5 minutes as `base.user_root` (shape of `odoo-addons/liwan_appointments/data/appointments_cron.xml:3-12`) runs `_liwan_tick`, per company: close the open tickets of earlier branch days and release the points; with `cancel_at_close`, cancel the waiting steps of services whose hours have ended; deliver the bell with the key `queue.long_wait:<step id>:<partner id>`. The kind follows `odoo-addons/liwan_helpdesk/models/mail_message.py:13-16` and `notification_types.py:18-56`.

- [ ] **Step 4: Run** the same command. Expected: `0 failed, 0 error(s)`.

- [ ] **Step 5: Commit** `feat(queue): close the day and warn about long waits`.

### Task 7: Zod contracts

Layer: `packages/contracts/src/queue/` only. Runs in parallel with tasks 2 to 6.

**Files:**
- Create: `shared.ts`, `config.ts`, `settings.ts`, `tickets.ts`, `board.ts`, `reports.ts`, `devices.ts`, `public.ts`, `__tests__/schemas.test.ts`
- Modify: `index.ts` (re-export the eight files)

**Interfaces:**
- Produces: one strict schema and one inferred type per shape of roadmap §3, named `<Shape>Schema` and `<Shape>`; request schemas `QueueServiceCreateSchema`, `QueueServicePatchSchema` (same pair for point, priority, hours), `QueueSettingsPatchSchema`, `QueueRequestKeySchema`, `QueueIssueRequestSchema` (key optional), `QueueKioskIssueRequestSchema` and `QueueEntryIssueRequestSchema` (key required), `QueueTransferRequestSchema`, `QueueNextRequestSchema`, `QueueDevicePairRequestSchema`, `QueueDevicePatchSchema`; list schemas `Queue<Shape>ListSchema`; `QueueBusEventSchema` (`{company_id, queue_ids}`).

- [ ] **Step 1: Write the failing test.** For every response schema: one sample with exactly the keys of roadmap §3 parses, and the same sample with one extra key fails. Plus:

```ts
it('lets a ticket link carry a bridge\'s own keys', () => {
  expect(QueueTicketSchema.parse({ ...ticket, links: [{ kind: 'appointments.booking', booking_id: 4 }] }).links).toHaveLength(1)
})
it('bounds the numeric settings', () => {
  expect(QueueSettingsPatchSchema.safeParse({ revision: 1, recall_limit: 6 }).success).toBe(false)
})
it('requires a well-formed request key on the public issuing requests only', () => {
  expect(QueueKioskIssueRequestSchema.safeParse({ token: 't', queue_id: 1 }).success).toBe(false)
  expect(QueueKioskIssueRequestSchema.safeParse({ token: 't', queue_id: 1, request_key: 'short' }).success).toBe(false)
  expect(QueueIssueRequestSchema.safeParse({ queue_id: 1 }).success).toBe(true)
})
it('exports nothing outside the Queue prefix', () => {
  expect(Object.keys(queue).filter(name => !name.startsWith('Queue'))).toEqual([])
})
```

- [ ] **Step 2: Run** `npm -w packages/contracts run test -- src/queue`. Expected: FAIL, unresolved imports.

- [ ] **Step 3: Write the schemas** from roadmap §3 (`z.strictObject`, links `z.looseObject({ kind: z.string() })`), on the layout of `packages/contracts/src/appointments/`.

- [ ] **Step 4: Run** the test again and `npm -w packages/contracts run build`. Expected: PASS, no type error.

- [ ] **Step 5: Commit** `feat(queue): add the queue contracts`.

### Task 8: Configuration and settings routes

Layer: `liwan_queue` controllers and serializers. Sensitive: route gates and company isolation. Feature `queue.enabled`; capabilities as roadmap §4. May run in parallel with tasks 3 to 6.

**Files:**
- Create: `controllers/queue_config.py`, `controllers/queue_settings.py`, `serializers/payload.py`, `serializers/queue_config.py`, `serializers/queue_settings.py`
- Modify: `controllers/__init__.py`, `serializers/__init__.py`
- Test: `tests/test_queue_config_routes.py`, `tests/test_queue_settings_routes.py`

**Interfaces:**
- Consumes: task 2's models and helpers.
- Produces: the first seven rows of roadmap §4; `dump_service`, `dump_point`, `dump_priority`, `dump_hours`, `dump_settings(company, viewer)`; `parse_*` readers that reject unknown keys with 422.

- [ ] **Step 1: Write the failing tests.** For each of the four resources and for settings: the 200 body has exactly the keys of roadmap §3; the agent gets 403 on every write; the outsider gets 403 on every read; `queue.enabled` closed refuses read and write; a record of `cls.other_company` is 404; an unknown key or an out-of-range value is 422 with `field`. Plus:

```python
def test_get_settings_before_the_first_save_answers_the_defaults(self):
    # revision 0, default_point_word 'window', recall_limit 3, ticket_paper '80mm', mobile_entry None
def test_first_patch_creates_the_row_with_a_branch_token(self):   # revision 1, mobile_entry.branch_id == company.id
def test_stale_revision_is_409(self)
def test_numbering_reset_change_reports_the_day_it_applies(self): # numbering_reset_from == tomorrow
def test_archive_and_restore_through_patch(self):                 # active false, then listed only with ?active=all
def test_duplicate_prefix_is_422_on_prefix(self)
def test_delete_hours_answers_deleted_and_id(self)
def test_agent_never_sees_the_branch_token(self):                 # GET /settings as agent -> 403
```

- [ ] **Step 2: Run** `npm run test:odoo -- --addons liwan_queue --no-dependents`. Expected: FAIL, 404 on the new paths.

- [ ] **Step 3: Implement** on the pattern of `odoo-addons/liwan_appointments/controllers/appointment_settings.py:22-52` (revision check, savepoint, 409). The delete answer follows `odoo-addons/liwan_telephony/controllers/telephony_ivr.py:64`.

- [ ] **Step 4: Run** the same command and `python3 -B tools/route_gate_policy.py`. Expected: `0 failed, 0 error(s)`; `route gate policy: ok`.

- [ ] **Step 5: Commit** `feat(queue): serve the queue configuration and settings`.

### Task 9: Ticket, point and board routes

Layer: `liwan_queue` controllers, serializers, one read model. Sensitive: route gates and company isolation.

**Files:**
- Create: `models/queue_board.py` (`liwan.queue.board`), `controllers/queue_tickets.py`, `controllers/queue_point_actions.py`, `controllers/queue_board.py`, `serializers/queue_ticket.py`, `serializers/queue_board.py`
- Modify: `models/__init__.py`, `controllers/__init__.py`, `serializers/__init__.py`, `models/queue_queue.py` and `models/queue_point.py` (archive and prefix guards), `models/ai_agent.py`, `tests/test_ai_agent.py`
- Test: `tests/test_queue_ticket_routes.py`, `tests/test_queue_point_routes.py`, `tests/test_queue_board_routes.py`, `tests/test_queue_company_isolation.py`

**Interfaces:**
- Consumes: tasks 3 to 5 (service), `_liwan_allowed_actions` (task 4), the hooks `_liwan_dump_link`, `_liwan_promised_times`, `_liwan_service_owner` and `FakeConsumer` (task 3), `_liwan_issuing_open` (task 2), task 8's serializers.
- Produces: the ticket, point-action and board rows of roadmap §4; `liwan.queue.board` with `_liwan_board(company, user) -> dict`, `_liwan_cursor(company, queues=None, extra=()) -> str` (`queues` narrows the scope, `extra` adds values the caller's answer depends on), `_liwan_waiting_ahead(step) -> int`, `_liwan_estimated_wait_minutes(queue, ahead) -> int | None`, `_liwan_slip(ticket) -> dict`; `dump_ticket(ticket, capabilities)` (the `actions` list is `_liwan_allowed_actions` cut down to what the caller's capabilities allow); the AI read tool `queue.board` over `GET /api/v1/queue/board` behind `queue.board.read`, with `display_label` in `sensitive_fields`.

- [ ] **Step 1: Write the failing tests.** For every route: the 200 key set of roadmap §3, 403 without the capability, the feature closed, 404 for another company's record. Plus:

```python
def test_issue_answers_ticket_access_and_slip(self):
    # slip.number 'A-001', paper '80mm', output 'print', heading_ar and heading_en the company name by default
def test_a_repeated_request_key_answers_the_first_ticket_and_no_key_issues_again(self):
    # POST twice with request_key K -> same ticket.id, number and access.token; POST twice without -> two numbers
def test_the_request_key_is_in_no_response(self)
def test_start_on_a_step_a_consumer_owns_is_409_service_owner_mismatch(self):   # FakeConsumer(owns=True)
def test_a_link_grants_no_queue_capability(self):
    # a user with no queue capability whose consumer linked a ticket gets 403 on every queue route;
    # the agent's capability keys are the same before and after the link
def test_staff_issue_ignores_closed_hours(self)
def test_a_board_reader_without_issue_cannot_issue_or_cancel(self)
def test_transfer_of_a_waiting_ticket_needs_issue_or_call_and_of_a_called_one_needs_call(self)
def test_actions_list_only_what_the_caller_may_do(self):          # board-only reader -> []
def test_action_from_a_wrong_state_is_409_conflict(self)
def test_next_returns_the_ticket_or_null(self)
def test_board_counts_waiting_and_longest_wait_and_names_my_point(self)
def test_board_next_lists_at_most_five_in_call_order(self)
def test_cursor_changes_on_a_ticket_change_and_on_a_configuration_change(self)
def test_cursor_changes_when_issuing_hours_open_or_close_with_no_write(self):   # clock moved across an interval edge
def test_cursor_changes_when_the_branch_day_rolls_over(self)
def test_cursor_is_stable_while_nothing_changes(self)
def test_estimated_wait_is_null_when_the_setting_is_off_or_nothing_was_served(self)
def test_list_filters_by_day_queue_and_step_state_and_pages(self)
def test_archiving_a_service_with_open_steps_is_409(self)
def test_prefix_change_with_tickets_today_is_409(self)
def test_archiving_an_open_or_occupied_point_is_409(self)
def test_each_route_sees_only_the_working_company(self):          # CompanyIsolationCase, liwan_api/tests/common.py:162
```

- [ ] **Step 2: Run** `npm run test:odoo -- --addons liwan_queue --no-dependents`. Expected: FAIL.

- [ ] **Step 3: Implement.** Estimated wait: the average `left_at - started_at` of the service's last 20 served steps today, times the steps ahead, divided by the open points serving it, in whole minutes; `None` when `show_estimated_wait` is off or there is no served step. Only served steps with a `started_at` enter that average. The cursor is a digest, computed per request and stored nowhere, of: the branch day; for each service in scope whether it is issuing now; the newest `write_date` and the count of the steps in scope entered today (one aggregate on the `(queue_id, entered_at)` index); the newest `write_date` and the count of the service, point, priority, hours and settings rows in scope; and `extra`.

- [ ] **Step 4: Run** the same command and `python3 -B tools/route_gate_policy.py`. Expected: `0 failed, 0 error(s)`; `route gate policy: ok`.

- [ ] **Step 5: Commit** `feat(queue): serve tickets, points and the live board`.

### Task 10: Reports

Layer: `liwan_queue`, read only. Feature `queue.enabled`, capability `queue.reports.read`.

**Files:**
- Create: `models/queue_report.py` (`liwan.queue.report`), `serializers/queue_report.py`, `controllers/queue_reports.py`
- Modify: `models/__init__.py`, `controllers/__init__.py`, `serializers/__init__.py`
- Test: `tests/test_queue_reports.py`

**Interfaces:**
- Produces: `GET /api/v1/queue/reports` answering `QueueReport`; `_liwan_report(company, first_day, last_day) -> dict`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_rows_count_each_outcome_per_service_point_and_agent(self):
    # fixture: A issued 3 (served, no_show, cancelled), one transferred to B and served there
    # by_queue A: issued 3, served 1, no_show 1, cancelled 1, transferred 1; by_queue B: issued 0, served 1
def test_average_wait_is_called_at_minus_entered_at(self)
def test_service_time_counts_only_steps_with_started_at(self):    # a consumer-answered step is left out
def test_from_and_to_default_to_today(self)
def test_range_longer_than_92_days_is_422(self)
def test_needs_reports_read_and_the_feature(self)
def test_another_company_is_not_counted(self)
```

- [ ] **Step 2: Run** `npm run test:odoo -- --addons liwan_queue --no-dependents`. Expected: FAIL.

- [ ] **Step 3: Implement** with `_read_group` over `liwan.queue.ticket.step`; nothing is stored.

- [ ] **Step 4: Run** the same command. Expected: `0 failed, 0 error(s)`.

- [ ] **Step 5: Commit** `feat(queue): report waits and service times from the steps`.

### Task 11: Devices, pairing and the guest service

Layer: `liwan_queue` model, the guest service, staff device routes, public pairing routes. Sensitive: public token entry and the documented `sudo()`. Features: `queue.kiosk`, `queue.display`. Schema: one table.

**Files:**
- Create: `models/queue_device.py`, `models/guest_service.py`, `controllers/public_common.py`, `controllers/public_pairing.py`, `controllers/queue_devices.py`, `serializers/queue_device.py`
- Modify: `models/__init__.py`, `controllers/__init__.py`, `serializers/__init__.py`, `security/ir.model.access.csv`, `security/queue_rules.xml`, `tools/arch_documented_sudo.json`, `tools/route_gate_allowlist.json`
- Test: `tests/test_queue_devices.py`, `tests/test_queue_guest.py`, `tests/test_queue_pairing_routes.py`

**Interfaces:**
- Produces:
  - `liwan.queue.device`: `company_id` (empty while pending), `name`, `kind`, `queue_ids`, `token_hash`, `pairing_code`, `pairing_secret_hash`, `pairing_expires_at`, `paired_at`, `last_seen_at`, `voice_available`; `CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'`, `CODE_LENGTH = 6`, `PAIRING_MINUTES = 10`, `MAX_PENDING = 50`; `_liwan_bind(code, kind, name, queues) -> device`.
  - `liwan.queue.guest`: `_liwan_new_pairing() -> (device, code, secret)`, `_liwan_pending(device_id, secret) -> device`, `_liwan_claim_token(device) -> str`, `_liwan_device(device_id, token, kind) -> device`, `_liwan_ticket(ticket_id, token) -> ticket`, `_liwan_branch(company_id, token) -> settings`, `_liwan_in_tenant(company) -> bool`, and the one elevation `_liwan_elevated(model_name)`.
  - `controllers/public_common.py`: `public_refusals` (decorator between `api_handler` and `requires_feature`: a closed feature and `MissingError` both leave as `MissingError`, so `api_handler` answers 404), `charge(record, scope, limit)` (429 `rate_limited`), `answered` (savepoint that keeps the charge, as `odoo-addons/liwan_appointments/controllers/appointment_guest.py:79-93`), `body_token(payload) -> str`.
  - Routes: the four device rows of roadmap §4 and the two pairing rows of §5; handlers `create_pairing`, `pairing_status`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_pairing_answers_a_six_character_code_valid_ten_minutes(self)
def test_status_is_pending_then_answers_the_token_exactly_once(self):   # second call after 'paired' is 404
def test_wrong_secret_expired_code_and_unknown_device_are_the_same_404(self)   # bodies compare equal
def test_bind_accepts_a_lowercase_and_spaced_code(self):          # 'k7m 2qx' binds 'K7M2QX'
def test_bind_needs_settings_manage_and_the_feature_of_the_kind(self)
def test_bind_refuses_services_of_another_company(self)
def test_fifty_pending_devices_cap_the_next_pairing_at_429(self)
def test_token_is_stored_only_as_a_hash(self):                    # no column holds the claimed token
def test_guest_device_is_pinned_to_its_company(self):             # device.env.company == device.company_id
def test_deleted_device_wrong_token_and_wrong_kind_are_404(self)  # MissingError for each
def test_a_device_outside_the_tenant_root_is_404(self)
def test_delete_device_answers_deleted_and_id_and_kills_the_token(self)
def test_guest_ticket_refuses_yesterdays_ticket(self)
```

- [ ] **Step 2: Run** `npm run test:odoo -- --addons liwan_queue --no-dependents`. Expected: FAIL.

- [ ] **Step 3: Implement.** The device asks for a pairing and keeps `secret`; the server stores its SHA-256 and shows `code`. A manager binds the code. The next status call with the right secret generates the long token (`secrets.token_urlsafe(32)`), stores only its SHA-256, clears the code and the secret hash, and answers the token once. Every comparison is `consteq`, also when the row is missing, as `odoo-addons/liwan_appointments/models/guest_service.py:28-52` does; the tenant check is the one at `:54-65`. Records come back elevated and pinned with `with_company`. Register the one `sudo()` in `tools/arch_documented_sudo.json` as `public_entry` with a reason that names `self.env[model_name].sudo()` in `_liwan_elevated` and the missing public rows of `liwan_queue/security/ir.model.access.csv`. List `public_pairing.py:create_pairing` and `:pairing_status` in the `no_capability` part of `tools/route_gate_allowlist.json` with their reason.

- [ ] **Step 4: Run** the same command, then `python3 -B tools/sudo_gate.py --base origin/main` and `python3 -B tools/route_gate_policy.py`. Expected: `0 failed, 0 error(s)`; both gates exit 0.

- [ ] **Step 5: Commit** `feat(queue): pair devices through one guest service`.

### Task 12: Public device and visitor routes

Layer: `liwan_queue` public controllers. Sensitive: public token entry. Features per roadmap §5.

**Files:**
- Create: `controllers/public_devices.py`, `controllers/public_visitors.py`, `serializers/queue_public.py`
- Modify: `controllers/__init__.py`, `serializers/__init__.py`, `models/queue_board.py`, `tools/route_gate_allowlist.json`
- Test: `tests/test_queue_public_display.py`, `tests/test_queue_public_kiosk.py`, `tests/test_queue_public_visitor.py`

**Interfaces:**
- Consumes: `liwan.queue.guest`, `public_common` (task 11); `_liwan_issue`, `_liwan_cancel`; `_liwan_issuing_open` (task 2); `_liwan_cursor`, `_liwan_slip`, `_liwan_waiting_ahead`, `_liwan_estimated_wait_minutes` (task 9); `_liwan_kiosk_check_in` (task 3).
- Produces: the seven remaining rows of roadmap §5; handlers `display_board`, `kiosk_config`, `kiosk_issue`, `entry_config`, `entry_issue`, `public_ticket`, `public_ticket_cancel`; on `liwan.queue.board`: `_liwan_display_board(device)`, `_liwan_kiosk_config(device)`, `_liwan_entry_config(company)`, `_liwan_public_ticket(ticket)`; budgets `DEVICE_LIMIT = 120`, `TICKET_LIMIT = 30`, `ENTRY_READ_LIMIT = 600`, `ENTRY_ISSUE_LIMIT = 30`.

- [ ] **Step 1: Write the failing tests.**

```python
# display
def test_display_lists_todays_last_ten_calls_newest_first(self)
def test_no_label_leaves_when_identity_is_number(self):           # every call: label is None
def test_label_shows_when_identity_is_label(self)
def test_a_current_cursor_answers_no_board(self)
def test_recall_changes_the_cursor_and_the_call_count(self)
def test_a_ticket_of_a_service_outside_the_device_leaves_its_cursor_alone(self)
def test_changing_the_devices_services_or_a_display_setting_changes_its_cursor(self)
def test_kiosk_cursor_changes_when_issuing_opens_or_closes_with_no_write(self)
def test_display_stores_voice_and_last_seen_at_most_once_a_minute(self)
# kiosk
def test_config_lists_only_the_devices_active_services(self)
def test_a_device_with_no_active_service_gets_an_empty_list_and_issues_nothing(self)
def test_kiosk_issues_a_walk_in_ticket_with_access_and_slip(self)
def test_kiosk_retry_after_a_lost_reply_returns_the_same_number_and_access(self)
def test_two_kiosks_with_the_same_key_get_two_tickets(self)
def test_issue_without_a_request_key_is_422_on_request_key(self)
def test_special_needs_a_kiosk_selectable_priority(self):         # another priority id -> 404
def test_walk_in_forbidden_or_closed_hours_is_409(self)
def test_a_service_outside_the_device_is_404(self)
def test_check_in_follows_the_links_hook(self):                   # False, True when the hook is patched
# visitor
def test_entry_needs_mobile_issuing_and_the_branch_token(self)    # setting off or wrong token -> 404
def test_entry_issue_outside_the_issuing_hours_is_409(self)
def test_entry_retry_with_the_same_key_returns_the_same_ticket(self)
def test_entry_issue_is_capped_at_thirty_a_minute_per_branch(self)   # the 31st is 429
def test_ticket_page_has_exactly_the_public_keys(self):           # roadmap QueuePublicTicket, no id, no called_by
def test_visitor_cancels_only_while_waiting(self):                # called -> 409
def test_yesterdays_ticket_is_404(self)
# all three files
def test_wrong_token_deleted_device_and_closed_feature_answer_the_same_404(self)
def test_a_display_token_does_not_open_a_kiosk_route(self)
def test_a_token_in_the_query_string_is_not_read(self):           # ?token=... with an empty body -> 404
def test_over_budget_is_429(self)
def test_a_refused_request_still_spends_the_budget(self)
```

- [ ] **Step 2: Run** `npm run test:odoo -- --addons liwan_queue --no-dependents`. Expected: FAIL.

- [ ] **Step 3: Implement.** Every handler: `route`, `api_handler`, `public_refusals`, `requires_feature`, then the guest lookup, the charge, and the work inside `answered`. Tokens are read from the body only. The issuer is `'device-<id>'` on the kiosk route and `'entry-<company id>'` on the entry route; a missing or malformed `request_key` is 422. A device cursor is `_liwan_cursor(company, queues=device.queue_ids, extra=(the device's service ids, kind))`, so a change of its services changes it while its own `last_seen_at` write does not. `last_seen_at` and `voice_available` are written when changed and at most once a minute. Add the seven handlers to the `no_capability` entry of `tools/route_gate_allowlist.json`.

- [ ] **Step 4: Run** the same command and `python3 -B tools/route_gate_policy.py`. Expected: `0 failed, 0 error(s)`; `route gate policy: ok`.

- [ ] **Step 5: Commit** `feat(queue): serve displays, kiosks and the visitor's ticket`.

### Task 13: Export, Arabic strings, API documents and the final gates

Layer: `liwan_queue` registrations and generated files.

**Files:**
- Create: `models/tenant_export.py`, `i18n/ar.po`
- Modify: `models/__init__.py`, `docs/api/openapi.json`, `docs/api/route-capabilities.json`, `docs/agents/repository-layout.md`
- Test: `tests/test_tenant_export.py`, `tests/test_queue_isolation.py`

**Interfaces:**
- Consumes: `model_dataset` and the reasons of `odoo-addons/liwan_api/models/tenant_export_hooks.py:30-36,90`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_export_lists_services_points_priorities_hours_settings_tickets_and_steps(self)
def test_export_never_carries_a_token_or_a_display_label(self):   # public_token, access_token, token_hash absent
def test_counter_link_and_device_are_technical_models(self):      # runtime_state, runtime_state, credentials
def test_request_key_is_never_exported(self)
# tests/test_queue_isolation.py
def test_the_addon_depends_on_the_foundation_and_notify_only(self):   # manifest depends == ['liwan_api', 'liwan_notify']
def test_no_application_or_bridge_is_needed_by_the_suite(self):
    # no file of this addon imports or names another rank-4 or rank-5 addon of tools/arch_layers.json
```

- [ ] **Step 2: Run** `npm run test:odoo -- --addons liwan_queue --no-dependents`. Expected: FAIL.

- [ ] **Step 3: Implement** with explicit column lists, as `odoo-addons/liwan_appointments/models/tenant_export.py` does. Write `i18n/ar.po` for every server string. Bring the repository-layout paragraph to the final state (models, routes, the one elevation, the cron).

- [ ] **Step 4: Regenerate and run the gates.**

```
python3 -B tools/api_surface.py && python3 -B tools/api_surface.py --check     # exit 0
npm run test:odoo -- --addons liwan_queue                                      # 0 failed, 0 error(s)
npm -w packages/contracts run test && npm -w packages/contracts run build      # pass
python3 -B tools/arch_policy.py --base origin/main                             # exit 0
python3 -B tools/git_policy.py --base origin/main                              # exit 0
python3 -B tools/sudo_gate.py --base origin/main                               # exit 0
python3 -B tools/route_gate_policy.py                                          # route gate policy: ok
python3 -B tools/catalog_check.py                                              # CATALOG_OK solutions=1
python3 -B tools/docs_policy.py                                                # exit 0
ruff check odoo-addons/liwan_queue && npm -w apps/web run lint                 # clean
```

Alone-install acceptance: the PR's `odoo-app-standalone` job for `liwan_queue` must be green. It installs the addon with neither Appointments nor Healthcare, fails when any application or bridge came along, runs this suite and probes the parameterless GET routes (`docs/testing.md`, "Stage notes"). The same check runs locally as `python3 -B tools/test_slot.py -- deploy/ci/odoo-app-standalone.sh liwan_queue` with the environment of `deploy/ci/odoo.sh` plus `ISOLATION_PORT`.

- [ ] **Step 5: Commit** `feat(queue): export queue data and document the API`.

---

## Spec coverage

| Spec section | Task |
| --- | --- |
| 1 Intent, 2 Decisions | all; no stored route, no vendor code, no SMS (nothing to build) |
| 3 Constraints (R2, R3, R4, R7, R8, R9, R10, public namespace) | 1 (R2, R4, R10), 3 (R9), 11 (R7, allowlist), 8 to 12 (R10 on every route) |
| 4 Device linking: pairing, token, revoke | 11; printing, voice and the hardware check are plan C and part 0 |
| 5 Data model | 2 (settings, queue, point, priority, hours), 3 (ticket, step, link, counter), 11 (device) |
| 5 States, the three facts of a step | 4 (transitions, `service_started`), 3 (`_liwan_was_served`), 6 (day end rows), 10 (service time) |
| 5 Numbering under concurrency | 3 |
| 5 Idempotent issuing | 3 (service, index, race), 7 (request shapes), 9 and 12 (routes) |
| 5 "Next" with two agents | 5 |
| 6 Ordering, transfer position, multi-service point | 5 (order), 4 (transfer position) |
| 6 Closing | 2 (hours), 6 (policy), 9 (staff may still issue), 12 (kiosk and phone stop) |
| 6 Long wait | 6 |
| 7 Consumer contract and hooks | 3 (hooks, ensure), 4 (answer, close, events), 5 (call next) |
| 7 Ownership and links | 3 (link conflict, added links), 4 (owner mismatch, consumer switched off, two consumers) |
| 8 Staff routes | 8, 9, 10, 11 |
| 8 Session-less authorisation, rate limits | 11, 12; the proxy pool is plan C |
| 8 Realtime | 4 (bus), 3 (index), 9 and 12 (cursor with the time-derived state); the listeners and the back-off are plans B and C |
| 9 Screens | plans B and C |
| 9 Settings (non-bridge rows) | 2 (storage), 8 (API) |
| 10 Features, capabilities, roles, names | 1 |
| 11 Bridges | plan E; the hooks they need are in 3, 4, 5, 11, 12 |
| 12 Tenant export, contracts, catalog | 13, 7, 1 |
| 13 Tests that matter | concurrent issuing 3; two agents and one point 5; transfer keeps the number 4; each call order 5; deleted device and wrong token 11, 12; no label when identity is `number` 12; a module that is off 8 to 12; company isolation 2, 9; request key 3, 9, 12; ownership, two consumers, consumer switched off and the test-only consumer 4; link conflict 3; cursor by time 9, 12; a link grants no queue capability 9; alone install 13; the attendance (with the consumer-closed booking ending `done`), kiosk check-in, "Appointments unchanged" and the consumer-side capability tests are plan E; the load measurement is a staging step (roadmap §8) |
| 16 Left to the builder | settled in tasks 2, 3, 5, 9, 11 and under "Planner's calls" |

## Planner's calls

- The id `queue` is freed by renaming one local in `liwan_payments` (task 1 step 1); the approved names stay.
- All `liwan_queue` routes, public ones included, are in this plan; spec section 13 had split them over parts C and D.
- The ownership hook is `_liwan_service_owner(step)` and returns the owning link kind, because a yes or no cannot say which consumer owns the step.
- One refusal code, 409 `service_owner_mismatch`, covers every caller that does not own the step's service. On a step the queue owns, a consumer may still close it as cancelled while it waits or is called.
- The stored request key is `'<issuer>:<key>'` in one column, so the issuer scope needs no second column. A repeat's body is not compared with the first request.
- The booking check-in routes take no request key: they issue through `_liwan_ensure_ticket`, where the booking link is the key. The amendment listed check-in among the routes that accept a key; this is the one place the plan differs from it.
- `_liwan_ensure_ticket` adds the links the found ticket lacks, which is what gives one visit one number.
- The cursor relies on a new index `(queue_id, entered_at)` on the steps, and a device's cursor ignores the device row's own `write_date` so its last-seen write does not resend the board.
- `GET /reports` defaults `from` and `to` to today.
- A closed feature on a public route answers the same 404 as a wrong token (`public_refusals`).
- Services, points and priorities are archived through `PATCH active`, not deleted, and `priority` gains `active`. Hours are deleted.
- Revoking a device deletes its row; there is no `revoked` column. The device gains `name`.
- Pairing: the long token is created when the device first polls after the bind and is stored only as a hash.
- `numbering_reset` is stored with the day it applies from, so the change waits for the next day without a cron.
- `ratio` reads today's called steps of the service: a walk-in is next when `booked >= ratio * (walk_in + 1)`.
- `separate` without `pick` behaves as `arrival`.
- Any holder of `queue.tickets.call` in the branch may act on a called or serving ticket; only the point's operator presses next. A user operates one point. Points are released at day end, not after inactivity.
- A ticket carries `actions`, so the pages do not repeat the state rules.
- The scaffold's AI agent is kept with one read tool over the board; the spec does not mention it.
- No contract fixture entries (`packages/contracts/fixtures/manifest.json`): refreshing them reruns eleven addons' tests locally, and Appointments has none. Parity is pinned by the exact key-set tests in tasks 8 to 12 and the strict samples of task 7.
- The tenant check of the guest service repeats six lines of the Appointments guest service, because an application may not import another. Moving both to `liwan.entitlement.service` is a foundation change outside this plan.

## Needs the owner

Nothing blocks this plan. Two points for later, both outside it: the customer-site hardware check (part 0) before plan C is accepted, and putting the unsold catalog tier on sale at release.

## Where the spec and the code disagree

- Spec sections 10 and 12 say the names are free and to start from `tools/new_app.py`. The tool refuses `queue` today (R2 token collision with `odoo-addons/liwan_payments/models/payment_transaction.py:293-296`).
- Two earlier points are now settled in the spec itself (commit `1114adacb`): a busy or locked point answers 409 at once, and the read routes need `queue.board.read`.
- The local skill `liwan-new-app` says the scaffold writes an AI bridge `liwan_<app>_ai`; the tool and `docs/agents/odoo-rules.md:121-125` put the agent inside the addon. The skill's "eleven pinned foundation tests" are gone too; the pins that remain are the four files named in task 1.
