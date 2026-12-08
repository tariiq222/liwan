# pbx-agent

The Multi-Tenant FreeSWITCH Cell Agent of LiwanOS (design: `docs/superpowers/specs/2026-10-28-liwan-telephony-design.md`,
D2 2026-12-08 amendment). One instance runs inside each FreeSWITCH cell — either a multi-tenant SaaS cell
(`PBX_TENANTS_FILE`) or a dedicated single-company cell (`PBX_DATABASE` + env vars for enterprise/government/`non_saas`)
using the exact same code path.

It is the only party that talks to FreeSWITCH over ESL (`mod_event_socket`), serves FreeSWITCH `mod_xml_curl`
(`directory`, `dialplan`, `configuration/sofia.conf`), writes `cell-db`, manages per-tenant recordings under
`<recordings_dir>/<tenant_id>/`, and delivers call events to each tenant's Odoo database.

It holds no Odoo code, imports nothing from Odoo, never opens an Odoo database, and never holds the root
`LIWAN_TELEPHONY_KEY` — only the derived `(events_key, reverse_key)` pairs of the tenants assigned to this cell.

## Endpoints

| Route | Method | Surface | Purpose |
|---|---|---|---|
| `/health` | GET | private | ESL reachability and stream state, `cell-db` reachability, tenant count, recordings free space, queue depth, delivery freshness and worker liveness |
| `/pbx/recordings/<token>` | GET | public (edge) | Resolves tenant by `Host`, verifies `(tenant, call, host, exp)` token against that tenant's `reverse_key`, streams `audio/wav` from `<recordings_dir>/<tenant_id>/<linkedid>.wav` |
| `/fs/xml-curl` | POST | cell-internal | Authenticated (`X-Liwan-FS-Secret` or HTTP Basic) FreeSWITCH `mod_xml_curl` endpoint for `directory`, `dialplan` and `configuration` (`sofia.conf`) |
| `/registration` | POST | private (Odoo) | Mints a short-lived WebRTC SIP password with overlap rotation and TURN REST credentials for the authenticated tenant |
| `/registration/{extension}` | DELETE | private (Odoo) | Revokes all active sessions for `(tenant, extension)` |
| `/extensions/{extension}` | PUT | private (Odoo) | Activates or disables an extension in `cell-db` for the authenticated tenant |
| `/extensions/{extension}` | DELETE | private (Odoo) | Disables an extension and revokes its sessions for the authenticated tenant |
| `/recordings/link` | POST | private (Odoo) | Mints a short-lived signed recording URL binding `(tenant, call, host, exp)` |
| `/recording/config` | PUT | private (Odoo) | Writes the tenant's recording policy (`always`/`off` + `announce`) atomically to `cell-db` |
| `/recordings/stop` | POST | private (Odoo) | Stops recording on live FreeSWITCH channels of THAT tenant's domain only and removes partial files |
| `/recordings/delete` | POST | private (Odoo) | Deletes recordings under THAT tenant's directory, skipping live calls observed in the last 12 hours |
| `/lines/info` | GET | private (Odoo) | Returns the tenant's `sip_host`, `sip_port`, and `static_address` |
| `/lines/{line_id}` | PUT | private (Odoo) | Upserts the tenant's line, inbound DID routes, and default outbound flag in `cell-db` and rescans external gateways |
| `/lines/{line_id}` | DELETE | private (Odoo) | Removes the tenant's line and routes from `cell-db` and kills its Sofia gateway |
| `/lines/{line_id}/test` | POST | private (Odoo) | Checks FreeSWITCH ESL reachability and live Sofia gateway / mode-b registration state |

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
