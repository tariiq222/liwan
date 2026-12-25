# pbx-agent

The Multi-Tenant FreeSWITCH Cell Agent of LiwanOS (design: `docs/superpowers/specs/2026-10-28-liwan-telephony-design.md`,
D2 2026-12-08 amendment). One instance runs inside each FreeSWITCH cell — either a multi-tenant SaaS cell
(`PBX_TENANTS_FILE`) or a dedicated single-company cell (`PBX_DATABASE` + env vars for enterprise/government/`non_saas`)
using the exact same code path.

It is the only party that talks to FreeSWITCH over ESL (`mod_event_socket`), serves FreeSWITCH `mod_xml_curl`
(`directory`, `dialplan`, `configuration/sofia.conf`, `configuration/callcenter.conf`), drives `mod_callcenter` over ESL, writes `cell-db`, manages per-tenant recordings under
`<recordings_dir>/<tenant_id>/`, and delivers call events to each tenant's Odoo database.

It holds no Odoo code, imports nothing from Odoo, never opens an Odoo database, and never holds the root
`LIWAN_TELEPHONY_KEY` — only the derived `(events_key, reverse_key)` pairs of the tenants assigned to this cell.

## Endpoints

| Route | Method | Surface | Purpose |
|---|---|---|---|
| `/health` | GET | private | ESL reachability and stream state, `cell-db` reachability, tenant count, recordings free space, queue depth, pending OCI uploads, delivery freshness and worker liveness |
| `/pbx/recordings/<token>` | GET | public (edge) | Resolves tenant by `Host`, verifies `(tenant, call, host, exp)` token against that tenant's `reverse_key`, streams `audio/wav` from that tenant's OCI bucket (when configured) or `<recordings_dir>/<tenant_id>/<linkedid>.wav` |
| `/fs/xml-curl` | POST | cell-internal | Authenticated (`X-Liwan-FS-Secret` or HTTP Basic) FreeSWITCH `mod_xml_curl` endpoint for `directory`, `dialplan` and `configuration` (`sofia.conf`, `acl.conf`, `callcenter.conf`) |
| `/registration` | POST | private (Odoo) | Mints a short-lived WebRTC SIP password with overlap rotation and TURN REST credentials for the authenticated tenant; records the session in SQLite before writing `cell-db` so the reaper tracks every password |
| `/registration/{extension}` | DELETE | private (Odoo) | Revokes all active sessions for `(tenant, extension)` |
| `/extensions/{extension}` | PUT | private (Odoo) | Activates or disables an extension in `cell-db` for the authenticated tenant |
| `/extensions/{extension}/routing` | PUT | private (Odoo) | Stores same-company personal DND and optional internal DND/no-answer destinations; strict signed database identity and monotonic revision, `{synced: true, revision}` only after the queue overlay is applied |
| `/extensions/{extension}` | DELETE | private (Odoo) | Disables an extension and revokes its sessions for the authenticated tenant |
| `/recordings/link` | POST | private (Odoo) | Mints a short-lived signed recording URL binding `(tenant, call, host, exp)` |
| `/recording/config` | PUT | private (Odoo) | Writes the tenant's recording policy (`always`/`off` + `announce`) atomically to `cell-db` |
| `/recordings/stop` | POST | private (Odoo) | Stops recording on live FreeSWITCH channels of THAT tenant's domain only, cancels pending uploads, and removes partial files |
| `/recordings/delete` | POST | private (Odoo) | Deletes recordings of up to 500 calls by `linkedid` for THAT tenant (OCI bucket + pending upload + local file), skipping live calls observed within the last 12 hours, and answers `{"deleted": [...], "missing": [...], "failed": [...]}`; one id purges one call; an object the bucket refuses to delete is `failed`, any other OCI error fails closed with `502` |
| `/recordings/sweep` | POST | private (Odoo) | Deletes up to 500 local recordings in THAT tenant's directory last written before `older_than` (refuses cutoffs younger than one day with `422`), skipping live calls and recordings still queued/in-flight for OCI upload, and answers `{"deleted": [...], "failed": [...]}` |
| `/recordings/usage` | GET | private (Odoo) | Answers `{"bytes": n, "files": n}` for THAT tenant's local recordings directory (regular `<call_id>.wav` files only; unreadable directory errors instead of answering zero) |
| `/lines/info` | GET | private (Odoo) | Returns the tenant's `sip_host`, `sip_port`, and `static_address` |
| `/routing/ivr/{company_id}` | PUT | private (Odoo) | Validates a full company IVR snapshot, stages normalized prompts, and atomically advances its revision; identical retries report the stored revision, conflicting equal revisions return 409 |
| `/routing/hours/{company_id}` | PUT | private (Odoo) | Stores a validated IANA-zone weekly schedule, local-date overrides and same-company closed destination; signed database identity and monotonic revision are enforced; answers `{applied, revision, company_id}` |
| `/lines/{line_id}` | PUT | private (Odoo) | Upserts the tenant's line, inbound DID routes (`{did, target_type: extension\|queue, target}`), and default outbound flag in `cell-db`, and reloads its external gateway only when the trunk changed, a reload is pending or FreeSWITCH lost the gateway; stops waiting for FreeSWITCH 3 s after the request arrived |
| `/lines/{line_id}` | DELETE | private (Odoo) | Removes the tenant's line and routes from `cell-db` and kills its Sofia gateway |
| `/lines/{line_id}/test` | POST | private (Odoo) | Checks FreeSWITCH ESL reachability and live Sofia gateway / mode-b registration state |
| `/queues/{queue_id}` | PUT | private (Odoo) | Upserts the tenant's call queue and replaces its member list in `cell-db`, then applies it to `mod_callcenter` |
| `/queues/{queue_id}` | DELETE | private (Odoo) | Removes the tenant's queue and its members from `cell-db` and `mod_callcenter` |
| `/queues/status` | POST | private (Odoo) | Reads anonymous cached measurements for up to 50 explicitly requested active tenant queues. First read warms the independent bounded snapshot worker; stale/unavailable states carry no current counts. Caller/channel identifiers, phone numbers and SIP details never leave this route. |
| `/queues/config` | PUT | private (Odoo) | Writes the tenant's agent ring time, wrap-up time and missed-call limit and applies them to its agents |
| `/agents/{extension}/status` | PUT | private (Odoo) | Stores the status (`available`/`break`/`offline`) requested for an agent of the tenant and applies it |
| `/agents/state` | GET | private (Odoo) | Answers `{"agents": [{"extension", "device_registered", "engine_state"}]}` for the tenant's active extensions, queue members and agents with a status; `engine_state` is the `mod_callcenter` agent state, or `null` for an extension that is no agent; `502` when FreeSWITCH or `cell-db` is unreachable |
| `/internal/tenants/{tenant_id}` | DELETE | control plane (`X-Liwan-PBX-Admin-Token`) | Purges all cell-local state of a deleted tenant (`cell-db` rows & cache, SQLite sessions/queue/pending uploads, local recording files, live ESL call tracking, FreeSWITCH Sofia gateways/ACLs) without touching any other tenant; requires `?database=` matching the tenant's database (409 on mismatch), and fails closed with `403` when `PBX_ADMIN_TOKEN` is unset |

