# FreeSWITCH multi-tenant telephony cell

FreeSWITCH (MPL 1.1), PostgreSQL 16 (`cell-db`), optional `coturn`, and `pbx-agent`, packaged as one **telephony
cell** (design D2 2026-12-08; `docs/superpowers/specs/2026-10-28-liwan-telephony-design.md` sections 2, 3, 4, 11, 12).

The exact same image, templates and Compose file run:
- a **multi-tenant SaaS cell** (`LIWAN_TELEPHONY_TENANTS_FILE` set, isolating every company in its own FreeSWITCH SIP
  `domain`, `cell_tenants` row, `/recordings/<tenant>/` directory, and derived key pair); and
- a **single-company dedicated or `non_saas` cell** (`LIWAN_TELEPHONY_TENANTS_FILE` empty, configured with single-tenant
  env vars).

The shared edge route (`deploy/telephony/edge/render_edge.py` -> `/ws` and `GET /pbx/recordings/<token>` on each
company host) and the shared SaaS `coturn` are separate components and are not embedded in a shared SaaS cell's public
surface.

## Topology

```
provider trunk / mode-b gateway ── SIP (5060/5061) & shared RTP ──▶ freeswitch (external profile) ─┐
browser ── wss://<tenant>/ws (shared Caddy edge) ──▶ freeswitch :5066 (internal WebRTC profile)   ─┤
browser ── TURN (udp/tcp) ──▶ coturn ── UDP to published RTP block ──▶ freeswitch                  ├─▶ cell volumes
freeswitch ── mod_xml_curl (POST :8601/fs/xml-curl, basic auth) ──▶ pbx-agent (telephony_internal) ├─▶ /recordings/<tenant>
pbx-agent ── ESL (:8021, liwan_esl ACL) ──▶ freeswitch (telephony_internal)                        ├─▶ cell-db (Postgres 16)
pbx-agent ── SQL (PBX_CELL_DB_URL) ──▶ cell-db :5432 (cell_tenants, fs_*, telephony_internal)      ├─▶ json_cdr (ro)
pbx-agent ── signed HMAC events ──▶ Odoo /api/v1/telephony/events                                  ─┘
```

Two networks, named for `LIWAN_TELEPHONY_CELL_ID`:
- `telephony_internal` (`internal: true`): carries ESL (`8021`), `mod_xml_curl` (`8601`), `cell-db` (`5432`) and
  internal WebRTC WS (`5066`). Nothing on this network is ever published to the public internet.
- `telephony_uplink`: carries provider SIP/RTP trunks, Odoo event delivery, and (when enabled) `coturn` relay traffic.

`freeswitch` and `pbx-agent` run as uid/gid `10002` with `cap_drop: [ALL]` and `no-new-privileges:true`. A one-shot
`volumes-init` job runs first with `network_mode: "none"` and only `CHOWN` + `DAC_OVERRIDE` to hand the shared
volumes to `10002:10002`, then exits 0. `cell-db` runs as `postgres` with `read_only: true` and `cap_drop: [ALL]` on
`telephony_internal` only.

The dedicated `telephony_ivr_media` volume is mounted at `/var/lib/pbx-agent/ivr-media`: writable in `pbx-agent`,
read-only in FreeSWITCH, and prepared by `volumes-init`. Keep it with the cell configuration database during
backup/restore. The repeatable agent schema upgrade adds `fs_ivr` without recreating the database or changing
existing lines, SIP sessions or recording policy. Signed Odoo replays repair missing immutable media files.
Retired media is collected after one hour; deleting a tenant removes its media immediately. No additional
FreeSWITCH module is needed: the existing `mod_dptools`, `mod_commands` and `mod_sndfile` supply IVR and scheduling.

## Multi-tenant isolation & dynamic configuration (`mod_xml_curl` + `cell-db`)

1. **No static users or stock dialplans:** `./freeswitch` is mounted over `/etc/freeswitch:ro` as a whole
   directory, replacing the image's stock configuration so default users (`1000..1019`) and stock dialplans never exist
   in the container.
