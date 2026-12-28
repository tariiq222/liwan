# Walk-in queue application (صفوف الانتظار): design

Status: approved by the owner on 2026-12-28.

Date: 2026-12-28. Citations checked in the main checkout at local `main` `aaacf27e1` (Odoo checkout `34eed49d8`). Plan A of the [roadmap](../plans/2026-12-28-liwan-queue-roadmap.md) (the addon `liwan_queue`) is implemented on branch `queue-core`; the web pages and the bridges are not built. This file (`docs/superpowers/specs/2026-12-28-liwan-queue-design.md`) owns the queue design. Its base is section 26 of `.scratch/healthcare-design/liwan-healthcare-design-v2.md`, a local working note that is not in the repository.

## 1. Intent

A visitor takes a numbered ticket, waits, is called to a service point, is served and leaves. Today LiwanOS has no people queue. The telephony call queue (`odoo-addons/liwan_telephony/models/telephony_queue.py:61`) is a different thing. The application must work alone, for any sector, and link to Appointments and Healthcare. The first customer owns screens of unknown brand and model, so nothing may depend on a device vendor.

Goals:
- Issue, call, serve and report on tickets per branch.
- Turn any browser-capable screen into a kiosk or a display.
- Order appointment holders the way the tenant chooses.

Non-goals:
- Predefined multi-station routes (reception, vitals, doctor, pharmacy). Staff transfer a ticket by hand and it keeps its number. A later phase can add stored routes without changing the ticket structure.
- Integration with a queue vendor's closed system, or a local print agent.
- SMS or WhatsApp. A ticket holds no phone number. A consumer that knows the person can send "your turn is near" later.
- Physical call buttons.
- An integration surface for external systems. If one is needed later (issue, read, call next, transfer, close, and an event subscription with reliable redelivery), it is built on the existing integration-key namespace (`/api/v1/integration/*`) over the same service contract of section 7. Nothing in the core is specific to one application, so no core change is expected for it.

Anti-goals: no sector or customer-type condition in code (R6), no copy of the booking's attendance state, no staff session on a device.

## 2. Decisions

Owner:
- Placement: `liwan_queue` is an application (rank 4) linked to other applications by bridges (2026-12-28).
- One application for any sector; single station now with manual transfer.
- The word for the service point is the tenant's choice.
- Three ways to order appointment holders, with the window mode as default.
- Every device is a browser.
- Anything that legitimately varies between tenants is a setting.

## 3. Constraints

| Rule | Effect on this design |
| --- | --- |
| R2 | `liwan_queue` owns its capabilities, groups, roles and record rules. |
| R3, R4 | `liwan_queue` depends on `liwan_api` and `liwan_notify`, a shared service it connects to from inside its own addon. It names no application and cannot depend on `liwan_customers` by choice, so a ticket carries no person. Bridges are rank 5, `auto_install`, define no model and stay under 700 lines of Python. |
| R7 | Session-less routes need documented `public_entry` cases in one guest service. No other `sudo()`. |
| R8 | Nothing is commercial; works in `saas` and `non_saas`. |
| R9 | Forbids new direct SQL on Odoo's tables, not on the application's own. One statement uses SQL: the counter upsert on the application's table, because the ORM has no insert-or-increment (`odoo-addons/liwan_crm/models/crm_lead_intake_bucket.py:6` records the same reason). |
| R10 | `queue.enabled` and module sub-features on every route; bridge routes and hooks also check the other application's feature. |
| Product contracts | Public routes live under `/api/v1/public/` and are listed in `tools/route_gate_allowlist.json`. |
| Presentation | Arabic default, RTL, logical properties, DESIGN.md section 5 for overlays. |

## 4. Device linking

| Approach | For | Against |
| --- | --- | --- |
| Every device is a browser | Brand independent, no installed software, one codebase | Needs a browser on or behind each screen; silent printing and audio depend on device settings |
| Local agent program at the customer | Drives printers directly | Installer, updates and support per operating system and per customer |
| Integrate a queue vendor's software | Reuses installed hardware and its features | Closed protocols, one integration per vendor, vendor unknown |

Chosen (owner): browser devices. A screen with no usable browser gets a small computer or TV stick behind it. A local agent is reconsidered only if a printer cannot print from a browser.

Pairing: the device opens `/device/queue`, which shows a short code. A manager enters the code in the queue settings and binds it to a branch, a role (display or kiosk) and its services. The device then holds its own long random token, stored server side as a hash and revocable at any time. It never holds a user session.

Printing uses `window.print()` with an 80mm or 58mm page style. Printing without a dialog needs the browser's kiosk-printing option on that device. The paperless option is a QR code to the ticket page. Voice uses the display browser's speech synthesis, with a chime and a highlighted number as the fallback.

Hardware check before any device work: open a test page on the customer's screen and confirm that it runs the app, speaks Arabic and can autoplay audio after one tap, and whether the kiosk can read a QR (a scanner that types, or a camera its browser can use). This is not verified today.