## Local IVR

The signed IVR endpoint accepts at most 16 MiB raw JSON and eight referenced prompts. WAV media must already be
mono 8 kHz, 16-bit PCM and at most 120 seconds; Odoo owns upload normalization. Each menu accepts one digit,
2–30 seconds of input waiting, and 1–3 total attempts. All bound DIDs and extension/queue destinations must be
active in the same tenant and company. A bound DID retains its direct route so withdrawing the menu restores it.

Hours are selected after authenticating either ingress mode. An open-hours menu overrides the direct route;
a closed-hours prompt precedes the existing closed destination. FreeSWITCH runs `play_and_get_digits` locally,
then a signed tenant/call-UUID-bound continuation selects the destination. Menu options may select a submenu;
every path is acyclic and contains at most five menus including entry. Fallbacks remain extension/queue/hangup.
A compact continuation binds the original revision, local snapshot digest, current menu and depth, with a fixed
one-hour expiry from ingress. Each level uses its own input attempts and timeout. A call keeps its original graph
and immutable audio while a new activation is published. Missing media follows that menu's fallback. A separate scheduler group bounds time in
the menu even if inbound RTP stops; only that group is canceled when the caller leaves the menu.

Prompt files live under `<queue_path.parent>/ivr-media/<tenant>/<sha256>.wav`; retained validated graph metadata is
`snapshot-<sha256>.json` in that directory. Existing validated DB snapshots are materialized after verifying their
audio digests, under the tenant purge lock. Retired metadata and media are collected after the one-hour call window.
The dedicated Compose volume is
writable by the agent and read-only in FreeSWITCH; it exposes no agent queue or credentials. `cell-db` stores only
prompt id, digest filename and duration metadata. A 60-second worker retains current media and collects retired
or failed-publication media after a one-hour grace. Tenant purge removes its media and snapshot. Publication,
sweeping and deletion share a tenant lock, and lifecycle tombstones prevent a racing publication from recreating data.