2. **Strict per-tenant SIP domain isolation:** `sip_profiles/internal.xml` omits `force-register-domain` and sets
   `accept-blind-reg=false`, `auth-calls=true`, `inbound-reg-force-matching-username=false` (because `useSoftphone.ts`
   sends `uri=sip:<ext>@<host>` with `authorization_user=<ext>-<slot>`, while `pbx-agent` enforces
   `sip_to_user`/`sip_from_user == session.extension` in `mod_xml_curl` `directory`), and
   `multiple-registrations=false`. Every WebRTC extension authenticates strictly inside its own tenant domain via
   `mod_xml_curl` (`directory`).
3. **Strict inbound trunk & mode-b gateway authentication:** `sip_profiles/external.xml` sets `auth-calls=true` and
   `apply-inbound-acl=liwan_ip_trunks`. Mode-b customer gateways digest-authenticate inbound calls, mode-a IP-auth
   trunks bypass auth via `liwan_ip_trunks` (served dynamically by `pbx-agent` via `mod_xml_curl` `acl.conf`), mode-a
   registered gateways match via their gateway Contact, and unauthenticated internet scanners receive `407`.
4. **Local resilience (`cell-db`) and `mod_json_cdr` reconciliation:** `postgres/01-schema.sql` creates `cell_tenants`,
   `fs_extensions`, `fs_extension_sessions` (composite PK `(tenant_id, auth_id)`), `fs_lines`, `fs_inbound_routes`,
   `fs_recording_config`, `fs_queues`, `fs_queue_members`, `fs_queue_config` and `fs_agent_status` — every row keyed
   by `tenant_id` and removed with its tenant. Ongoing and new calls continue from
   `cell-db` if Odoo is momentarily unreachable. FreeSWITCH writes completed A-leg JSON CDRs via `mod_json_cdr` to
   `/var/log/freeswitch/json_cdr`, mounted read-only into `pbx-agent` (`PBX_CDR_DIR`) for periodic reconciliation.
5. **Fail-closed recording policy:** `fs_recording_config` stores `(tenant_id, policy, announce)` with `policy IN
   ('always', 'off')`. Missing rows or an unreachable `cell-db` fail closed and record nothing.
6. **Root key exclusion:** `LIWAN_TELEPHONY_KEY` never exists on a cell host; `render.py` refuses any env file that
   contains it.

## Call queues and sounds

- `mod_callcenter` runs the queues. `pbx-agent` serves `callcenter.conf` through the `configuration` binding of
  `mod_xml_curl`; the package holds no static queue, agent or tier.
- `mod_local_stream` streams the hold music `liwan_default` from `sounds/music/`.
- `sounds/` is mounted read-only at `/usr/share/freeswitch/sounds/liwan`. The repository ships no audio: see
  `sounds/README.md` for the files the operator provides. A call whose recording announcement file is missing is not
  recorded.

## Recording retention, sweep, and anonymisation

- **Retention.** The database's `recording_retention_days` (1 to 3650 days) is enforced by Odoo: a daily
  `liwan.telephony.cron` run asks `pbx-agent` (`POST /recordings/delete`) to delete the recordings of calls past their
  window, 10 calls per request, and marks `recording_state = expired` for calls reported `deleted`, or `missing` when
  the row said a recording existed. Each answer is committed before the next request, and what one cron run has no time
  for is left to another one right after it, until nothing is due. The call's `recording_ask_after` says when it is
  asked about again: a day later when the agent still holds the recording, reports it `failed` or refuses the call id,
  and one hour later when the request fails for that call alone (a failed request expires nothing and is repeated with
  half its calls to find it). When 8 requests in a row fail, or no due call is left that is answered, the agent is taken
  to be down: no call is marked and the run is repeated an hour later. Every run plans the next one for the first call
  that waits, one planned run at a time, however often the cron runs meanwhile. A recording in `failed` is a local file
  that could not be removed or an object the bucket refuses to delete (`403` or `409`): its row stays `available` and
  Odoo logs it. Any other OCI Object Storage error fails closed with `502`. Neither cancels the pending upload or
  deletes the local copy. The agent skips calls its ESL stream observed within the last 12 hours
  (`LIVE_LEG_WINDOW_SECONDS`), and empties that live set on ESL reconnect so a lost hang-up event never pins retention
  indefinitely. Recorded calls stuck in a non-terminal state past both retention and the 24-hour grace window
  (`LOST_END_GRACE`) are also asked about via `POST /recordings/delete`, so OCI-stored recordings never leak after their
  local staging file is unlinked. Finished anonymised calls are asked for ahead of the retention backlog regardless of
  age and of an earlier attempt; an anonymised call whose hang-up event was lost is asked about 24 hours after its first
  event.