## 5. Data model

All names are under `liwan.queue.*`. A branch is a `res.company`. A "service" in the UI is a `queue` record.

| Model | Purpose and main fields |
| --- | --- |
| `settings` | One per company: branch policies of section 9, `timezone`, `public_token`, `revision`. |
| `queue` | A service: `name_ar`, `name_en` for staff, `public_label` for the public, `prefix`, `company_id`, `sequence`, `active`, point word, per-service policies. |
| `point` | A service point: `label` (for example "3"), `queue_ids`, `company_id`, `operator_id`, `opened_at`, `active`. |
| `priority` | A priority category: `name_ar`, `name_en`, `weight`, `kiosk_selectable`, `company_id`. |
| `hours` | Weekly issuing intervals: `company_id`, optional `queue_id`, weekday, from, to. No rows means always open. |
| `ticket` | `company_id`, `number` (A-027), `day`, `priority_class` (`booked`, `walk_in`, `special`), `priority_id` for special, optional `display_label`, `source`, public token, optional `request_key` (see "Idempotent issuing"), `state` (`open`, `closed`). No customer and no phone. |
| `ticket.step` | One pass through one service: `ticket_id`, `queue_id`, `entered_at` (never rewritten, for reports), `queued_at` (the ordering time), `sent_back`, `called_at`, `call_count`, `called_by_id`, `point_id` or `destination_label` (exactly one once called), `started_at` (the queue's own service-time stamp, see "States"), `left_at`, `outcome`, `auto_closed`. |
| `ticket.link` | `ticket_id`, `kind` (registered by a consumer), `ref` (opaque id). Unique per `(kind, ref)` among open tickets. |
| `counter` | `queue_id`, `day`, `last`. |
| `device` | `company_id`, `kind`, `queue_ids`, token hash, pairing code and expiry, `last_seen_at`, `voice_available`. Revoking a device deletes its row. |

`liwan.queue.service` (abstract) is the only writer of tickets, steps and links. Report times come from the steps; nothing is aggregated or stored twice.

### States

A step is `waiting`, `called`, `serving` or `left`. A left step has one outcome: `served`, `no_show`, `cancelled` or `transferred`. A ticket is `open` until its last step is left with no new step, or the day ends; closing erases `display_label`. A service point is occupied by its single step in `called` or `serving`.

Three facts about a step are kept apart:

- Its state. The event `service_started` fires once on every transition into `serving`, whoever triggers it (the agent's start or a consumer's answer).
- Who owns the service timing. The queue owns it unless a consumer owns the step (section 7, "Ownership and links"). `started_at` is only the queue's own measurement: it is written when the queue times the service (the agent's start) and stays empty when a consumer does. Reports count service time only for steps with a `started_at`.
- Its outcome. A ticket was served when one of its steps left with outcome `served`. Nothing else reads `started_at` to decide that.

| Step before | Action | Result | Who |
| --- | --- | --- | --- |
| none | issue | waiting | reception, kiosk, phone, a bridge |
| waiting | next | called | agent at an open point, or a consumer |
| called | recall | called, `call_count` + 1, up to `recall_limit` | agent |
| called | postpone | waiting, `queued_at` = now, `sent_back` | agent |
| called | start (answered) | serving, `started_at` = now, `service_started` | agent |
| waiting, called | answer by the consumer that owns the step | serving, no `started_at`, `service_started` | a bridge |
| serving | finish, or the owning consumer's close | left, served | agent, or a bridge |
| serving | owning consumer closes as cancelled | left, cancelled, ticket closed | a bridge |
| called | no-show | left, no_show; by `no_show_action` the ticket closes or a new waiting step opens with `queued_at` = now and `sent_back` | agent |
| waiting, called, serving | transfer | left, transferred; new waiting step in another service, same number | agent; reception for waiting |
| waiting, called | cancel | left, cancelled, ticket closed | reception, agent, visitor (waiting), a bridge |
| waiting, called | day end | left, cancelled | cron |
| serving | day end | left, served, `auto_closed` | cron |

### Numbering under concurrency

The day is the calendar date in the branch time zone. Issuing runs one statement, `INSERT ... ON CONFLICT (queue_id, day) DO UPDATE SET last = last + 1 RETURNING last`, in the transaction that creates the ticket (same technique as `odoo-addons/liwan_api/models/public_limit.py:47`). Concurrent issuers serialise on the row and Odoo replays a serialisation failure. `(company_id, day, number)` is also unique. A prefix is unique within a company, archived services included, so numbers cannot collide. With `numbering_reset = never` the counter uses one fixed day key; a change of this setting applies from the next day. A number is never derived from a file or booking number.

### Idempotent issuing