Automatic prompt answer is marked `liwan_auto_answered`; it is not a human answer. Extension recording starts
on the destination leg's answer, with early media ignored. The caller's bridge event/CDR bridge timestamp supplies
the human answer time. Queue entry starts queue waiting, and its agent answer continues to use the call-center
answer event. Destination legs do not create duplicate calls or include IVR prompts in recordings.

## Personal extension routing

Personal routing is disabled by default. The signed snapshot contains `database`, `company_id`, a positive
microsecond `revision`, `do_not_disturb`, `ring_seconds` (5–60), and nullable `dnd_destination` and
`no_answer_destination` (`{type: extension|queue, target}`). Extension targets are extension digits; queue
targets are decimal queue ids. The cell requires active same-company sources and destinations and rejects
cycles. Identical retries acknowledge the same revision; stale or changed equal revisions return 409.
The PostgreSQL `fs_extension_routing` table and the in-memory snapshot use the same policy. Startup upgrades
create this table repeatably. Disabling or moving an extension clears its policy while retaining its revision
tombstone, so a delayed former assignment cannot restore it.

DND suppresses direct extension ringing and queue offers without editing the requested available/break/offline
status or terminating calls. Queue registration refresh and reconnect rebuild apply the overlay again; ETA
excludes DND agents. The private route returns 502 when the queue update fails, allowing Odoo to keep the
setting pending and retry its unchanged revision.

Direct DID, hours, IVR, internal and queue-exit extension calls share routing. No-answer routing requires an
actual timeout and a signed continuation bound to the caller's UUID. Busy/rejected/answered calls do not
redirect. Each call can take one personal redirect, rechecks the recipient's company and DND, and cannot use
an external queue fallback after redirecting. Queue agent offers never use personal forwarding settings.
There is no voicemail. Recording still starts on the human answer; queue waiting remains unrecorded.

## Call queues

`mod_callcenter` does the queueing and ringing; `pbx_agent/callcenter.py` drives it from `cell-db`, so queues work while
Odoo is unreachable. Queues are named `q<id>@<tenant domain>` and agents `<extension>@<tenant domain>`.

Distribution choices are `ring_all`, `longest_idle`, `round_robin`, `sequential`, `random`, and `fewest_calls`.
The last two map to FreeSWITCH `random` and `agent-with-fewest-calls`; the answered-call counter belongs to the
FreeSWITCH agent, across its queues. Existing selected strategies and the `longest_idle` default stay unchanged.

- **Loading:** FreeSWITCH starts before this agent, so every ESL (re)connect loads `mod_callcenter` when it is not
  loaded and rebuilds all tenants' queues, agents, tiers and waiting counts. A failed apply is retried.
