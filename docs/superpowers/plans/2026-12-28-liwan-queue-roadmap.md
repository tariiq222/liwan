# Walk-in queue application: roadmap and frozen interface

Spec: `docs/superpowers/specs/2026-12-28-liwan-queue-design.md` (approved 2026-12-28). Plan A is implemented on branch
`queue-core`; plans B, C and E are not written. This page orders the four plans and freezes what they share. Plans B, C
and E are written against this page and do not need plan A's task bodies. A change to a frozen name or shape is made here
first, then in the plan that owns the file.

## 1. Plans

| Plan | Delivers | Needs | File |
| --- | --- | --- | --- |
| A core | Addon `liwan_queue` whole: registration, models, state machine, numbering, next, ordering, cron and bell, every `liwan_queue` route (staff and public), consumer contract, zod contracts of the `queue` namespace | Nothing | `docs/superpowers/plans/2026-12-28-liwan-queue-core.md` |
| B staff web | `/queue`, `/queue/issue`, `/queue/board`, `/queue/reports`, `/settings/apps/queue`, the bell entry, the `liwan/queue` bus listener | A's contracts (A task 7) to start; A's staff routes to finish | not written |
| C devices web | `/device/queue` (pairing, kiosk, display), `/q` and `/q/ticket`, the proxy admission pool for queue polling, the QR library, print stylesheet, voice | A's contracts to start; A's public routes to finish; part 0 (hardware check on the customer's screen and printer) and the staging load measurement of section 8 before acceptance | not written |
| E bridges | `liwan_queue_appointments` (addon, contracts, routes, then its web parts), `liwan_queue_healthcare` (role grants now, encounters later) | Odoo side after A; web side after B and C | not written |

Order: A, then B and C in parallel, then E. E's Odoo side may start once A is merged.

Difference from spec section 13: the spec put the public device routes in part C and the phone routes in part D. Here every
route of `liwan_queue` is in plan A, so the addon lands with one security review, and part D's pages join plan C.

## 2. Names

| Thing | Value |
| --- | --- |
| Addon, rank | `liwan_queue`, 4; depends `liwan_api`, `liwan_notify` |
| Commit scope | `queue` (valid from the commit that registers the addon; see plan A task 1) |
| Features | `queue.enabled`; `queue.kiosk`, `queue.display`, `queue.mobile` (parent `queue.enabled`) |
| Capabilities | `queue.board.read`, `queue.tickets.issue`, `queue.tickets.call`, `queue.reports.read`, `queue.settings.manage`; `issue` and `call` depend on `board.read` |
| Roles | `queue_agent` (board, issue, call), `queue_manager` (all five); vendor support holds all five; the employee role none |
| Models | `liwan.queue.settings`, `.queue`, `.point`, `.priority`, `.hours`, `.ticket`, `.ticket.step`, `.ticket.link`, `.counter`, `.device`; abstract `liwan.queue.service`, `.links`, `.ordering`, `.board`, `.report`, `.guest` |
| Notification kind | `queue.long_wait` (model `liwan.queue.queue`, feature `queue.enabled`) |
| Bus channel | `liwan/queue`, payload `{company_id, queue_ids}`, sent to the operators of open points after every ticket change |
| Web folders | `pages/queue`, `pages/device`, `pages/q`, `components/queue`, `composables/queue/*`, `modules/queue`, locale `queue.json` |
| Contracts | `packages/contracts/src/queue/`: `shared.ts`, `config.ts`, `settings.ts`, `tickets.ts`, `board.ts`, `reports.ts`, `devices.ts`, `public.ts`, `index.ts`. Every export starts with `Queue` (the barrel is flat and telephony already exports `TelephonyQueue*`). |

## 3. Wire shapes

Timestamps are ISO UTC strings, dates `YYYY-MM-DD` in the branch time zone, lists `{items, total}`, every object strict.
Schema names are the zod exports with the `Schema` suffix.

```
QueuePointWord      'window' | 'clinic' | 'room' | 'desk' | 'counter' | 'custom'
QueueCallOrder      'promised_time' | 'arrival' | 'booked_first' | 'ratio' | 'separate'
QueueRequestKey     string, 16..64 of [A-Za-z0-9_-]  made by the client, one per issuing attempt, never returned
QueueUserRef        {id, name}                      id is a res.users id
QueueServiceRef     {id, name_ar, name_en, public_label, prefix}
QueueDestination    {ar, en}                        "عيادة 3" / "Clinic 3", or a consumer's label in both

QueueService        {id, name_ar, name_en, public_label, prefix, sequence, active,
                     point_word: 'inherit' | QueuePointWord, point_word_custom_ar|null, point_word_custom_en|null,
                     call_order, booked_ratio 1..10, window_before_minutes 0..120, window_after_minutes 0..120,
                     no_show_action: 'close' | 'back_of_line', long_wait_minutes 0..240}
QueuePoint          {id, label, queue_ids: number[], active, operator: QueueUserRef|null, opened_at|null}
QueuePriority       {id, name_ar, name_en, weight 1..100, kiosk_selectable, active}
QueueHours          {id, queue_id|null, weekday 0..6 (0 is Monday), from_minute 0..1439, to_minute 1..1440}

QueueSettings       {revision, timezone, default_point_word: QueuePointWord, point_word_custom_ar|null,
                     point_word_custom_en|null, recall_limit 1..5, transfer_position: 'keep_time'|'end',
                     closing_policy: 'serve_remaining'|'cancel_at_close', numbering_reset: 'daily'|'never',
                     numbering_reset_from: date|null, display_identity: 'number'|'label', show_estimated_wait,
                     kiosk_walk_in: 'forbidden'|'allowed', mobile_issuing, announcement_language: 'ar'|'en'|'both',
                     ticket_heading_ar|null, ticket_heading_en|null, ticket_footer_ar|null, ticket_footer_en|null,
                     ticket_paper: '80mm'|'58mm', ticket_output: 'print'|'qr'|'both',
                     mobile_entry: {branch_id, token}|null}

QueueStep           {id, queue: QueueServiceRef, state: 'waiting'|'called'|'serving'|'left',
                     outcome: 'served'|'no_show'|'cancelled'|'transferred'|null, entered_at, queued_at, sent_back,
                     called_at|null, call_count, called_by: QueueUserRef|null, point: {id, label}|null,
                     destination: QueueDestination|null, started_at|null, left_at|null, auto_closed, service_owned}
QueueTicketAction   'recall' | 'postpone' | 'start' | 'finish' | 'no_show' | 'transfer' | 'cancel'
QueueTicket         {id, number, day, state: 'open'|'closed', priority_class: 'booked'|'walk_in'|'special',
                     priority: {id, name_ar, name_en}|null, display_label|null,
                     source: 'reception'|'kiosk'|'mobile'|'consumer', links: [{kind, ...}] (loose objects),
                     promised_at|null, created_at, steps: QueueStep[] (oldest first, the last is current),
                     actions: QueueTicketAction[] (what this caller may do now)}
QueueSlip           {number, branch_name, queue_public_label, issued_at, heading_ar, heading_en, footer_ar|null,
                     footer_en|null, paper, output, waiting_ahead, estimated_wait_minutes|null}
QueueTicketAccess   {ticket_id, token}              the ticket page is /q/ticket#<ticket_id>.<token>
QueueIssued         {ticket: QueueTicket, access: QueueTicketAccess, slip: QueueSlip}
QueuePublicIssued   {access: QueueTicketAccess, slip: QueueSlip}

QueueBoard          {day, server_time, cursor, my_point_id|null,
                     queues: [{queue: QueueServiceRef, call_order, issuing_open, waiting, longest_wait_seconds|null,
                               next: QueueTicket[] (at most 5, in call order)}],
                     points: [{id, label, queue_ids, operator|null, opened_at|null, current: QueueTicket|null}]}
QueueReport         {from, to, by_queue: QueueReportRow[], by_point: QueueReportRow[], by_agent: QueueReportRow[]}
QueueReportRow      {id, name_ar, name_en|null, issued|null, called, served, no_show, cancelled, transferred,
                     avg_wait_seconds|null, avg_service_seconds|null}       issued and name_en are null outside by_queue

QueueDevice         {id, name, kind: 'display'|'kiosk', queue_ids, paired_at, last_seen_at|null, voice_available|null}
QueuePairing        {device_id, code, secret, expires_at}
QueuePairingStatus  {state: 'pending'|'paired', kind: 'display'|'kiosk'|null, token|null}   token is answered once
QueueDisplayCall    {step_id, call_count, number, label|null, queue_public_label, destination, called_at}
QueueDisplayBoard   {branch_name, announcement_language, calls: QueueDisplayCall[] (today's last 10, newest first)}
QueueDisplayAnswer  {cursor, board: QueueDisplayBoard|null}      board is null when the sent cursor is current
QueuePublicService  {id, public_label, issuing_open, waiting, estimated_wait_minutes|null}
QueueKioskConfig    {branch_name, walk_in, check_in, queues: QueuePublicService[],
                     priorities: [{id, name_ar, name_en}]}
QueueKioskAnswer    {cursor, config: QueueKioskConfig|null}
QueueEntryConfig    {branch_name, queues: QueuePublicService[]}
QueuePublicTicket   {number, branch_name, queue_public_label, state: 'waiting'|'called'|'serving'|'closed',
                     label|null, destination|null, waiting_ahead|null, estimated_wait_minutes|null, can_cancel}
```

`label` and `display_label` leave the server on a public route only when `display_identity` is `label`. `check_in` is the
answer of the hook `_liwan_kiosk_check_in` (false without a bridge). `service_owned` is true while a consumer owns the
step (section 6); it is read from the hook on every answer.

`cursor` is an opaque string, computed on each request and stored nowhere. It changes whenever the answer could: a write
or a new row among the day's steps in scope, a change of the configuration behind the answer (services, points,
priorities, hours, settings, the device's own services), the branch day rolling over, and a service's issuing hours
opening or closing. The scope is the caller's branch, narrowed to the device's services on a device route.

## 4. Staff routes

All `type='json2'`, `auth='user'`, `api_handler`, under `/api/v1/queue`. Feature is `queue.enabled` (read for GET, write
otherwise) unless stated. Errors: 403 `forbidden`, 404 `not_found` (also for a record of another company), 409 `conflict`
(wrong state, stale revision, occupied or locked point), 422 `invalid`.

| Method and path | Capability | Request | Response |
| --- | --- | --- | --- |
| GET `/queues`, `/points`, `/priorities`, `/hours` | `queue.board.read` | `?active=true\|false\|all` (default true; not on hours) | list of `QueueService`, `QueuePoint`, `QueuePriority`, `QueueHours` |
| POST `/queues`, `/points`, `/priorities`, `/hours` | `queue.settings.manage` | the shape without `id`, `operator`, `opened_at`; optional fields take the spec defaults | the record |
| PATCH `/queues/<id>`, `/points/<id>`, `/priorities/<id>`, `/hours/<id>` | `queue.settings.manage` | any subset; `active: false` archives, `true` restores | the record |
| DELETE `/hours/<id>` | `queue.settings.manage` | none | `{deleted: true, id}` |
| GET `/settings` | `queue.settings.manage` | none | `QueueSettings` (`revision` 0 and the defaults before the first save) |
| PATCH `/settings` | `queue.settings.manage` | `{revision, ...subset}` | `QueueSettings`; 409 on a stale revision |
| GET `/tickets` | `queue.board.read` | `?day&queue_id&step_state&open&limit&offset` (day defaults to today) | list of `QueueTicket` |
| GET `/tickets/<id>` | `queue.board.read` | none | `QueueTicket` |
| POST `/tickets` | `queue.tickets.issue` | `{queue_id, priority_id?, request_key?}` | `QueueIssued`; a repeated `request_key` answers the first ticket |
| POST `/tickets/<id>/recall`, `/postpone`, `/start`, `/finish`, `/no-show` | `queue.tickets.call` | none | `QueueTicket` |
| POST `/tickets/<id>/transfer` | `queue.tickets.call`, or `queue.tickets.issue` while the step waits | `{queue_id}` | `QueueTicket` |
| POST `/tickets/<id>/cancel` | `queue.tickets.issue` | none | `QueueTicket` |
| POST `/points/<id>/open`, `/close` | `queue.tickets.call` (`close` also by `queue.settings.manage`) | none | `QueuePoint` |
| POST `/points/<id>/next` | `queue.tickets.call`, caller is the point's operator | `{pick?: 'booked'\|'walk_in'}` | `{ticket: QueueTicket\|null}` |
| GET `/board` | `queue.board.read` | none | `QueueBoard` |
| GET `/reports` | `queue.reports.read` | `?from&to` (both default to today; at most 92 days) | `QueueReport` |
| GET `/devices` | `queue.settings.manage` | none | list of `QueueDevice` |
| POST `/devices/pair` | `queue.settings.manage`; feature `queue.kiosk` or `queue.display` by `kind` | `{code, kind, name, queue_ids}` | `QueueDevice`; 404 for an unknown or expired code |
| PATCH `/devices/<id>` | `queue.settings.manage` | `{name?, queue_ids?}` | `QueueDevice` |
| DELETE `/devices/<id>` | `queue.settings.manage` | none | `{deleted: true, id}`; the device token stops working |

Archiving replaces deletion for services, points and priorities because tickets refer to them. `pick` narrows the call to
one class on a service whose order is `separate`; without it that service is called as `arrival`. `start` and `finish` on
a step a consumer owns answer 409 `service_owner_mismatch`.

Idempotent issuing: the same `request_key` from the same issuer (the signed-in user, the device, or the branch entry) on
the same branch day answers the first ticket again, with the same number and access, and creates nothing. The body of the
repeat is not compared. The key is optional on the staff route and required on the two public issuing routes (422
`invalid`, field `request_key`, when missing or malformed). A repeat still spends the public budget.

## 5. Public routes

All `POST`, `type='json2'`, `auth='public'`, `save_session=False`, under `/api/v1/public/queue`, token in the body. Every
refusal that concerns identity (unknown id, wrong or expired token, deleted device, another tenant's row, a closed feature,
a setting that turns the entry off) is the same 404 `not_found`. A valid caller gets 409 `conflict` for a business refusal
and 429 `rate_limited` over its budget. While the tenant is unpaid or expired, or the branch is read-only (over the
purchased number), the display, kiosk, entry and ticket reads keep answering. In an unpaid or expired tenant `/pairing`,
`/pairing/status`, issuing and cancelling answer the 404 of a closed feature. In a read-only branch issuing, cancelling
and the `/pairing/status` poll that would claim the token answer 403 `branch_read_only`.

| Path | Features | Request | Response |
| --- | --- | --- | --- |
| `/pairing` | `queue.kiosk` or `queue.display` | `{}` | `QueuePairing` (code valid 10 minutes) |
| `/pairing/status` | same | `{device_id, secret}` | `QueuePairingStatus` |
| `/displays/<id>/board` | `queue.enabled`, `queue.display` | `{token, cursor?, voice_available?}` | `QueueDisplayAnswer` |
| `/kiosks/<id>/config` | `queue.enabled`, `queue.kiosk` | `{token, cursor?}` | `QueueKioskAnswer` |
| `/kiosks/<id>/tickets` | `queue.enabled`, `queue.kiosk` | `{token, queue_id, priority_id?, request_key}` | `QueuePublicIssued`; 409 when walk-in is forbidden or issuing is closed |
| `/entry` | `queue.enabled`, `queue.mobile` | `{branch_id, token}` | `QueueEntryConfig` |
| `/entry/tickets` | `queue.enabled`, `queue.mobile` | `{branch_id, token, queue_id, request_key}` | `QueuePublicIssued` |
| `/tickets/<id>` | `queue.enabled`, `queue.mobile` | `{token}` | `QueuePublicTicket` |
| `/tickets/<id>/cancel` | `queue.enabled`, `queue.mobile` | `{token}` | `QueuePublicTicket`; 409 unless waiting |

Polling: displays and kiosks every 3 seconds with `cursor`, the ticket page every 10 seconds while visible. Budgets per
minute on `liwan.api.public.limit`: 120 per device, 30 per ticket, 600 reads and 30 issued tickets per branch entry, 30 new
pairing codes per tenant with at most 50 pending.

Requirements on plan C: give these routes their own admission pool in the proxy
(`apps/web/server/utils/publicApi.ts:20-22`) and check the edge's per-address limit with several screens behind one
address; send one fresh `request_key` per issuing attempt and reuse it on every retry of that attempt. The key comes
from a cryptographic random generator with at least 128 bits, because all phones of a branch share one issuer. Back off
when a poll fails on the network (the curve is plan C's call) and resume with the last cursor. The answers
`{cursor, board}` and `{cursor, config}` do not depend on polling, so the transport can later be replaced by push without
changing them. A display remembers every `(step_id, call_count, called_at)` it has announced, not only the newest one: a
recall of an older ticket and two calls between polls are then each announced once.

Requirement on plan B: `PATCH /settings` sends only the keys the user changed. `GET /settings` answers the time zone in
effect, so sending the whole answer back would store a fallback time zone as the branch's own choice.

## 6. Consumer contract (for plan E)

Only bridges call these. All run in the caller's environment and add no `sudo()`.

```python
# liwan.queue.service
_liwan_ensure_ticket(queue, links, priority_class, display_label=None)   # links: [(kind, ref)]; returns the open ticket
_liwan_ticket_for(link)                                                  # the open ticket of (kind, ref), or empty
_liwan_call_next(queues, point=None, destination_label=None, pick=None)  # the called step, or empty
_liwan_answer(link)                                                      # waiting or called -> serving, no started_at
_liwan_close(link, outcome)                                              # outcome: 'served' | 'cancelled'

# liwan.queue.ticket
_liwan_was_served()               -> bool                  a step left with outcome 'served'

# liwan.queue.links (a bridge inherits and extends through super())
_liwan_link_kinds()               -> frozenset[str]        default empty; `appointments.booking` is plan E's
_liwan_promised_times(tickets)    -> {ticket_id: datetime} naive UTC; default {}
_liwan_service_owner(step)        -> str | None            the link kind that owns the step; default None
_liwan_on_step_event(step, event) -> None                  events: 'issued', 'called', 'service_started',
                                                           'step_left', 'ticket_closed'
_liwan_dump_link(link)            -> dict                  default {'kind': link.kind}
_liwan_kiosk_check_in(company)    -> bool                  default False

# liwan.queue.guest (the only elevated entry; a bridge's public route calls it and never elevates itself)
_liwan_device(device_id, token, kind)   # the paired device, elevated and pinned to its company, else MissingError
_liwan_ticket(ticket_id, token)         # today's ticket, same rule
```

Rules a bridge relies on:

- `'service_started'` fires once on every transition into `serving`, by the agent's start or by `_liwan_answer`. On
  `'ticket_closed'` the ticket was served when `_liwan_was_served()` is true. `started_at` is only the queue's own timing:
  set by the agent's start, empty after `_liwan_answer`, and read by the reports alone.
- `_liwan_ensure_ticket` is idempotent by link: it returns the open ticket that holds any of the links and adds the links
  it lacks. Links that belong to two different open tickets raise 409 `link_conflict` with `details.ticket_ids`; nothing
  is merged. A link of an unregistered kind raises `ValueError`. No request key is needed on a route that issues this way.
- Ownership is per step and per link kind. A bridge returns its own kind from `_liwan_service_owner(step)` for its steps
  and `super()` otherwise, and only while its application's feature is on. The answer is read every time and never
  stored, so a consumer that is switched off or uninstalled hands its steps back to the queue at the next read: the
  agent's start and finish appear, the links stay as opaque `{kind}` references, and nothing is stuck.
- On an owned step, `_liwan_answer` and `_liwan_close` work only through a link of the owning kind; any other link, and
  the agent's start or finish, get 409 `service_owner_mismatch`. On a step the queue owns, a consumer may only
  `_liwan_close(link, 'cancelled')` while it waits or is called; `_liwan_answer` and a close as served get the same 409.
- A transfer or a return to the back of the line opens a new step with no event of its own: a consumer first hears of
  that step at `called`.
- What a bridge writes when its record is cancelled after service began is the bridge's own rule. The queue only
  receives a close.
- A link gives no capability: the consumer's users get no `queue.*` key from it and queue users get none of the
  consumer's. Plan E proves this for each bridge.

## 7. Owners of shared files

One writer per file. A plan that needs a line in another plan's file asks that plan's task to add it.

| File | Writer |
| --- | --- |
| `tools/arch_layers.json` | A: `liwan_queue` at rank 4 and the whole `web_apps.queue` entry (`components: [queue]`, `pages: [queue, device, q]`, `composables: [composables/queue/*]`), so B and C never edit it. E: its two bridges at rank 5. |
| `deploy/catalog/solutions/platform_v5.json` and the copies `catalog_check.py --sync-release-copies` rewrites | A (tier `queue` with the four features). The catalog names no bridge; E reruns the sync so the derived module lists pick its bridges up. |
| `tools/route_gate_allowlist.json`, `tools/arch_documented_sudo.json` | A for every `liwan_queue` route and its one `public_entry` case. E adds only its own bridge routes; it adds no sudo case. |
| `docs/api/openapi.json`, `docs/api/route-capabilities.json` | Generated by `python3 -B tools/api_surface.py`; each plan that changes routes regenerates after merging `origin/main`. |
| `packages/contracts/src/index.ts` | A (one export line). |
| `packages/contracts/src/queue/**` | A. E adds `queue/appointments.ts` and its one line in `queue/index.ts` after A is merged. |
| `packages/contracts/src/appointments/**` | E (new file `appointments/queue.ts` and one barrel line). |
| `apps/web/app/modules/queue/manifest.ts`, `apps/web/app/pages/queue/**`, `apps/web/i18n/locales/{ar,en}/queue.json` | Created by A's scaffold with the capability set to `queue.board.read`; B owns them from then on. C adds keys to `queue.json` only under `queue.device` and `queue.public`, after B's first merge. |
| `apps/web/i18n/locales/{ar,en}/access.json`, `common.json` | A: role descriptions `queue_agent`, `queue_manager`, the domain label and the launcher description. |
| `apps/vendor-admin/i18n/locales/{ar,en}/vendor.json`, `packages/commercial-contracts/src/commercial/catalog.ts`, the pinned catalog counts in `tools/test_managed_policy.py`, `tools/test_liwan_cli_operator.py`, `apps/control-plane/src/shared/catalog-features.test.ts`, `apps/control-plane/src/__tests__/worker-catalog-policy.test.ts` | A task 1. |
| `apps/web/server/utils/publicApi.ts`, `apps/web/server/routes/api/v1/[...path].ts`, `apps/web/package.json` (QR library) | C. |
| `docs/agents/repository-layout.md` | A adds the `liwan_queue` paragraph; E adds its bridges. |
| `odoo-addons/liwan_payments/models/payment_transaction.py` | A task 1, one rename (see plan A, planner's calls). |

## 8. Not decided here

- Part 0, the hardware check, is done on the customer's own screen and printer by someone on site. It gates plan C's
  acceptance, not plan A.
- The catalog tier is created unsold (`sellable: false`), as the scaffold does for every new application. Putting it on
  sale and pricing it is a sales step at release.
- Load is not a task of plan A. Before plan C is accepted, measure on staging with a growing number of branches and
  devices: the time from pressing next to the answer, the display's answer time on an unchanged and on a changed cursor,
  and the database cost of the polling. Record the numbers with the acceptance.