A kiosk tap, a phone request or a reception click can be sent twice when the reply is lost. Every route that issues a ticket takes a client-generated `request_key` (16 to 64 characters of `A-Z a-z 0-9 _ -`). It is required on the public issuing routes (kiosk and phone) and optional on the staff route. The service stores it on the ticket as `request_key`, prefixed with the issuer (`user-<id>`, `device-<id>`, `entry-<company id>`), under a unique index on `(company_id, day, request_key)` for rows that have one. So a key cannot collide across issuers, it matters for the ticket's day only, and there is no second table. A repeat of the same key by the same issuer on the same day answers the first ticket again (same number, same access token) and creates nothing; the body of the repeat is not compared. Two concurrent duplicates meet on the counter row or on the index, Odoo replays the loser, and the replay finds the first ticket. The key is never serialized, exported or shown.

Issuing through `_liwan_ensure_ticket` needs no key: it is idempotent by link, so a repeated booking check-in (at the kiosk or at reception) returns the open ticket of that booking.

### "Next" with two agents

`_liwan_call_next` does, in one transaction:
1. `point.lock_for_update()` when a point calls. Odoo 19 does not wait for a lock: when another transaction holds it, the call raises `LockError` (`/Users/tariq/code/odoo/odoo/orm/models.py:5587-5595`). A second press on a service point that is busy or being locked is therefore refused at once with HTTP 409 `conflict`; it does not queue behind the first press.
2. Refuse (409 `conflict`) if the point has a step in `called` or `serving`. A partial unique index on `point_id` covers exactly those two states.
3. Compute the ordered ids of the waiting steps by section 6, then `browse(ids).try_lock_for_update(limit=1)`. With a limit, the lock query keeps the order of the recordset (`/Users/tariq/code/odoo/odoo/orm/models.py:5609-5627`, through `set_result_ids` in `odoo/tools/query.py:230-253`) and skips rows another transaction holds. It needs no direct SQL. The two-agent test proves it.

Every other transition locks the step first and re-checks its state.

## 6. Ordering and closing

Each step has one ordering time, `queued_at`. Special tickets always go first, by category weight and then `queued_at`. The rest follow the service's `call_order`:

| `call_order` | Next ticket |
| --- | --- |
| `promised_time` (default) | A booked ticket that arrived within the window around its appointment (default 15 minutes before and after) goes ahead of walk-ins, ordered by appointment time and then `queued_at`. Everyone else by `queued_at`. |
| `arrival` | By `queued_at`, booked or not. |
| `booked_first` | Every booked ticket before walk-ins, each group by `queued_at`. |
| `ratio` | `booked_ratio` booked tickets (1 to 10, default 2) per walk-in, computed from the day's calls; each group by `queued_at`. |
| `separate` | Booked and walk-in are two lists by `queued_at`; the agent presses "next booked" or "next walk-in". |

Postpone and `back_of_line` set `queued_at` to now, so the ticket re-enters at the end of its class. In `promised_time` a `sent_back` step is ordered as an ordinary ticket; keeping its appointment rank would call it again at once. A transfer sets the new step's `queued_at` by `transfer_position`: `keep_time` copies the previous step's value, `end` uses now.

The owner's window mode is folded into `promised_time`, not added beside it. Both position a booked ticket by its appointment time, section 26 gave that value no other behaviour, and two values would be two rules for one fact. Without a consumer that supplies appointment times, `promised_time` behaves as `arrival`, so the default is safe for a standalone tenant.

A point serving several services takes the first candidate of each and picks special tickets first by category weight, then by `queued_at`.

Closing: after issuing hours, kiosk and phone issuing stop and staff can still issue. `closing_policy` `serve_remaining` (default) lets agents keep calling until midnight branch time; `cancel_at_close` cancels waiting steps when the hours end.

Long wait: when a waiting step passes `long_wait_minutes`, holders of `queue.settings.manage` in the branch get a bell with generic text. The application registers this notification itself: it adds the kind to `mail.message.liwan_notification_kind`, extends `liwan.notify.registry` (`odoo-addons/liwan_notify/models/notify_registry.py:15-31`) and sends through `_liwan_deliver` (`notify_service.py:47`). `liwan_notify` needs no prerequisite change. Section 26's `liwan_queue_notify` bridge does not exist: an application may not be bridged to a shared service (`tools/arch_policy.py:38-39`).

## 7. Consumer contract

The contract of section 26 stays neutral and lives in `liwan_queue`. Only bridges call it.

- `liwan.queue.service`: `_liwan_ensure_ticket(queue, links, priority_class, display_label)` returns the open ticket holding any of the links (and adds the links it lacks) or creates one; `_liwan_call_next(queues, point=None, destination_label=None)`; `_liwan_answer(link)`; `_liwan_close(link, outcome)`. The Appointments bridge passes no `display_label`, so with `display_identity = label` the screens fall back to the number. Only a consumer that owns an alias passes one.
- `liwan.queue.links`, hooks on the pattern of `odoo-addons/liwan_meetings/models/meeting_links.py:19`:

| Hook | Default in `liwan_queue` | Implemented in |
| --- | --- | --- |
| `_liwan_promised_times(tickets)` | none | `liwan_queue_appointments`: booking start |
| `_liwan_service_owner(step)`: the link kind that owns the step's service, or none | none (the queue owns it) | `liwan_queue_healthcare`, once encounters exist |
| `_liwan_on_step_event(step, event)`, events `issued`, `called`, `service_started`, `step_left`, `ticket_closed` | nothing | `liwan_queue_appointments`: writes attendance |
| `_liwan_dump_link(link)` | kind only | each bridge for its own kind |

Ownership and links:

- Ownership is per step. A step is owned by the link kind that `_liwan_service_owner(step)` returns; with no answer it is the queue's. The hook is asked every time it is needed and its answer is never stored.
- An owned step is answered and closed only through a link of the owning kind. `_liwan_answer` or `_liwan_close` through another consumer's link, and the agent's start or finish, are refused with 409 `service_owner_mismatch`; the agent screen offers neither button for it. On a step the queue owns, a consumer may only close it as cancelled while it waits or is called; its `_liwan_answer` or a close as served gets the same refusal.
- `_liwan_ensure_ticket` with links that belong to two different open tickets is refused with 409 `link_conflict`, naming both tickets. Tickets are never merged silently.
- When a consumer's feature is turned off or its bridge is uninstalled while it has open tickets, the queue keeps working. A bridge answers its hooks only while its application's feature is on, so the steps it owned become the queue's at the next read and the agent's start and finish appear. Its links stay as opaque references that serialize as their kind only. Only a new link of an unregistered kind is refused.
- A booking cancelled after service began is the consumer's business rule: the bridge decides what it writes, and the queue only receives a close.

Section 26's `_liwan_queue_links` was to be implemented by `liwan_healthcare_appointments`, which may not depend on the queue. Instead `liwan_healthcare` owns a neutral hook listing an encounter's links and its destination name, `liwan_healthcare_appointments` adds the booking link and the room, and `liwan_queue_healthcare` passes them to the queue. One visit therefore gets one number.

## 8. API, access and realtime

Staff routes are `type='json2'`, `auth='user'`, with `api_handler`, explicit methods, `{items, total}` lists and `{code, message, field}` errors with 403, 404, 409 or 422. Each route checks feature and capability and looks records up inside the current company. Public routes are `auth='public'`, `save_session=False`, with one identical 404 for every refusal.

| Routes | Auth |
| --- | --- |
| `GET/POST /api/v1/queue/tickets`, `GET .../tickets/<id>`, `POST .../tickets/<id>/{recall,postpone,start,finish,no-show,transfer,cancel}` | session |
| `GET /api/v1/queue/points` | session, board.read |
| `POST .../points/<id>/{open,close,next}` | session, tickets.call (`close` also settings.manage) |
| `GET /api/v1/queue/board` | session |
| `GET /api/v1/queue/{queues,priorities,hours}` | session, board.read |
| `POST` and `PATCH /api/v1/queue/{queues,points,priorities,hours}`, `DELETE /api/v1/queue/hours/<id>` | session, settings.manage |
| `GET/PATCH /api/v1/queue/settings` | session, settings.manage |
| `GET /api/v1/queue/devices`, `POST .../devices/pair`, `PATCH`, `DELETE .../devices/<id>` | session, manage |
| `GET /api/v1/queue/reports` | session, reports |
| `POST /api/v1/public/queue/pairing`, `.../pairing/status` | public, short code and pairing secret |
| `POST /api/v1/public/queue/displays/<id>/board` | public, device token |
| `POST /api/v1/public/queue/kiosks/<id>/{config,tickets}` | public, device token |
| `POST /api/v1/public/queue/entry`, `.../entry/tickets` | public, branch QR token |
| `POST /api/v1/public/queue/tickets/<id>`, `.../tickets/<id>/cancel` | public, ticket token |
| `GET /api/v1/queue/appointments/bookings`, `POST .../bookings/<id>/check-in`, `GET/PATCH /api/v1/queue/appointments/settings` (bridge) | session |
| `GET/POST /api/v1/appointments/bookings/<id>/queue-ticket`, `GET/PUT /api/v1/appointments/types/<id>/queue` (bridge) | session |
| `POST /api/v1/public/queue/kiosks/<id>/check-in` (bridge; `appointments.enabled`, `queue.enabled`, `queue.kiosk`) | public, device token; body is either the scanned booking link, or `reference` with `phone_last4` |
| `POST /api/v1/public/queue/bookings/<id>/check-in-code` (bridge; same features) | public, the booking's own token; says whether to show the QR |

The issuing routes (`POST /api/v1/queue/tickets`, `.../kiosks/<id>/tickets`, `.../entry/tickets`) take the `request_key` of section 5.

### Session-less authorisation

Public routes use the existing public namespace exception (owner decision D3) with a token per device, ticket or branch. Tokens are sent in the request body or a URL fragment, never in a query string. The public user has no ACL, so one guest service compares the token in constant time and then returns the record elevated and pinned to its company, documented as `public_entry` like `odoo-addons/liwan_appointments/models/guest_service.py`. Rate limits use `liwan.api.public.limit`.