- **Calls:** a DID or an internal call to a queue number enters `callcenter`. A caller the queue gives up on (maximum
  wait, used-up retries, full queue) goes to the dialplan destination `liwan_noanswer_<id>`. A call passes through at
  most three queues. Forwarding such a caller to an external number is limited to five a minute per tenant (or the
  tenant's outbound ceiling when lower), counted apart from employees' outbound calls.
- **Agents:** the status Odoo asked for applies while a device is registered, otherwise the agent is logged out. After
  the tenant's limit of consecutive missed calls the agent goes on break and an `agent` event is sent to Odoo.
- **Recording:** a queue call is recorded from the moment the caller is connected to an agent; a no-answer destination
  that rings an extension or an external number is recorded from the moment that party answers. Both pass the same
  fail-closed gate as every other recording, and a queue set to `never` records neither. When the tenant announces
  recording, both sides hear the announcement as the recording starts.
- **Channel variables on the caller's channel:** `liwan_queue_id`, `liwan_line_id` (DID calls),
  `liwan_queue_joined_epoch`, `liwan_queue_left_epoch` (unset when the caller hung up while waiting),
  `liwan_queue_outcome` (`abandoned` until changed to `answered`, `timeout` or `overflow`) and
  `liwan_answered_extension`. A DID call that rings an extension directly carries `liwan_line_id` too.
- **Call events:** every call event carries `line_id`, `queue_id`, `wait_seconds` and `queue_outcome` (`null` when they
  do not apply). A queue call is keyed by the caller's channel UUID. It becomes `answered` when an agent takes it, with
  that agent's extension in `dialed_exten` and `connected_number`; legs offered to agents (`cc_side=agent`) that nobody
  answers send nothing. CDR reconciliation reads the same facts from the caller's CDR.
- **Prompts** the operator provides under `/usr/share/freeswitch/sounds/liwan/`: `position/<n>.wav` (position
  announcement), `try-later.wav` and `closed.wav` (announcement destinations).
- **Verified on a real FreeSWITCH** (the pinned image, scripted SIP phones, stand-ins for `cell-db` and Odoo):
  loading `mod_callcenter`; a `longest_idle` queue answered by an agent; a `sequential` queue timing out to an
  extension; an agent logged out on unregistration and available again on registration; `queue_id`, `wait_seconds`
  and the `answered` and `timeout` outcomes in call events; recording of direct, queue and no-answer calls, nothing
  recorded while ringing, and both sides hearing the announcement.
- **Not yet verified there:** the `ring_all` and other strategies, the `overflow` and `abandoned` outcomes, audible hold
  music and prompts, the automatic break after missed calls, browser (WebRTC) phones, a provider trunk, and a run with
  a real `cell-db` and Odoo.

## Company business hours

Line, extension and queue projections carry optional positive `company_id`. Existing rows keep their direct
routing; each inbound DID defaults `follow_business_hours` to `false`. Opting in requires a company identity and
an active destination already synchronized for that company. Hours snapshots contain `database`, a positive
`revision`, `timezone`, `weekly` (`day` 0 = Monday through 6 = Sunday, `start_minute`, `end_minute`), `exceptions`
(ISO local `date` and replacement `windows`) and `closed_destination` (`extension`, `queue`, `announcement`, `hangup`).
Periods include their start and exclude their end; split overnight periods at midnight. An exception replaces the
whole local day. Empty exception windows close that day. Snapshot validation rejects invalid zones, dates,
overlaps and destinations without replacing the last valid settings. Bounds are 336 weekly periods, 366 exceptions,
and 48 periods per exception. A lower or equal revision cannot replace the persisted schedule. A newer snapshot
with `closed_destination: null` clears the policy while retaining its revision, so an older retry cannot revive it.

The direct SIP and authenticated gateway ingress use one selection function after validating the line and DID.
An absent or invalid synchronized policy, or a closed destination whose company ownership has changed, preserves
the original inbound route. The cell uses its trusted clock and local PostgreSQL snapshot without contacting Odoo.
Startup adds the hours schema transactionally to queue-era volumes; see the deployment upgrade instructions.

`PUT /routing/hours/{company_id}` answers `{"applied", "revision", "company_id"}`: `applied` is true only when this
snapshot was written, and `revision` is the revision stored on the cell after the request, so an equal or older
snapshot answers `applied: false` with the stored revision. Revisions are integers below 2^53 (Odoo sends
microseconds since the epoch) and the column is `BIGINT`.

`PUT /lines/{line_id}` reloads the Sofia gateway, the trunk ACL and the external profile (`killgw`, `reloadacl`,
`rescan`) in three cases: a reload is pending, an active mode-a line has no gateway in FreeSWITCH, or the request sets
`reload_gateway: true` (optional, default `false`; Odoo's "Test line" sends it so an admin can force the trunk to register
again; it does nothing for a mode-b, inactive or host-less line). A reload becomes pending in the same transaction as the
write when the rendered gateway changed (provider host, port, authentication method, and the username and password a
registering trunk sends), including a new rendered gateway and a gateway that stops being rendered. It is stored in
`fs_lines.gateway_reload_pending` and cleared only after all three ESL steps succeeded. The line is stored before any
ESL step, so once that write succeeded the route always answers `200` (a failed write answers `502` and touches nothing
else): Odoo must not roll back a save the cell already holds. The answer carries `gateway_reload_pending`, `true` when a
needed reload did not complete (an ESL step failed or ESL is unreachable, or the flag could not be cleared) and `false`
otherwise, including for a mode-b line and for a line that needed no reload; the agent logs a warning with the tenant and
line id in the `true` case. The flag stays set, so the next request for the line runs the reload again even when its fields
are identical; an unchanged trunk with nothing pending is not re-registered.

Everything after the write (the gateway-state lookup, the three commands and the flag clear) is waited for only until
`LINE_SYNC_BUDGET_SECONDS` (3 s) after the request arrived, below the 5 s Odoo waits for the agent: a hung FreeSWITCH, where
each ESL command can block for 10 s, must not make Odoo time out and roll back a save the cell already holds. The signature
check, the destination checks and the cell write use part of that budget, so the wait is what they left (never negative);
they are not bounded themselves (the cell database's connect timeout is 5 s), so a slow cell can still exceed Odoo's wait.
A reload still running at the deadline answers `200` with `gateway_reload_pending: true` and logs a warning (`gateway reload
passed its deadline`, tenant and line id) and keeps running in its thread. A reload that ends in an unexpected error before
the deadline answers the same way and logs `unexpected gateway reload failed` with the tenant, line id and exception type; one
that fails after the answer logs `late gateway reload failed`. A reload owed because the gateway changed already has its
durable flag from the write, so the next request retries it. The two other triggers carry no flag and need none: a missing
gateway is checked again on every request, and a `reload_gateway: true` request is its own retry. The post-write phases of one
line (tenant and line id) run one after another on a per-line lock held by the thread, so a second reload never kills the
gateway between the first one's rescan and its flag clear; a request waiting for the lock past its budget answers pending, and
the phase that runs last reads the line's current row. The flag is cleared only for the write that
was reloaded: every write replaces `fs_lines.gateway_token` (a random UUID) and the clear compares it, so a slow reload of
an earlier write cannot clear the flag a newer write set. `DELETE /lines/{line_id}` is unchanged.

The queue-era upgrade (repeatable, no accumulating constraints, same shape as a fresh `01-schema.sql`) is checked
against a real PostgreSQL server by `tests/test_hours_postgres.py`. It starts its own throwaway cluster with
`initdb` and `pg_ctl` (found on `PATH` or under the usual Homebrew and Debian directories) in a temporary directory,
so the normal test command below runs it. It skips when those binaries or `psycopg` are missing; set
`PBX_REQUIRE_POSTGRES=1` to fail instead (CI does).

## Session and storage lifecycle notes

- **Write-before-`cell-db` sessions & connection reuse:** `POST /registration` persists the session row in SQLite before writing `fs_extension_sessions` in `cell-db`, so no password can exist in `cell-db` without an expiry the reaper knows; if the `cell-db` write reports a failure the row is marked due immediately so the reaper cleans up any commit that landed. `PostgresCellStore` reuses up to four idle `cell-db` connections and replaces a dropped idle connection automatically.
- **Per-recording delete failures vs. OCI fail-closed:** `POST /recordings/delete` reports a local file the system refuses to delete (`OSError`) and an object the bucket refuses to delete (`403` or `409` to its `DELETE`, for example under a retention rule) in `failed`, so one stuck recording never blocks the rest of a batch. Any other OCI Object Storage answer or error propagates as `502`. Neither cancels the pending upload or deletes the local copy. Refused credentials fail the look-up before the first `DELETE`, so the request answers `502` and Odoo repeats its run an hour later; credentials that may read but not delete make every recording `failed`, and Odoo asks about each again a day later.
- **One connection per deletion request:** the bucket look-ups and deletions of one `/recordings/delete` or `/recordings/sweep` request share one connection, reopened once when the storage closed it between two objects. Each object costs a `HEAD` before its `DELETE`: S3 answers `204` for a key that does not exist, so the `DELETE` alone cannot tell `deleted` from `missing`.
- **Orphan sweep protection:** `POST /recordings/sweep` scans only `<recordings_dir>/<tenant_id>/`, skips calls still observed live by ESL AND any file still tracked in `pending_uploads` by `RecordingUploader`, deletes the tenant's OCI bucket object (when configured) before unlinking the local file, and reports per-file OCI or local delete failures in `failed` without removing the local copy or stopping the batch.

## Configuration

| Variable | Required | Meaning |
|---|---|---|
| `PBX_CELL_ID` | no | Cell identifier reported in `/health`; default `cell-1` |
| `PBX_ESL_HOST` | yes | FreeSWITCH ESL hostname or IPv4 on the cell private network |
| `PBX_ESL_PORT` | no | FreeSWITCH ESL port; default `8021` |
| `PBX_ESL_PASSWORD` | yes | FreeSWITCH ESL password; never logged |
| `PBX_XML_CURL_SECRET` | yes | Shared secret for `POST /fs/xml-curl` (`X-Liwan-FS-Secret` or HTTP Basic); never logged |
| `PBX_CELL_DB_URL` | yes | PostgreSQL DSN for `cell-db`; never logged or included in errors/`repr()` |
| `PBX_TENANTS_FILE` | multi-tenant | Absolute path to JSON tenant registry file (cannot be combined with single-tenant env vars) |
| `PBX_DATABASE` | single-tenant | Company database name (single-company cell mode) |
| `PBX_PUBLIC_HOST` | single-tenant | Company public host bound into recording tokens and WSS |
| `PBX_DOMAIN` | no | Company FreeSWITCH domain; defaults to `PBX_PUBLIC_HOST` |
| `PBX_TENANT_ID` | no | Tenant identifier; defaults to `PBX_DATABASE` |
| `PBX_EVENTS_KEY` / `PBX_REVERSE_KEY` or `PBX_KEYS_FILE` | single-tenant | Derived 64-hex telephony keys for the tenant |
| `PBX_ODOO_EVENTS_URL` | single-tenant | Odoo `POST /api/v1/telephony/events` URL |
| `PBX_RECORDINGS_DIR` | yes | Existing directory containing per-tenant subdirectories `<recordings_dir>/<tenant_id>/` |
| `PBX_RECORDINGS_MIN_FREE_BYTES` | no | Free-space floor for `/health`; default `536870912` (512 MiB) |
| `PBX_QUEUE_PATH` | yes | Absolute path of the SQLite event queue and session DB |
| `PBX_CDR_DIR` | no | Optional directory containing FreeSWITCH `mod_json_cdr` files for reconciliation |
| `PBX_RECONCILE_SECONDS` | no | CDR reconciliation interval (30..86400); default `300` |
| `PBX_LISTEN_HOST` / `PBX_LISTEN_PORT` | no | HTTP bind address/port; default `0.0.0.0:8601` |
| `PBX_STUN_URL` / `PBX_TURN_URL` / `PBX_TURN_SECRET` | no | Optional ICE servers (`PBX_TURN_SECRET` >= 32 chars required when `PBX_TURN_URL` is set) |
| `PBX_SESSION_SECONDS` / `PBX_SESSION_OVERLAP_SECONDS` | no | WebRTC SIP session lifetime (30..120, default 120) and overlap (0..60, default 30) |
| `PBX_OUTBOUND_MAX_CALLS_PER_EXTENSION` | no | Per-extension concurrent outbound limit; default `2` |
| `PBX_OUTBOUND_MAX_SECONDS` | no | Maximum outbound call duration (`sched_hangup`); default `7200` |
| `PBX_RECORDING_ANNOUNCE_SOUND` / `PBX_UNAVAILABLE_SOUND` | no | Sound paths for recording announcement and rejected/unavailable calls |

## Tests

```sh
python3 -B -m unittest discover -s apps/pbx-agent/tests -p 'test_*.py' -v
ruff check apps/pbx-agent
```

The cell schema regression can also run against an explicitly isolated PostgreSQL database named
`liwan_scratch_*` (never a live database). It creates and drops its own temporary schemas:

```sh
PBX_TEST_POSTGRES_DSN='host=127.0.0.1 port=<scratch port> dbname=liwan_scratch_queues' \
  python3 -B -m unittest discover -s apps/pbx-agent/tests -p 'test_cell_schema_postgres.py' -v
```

This checks the fresh schema, the existing four-strategy CHECK upgrade, row preservation, strict unknown-value
refusal, and repeated startup with a concurrent reader that would block an exclusive table lock.