- **The sweep.** A local recording file whose call never reached Odoo is named by no request, so every run (daily,
  planned or after an anonymisation, also when no deletion request was answered) ends with a `POST /recordings/sweep`
  carrying the retention cutoff (`older_than`): the agent deletes up to 500 local `<call_id>.wav` files in that tenant's
  directory last written before it (deleting any OCI bucket object first when configured, and failing closed into
  `failed` on `ObjectStorageError` without unlinking the local copy), skipping calls its ESL stream observes AND files
  still queued or in-flight for OCI upload (`pending_uploads`), and answers `{"deleted": [...], "failed": [...]}`. A
  cutoff younger than one day is refused (`422`).
- **What anonymisation does not reach.** Anonymising a call in Odoo clears its remote number and linked partner there
  and triggers deletion of its audio (local and OCI). FreeSWITCH `mod_json_cdr` files retain call metadata until rotated
  or pruned on the cell host, and `pbx-agent`'s SQLite queue retains acknowledged event bodies for 24 hours after Odoo
  accepts them.
- **Workspace deletion purge.** On 30-day workspace deletion (`clean_telephony` in the control-plane shared worker, run as an effect of the network effect gate and configured
  there, in `/etc/liwan/effect-network.env`, via `LIWAN_TELEPHONY_AGENT_URL` and `LIWAN_TELEPHONY_ADMIN_TOKEN`), `pbx-agent` serves `DELETE /internal/tenants/{tenant_id}`
  on its private port (`8601`), authenticated with `X-Liwan-PBX-Admin-Token` against `PBX_ADMIN_TOKEN` (`LIWAN_TELEPHONY_ADMIN_TOKEN`,
  fail-closed when empty). It records a durable `purged_tenants` tombstone in SQLite, stops active recordings and kills Sofia
  gateways, purges the tenant's SQLite queue/sessions/local recordings, and deletes its `cell-db` rows and snapshot cache.

## Ports

Every published port binds `LIWAN_TELEPHONY_STATIC_ADDRESS` and nothing else:

| Host port | Protocol | Purpose | Published when |
| --- | --- | --- | --- |
| `RTP_START`–`RTP_END` | UDP | Cell shared RTP media range | Always |
| `LIWAN_TELEPHONY_SIP_PORT` (default `5060`) | UDP and TCP | Standard SIP trunks and mode-b gateways | `LIWAN_TELEPHONY_PUBLIC_SIP=true` |
| `LIWAN_TELEPHONY_TLS_PORT` (default `5061`) | TCP | SIP TLS (mounts `LIWAN_TELEPHONY_SIP_TLS_CERT_DIR` read-only at `/etc/freeswitch-tls`) | `LIWAN_TELEPHONY_SIP_TLS=true` (requires `LIWAN_TELEPHONY_PUBLIC_SIP=true`) |
| `LIWAN_TELEPHONY_TURN_PORT` → `3478` | UDP and TCP | TURN listener (standalone / `non_saas`) | `LIWAN_TELEPHONY_TURN_PUBLISHED=true` and `LIWAN_TELEPHONY_ADDRESS_DEDICATED=true` |
| `TURN_MIN_PORT`–`TURN_MAX_PORT` | UDP | TURN relay range | `LIWAN_TELEPHONY_TURN_PUBLISHED=true` and `LIWAN_TELEPHONY_ADDRESS_DEDICATED=true` |

Never published on the host: `5432` (`cell-db`), `5066` (WebRTC WS — reached via Caddy on `telephony_internal`),
`5080` (internal Sofia SIP), `8021` (FreeSWITCH ESL), and `8601` (`pbx-agent` HTTP/`mod_xml_curl`/health).

## Render and start

Copy `env.example` to a root-only file on the host (mode 0600, outside the checkout), fill it in, then:

```sh
python3 -B deploy/telephony/render.py --env /etc/liwan/telephony/cell-1.env --out /var/lib/liwan-telephony
docker compose --project-directory /var/lib/liwan-telephony --env-file /etc/liwan/telephony/cell-1.env up -d
```