Considered and not chosen: a `queue_device` auth method modelled on `inbox_hook` (`odoo-addons/liwan_inbox/models/ir_http.py:8-20`), running as an inactive machine user with its own ACLs. It is a stronger boundary with no `sudo()`, but it needs a new recorded exception and proxy changes to forward a device header. `auth='integration_key'` exists (`odoo-addons/liwan_integrations_sa/models/ir_http.py:149-158`) but the web app's browser code may not call that namespace.

One proxy change remains: public routes share an admission pool with sign-in, so queue polling needs its own pool, as booking links have (`apps/web/server/utils/publicApi.ts:20-22`, `apps/web/server/routes/api/v1/[...path].ts:66`). A branch's devices share one public address, so the edge's per-address limit must be checked with several polling screens. Pairing codes expire after 10 minutes, pending devices are capped, and phone issuing is capped per branch per minute.

### Realtime

The bus is session based: the client connects only for a signed-in user (`apps/web/app/plugins/bus.client.ts:25`) and subscribes with no channel names (`apps/web/app/composables/useBus.ts:371-373`). The agent screen gets `liwan/queue` notifications sent to operators of open points, with `busFallbackInterval` (`useBus.ts:470`) while the socket is down. The overview polls every 10 seconds, displays and kiosks every 3 seconds with a revision cursor, and the phone page every 10 seconds while visible. The cursor is computed on each request and stored nowhere. It covers what the answer depends on: the newest write and the count of the day's steps, the configuration rows behind the answer (services, points, priorities, hours, settings and the device's own services), and the state that changes by time alone, which is the branch day and whether each service is issuing now. It is scoped to the caller's branch and, for a device, to its services, so the check is one indexed aggregate over the day's steps (index on `(queue_id, entered_at)`) plus a few configuration rows. Device pages back off when the network fails. The answer shapes do not depend on polling, so the transport can later become push without changing them. The display announces each `(step, call_count, called_at)` it has not announced. Push to devices would need a token-authorised websocket channel and is not proposed.

## 9. Screens and settings

### Screens

| Page | Route | Kind |
| --- | --- | --- |
| Agent screen | `/queue` | page |
| Reception issuing | `/queue/issue` | page |
| Live overview | `/queue/board` | page |
| Reports | `/queue/reports` | page |
| Settings | `/settings/apps/queue` | page; `.../new` forms in `SharedCreatePanel` |
| Kiosk and display | `/device/queue` | public page, no layout |
| Phone entry and ticket | `/q`, `/q/ticket` | public pages, no layout |

No new overlay: cancel uses `SharedInlineConfirm`, transfer an inline select.

Agent screen:

```
[عيادة 3 ▾]                          المنتظرون: 7
+--------------------------------------------+
|  A-027   الاستشارات     تم النداء           |
|  [ابدأ] [إعادة النداء] [تأجيل] [لم يحضر]    |
|  [تحويل ▾]                                 |
|  بعد البدء: قيد الخدمة 04:12 [تحويل ▾] [إنهاء] |
+--------------------------------------------+
[ التالي ]
التالية: A-028 · B-004 (أولوية) · A-029
```

Reception issuing:

```
الأولوية: [عادي ▾]
[ الاستشارات  · 4 ينتظرون ] [ الفواتير · 0 ]
آخر تذكرة: A-031   [طباعة] [QR]
```

Live overview: one card per service (waiting, longest wait) and one row per point (operator, current code).

Reports: date range and branch, then tables by service, point and agent: issued, served, no-show, cancelled, average wait, average service time. Service time counts only steps with a `started_at`; a step the day end closed counts as served but not in the average service time. Each row carries `name_ar` and `name_en`.

Settings: tabs for general, services, service points, priorities, hours, devices (enter pairing code, last seen, voice available, revoke), and appointments when the bridge is installed.

Kiosk:

```
          خذ رقمك            [EN]
   [ الاستشارات ]   [ الفواتير ]
   [ لدي موعد ]            (only when check-in is on)
   -> A-031, printed and/or QR
```

Kiosk check-in:

```
   امسح رمز حجزك
   أو اكتب رقم الحجز وآخر 4 أرقام من جوالك
   [ APT/2026/000123 ]  [ 0000 ]  [ تأكيد ]
   -> A-031  |  تعذر تسجيل الوصول، راجع الاستقبال
```

Display:

```
+--------------------------+---------------+
|   A-027  ← عيادة 3        | السابقة        |
|                          | B-003  شباك 1  |
|                          | A-026  عيادة 2 |
+--------------------------+---------------+
```

The destination is the service's point word (or the branch default) followed by the point label, or the name a consumer passed. It appears on the ticket, display, voice, agent screen and reports. The display and ticket page show only the number, the destination and the service's public label, plus `display_label` when `display_identity` allows it. The visitor's name and phone are never stored.

### Settings

"Branch" is the company settings row, "service" a queue record. All are changed by `queue.settings.manage` in that company and readable through the API. Each setting is stored once.

| Setting | Scope | Type and values | Default | Effect on existing data |
| --- | --- | --- | --- | --- |
| Services, prefixes, public labels | branch | records | none | issued numbers unchanged |
| Service points and their services | branch | records | none | next call onwards |
| Priority categories | branch | name, weight, on kiosk | none | waiting tickets reorder |
| Issuing hours | branch, service override | weekly intervals | always open | new issuing |
| Time zone | branch | IANA name | company partner's, else Asia/Riyadh | new tickets |
| Default point word | branch | window (شباك), clinic (عيادة), room (غرفة), desk (مكتب), kawntar (كاونتر), custom ar + en | window | shown at once |
| Point word | service | inherit, or the list above | inherit | shown at once |
| `call_order` | service | promised_time, arrival, booked_first, ratio, separate | promised_time | next call onwards |
| `booked_ratio` | service | 1 to 10 | 2 | next call onwards |
| Window before and after | service | 0 to 120 minutes | 15 and 15 | next call onwards |
| `no_show_action` | service | close, back_of_line | close | later no-shows |
| `long_wait_minutes` | service | 0 to 240, 0 is off | 0 | at once |
| `recall_limit` | branch | 1 to 5 | 3 | at once; at the limit only recall is removed (postpone, transfer and cancel stay) |
| `transfer_position` | branch | keep_time, end | keep_time | waiting tickets reorder |
| `closing_policy` | branch | serve_remaining, cancel_at_close | serve_remaining | today's waiting tickets |
| `numbering_reset` | branch | daily, never | daily | from the next day |
| `display_identity` | branch | number, label | number | screens at once |
| `show_estimated_wait` | branch | boolean | off | at once |
| `kiosk_walk_in` | branch | forbidden, allowed | allowed | kiosks at once |
| Phone issuing by branch QR | branch | boolean | off | at once |
| Announcement language | branch | ar, en, both | ar | at once |
| Ticket heading and footer | branch | text ar, en | company name, empty | next print |
| Ticket paper | branch | 80mm, 58mm | 80mm | next print |
| Ticket output | branch | print, qr, both | print | next issue |
| `queue_on_arrival` | branch (Appointments bridge) | boolean | off | arrivals after the change |
| `default_queue_id` | branch (Appointments bridge) | a service | none | new tickets |
| `liwan_queue_id` | booking type (bridge) | a service, empty uses the default | empty | new tickets |
| Booking check-in at the kiosk (by booking QR, or reference with the phone's last four digits) | branch (Appointments bridge) | boolean | off | at once |
| `waiting_source`, default and clinic queue | Healthcare bridge, with encounters | as section 26 and the clinical design | encounters | later |

Estimated wait is computed on read from recent steps.

## 10. Features, capabilities, names

| Feature key | Gates |
| --- | --- |
| `queue.enabled` | base: services, points, agent screen, reception issuing, reports |
| `queue.kiosk` (parent `queue.enabled`) | kiosk pairing and issuing |
| `queue.display` | display pairing, board and voice |
| `queue.mobile` | phone routes and QR |

Modules that are off are refused on the server and hidden in the UI. Registry shape: `odoo-addons/liwan_telephony/models/feature_registry.py:24-41`.

| Capability | Allows |
| --- | --- |
| `queue.board.read` | see tickets, lists and overview |
| `queue.tickets.issue` | issue, cancel |
| `queue.tickets.call` | open a point, call, recall, postpone, serve, transfer |
| `queue.reports.read` | reports |
| `queue.settings.manage` | services, points, devices, settings |

`issue` and `call` depend on `board.read`. None opens a record of a consumer. Built-in roles: `queue_agent` (board, issue, call), `queue_manager` (all). Vendor support gets all, as in Appointments (`odoo-addons/liwan_appointments/models/access_service.py:34-39`); the employee role gets none.

Names: addon `liwan_queue`, models `liwan.queue.*`, features `queue.*`, web `pages/queue`, `components/queue`, `modules/queue`, locale `queue.json`. A search found no existing addon, model, feature key or folder with these names. Telephony uses `liwan.telephony.queue`, `telephony.queues` and `telephony.*`. In Arabic this application is "صفوف الانتظار" and telephony keeps "قوائم الانتظار".

## 11. Bridges

### Where bridge UI lives

The precedent is the CRM opportunity on a support ticket. The component sits in the hosting application's folder (`apps/web/app/components/helpdesk/HelpdeskOpportunityCard.vue`), the host page imports it (`apps/web/app/pages/helpdesk/[id].vue:11` and `:228`), its composable shows it only when the caller holds both applications' capabilities (`apps/web/app/composables/useHelpdeskOpportunity.ts:24-29`), and it calls the bridge's route under the host's API prefix (`odoo-addons/liwan_helpdesk_crm/controllers/opportunity.py:32`). A capability implies its feature on the client, so no separate flag is needed. UI on a queue screen therefore lives in `components/queue`, UI on an Appointments screen in `components/appointments`, and neither folder imports the other (`tools/arch_layers.json` `web_apps`). A call bar inside appointment lists is possible this way but is not in the first version.

### `liwan_queue_appointments`

Real fields: booking states come from the engine (`pending`, `scheduled`, `confirmed`, `canceled`); attendance is `liwan_attendance` with `arrived`, `in_service`, `done`, `no_show` and fixed transitions (`odoo-addons/liwan_appointments/models/resource_booking.py:14-19`). `liwan_walk_in` marks walk-ins (`:34`). There is no arrival time and no queue position.

- Adds the fields and settings of section 9 and registers the link kind `appointments.booking`.
- With `queue_on_arrival` on, recording `arrived` from any screen ensures a ticket: `booked`, or `walk_in` for a walk-in booking.
- Check-in on the queue screen searches today's bookings by reference or name, records `arrived` and issues the ticket whatever `queue_on_arrival` says. It needs `appointments.bookings.write` and `queue.tickets.issue`. The attendance logic in the controller (`controllers/appointment_bookings.py:193-206`) moves to a model method both paths call.
- Kiosk check-in, when on, accepts one of two proofs: the QR of the booking link (the link carries the booking's own token), or the reference shown on the booking page (`apps/web/app/pages/book/[id].vue:122`) typed together with the last four digits of the booking's phone number. A typed reference on its own is refused. The bridge resolves either proof to that booking, then does the same as above for today's bookings inside the window. The answer shows only the ticket number, every refusal is identical (digits that do not match answer exactly as an unknown reference does), and attempts are limited per device.
- The phone is the one on the booking's requester contact (`booking.partner_ids[:1]`, `odoo-addons/liwan_appointments/models/resource_booking.py:191`, field `res.partner.phone`); the booking model stores no phone of its own. A booking can have no phone, since `phone_field` may be `optional` or `hidden` (`odoo-addons/liwan_appointments/models/appointment_settings.py:90`). Such a booking checks in by QR or at reception only.
- Booking references are sequential, so a reference alone would let someone at the kiosk check in another person's booking. That is closed by requiring the QR's token or the matching phone digits, with the attempt limit bounding guesses at the digits.
- The booking page shows the QR when kiosk check-in is on.
- With `attendance_tracking` off, check-in still issues the ticket and writes no attendance.

Attendance for a booking-linked ticket, each write allowed by `ATTENDANCE_TRANSITIONS`:

| Queue event | Booking before | Written |
| --- | --- | --- |
| `service_started` (a step enters `serving`, by the agent's start or a consumer's answer) | `arrived` | `in_service` |
| a later `service_started` after a transfer | any other value | nothing |
| ticket closes after it was served (a step left with outcome `served`) | `arrived` or `in_service` | `done`, once |
| ticket cancelled or closed at day end without service | any | nothing |
| queue no-show | any | nothing (`arrived` cannot become `no_show`) |

Any other current value (none, `no_show`, `done`) is left alone. The queue keeps its own times, because a booking stores none. A linked ticket that another consumer answered and closed as served therefore ends with the booking `done`, although no step has a `started_at`. Cancelling a booking or clearing its attendance (`resource_booking.py:129-135`) closes the ticket as cancelled when the queue owns the step; what the bridge writes when the booking is cancelled after service began is its own rule, and the queue only receives the close.

Access has no new `sudo()`: ACL rows and company record rules let booking editors create tickets and queue agents write attendance. The builder proves this with tests and reports a failure instead of working around it.

### `liwan_queue_healthcare`

On `main`, `liwan_healthcare` has capabilities, roles, features and branch strictness, and no patient, encounter or appointment model (`odoo-addons/liwan_healthcare/__manifest__.py:12-15`).

First step: grant queue capabilities to healthcare roles. Reception, practitioner, prescriber and nursing get board, issue, call; the healthcare manager gets all five.

With encounters (clinical design phases 1 and 17): add `waiting_source`, the default queue and the clinic's queue by extension; ensure a ticket when a visit opens; return its link kind from `_liwan_service_owner` for linked steps while the Healthcare feature is on, so the visit records service start and end and the queue shows no start or finish button for them; starting a visit calls `_liwan_answer` and finishing it `_liwan_close`; pass `patient.alias` as `display_label`, never the real name. The healthcare work owns `liwan_healthcare`, so this is coordinated with it.

Other consumers, such as Helpdesk, get their own bridge and link kind.

## 12. Design checks

| Check | Answer |
| --- | --- |
| Options as settings | Section 9. Sector differences are point word, priorities, call order and module choice; no code conditions. |
| Links between applications | One bridge per consumer. Neither application imports the other. |
| Base and modules | Base works with no device. Kiosk, display and phone are independent sub-features. |
| Architecture | The application owns data and rules; its service is the only ticket writer. Attendance stays in Appointments, visit state in Healthcare. Wait and duration are computed from steps. A new module adds a sub-feature, routes and pages; a new consumer adds a bridge; a new call order extends one list. |

Also required: tenant export hooks, contracts in `packages/contracts`, release catalog entry. Start from `tools/new_app.py`.

## 13. Phasing

| Part | Content | After |
| --- | --- | --- |
| 0 | Hardware check on the customer's screen and printer | none |
| A | Contracts, addon, models, numbering, next, contract and hooks, staff routes | none |
| B | Agent, reception, overview, settings, reports pages | A contracts; parallel with A routes |
| C | Public device routes, pool, pairing, kiosk, display | A, 0 |
| D | Phone routes and pages (needs a QR library; none is in `apps/web`) | A; parallel with C |
| E | Appointments bridge: addon, contracts, routes including kiosk check-in (by QR, or reference with the phone's last four digits); then its UI and the booking QR (needs the QR library of D) | backend after A; web after B, C |
| F | Healthcare bridge: role grants; encounter integration later | A; encounters |

Web file ownership:
- B: `pages/queue`, `components/queue` (except `device/`), queue composables, `modules/queue`, `queue.json`, `pages/settings/apps/queue`.
- C: `pages/device`, `components/queue/device`, device composables.
- E: new files only in the queue folder (booking check-in panel, appointment settings tab, kiosk check-in) and in Appointments (`components/appointments` ticket card, booking-type queue field, booking QR, `composables/useAppointmentQueue.ts`), plus the import lines in B's and C's pages and in `pages/appointments/[id].vue`, the type form and `pages/book/[id].vue`, and its keys in `appointments.json`. E's web work therefore starts after B and C land.

Tests that matter: concurrent issuing gives distinct numbers; two agents get different tickets; one point cannot hold two; transfer keeps the number; each call order; revoked device and wrong token give 404; no `display_label` leaves when identity is `number`; a module that is off refuses its routes; each attendance row of section 11; kiosk check-in refuses a reference without matching phone digits; company isolation; Appointments works unchanged with `queue.enabled` off; a retried issue with the same `request_key` returns the same number, two keys give two numbers and concurrent duplicates give one ticket; a consumer-answered and consumer-closed linked ticket ends with the booking `done`; another consumer's answer or close on an owned step is refused; links of two open tickets are refused; the cursor changes when issuing hours open or close and when the day rolls over; the addon installs and passes alone, with neither Appointments nor Healthcare; a test-only consumer inside the addon's tests uses the contract with no change to its other files; two consumers on one ticket keep the served outcome; a consumer switched off leaves the queue working; a link grants no capability in either direction. Load (call latency, display response, database cost as branches and devices grow) is measured on staging before the devices part is accepted.

## 14. Coordinator's calls

- Device and visitor access through the public namespace with per-token checks.
- The window mode folded into `promised_time`, default for every service.
- `kiosk_walk_in` defaults to allowed, so a paired kiosk issues numbers at a standalone tenant; `queue_on_arrival` defaults to off.
- Booking check-in at the kiosk is a bridge setting, default off, by the booking's QR, or the typed reference with the last four digits of the booking's phone; never the reference alone.
- Bridge UI lives in the hosting application's folder, as the helpdesk and CRM precedent does.
- Attendance writes follow the table in section 11.
- The Appointments bridge passes no `display_label`.
- One `queued_at` per step; a sent-back step loses its appointment rank.
- With `attendance_tracking` off, check-in issues the ticket only.
- The next ticket is locked through the ORM; only the counter uses SQL.
- Step states are `waiting`, `called`, `serving`, `left`.
- `separate` added to `call_order`; `recall_limit` replaces "calls before no-show".
- `transfer_position`, `closing_policy`, phone issuing and ticket output as settings.
- No manual "return from no-show"; `no_show_action` covers it.
- Two built-in roles, agent and manager.
- No `liwan_queue_notify` bridge; the application depends on `liwan_notify`.
- No call bar inside other applications' pages in the first version.
- `service_started` follows the state, "served" follows the outcome, and `started_at` is only the queue's own timing (architecture review, 2026-12-28).
- A `request_key` makes issuing idempotent: required on the public issuing routes, optional for staff, stored on the ticket for its day. Check-in needs none because the booking link already is the key.
- Step ownership is per link kind and read from the hook each time; a mismatch is 409 `service_owner_mismatch`, links of two open tickets are 409 `link_conflict`.
- The refresh cursor also carries the branch day and whether each service is issuing.

## 15. Open decisions for the owner

None. Every user-visible choice found is a tenant setting or already decided.

## 16. Left to the builder

Field-level constraints and indexes, contract schemas, pairing code alphabet and token lengths, the print stylesheet, the voice phrase for each language, the exact ACL rows (including the bridges'), whether an open point is released automatically after inactivity, how `ratio` reads the day's calls, and the report query shapes.