The rendered root directory is mode `0700`, rendered subdirectories are `0755`, and files inside are `0644` so non-root
uid `10002` inside the container can traverse `./freeswitch:/etc/freeswitch:ro` while no other host user can traverse
into the rendered secrets (`event_socket.conf.xml`, `xml_curl.conf.xml`, `turnserver.conf`).

### Optional SIP TLS (`5061/tcp`)

SIP TLS is disabled by default (`LIWAN_TELEPHONY_SIP_TLS=false`), so `5061/tcp` is never published as a dead port and
`external.xml` renders `<param name="tls" value="false"/>`. To enable SIP TLS:

1. Keep `LIWAN_TELEPHONY_PUBLIC_SIP=true`.
2. Set `LIWAN_TELEPHONY_SIP_TLS=true` and `LIWAN_TELEPHONY_SIP_TLS_CERT_DIR` to an absolute host directory (no `..`
   segments) readable by uid `10002` containing the FreeSWITCH TLS certificate bundle (`agent.pem`, `cafile.pem`).
3. Re-render: `compose.yml` publishes `LIWAN_TELEPHONY_TLS_PORT` (default `5061/tcp`) and bind-mounts the certificate
   directory read-only at `/etc/freeswitch-tls`, while `external.xml` enables `tls=true` with
   `tls-version=tlsv1.2,tlsv1.3`.

### Optional OCI Object Storage (S3-compatible) call recordings

- **Multi-tenant SaaS cells (`LIWAN_TELEPHONY_TENANTS_FILE` set):** configure `recording_storage` per tenant inside
  `tenants.json`. Single-tenant `LIWAN_TELEPHONY_RECORDING_S3_*` env vars are refused by `render.py`.
- **Single-company cells (`LIWAN_TELEPHONY_TENANTS_FILE` empty):** leave all six `LIWAN_TELEPHONY_RECORDING_S3_*` vars
  empty for local-volume storage, or set `ENDPOINT`, `REGION`, `BUCKET`, `ACCESS_KEY`, and `SECRET_KEY` (plus optional
  `PREFIX`) together to forward OCI S3 credentials to `pbx-agent` as `PBX_RECORDING_S3_*`.

## Upgrading a cell with an existing `cell-db` volume

`postgres/01-schema.sql` initializes a fresh volume. On an existing **call-queue-era** volume, `pbx-agent` startup
first expands the queue strategy CHECK to accept `random` and `fewest_calls`, keeping all queue rows and settings.
This idempotent update uses the existing table owner; it does not add grants. Only the first upgrade takes a
table lock; subsequent starts inspect the constraint without altering it.

Startup then checks the hours columns and runs any missing additions in one repeatable transaction, serializing
concurrent first upgrades. A complete schema needs no table alteration on later starts. The additions are company
ownership of lines, extensions and queues, the DID business-hours opt-in (default `false`), the line's durable `gateway_reload_pending` flag (default `false`;
`PUT /lines/{id}` sets it when the trunk gateway changed and clears it after FreeSWITCH reloaded the gateway, so a
failed reload is retried on the next request; the line's `gateway_token` UUID, replaced by every write, lets the clear
apply only to the write that was reloaded; a reload still running 3 s after the request arrived leaves the flag set and
answers `gateway_reload_pending: true`), and `fs_business_hours`. It preserves existing lines, passwords, sessions,
routes, queues and recording policy; do not remove the volume for this upgrade. A schedule is local to
`(tenant_id, company_id)`; its positive revision prevents an older signed retry from replacing a newer policy.
`apps/pbx-agent/tests/test_hours_postgres.py` runs the upgrade three times on a throwaway PostgreSQL cluster and
compares the result with `postgres/01-schema.sql`.

A volume created **before call queues** still has `fs_inbound_routes.target_extension` and lacks queue tables;
that older unsupported layout is refused before either migration. The following reset applies only to that
pre-queue layout and removes its stored cell configuration. For cell `cell-1`:

```sh
python3 -B deploy/telephony/render.py --env /etc/liwan/telephony/cell-1.env --out /var/lib/liwan-telephony --force
docker compose --project-directory /var/lib/liwan-telephony --env-file /etc/liwan/telephony/cell-1.env down
docker volume rm cell-1-telephony-cell-db
docker compose --project-directory /var/lib/liwan-telephony --env-file /etc/liwan/telephony/cell-1.env up -d
```

The other volumes (recordings, agent state, logs) are kept. The new `cell-db` is empty. Save every line, every
extension and the recording settings again in Odoo before calls route: Odoo does not resend those by itself. Its hourly
job resends only the queue settings, the queues and the agent statuses (saving them again sends them at once).

## Shared edge route (`deploy/telephony/edge/render_edge.py`)

`telephony-registry.json` maps each tenant host to its cell's FreeSWITCH WebRTC listener and `pbx-agent`:

```json
{"companies": {"acme.example": {"freeswitch": "10.0.3.11:5066", "agent": "10.0.3.11:8601"}}}
```

```sh
python3 -B deploy/telephony/edge/render_edge.py --snapshot <telephony-registry.json> --out <telephony.caddy>
```

The snippet forwards only `/ws` (to `freeswitch`, setting `X-Forwarded-For` to `{client_ip}`) and
`GET /pbx/recordings/<token>` (to `agent`), answers `403` to any private routing header (`X-Liwan-*`, `X-Odoo-*`,
`X-Openerp-*`), strips client forwarding headers, and lets `deploy/stack/Caddyfile` answer `404` on every other path.

## Repository checks

```sh
python3 -B -m unittest discover -s deploy/telephony/tests -p 'test_*.py' -v
python3 -B -m unittest discover -s deploy/telephony/edge -p 'test_*.py' -v
PYTHONPATH=deploy python3 -B -m unittest deploy/test_container_hardening.py -v
ruff check deploy/telephony
```

## Files

| Path | What |
| --- | --- |
| `compose.yml` | Five hardened services (`volumes-init`, `cell-db`, `freeswitch`, `coturn`, `pbx-agent`), cell networks and volumes |
| `compose.local.yml` | Loopback-only local development override |
| `render.py` | Renders all templates from one env file, validates ranges/modes/secrets, refuses `LIWAN_TELEPHONY_KEY` |
| `env.example` | Tracked cell env template with safe placeholders (no secrets) |
| `freeswitch/freeswitch.xml.template` | Minimal root XML pulling `vars.xml`, `autoload_configs/*.xml`, and `sip_profiles/*.xml` |
| `freeswitch/vars.xml.template` | Cell network/port/RTP variables and codec prefs (`OPUS,PCMU,PCMA`) |
| `freeswitch/autoload_configs/*.xml.template` | Minimal module list (`mod_hash`, `mod_json_cdr`, `mod_callcenter`, ...), `local_stream.conf` hold music, `acl.conf` (`liwan_esl` + `liwan_ip_trunks`), `mod_xml_curl`, internal-only ESL (`8021`), `json_cdr.conf`, and `switch.conf` RTP/session limits |
| `freeswitch/sip_profiles/{internal,external}.xml.template` | Multi-tenant WebRTC (`:5066`, no `force-register-domain`) and standard SIP (`5060`/`5061`, `auth-calls=true`, `apply-inbound-acl=liwan_ip_trunks`) profiles |
| `sounds/` | Operator-provided prompts and queue hold music, mounted read-only into FreeSWITCH |
| `postgres/01-schema.sql` | Multi-tenant `cell-db` schema (`cell_tenants`, `fs_extensions`, `fs_extension_sessions`, `fs_lines`, `fs_inbound_routes`, `fs_recording_config`, `fs_queues`, `fs_queue_members`, `fs_queue_config`, `fs_agent_status`, `fs_business_hours`) |
| `coturn/turnserver.conf.template` | Optional standalone TURN REST config restricted to `STATIC_ADDRESS` |
| `edge/render_edge.py`, `edge/test_edge.py` | Shared Caddy edge snippet renderer (`freeswitch` + `agent`) and Caddy/header tests |
| `test-page/index.html` | JsSIP local test tool (pinned CDN version with SRI) |
| `tests/test_render.py` | Unit tests for FreeSWITCH cell rendering, toggles, refusals, hardening, and multi-tenant vs single-company modes |
