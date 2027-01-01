# Shared isolation boundary — implementation foundation, not release approval

Host allocation follows the [2026-12-29 target](../../docs/operations/environment-bringup.md#liwan-topology): customer
workloads/executor on production x86, company and primary CP on separately protected ARM services, isolated staging
control/test/acceptance services on demand. The full public demo is separately planned beside the website at OVH in
isolated services under the topology's cost, privacy/transfer, resource, purge and logging gates. The guard's network isolation remains required. Existing local runtime paths and registry
publication/effect commands below are co-located implementation details; they do not implement a cross-host CP/executor
transport. Keep vendor payload out of customer images and do not expose CP DB or Docker credentials to bridge the split. Standalone
demo packaging/admission selection is not implemented here: one destination admits new visitors; original sessions drain
in place. See the [Saudi CRM rules](../../docs/operations/environment-bringup.md#demo-sales-delivery) for registration and explicit quote requests.
Never clone/migrate demo DBs or fall back into customers. Paid
conversion creates a clean new Saudi workspace with no demo content.

> Historical checkpoint: the commands, results, branch and unmerged status below
> describe the execution stage recorded here. Shared packages 1–7 were subsequently
> integrated into `main` through `7ffee66e` and `3fd76c38`. For the consolidated
> implementation status and remaining release gates, see [current hosting status](../../docs/project-closure/saas-hosting-direction-status.md).
> This annotation does not rerun tests or broaden the original evidence.

`guard.mjs` is a Node 24+ private HTTP/WS proxy; `start.mjs` is its opt-in entrypoint.
It imports the existing TypeScript resolver and registry utilities using Node native
TS stripping. The image must retain `apps/web/server/utils/{tenantRegistry,tenantHostResolver}.ts`
at their repository-relative paths. No runtime NPM dependency is needed by guard.
`Dockerfile` now implements this layout on `node:24.21.0-alpine`, runs as `node`,
and verifies the import graph during image build. Image build itself is NOT RUN.

## Required topology / configuration (t5 integration owner)

Public TLS edge → guard:8080 → web:3000 OR Odoo:8069 / Odoo WS:8072.
Nuxt BFF and SSR → guard:8080, NEVER directly to Odoo. Only edge publishes a port.
Guard and Odoo/web listener networks must be unreachable from customers. An internal
header secret is defense in depth, NOT a replacement for this network boundary.
`Caddyfile` uses the pinned rate-limit module in
`deploy/proxy/Dockerfile` (not the unmodified official Caddy image). Limits are per
client address (an IPv6 client counts by its `/64`): the edge socket peer unless `LIWAN_TRUSTED_PROXIES` names an outer edge. Auth is 20/min, `/api/v1`
without the session cookie 300/min, `/api/v1` with it 750 per 15 seconds, public site 30/min, Odoo/web 600/min and
`/websocket` 120/min in a zone of its own. The other zones and their paths are listed in
[edge-rate-limit.md](../security/edge-rate-limit.md). Immutable static assets (`/_nuxt/*`, `/_i18n/*`,
`/fonts/*`, `/favicon.ico`, `/robots.txt`) are exempt from the `liwan_web` zone so client
asset requests do not exhaust the interactive web budget or cause 429 white-screens for
tenants behind a shared client IP. `deploy/test_edge_rate_limit.py` runs the real module in
a container; rate-limit behavior under load is not measured by it.

F5 rate budget (per client IP/min). Odoo's own `/web/assets/*` and `/web/static/*` are
not served through this edge (guard admits no such route), so nothing is exempted for
them; `/web/image/*` is ACL-checked and stays limited, and `/web/content/*` is not served at all
(attachments download through the owning `/api/v1/.../attachments/<id>/download` routes).
`/web/session/get_session_info` (browser websocket version probe, `useBus.ts`) was
matched by the `/web/session/*` auth zone, i.e. it shared the 20/min login bucket; it
now counts in `liwan_odoo`. Other `/web/session/*`, `/web/login`, `/api/auth/*` stay in
`liwan_auth` at 20. Image bytes get `liwan_odoo_image` (1200) instead of competing with
RPC/report traffic in `liwan_odoo` (600). Target: 30 users behind one NAT x 2 page
loads/min = 60 loads/min. Per load: 1 probe + ~2 logo/favicon + ~10 avatars (assumed,
unmeasured) -> odoo 60 (<600), image 60x12=720 (<1200). Auth unchanged.
Reject inbound `X-Liwan-Proxy-Token` and `X-Liwan-Tenant-Revision` at edge;
do not merely forward it. Strip forwarding headers, do not trust client proxy IPs.
Guard itself rejects DB/session/forwarding selection headers. The edge writes the visitor
address, `X-Liwan-Client-Ip`, on every request and refuses a client's copy. The guard refuses
(403) any value that is not one plain IP address and any `X_Liwan_*` spelling, and passes the
address to Nuxt on every tenant route. Odoo gets it on two calls of the trusted hop alone:
`/api/v1/integration/*` and the exact `POST /web/session/authenticate`. The common
host keeps it on its lookup, contact, demo and payment-return calls and drops it elsewhere. A
request without it is served, except on those calls and on the integration namespace. TLS is terminated at
edge; private HTTP hops are assumed protected. Cookies always Secure in shared.

Odoo MUST have `proxy_mode=False`, `dbfilter=^%h$`, `list_db=False`. Guard sets Odoo
Host to the registry's validated database identifier, not user input, and does not
send X-Odoo-Database. Thus monodb discovery is restricted to that exact name, never
the sole unrelated DB. No stock Odoo source changes. One documented R9 exception, the server-wide module `liwan_shared_dbselect` (`server_wide_modules = base,web,liwan_shared_dbselect`, required by the config validator). It binds two database lists: HTTP lists only databases with an explicit `CONNECT` entry in `datacl` that the runtime role does not own; cron lists those minus any whose `ir_module_module` is behind the running code (a read-only schema gate, so one stale database cannot kill the cron worker for all tenants). See `docs/agents/odoo-rules.md` "Shared database list (R9 exception)". Stock filestore
layout is `data_dir/filestore/<database>`: runtime registry rejects database != filestore.
Odoo sessions are unwrapped only on the Odoo hop after tenant binding verification.

Environment:
- all shared processes: `LIWAN_TENANCY_MODE=shared` (unset/dedicated keeps Nuxt legacy behavior)
- guard + Nuxt: `LIWAN_TENANT_REGISTRY_PATH`, read-only mount of atomically published registry;
  `LIWAN_SHARED_PROXY_TOKEN`, random >=32-byte secret, no logs. Only guard and Nuxt hold it; see
  "Shared secrets and their reach".
- guard: `LIWAN_SESSION_KEYS` JSON map key-id → >=32-byte random secret;
  `LIWAN_SESSION_ACTIVE_KID`, `LIWAN_GUARD_PORT` (default 8080),
  `LIWAN_GUARD_ODOO_URL`, `LIWAN_GUARD_WEB_URL`, `LIWAN_GUARD_WS_URL` (Odoo's evented port; the guard refuses to start
  without it, because a socket or an export download must never fall back to an HTTP worker)
- guard + Nuxt, optional: `LIWAN_RESTORE_REGISTRY_PATH`; guard only: `LIWAN_GUARD_RESTORE_ODOO_URL`
  and `LIWAN_GUARD_RESTORE_WS_URL` (both required with the path). See "Restore hosts".
- guard + Nuxt + ai service, optional: `LIWAN_DEMO_REGISTRY_PATH`; guard only, optional: `LIWAN_DEMO_EXPIRED_URL`. See "Demo hosts".
- Nuxt: `NUXT_ODOO_URL=http://guard:8080`, public WS URL empty (same-origin).
  Remove Odoo routeRules and dev WS bypass in shared only. Do not expose keyring to Nuxt.
- control-api + control-worker (invitation acceptance): control-api has no Docker access; it hands
  the new admin password to control-worker over an internal HTTPS channel, in memory only.
  Both: `INTERNAL_EFFECT_KEY`, random >=32-byte secret distinct from `CONTROL_SERVICE_KEY` and the
  customer commercial key (unset = channel off, every acceptance returns 503).
  control-api: `INTERNAL_EFFECT_URL` (https) and `INTERNAL_EFFECT_CA` (absolute path).
  control-worker: `INTERNAL_EFFECT_HOST`, `INTERNAL_EFFECT_PORT` (default 4188),
  `INTERNAL_EFFECT_TLS_KEY`, `INTERNAL_EFFECT_TLS_CERT` (absolute paths); the certificate SAN must
  match the URL host. Put the channel on an internal-only network that only these two join.

## Shared secrets and their reach

Each secret below is one value for the whole shared stack. Generate every one with at least 32 random
bytes (`openssl rand -hex 32`), keep them distinct, and never reuse one for another purpose.

| Secret | Held by | What a holder can do |
| --- | --- | --- |
| `LIWAN_SHARED_PROXY_TOKEN` | guard, web | The guard treats its holder as internal: identity headers and `/api/v1` pass straight to Odoo for any tenant in the registry. |
| `LIWAN_TIKTOK_RELAY_TOKEN` | odoo, tiktok-relay (`tiktok` profile only) | Register or remove a TikTok account binding for a tenant on the relay. It opens nothing on the guard. Leave it empty when the stack runs no TikTok app; a relay with an app secret refuses to start without it. |
| `LIWAN_AUTHENTICA_API_KEY` | odoo | Send sign-in SMS through the operator's Authentica account, billed to it. See "Sign-in SMS (Authentica)". |
| `AI_SERVICE_TOKEN` | web, ai | Call ai-service for any tenant: the tenant and user travel as plain `x-liwan-tenant` / `x-liwan-user` headers. |
| `LIWAN_AI_USAGE_KEY` | web, odoo | The root of the AI usage recorder bearer: each side derives the per-database bearer from it, and the holder can add usage rows in every tenant of the stack (within the route's bounds), nothing else. 64 hex characters, generated by `deploy/ai/ensure_secrets.sh`. Without a well-formed value in both services the assistant answers "unavailable" (503 `ai_unavailable`). Rotate on purpose: replace it and restart `odoo` and `web` together. |
| `CUSTOMER_COMMERCIAL_SERVICE_KEY` | web, control-api | Sign a commercial principal (tenant and capabilities) that the control plane accepts. |
| `AI_DB_PASSWORD` (role `liwan_ai`) | ai | Connect to its own `liwan_ai` database and to each tenant database that `ai/tenant_schema.sql` opened to it; `PUBLIC` keeps no `CONNECT`. |
| `DB_ADMIN_PASSWORD` (role `postgres`) | db, restore-db, release and lifecycle tooling | Superuser of the PostgreSQL cluster: create, drop and restore databases, change grants, read every schema including `liwan_ai`, run OS commands through PostgreSQL. It never executes tenant-controlled code: it works in database `postgres`, runs only two fixed scripts inside a tenant database (the bootstrap and `ai/tenant_schema.sql`, `search_path` pinned to `pg_catalog`), and everything that touches tenant tables logs in as the owning role (`odoo`, `liwan_ai`); the one other admin session there is `pg_dump` (PostgreSQL 16.4 or later). Never in the `odoo` or `pgbouncer` environment. Odoo connects as the plain role `odoo` (`DB_PASSWORD`), which owns its tables but no database and cannot create roles or databases. |

## Sign-in SMS (Authentica)

Two-step sign-in sends its code by SMS or email. SMS goes through Authentica when Odoo has both operator
variables below; without them the sign-in screen offers email only and nothing fails.

| Variable | Meaning |
| --- | --- |
| `LIWAN_AUTHENTICA_API_KEY` | The Authentica account key (sent as `X-Authorization`). One account serves every tenant on shared hosting; a customer-hosted deployment sets its own. |
| `LIWAN_AUTHENTICA_TEMPLATE_ID` | The numeric id of the approved SMS template. |

Both go in `deploy/.env` (Compose passes them to `odoo` only) or, on shared hosting, in the Compose environment
of the `odoo` service. They are read from the Odoo process environment, never from a tenant database row, and are
neither returned by an API nor logged. The optional database parameter `liwan.login.sms.provider` overrides the
choice (`authentica`, or `simulator` for development only; the simulator is refused outside a test run). Empty
means Authentica whenever both variables are set.

Template: Odoo generates and verifies the 6-digit code itself and passes it in the `otp` field of
`send-otp`, so the approved template must accept a caller-supplied OTP and
the Authentica application must allow SMS delivery. The call has a 3 s connect and 5 s read timeout and is made
once. A failed SMS leaves email available within the existing per-user limits. Both providers share one local
code, expiry, verification attempt count and issuance budget. Failed requests count toward the limits.

### Optional Saudi SMS backup

Set all three variables on serving Odoo only. Leave all three empty to disable the backup.
Use separate credentials per environment and keep production credentials out of development and restores.

| Variable | Value |
| --- | --- |
| `LIWAN_TWILIO_VERIFY_SERVICE_SID` | Verify service SID beginning with `VA`. Enable Custom Verification Code, six digits, SMS to Saudi Arabia and Fraud Guard. |
| `LIWAN_TWILIO_VERIFY_API_KEY_SID` | Dedicated restricted API key SID beginning with `SK`, with permission to create Verify verifications. |
| `LIWAN_TWILIO_VERIFY_API_KEY_SECRET` | Secret for that key. Never use the Main key or the tenant's WhatsApp credentials. |

A connection outage, timeout, HTTP 408 or 5xx from Authentica permits one Twilio Verify SMS attempt to a Saudi
mobile. So does an empty Authentica balance: after any other refusal except HTTP 422 and 429, Odoo reads the balance
once and uses the backup only when the answer confirms zero or less. The same code can arrive twice if the primary
accepted it before timing out, or accepted it with an unreadable answer and spent the last credit on it, because the
balance then reads zero. A confirmed balance is a finite JSON number or canonical ASCII integer/decimal text
(optional minus, no leading zeros, exponent, whitespace or separators), with literal `success: true` and HTTP 200.
The balance response must have unique object keys and finite numbers, decoded exactly without float rounding.
A successful primary send, HTTP 422 (invalid recipient or input), HTTP 429 (rate
limit), a refusal with a positive or unreadable balance, a certificate error or a missing primary configuration does
not trigger a second provider. API acceptance cannot establish handset delivery. No callback triggers a second SMS
after acceptance.
An operator overriding `ODOO_EGRESS_HOSTS` must include `verify.twilio.com`. After deployment, verify on a
consenting Saudi test handset using a test environment and controlled primary failure. Check that one code works
only once and that email remains available after a double failure within the limits. To roll back, clear all three variables and
recreate serving Odoo with the authorized release workflow.

Odoo needs an outbound HTTPS route to `api.authentica.sa:443`. The shared Compose overlay attaches `odoo` to
internal-only networks, so this route must be provided by the operator (for example an egress proxy set as
`HTTPS_PROXY` in the `odoo` environment) before the variables take effect.

Odoo and `restore-odoo` never receive `LIWAN_SHARED_PROXY_TOKEN`, and `restore-odoo` receives no relay token
either. The last three rows still reach every tenant: narrowing them needs a per-tenant signature from Nuxt that
ai-service and the control plane verify, or a role per tenant database, which are code changes outside the
deployment templates (AUDIT-042, open).

## Health and startup packaging (t8)

`start.mjs` rejects invalid mode/port/token/registry before listening. The guard
Dockerfile healthcheck is `node deploy/shared/healthcheck.mjs`: local TCP connect to
127.0.0.1:$LIWAN_GUARD_PORT, 2-second timeout, no output or database selection.
This is **liveness only**, not registry freshness/upstream/readiness proof. No public
health route was added or exempted from tenant checks. In the shared overlay Nuxt's
probe fetches the public static `/favicon.ico` on loopback port 3000 (served before the
tenant boundary, no proxy token, no upstream), never untrusted `/login`; Odoo's fetches
`/web/health?db_server_status=1`, which answers without a tenant database and fails when no
HTTP worker answers or PostgreSQL is unreachable; the TikTok relay answers its internal
`/healthz`. There must be no web→guard health dependency cycle. Real routed tenant probes
remain a separate acceptance gate.

The shared Odoo config is rendered by the release command from `deploy/stack/odoo.conf.template` (`release.py prepare`
fills it from the shared env file and the sizing plan into `<LIWAN_SHARED_ODOO_CONFIG>.next`, validates it with
`validate_odoo_config.py`, and `activate` renames it into place keeping owner and mode). A live file that was not
rendered by the command is adopted only when it says what the render says; otherwise `prepare` refuses with
`odoo_config_drift`, naming the differing keys (secrets by presence only, never values). `odoo.restore.conf` is an
INCOMPLETE reference for the restore profile: the restore role mounts a complete operator config
(`LIWAN_RESTORE_ODOO_CONFIG`) containing `db_host`, `db_user` and `db_password`, never the repository reference.
`deploy/odoo/entrypoint.sh` invokes `odoo_secure.py` with `/etc/odoo/odoo.conf`; neither consumes HOST/USER/PASSWORD nor
injects DB credentials. No secret is passed in argv, buildargs or logs. The file is bound read-only at
`/etc/odoo/odoo.conf` with mode 0400 or 0440, owner root or runtime UID 10001, with read access for Odoo (for 0440,
operator assigns the runtime-readable group). Parent directory must be controlled by the operator; no untrusted
writer. Validation is pre-start, not a concurrent config mutation defense.

Shared startup integration contract for t5: mount `launch_odoo.py` and
`validate_odoo_config.py` read-only in `/opt/liwan/shared/`, set entrypoint to
`["/opt/venv/bin/python","/opt/liwan/shared/launch_odoo.py"]`, command to `[]`, and
`LIWAN_TENANCY_MODE=shared`. This wrapper accepts no CLI overrides, validates the
fixed config path, then execs `/usr/local/bin/liwan-odoo` unchanged. It does not
replace the secure PDF launcher. Dedicated continues using its original entrypoint.
The validator requires exact `dbfilter=^%h$`, `list_db=False`, `proxy_mode=False`,
`server_wide_modules=base,web,liwan_shared_dbselect`, `workers=2`, `data_dir=/var/lib/odoo`, forbids any `db_name`, and fails missing or
placeholder credentials. Parser errors and failures emit only
`shared_config_rejected`, never values or config contents. It is not a credential
strength/validity check and does not connect to DB.

Offline check: `python3 deploy/shared/validate_odoo_config.py /operator/config/path`
(the argument is a path, not a password). Actual wrapper hookup belongs to t5;
this validator alone is **not proof of startup enforcement**. Unit tests mock exec;
Docker/Odoo startup, mount UID mapping, network and database connectivity are NOT RUN.
The non-root guard user needs read access to its registry bind mount; mount the
registry **directory** read-only when publisher uses atomic file replacement so
readers observe new inodes rather than an old individually mounted file.

`node --test deploy/shared/package.test.mjs` checks static image/import/config/health
contracts without Docker, DBs or listeners. It is not a Docker build or Caddy parser.
Docker image build, Docker Compose runtime, live HTTP health and Caddy validation:
**NOT RUN**. Dedicated files were not changed by t8; shared remains opt-in.

## Registry authority and revisions

`{schemaVersion:1,snapshotRevision:nonNegativeInteger,targets:[{host,tenantId,database,
filestore,enabled,registryRevision}]}`. Host must be canonical lowercase ASCII.
`{schemaVersion:1,snapshotRevision:0,targets:[]}` is the only valid empty registry: the
deny-all bootstrap snapshot. Guard refuses every host until the first onboarding
publication replaces it with revision 1. A fresh deployment seeds that file before
starting guard; no tenant needs to exist first. Any populated snapshot has revision >= 1.
Global snapshot revision is CAS publication control; registryRevision is per tenant.
The resolver preserves existing global host/id/database/filestore uniqueness checks.
`mutateRegistry` requires explicit trusted management authority + actor, CAS revision,
monotonic tenant revision, immutable database/filestore and returns audit metadata.
This primitive is NOT an authenticated CRUD API or durable publisher. Only the
control-plane writer may atomically persist snapshot + audit (t5); readers cannot write.
No deletion operation is provided: disabled rows are retained as tombstones, keeping
identities/resources reserved. The control-plane must never replace a snapshot from
untrusted input or drop tombstones. Host/enabled changes bump per-tenant revision.

Readers do not cache: disable affects next request and next WS handshake after
publication. Already running HTTP requests may finish; an export download is checked every 30 seconds (see
"Export download"). WS connections forcibly close
within 30 seconds of handshake, bounding reauthorization delay; this is not immediate
revocation. Revise through registry writer; writing a static file manually bypasses
CAS/audit and is not an authorized mutation protocol.

### A stuck publication barrier: 503, not 403

The control plane writes `<registry>.pending` before it commits a snapshot and removes it after the new
file is durable. If that publisher dies, the barrier stays. Readers must keep failing closed — serving the
old file could re-enable a tenant that was just disabled — but "the registry is not published" is an
**unavailable service**, not a refusal of this tenant. Both readings come from
`registryUnavailable()` in `apps/web/server/utils/tenantRegistry.ts`, so every reader agrees:

- the guard answers **503** with `content-type: application/json` and
  `{"code":"tenant_registry_unavailable","message":"…"}`, for every host, and writes **no**
  `tenant_boundary_rejected` audit line;
- genuine boundary refusals (unknown host, forged header, disabled target, stale revision, a broken restore
  registry) still answer **403** `tenant_boundary_rejected` and are audited;
- a tenant in maintenance, or whose release route is unavailable or stale, answers the same 403
  `tenant_boundary_rejected` as an unknown host (same status, body and headers; AC-01, owner decision
  2026-12-09), so the cases cannot be told apart from outside. The dedicated guard answers 403
  `dedicated_boundary_rejected` likewise. Only the privileged release status endpoint still reports
  `release_status_unavailable` (503) to proxy-token callers;
- the AI write permit (`withReleaseLease` in `apps/web/server/utils/releaseRouting.ts`, called from
  `apps/web/server/utils/ai/upstream.ts`) still answers 503 when maintenance begins after the guard already
  admitted the request. This is intentional: only an admitted live tenant can reach it, so it reveals no tenant;
  a release-route failure other than maintenance is logged by the guard as `release_route_unavailable`;
- the Nuxt hop answers 503 for the registry condition (`tenantRequest`) and 403 for the rest, a release
  refusal (`installReleaseContext`) included;
- `start.mjs` refuses to start while a barrier is present (fail-closed) and prints one line naming the
  barrier file and the recovery command instead of an uncaught stack trace.

Recovery while the control plane is down. The barrier records `{"snapshotRevision":N}`, the snapshot revision
its publication was going to make durable. `registry-recover.mjs` needs no database, network or control plane. It
validates the published registry, requires the barrier to be a regular file that records N, and clears the barrier
**only when the registry file's `snapshotRevision` is at least N**. The control plane replaces the file strictly
after it commits, so a file at N or later is the committed authority and only the final unlink was lost.

A file **below** N cannot be trusted. If the publisher died after committing a tenant disable but before replacing
the file, the file still lists that tenant as enabled, and clearing the barrier would serve it again. The tool cannot
tell that case from a publication that never committed, because it does not read the database, so it refuses
(`registry_behind_barrier`, exit 1) and keeps the barrier. It also refuses a barrier that does not record a
revision (`barrier_unverifiable`): empty, torn or from another tool. Readers stay closed (503) in both cases.

Without `--confirm` it only reports (dry run) and applies the same refusals. With `--confirm` it removes **only**
`<registry>.pending` and `<registry>.publisher-lock`; it never writes, truncates or renames the registry JSON. The
barrier is removed last, so an interrupted recovery leaves readers closed.

`--release-lock` is the one mode that works when the tool refuses: it removes **only** `<registry>.publisher-lock`
(dry run by default, `--confirm` to act), never `.pending` and never the registry JSON, so readers stay closed
until the control plane republishes. Use it only after every publisher is stopped; the recorded pid is shown as
evidence for the operator, not used to decide, because a pid cannot be proven dead across containers or reused
pids. The control plane deliberately does not take over a lock itself for the same reason.

```sh
# 1. stop every registry publisher (control-plane control-worker / any admin CLI) first:
#    a paused publisher may still resume, and the lock is never reclaimed by TTL or PID.
# 2. run from a repository checkout on the host that owns the writable state directory
#    (the guard container mounts the registry read-only, so the tool does not run there):
node deploy/shared/registry-recover.mjs --registry <stateDir>/registry.json
node deploy/shared/registry-recover.mjs --registry <stateDir>/registry.json --confirm
# 3. restart the guard (or let Compose restart it).
#
# If step 2 exits 1 with registry_behind_barrier or barrier_unverifiable, do NOT delete the barrier by hand.
# The control plane must republish from the database. A publisher that died hard (SIGKILL, OOM, host loss)
# also left <stateDir>/registry.json.publisher-lock, and the control plane never reclaims it by TTL or pid:
# without step 2a, POST /v1/registry/recover fails with registry_lock_unavailable.
# 2a. only if that lock exists, and every publisher is confirmed stopped (it prints the recorded pid):
node deploy/shared/registry-recover.mjs --registry <stateDir>/registry.json --release-lock
node deploy/shared/registry-recover.mjs --registry <stateDir>/registry.json --release-lock --confirm
# 2b. start the control plane and call POST /v1/registry/recover (vendor.tenants.manage, step-up). It rebuilds
#     the snapshot from the database, replaces the file and clears the barrier, so the file, the audit row and
#     the durable authority agree. The guard keeps answering 503 until then; restart it afterwards (step 3).
```

Recovery on an empty or rebuilt host. After the control-plane database is restored on a new host, `init-host.sh` has
written a deny-all registry file at revision 0 and no barrier exists. `POST /v1/registry/recover` then starts its own
barrier (`{"snapshotRevision":N}`, N the database revision), writes the database snapshot over the file and clears the
barrier. The file is also republished when it is missing. If that call threw after starting the barrier, calling it
again finishes the barrier it left. If the control plane was killed instead (SIGKILL, OOM, host loss), the publisher
lock is still there and the next call answers `registry_lock_unavailable` until the lock is released offline: run
step 2a above (`--release-lock`, every publisher stopped), then call the route again. With no barrier the route refuses,
and leaves the file and the registry tables untouched, in these cases:

- the file's `snapshotRevision` equals the database revision: `registry_recovery_not_needed` (the registry is current);
- the file's `snapshotRevision` is above the database revision: `registry_ahead_of_database` (the file carries
  authority the database lacks, so an operator must find out why before anything is overwritten);
- the file is not a valid snapshot (`registry_file_unreadable`): not a regular file (a symlink or FIFO is never
  followed), not JSON, not `schemaVersion` 1 with a `snapshotRevision` and a `targets` array of valid targets, or
  revision 0 carrying a target.

A database at revision 0 with no file also answers `registry_recovery_not_needed`: no file already means no tenant is
routed. Every authorized call that gets as far as the database snapshot, refused or not, writes the `registry.recovery_requested`
audit event. An initial onboarding refusal rolls back before that event; a refusal during the host command's final
authority revalidation keeps the already committed event and the fail-closed publication barrier.

Host command for a rebuilt host. Before any vendor can sign in there is no one to call the route, so the host operator
runs the same recovery from the control-plane compose project (`<compose files>` are the production control-plane files):

```sh
docker compose <compose files> --profile admin run --rm --pull never -T control-admin registry-recover "<reason>"
```

It takes exactly one argument, the reason (3 to 1000 characters after trimming, as on the route), calls the same
`recoverRegistry` as the route and needs no vendor session or step-up: it has the trust of `bootstrap-owner`, since root
on the host can already write `registry.json`. Success prints `registry_recovered snapshotRevision=N` and exits 0. A
refusal prints its code (or, for a bad reason or argument count, a message) on stderr, exits 1 and leaves the registry
file untouched. The codes are:

- `registry_recovery_not_needed`, `registry_ahead_of_database`, `registry_file_unreadable`: as for the route, refused
  after the audit event is written;
- `registry_unavailable`: `LIWAN_TENANT_REGISTRY_PATH` is not set for the service;
- `registry_lock_unavailable`: a publisher lock is held or was left by a hard kill (step 2a above);
- `shared_onboarding_readiness_required`, `shared_onboarding_forbidden`, `tenant_operations_unavailable`: an enabled
  binding belongs to an onboarding that is not ready to publish (see below).

The `registry.recovery_requested` audit event is written, with the actor `operator` instead of a vendor account and the
trimmed reason, only when the call reaches the database snapshot: the first three codes above leave it, and so does
success. A bad reason or argument count, `registry_unavailable`, `registry_lock_unavailable` and an initial onboarding
refusal stop earlier and leave no committed audit row. If the host command's final authority revalidation refuses after
the snapshot transaction committed, `registry.recovery_requested` remains and the publication barrier is retained;
the registry is not made visible. The `--release-lock` step above still comes first after a hard kill.

The command skips only its own vendor-capability check; the onboarding owner's current authority and the tenant must
still hold. For a commercial-fulfillment owner, only this host command can recognize an ordinary commercial activation
interrupted after route enable: `CONTROL_INSTALLATION_ID` must match the exact persisted service issuer and UID, and the
onboarding, verified provision job, journal, receipt, enabled binding and tenant must agree. It locks and rechecks the
existing commercial enrollment authority, including the customer/subscription tenant links, again in the final publication
transaction. It neither changes the onboarding to `active` nor needs an early shared worker or worker permit.
A missing, revoked, unpaid, stale, cross-installation or mismatched proof still answers `shared_onboarding_forbidden`.
Deletion, maintenance, disabled operations and quarantine still block publication. An onboarding in any other stage but
`activating` or `active` (for example `needs_intervention`) answers `shared_onboarding_readiness_required` instead and needs
its existing operator resolution. The HTTP route cannot opt into this host-only recognition. Source-founded activation
keeps its separate confirmation and quarantine gates; this command creates no founding proof. Resolve a refusal through
its owning workflow before retrying; do not start the worker before the release permits it.

`node --test deploy/shared/registry-recover.test.mjs` covers this offline: recovery leaves the registry bytes
unchanged, refuses an invalid registry, refuses a registry behind the barrier or a barrier with no revision (and
keeps both marker files), clears one whose registry carries the revision, and releases a stale publisher lock
without touching the barrier or the registry. The control-plane tests (`registry-store.test.ts`,
`registry-publisher.test.ts`) cover what the publisher writes into the barrier and show the control-plane
recovery acquiring the released lock and republishing. A live
recovery is an operator action, not a test result; nothing here proves a real publisher crash or a production
control-plane outage.

## Restore hosts

A verified restore is published by the control plane (`publishOdooRestore`) as a route in a **separate** registry file,
`<stateDir>/restore-registry/registry.json`, with the same schema as the tenant registry and one target per approval:
host `r<approval uuid hex>.restore.<domain>`, tenant id `r<approval uuid hex>`, and the scratch database as both
`database` and `filestore`. The files are never merged (the control plane's `shared_odoo_restore_registry_guard`
trigger keeps a restore database out of the tenant bindings).

Readers:
- **guard** reads the file per request, with no cache, when `LIWAN_RESTORE_REGISTRY_PATH` is set. A restore host goes
  through the same `requestPlan` as a tenant host: the same forbidden headers and routes, the same proxy-token check,
  the same session binding. The restored database lives in `restore-db`, so the guard sends a restore host's Odoo
  traffic to `LIWAN_GUARD_RESTORE_ODOO_URL` (`restore-odoo`) and never to the tenant Odoo; web traffic still goes to the
  one Nuxt service.
- **Nuxt** (`tenantRequest`) resolves a restore host from the same file, so the page it renders carries the restore
  target's revision; it is consulted only for restore hosts.
- **edge** (`deploy/stack/Caddyfile`): while the pool's maintenance marker exists, a restore host gets the same Arabic
  maintenance `503` (`Retry-After: 60`, `Cache-Control: no-store`) as every tenant host, before the guard is reached; an
  address outside `LIWAN_RESTORE_ALLOW` still answers 404 first ([release/README.md](../release/README.md), "The fence
  during a release").

Failure rule. The restore file is consulted **only** for hosts shaped `r<32 hex>.restore.<domain>`, so it can never
affect a tenant host:
- no path configured, or a host outside that shape: no restore targets;
- file absent (and no `registry.json.pending` barrier): no restore targets, so the restore host is unknown (403);
- anything else is `restore_registry_unavailable` (403) for that restore host: a barrier file, an unreadable or
  malformed file, `database != filestore`, a target whose host is outside the restore shape, or a host, tenant id,
  database or filestore that the tenant registry also carries (hosts stay globally unique across both files);
- a broken **tenant** registry still denies every request, restore hosts included.
With release routing on (`LIWAN_RELEASE_ROUTES_DIR`) a restore host is refused (`restore_release_routes_unsupported`):
a restore target has no release route.

Publication barrier. `publishOdooRestore` creates `registry.json.pending` before it renames the route into the registry
file and inserts its `shared_odoo_restore.route_published` audit row. Only a verified COMMIT removes it: the COMMIT's own
acknowledgement, or its audit row when the outcome was unknown. Every other ending keeps the barrier, so every restore
host stays refused whatever the file holds: a rejected COMMIT, a connection lost at COMMIT, a failed audit insert or route
rename, a failed restore of the previous route file, or an outcome that could not be verified. The worker puts the
previous registry back when it knows the attempt did not commit, and marks the publication `needs_intervention`.

Reconciliation. `reconcileRestorePublication` (`apps/control-plane/src/shared/odoo-backup.ts`) runs under the publication
lock and reads the barrier's audit id against the database. A committed route file is kept and its publication row
becomes `published`; otherwise the previous registry bytes are restored, or the registry file removed when the attempt
created it, and the row is queued again. The barrier is removed last. The shared worker runs it for a publication that
failed behind its own barrier, once per publication and worker process; a publication that fails again stays
`needs_intervention`. The host operator may run the same function after stopping every restore publisher. A barrier that
cannot be read fails the worker's pass and changes no row. A `.publisher-lock` a crashed publisher left stops the repair:
the worker marks the publication `needs_intervention` again on every pass, and nothing changes until an operator removes
that lock once the publisher is confirmed gone.

Compose (`deploy/stack/compose.yml`). `LIWAN_RESTORE_REGISTRY_DIR` must be the control plane's
`<stateDir>/restore-registry` (mounted read-only into guard and web at `/etc/liwan-restore`; the default
`./data/restore-registry` is an empty directory, so a stack that does not set it serves no restore host). The
`restore` profile declares `restore-db` (same pinned image as `db`) and `restore-odoo` (same image as `odoo`), the two
services `tools/shared_saas_lifecycle/odoo_backup.py` restores into. They start only with `--profile restore`, publish
no port, share no network with `db` or `odoo`, and use their own volumes. `restore-odoo` mounts
`LIWAN_RESTORE_ODOO_CONFIG`, a validated external config whose `db_host` is `restore-db`; unset, it mounts
`deploy/shared/odoo.restore.conf`, an incomplete reference the startup validator rejects. The external file needs the
same `server_wide_modules = base,web,liwan_shared_dbselect` line as the live config (and `max_cron_threads = 0`); the release
checks it in `prepare` when the key is set.

**Access control: who may reach a restore host (owner decision 2026-11-08).** A restore host is on the public edge and
is authenticated like a tenant host, by the restored database's own users, so it would otherwise accept the
credentials the backup held — including a user disabled since the backup, or an old password. Its name is not
guessable (128-bit approval id) and publishing it needs a step-up vendor session, but neither is access control.

So the edge restricts `*.restore.{$DOMAIN}` to the operator's own addresses: the site answers **404** for any client
outside `LIWAN_RESTORE_ALLOW`, an allowlist in Caddy `client_ip` syntax (`CIDRs`, `private_ranges`, or bare
addresses). There is deliberately **no default**: with the variable unset or empty, every restore host answers 404,
so a deployment cannot expose a restore by forgetting to set it. The match is on `client_ip`. `trusted_proxies` is set
once, in the Caddyfile's global block, from `LIWAN_TRUSTED_PROXIES`, and its default trusts nothing: `client_ip` is then
the socket peer and no client-supplied header can claim an allowlisted address. Behind an outer edge the variable names
that edge, and the client is read from `X-Forwarded-For` right to left, skipping trusted hops. A customer
administrator therefore reaches a restored copy only through an operator, which is the intended review step: a
restore is a recovery artefact, not a service. Expiry and unpublish remain future work; today a published route
stays until the operator removes it from the restore registry file.
`restore-odoo` is deliberately given no `LIWAN_TIKTOK_RELAY_TOKEN`: Odoo reads it only for the TikTok relay.

**Operator prerequisite: wildcard DNS and a wildcard certificate.** The Caddyfile serves
`*.restore.{$LIWAN_RESTORE_DOMAIN:invalid.invalid}`, but without both of the following a restore host is not served:
1. `LIWAN_RESTORE_DOMAIN` set to the control plane's `domainSuffix`, the base domain (`dev.example.test`, not
   `restore.dev.example.test`): the control plane builds tenant hosts as `t<hex>.<domainSuffix>` and restore hosts as
   `r<hex>.restore.<domainSuffix>`, and Caddy adds the `restore.` label itself. This is a **separate** variable from `DOMAIN` on
   purpose: `DOMAIN` is a site-address list that may carry several tenant hosts
   (`DOMAIN="a.accept.test b.accept.test"`), so deriving the restore wildcard from it produced a site that matched no
   published restore. With the variable unset the site falls back to `invalid.invalid`, which serves nothing.
2. a wildcard DNS record, `*.restore.<domainSuffix>`, pointing at the edge;
3. a TLS certificate valid for `*.restore.<domainSuffix>`. The stock proxy image (`deploy/proxy/Dockerfile`: Caddy plus
   `caddy-ratelimit`) has no DNS-challenge module, so Caddy cannot obtain a wildcard certificate by itself. The
   operator supplies it, for example by building the proxy with a DNS provider module and adding a `tls { dns ... }`
   block, or by adding a `tls <cert> <key>` line, to the restore site only. Neither route is shipped or verified here.

**A restored database runs no scheduled job.** `restore-odoo` is a recovery copy, so every cron the backup held is
overdue on it and would mutate the data before an operator inspects it — `liwan_inbox`'s maintenance cron deletes
conversations and attachments, which also makes `BackupRunner.verify_restore()` fail on a changed attachment
inventory. Compose therefore starts it with `--max-cron-threads=0` and `LIWAN_RESTORE_ROLE=1`, and
`deploy/shared/validate_odoo_config.py` refuses any other argument set or any `max_cron_threads` other than `0` in the
restore config. That is a server-side invariant, not advice in a reference file.

Not verified: no shared stack was started for this change, so serving a restored tenant end to end (DNS, TLS, guard to
`restore-odoo`, Nuxt login) is unproven until an operator runs it with the wildcard certificate in place.

## Demo hosts

A demo workspace ([design](../../docs/superpowers/specs/2026-12-21-disposable-24h-demo-design.md)) is a throwaway tenant on the
shared Odoo. One random 12-hex id names all of it: host `demo-<id>.<domain>`, tenant id `demo_<id>`, database and filestore
`liwan_demo_<id>`. The control plane publishes the live ones in a third registry file, `<stateDir>/demo-registry/registry.json`
(the tenant registry's schema, `registryRevision` always 1, so a sibling that starts or ends never drops a session).

`LIWAN_DEMO_REGISTRY_PATH` names that file for guard, Nuxt and the ai service. Only a request for a demo-shaped host (in the ai
service, a demo tenant id) reads it, and only when the tenant registry does not name that host, so nothing about it can affect a
paying tenant:

- no path configured, or the file absent: no demos;
- a `registry.json.pending` barrier, an unreadable or malformed file, a target that is not one demo identity, or a target whose host,
  tenant id, database or filestore a tenant or a restore target also has: `demo_registry_unavailable`, a 403 for every demo host. Nuxt
  answers 403 too, never the 503 of an unpublished tenant registry;
- with release routing on, a live demo host is refused (`demo_release_routes_unsupported`), like a restore host.

What differs from a tenant host:

- the session envelope and its cookie live 24 hours, with neither the renewal nor the seven-day limit of a tenant's, and the device
  cookie lives one day instead of 30;
- `/demo/enter` and `POST /api/commercial/demo/enter` work over a stale session cookie, like `/login`, and the call may write the
  device cookie. `enter` and `quote` carry the visitor address and take at most 8 KiB. Nuxt answers 404 for them, and for the pages
  `/demo/enter` and `/demo/quote`, on any host that is not a demo workspace;
- a `GET` or `HEAD` to a demo-shaped host that no enabled target serves goes to `LIWAN_DEMO_EXPIRED_URL` (302, exactly the configured
  value, `no-store`, not audited). The variable unset, or not an absolute https URL (logged once as `demo_expired_url_invalid`), keeps
  the 403 of an unknown host, as does every other method, an internal hop, a websocket upgrade and an untrusted demo registry.

The demo calls (`start`, `resend`, `verify` and `status` on the common host, `enter` and `quote` on a demo host) hold a body credit of
their own guard queue until their relay ends, so slow ones never delay a tenant's sign-in. The queue has the size of the tenants' one
(`NUXT_ODOO_POOL_SESSION_ACTIVE` and `_QUEUED`, computed from the box profile by `deploy/odoo_sizing.py` into `sizing.env`, giving 7 and 112 on
`e5_6ocpu_48g`, and 4 and 64 on the two small profiles and as the code default when unset). A call that finds it full, or waits 15 seconds, gets the 502
`tenant_upstream_unavailable`.

An open bus socket of a demo ends at the first recheck (30 seconds) after its target leaves the registry.

A provider callback (`/api/v1/inbox/hooks/*`, `/api/v1/public/integrations/hooks/*`) has no route of its own on a demo host: the edge
and the guard pass it as on any tenant host, to Nuxt and then to that demo's own database, where Odoo's demo fences decide what it may
do. Once the demo ends its `POST` is refused with the 403.

## Console backups (the effect's artifact)

A backup started from the console is taken by `tools/shared_saas_lifecycle/odoo_backup.py`, the lifecycle effect; the
control plane only records the result (`shared_odoo_backups`) once it has read the manifest back. The effect calls the
backup package's one `capture()` (`deploy/backup`), the same call the release, the CLI and the timer make, and supplies
only the transports: the dump and its table listings through the `db` container, the referenced files as one tar
through the `odoo` container. The capture sequence and what `consistency: "SNAPSHOT"` means are in
`deploy/OPERATIONS.md` ("How a capture copies a running tenant").

**The shared Odoo keeps serving.** A console backup stops nothing and is not an outage for any tenant. The list of
files comes from the dump itself, each file is checked against the size and SHA-1 the dump holds, and a file that
garbage collection removed between the dump and the copy makes the capture start again from a new dump (three attempts).
A capture that still falls short, or a dump that holds a module mid-install or mid-upgrade, fails the job with
`capture_refused` and leaves no manifest; a missing attachment keeps that tenant's captures refused until it is repaired.

One backup is `<stateDir>/backups/<backup id>/`:

| Path | What it is |
| --- | --- |
| `reservation.json` | the attempt that took it (`digest`, `attemptId`, `sourceImageId`, `postgresImageId`), mode 0640 so the worker's group can read it |
| `store/<tenant id>/candidate/<UTC stamp>/artifact.tar.enc` | the one encrypted artifact: `database.dump`, `objects.index`, `objects/<key>` and the snapshot manifest in one archive (`aes-256-cbc-pbkdf2`, `openssl -pass file:`), mode 0600 |
| `store/<tenant id>/candidate/<UTC stamp>/checksums.sha256` | the digests of the ciphertext and the manifest, mode 0600 |
| `store/<tenant id>/candidate/<UTC stamp>/manifest.json` | the package manifest (`format: "odoo-pg-bucket-v4"`, `key_id`, `kind: "candidate"`, `consistency: "SNAPSHOT"`), written last, mode 0640; the success marker of the capture |

The store is a filesystem store of its own per backup, so a restore fetches exactly that artifact with the package's
`fetch_artifact` and the tenant deletion that removes `backups/<id>` removes it whole. The manifest carries an HMAC
keyed from the passphrase of the key its `key_id` names; the control plane cannot check it and reads only the fields, while the effect authenticates
it in `observe` and before every restore. The plaintext exists only as mode 0600 files in a private directory inside
the backup directory, removed when the capture or the restore ends.

**Size and time.** A workspace of any size is captured and restored; `deploy/OPERATIONS.md` ("Size, disk and time") states the
bounds. The operator sees the refusals by name: `storage_insufficient` (the state or Docker disk has no room, checked before
the first byte), `artifact_limit` and `archive_limit` (a stream held more than the source or the manifest states),
`artifact_stalled` (a stage moved nothing for 20 minutes), `object_storage_unsupported`
(the workspace keeps files in a bucket, which no capture copies yet) and `backup_format_retired` (a backup an earlier release wrote: take
a new one). The worker renews the job's lease while the effect runs and while it reads the result back.

**The key.** Both paths use `LIWAN_BACKUP_KEYRING_DIR` and `LIWAN_BACKUP_KEY_ID`: an absolute path to a directory of
mode 0700 holding one file per key id (each mode 0600 or 0400, one line of 16 to 1022 bytes) and the id captures use,
the same rule the release backup states in `deploy/OPERATIONS.md`. A restore opens the artifact with the key its
manifest names, so after a rotation an older backup needs its key file to stay in the directory. The effect account
reads the ring, so the directory belongs to `liwan-effect` (for example `/etc/liwan/backup-keys`, owner `liwan-effect`,
mode 0700) and `/etc/liwan/effect.env`, the `EnvironmentFile=-` of `liwan-effect@.service`, carries the path and the id.
The gate forwards those two names to the effect's environment, and so does a gate the worker spawns itself on a local stack. A missing or
unusable key fails the job with `backup_key_unavailable` before anything is written; keep a copy of the key off the
host, because without it every artifact in the bucket and under `<stateDir>` is unreadable.

**After a killed attempt.** Nothing was stopped, so there is nothing to restart. A capture killed outright can leave
its private plaintext directory behind; the effect's `reconcile` action, which `applyFenced` sends with the failed
attempt's id after a failed backup or restore, removes those directories, and only when no other attempt owns the
`runtime-gate` and no other attempt's effect container is live. The next capture sweeps them too.

## Session and route contract

Cookie name `session_id` replaces raw SID. Value is base64url(JSON array
`[2,kid,tenantId,registryRevision,startedAt,exp,sid]`) + '.' + HMAC-SHA256 base64url. HMAC gives
integrity NOT confidentiality: SID remains decodable. Constant-time MAC verification, 2048-character
envelope limit; any other shape or version is refused.

Lifetime (owner decision 2026-12-31): 8 hours without use and 7 days from the sign-in, one value for every tenant and no
setting (`SESSION_IDLE_TTL` and `SESSION_ABSOLUTE_TTL` in `guard.mjs`). `startedAt` is the sign-in time and `exp` never passes
`startedAt` + 7 days. A session id Odoo rotates is sealed with the same `startedAt`. Only the web server's own
`POST /web/session/authenticate` starts the 7 days again, also when the browser still holds an envelope that opens: Odoo gets that old
session, to replace it, and its `startedAt` ends with it. The cookie's Max-Age is what the envelope has left, so the browser
drops both together and the next call answers 401; an expired envelope sent anyway keeps the 403. A demo host has its own 24 hours.
A page that polls counts as use.

Renewal: a browser's admitted request with less than half of the 8 hours left is answered with a new envelope of the same session.
Three replies carry none:

- one that sets or clears the session itself;
- one a shared cache may store: any `Cache-Control` without `private` or `no-store`. A reply without the header gets
  `Cache-Control: private` together with the renewal;
- a late one, whose session Odoo replaced (rotation, new sign-in) or ended (sign-out) while it was on its way. It would put the old
  session back over the new one. The guard remembers such a session id for 15 minutes, longer than any request that held it, and at
  most 10,000 of them, the oldest leaving first.

That memory is the guard process's own. It is complete because the stack runs one guard, which sees the browser's hop and the web
server's hop to Odoo alike; a second guard process for the same tenants would need a shared one. A restart empties it.

Key rotation: retain the old verification key for 8 hours (24 while demos run). Every envelope is sealed with the active key, so by
then the ones of the old key have expired and sessions in use have moved. Removing it earlier revokes sessions. Changing tenant
revision invalidates its envelopes only. Raw legacy shared sessions fail closed and
require a cookie-clear/relogin; there is no silent migration.

Cookies emitted by Odoo are reduced to `session_id`, host-only, Path=/, Secure,
HttpOnly, SameSite=Lax, bounded Max-Age. MFA pre-session uses the same envelope.
Odoo answers anonymous requests with a session too, so the guard seals a session of an Odoo reply only when the request
carried an envelope that opens (Odoo's rotation can land on any such request: API, logo, export file, bus) or is
the web server's own `POST /web/session/authenticate`, exactly that method and target. Every other Odoo reply loses its
session cookie. A cookie Odoo clears stays a clear, and `/web/session/destroy` answers only the clear, never the fresh
anonymous session Odoo adds. Behind the shared guard a browser without a session therefore gets one from two calls only,
both relayed by Nuxt:
`POST /api/auth/login` with the right password and, by design, demo entry (`POST /api/commercial/demo/enter`), which has
no password and is bounded by its one-time link and the demo admission.

The browser holds `__Host-session_id` and `__Host-liwan_device`; the guard renames exactly those two for the hops
behind it. Any other pair whose name is one of `session_id`, `liwan_device` or their `__Host-` forms once every character
outside `A-Z a-z 0-9 _ -` is ignored (`session_id =x`, a no-break space, quotes, a tab) is dropped, and never counts
as a second session. Letter case is not folded: neither werkzeug nor Nuxt's parser reads `Session_ID` as the session.

The device pair passes a hop only as exactly one well-formed pair, and only on the calls that read it: sign-in (the browser's
`POST /api/auth/login` and the trusted `POST /web/session/authenticate`) and remembering or forgetting a device. Any other call, two
pairs or a malformed one reach the hop without it, and the call goes on as from an unknown device. A rejected envelope on the login
call is cleared and the device pair stays. Only the device routes, the code check and demo entry may set the cookie: a sign-in
reply never does.

The dedicated edge applies the same names and the same header pattern (`x-liwan-*`, also spelled `X_Liwan_*`) but has no
envelope: the pair holds Odoo's raw id, and Odoo authenticates it. It has no seal rule either: it hands on whatever
session Odoo sets, anonymous ones included, with only the cookie renamed. More than one session pair answers 403 on either hop
before a lease is taken, on every route but the integration namespace, which takes no cookie; there is no recovery route,
because a browser holds one `__Host-session_id` at most. Its Odoo hop gets the session pair and one well-formed device
pair, never another cookie: werkzeug reads a quoted value across `;`, so planted halves (`a="x`, `b="`) would hide the
session. Unlike the shared guard it sends the device pair on every Odoo route except the export download. The Nuxt hop
keeps the other cookies.

Nuxt keeps envelope unchanged and forwards it only to guard. Login BFF injects
registry DB; guard permits matching `params.db` only on private authenticate call.
Client query/body db/database/session_id/sid selectors are rejected (the one exception is the top-level `session_id` of
`POST /api/commercial/demo/status` on the common host, which names a demo request, not a session); non-JSON Odoo
writes denied. Body limit 16 MiB; this intentionally does not support generic Odoo
multipart routes. Reviewed API attachment JSON remains supported.

Allowed Odoo surface: `/api/v1/*` on the private BFF hop, `/websocket`, the browser's own export download
(below), the image shapes of [IMAGE-ROUTES.md](IMAGE-ROUTES.md), the company logo, and private BFF
`/web/session/authenticate` and `/web/session/destroy`. Generic RPC, DB manager,
Odoo console, raw web login, reports/mail/bus routes are denied; customer UI stays
Nuxt. WS upgrade copies handshake + bytes in both directions and rewraps cookies.

## Export download

`GET` and `HEAD` of `/api/v1/admin/tenant-export/<positive id>/download` are the one API route a browser reaches on Odoo
without Nuxt, on both edges. The file has no size limit: Nuxt buffers at most 32 MiB, and Odoo kills an HTTP worker at its time
limit. Both guards therefore send it to Odoo's evented port (`LIWAN_GUARD_WS_URL`, the pool's `wsUrl`), never to a worker.

- **The exact raw target only.** A query, an encoded or repeated slash, a dot segment, a trailing slash, other letter case, another
  method, a request body, a request another site started (`Sec-Fetch-Site`) and the web server's trusted hop get the 403 of any
  refused route, so no spelling reaches an Odoo worker through Nuxt.
- **Admission is every tenant request's:** host to tenant, maintenance barrier, release lease, header cleaning. Odoo gets the
  session cookie and no other. No session cookie answers 401; a foreign or expired envelope keeps the 403.
- **Limits:** 4 downloads at once per guard process and 2 per tenant, with no queue. One more answers 429 with `Retry-After: 60`.
  A `HEAD` holds a place while it runs. A browser that fetches one file in parallel ranges uses a place per range.
- **Progress:** there is no total deadline. A download is cut after 5 minutes without progress on either side: no byte from Odoo, and
  no byte leaving the guard towards the caller. A caller that stops in the middle of a write can last one period more. What the guard
  sees is its own kernel taking bytes, and Linux takes more only once a good part of the send buffer has left. The lowest
  steady speed is therefore about 15 KB/s (0.12 Mbit/s): the default buffer limit of 4 MiB in 5 minutes, calculated and not yet
  measured on a host. A slower line may be cut.
- **No spooling in front:** 200 and 206 carry `X-Accel-Buffering: no`. An nginx edge would otherwise store about 1 GiB of the file and
  then stop reading until the caller caught up, which looks like a caller that left.
- **Rechecks:** the tenant is checked again every 30 seconds. A disabled or republished tenant, a maintenance barrier or a new route
  generation cuts the download, so a release waits at most that long for its lease.
- **Signing out or losing the role does not stop a download that is running.** Both are decided by Odoo when the download starts and
  hold for that one file; the next request, a resumed range included, is refused. The guard cannot ask again: it knows the session
  only as its envelope, which may expire while a large file is still moving. To stop a running download, disable
  the tenant or put it in maintenance.
- **A cut connection never looks complete**, and the browser may resume with `Range` and `If-Range`.
- **Refusals are the guard's own JSON** (`code`, `message`, `no-store`): Odoo's 401, 403, 404, 412, 416 and 429 keep their status, and
  anything else but 200, 206 and 304 becomes 502 `export_download_unavailable`. Nothing of Odoo's page or headers passes. A replaced
  or expired export answers 404: download the new one. The 412 `precondition_failed` answers a resume whose `If-Match` or
  `If-Unmodified-Since` does not fit the file published under that id: start again.

`node --test deploy/shared/export-download.test.mjs` covers both guards against loopback servers. Only a host proves a real evented
Odoo, a file of many gigabytes over a slow line through the outer edge (that this edge honours `X-Accel-Buffering`, and the lowest
steady speed above with that host's kernel buffers), and a release during a download.

## Evidence and remaining gates

`node --test deploy/shared/guard.test.mjs`: offline/mock only. Covers ten positive
bindings + ninety cross-tenant cookie rejection pairs, raw/tampered/expired/revoked
cookies, rotation, conflicts, unauthorized mutations, DB-body injection, actual
loopback HTTP auth/content/MFA, SSR hop preservation and WS upgrade byte echo.
These temporary mock listeners/databases are not Odoo/production evidence (no DB).

Required t5/t6/t7: full built Nuxt SSR inherited-header behavior, existing dedicated
regression, Caddy syntax/rate-limit integration, image/layout checks, network-negative
proof, real Odoo multi-DB/no-DB selection and MFA/logout/download behavior, independent
security review. No live Odoo, DB, deployment, DNS, commit, merge or push was performed.
Until these gates pass this is NOT an accepted isolation deployment or launch-ready.

## TikTok relay (shared hosting only)

TikTok registers one webhook and one OAuth redirect for the platform app, so a shared
deployment needs one endpoint in front of every tenant database. `tiktok-relay.mjs` is
that endpoint: it verifies what TikTok sent, finds the tenant that owns the account, and
forwards to that tenant's public origin. A dedicated (non-SaaS) deployment has no relay
and no binding: the customer's own app points straight at its server.

Public routes (on `LIWAN_TIKTOK_RELAY_HOST`, `/tiktok/*` only):

- `POST /tiktok/webhook`: verifies `Tiktok-Signature` (`t=<unix s>,s=<hex>`, HMAC-SHA256
  over `"{t}.{raw body}"`) and refuses a delivery more than five seconds away from now in
  either direction, so a timestamp dated in the future is refused like a stale one. It reads the
  envelope's `user_openid`, and forwards the unchanged body and signature to
  `https://<tenant host>/api/v1/inbox/hooks/tiktok`. An unknown account, or one whose
  tenant is disabled or left the registry, answers 200 and forwards nothing (TikTok must
  not retry forever); a tenant 5xx or timeout answers 502 so it does retry. The tenant
  hop presents the signature only: the shared edge refuses any inbound
  `X-Liwan-Proxy-Token`, and the guard strips the internal headers on the public hop.
- `GET /tiktok/oauth/callback`: verifies the signed OAuth state with the same client
  secret and bounces the unchanged query to the tenant's callback. The state's host is
  matched against the active registry targets: the public host, or the tenant database
  identifier, because the guard rewrites the Odoo hop's `Host` to that database. Anything
  else answers a fixed 400 page that never echoes the request.

While the pool's maintenance marker exists the edge answers the relay host with the maintenance `503`
before the relay is reached, so a delivery in a release window waits for TikTok's own retry.

Internal route (reached only from the `relay_odoo` network, never through the edge):

- `PUT /internal/tiktok/bindings/<open_id>` `{"tenant_id": "..."}` and `DELETE …` with the
  same body, with `X-Liwan-Proxy-Token` compared in constant time. Both methods name the
  caller's tenant: `tenant_id` must resolve to an active registry target (its `tenantId` or its
  `database`), a missing or invalid body answers 400 and an unknown or disabled tenant 422. The
  proxy token is shared, so it proves no tenant by itself: `DELETE` removes the binding only when
  it belongs to the caller's tenant, an account held by another active tenant answers 409 and
  keeps its routing, and a missing binding answers 200 `{"removed": false}`. A binding whose own
  tenant is no longer active routes nothing (Review Focus 5), so an active tenant's `DELETE`
  drops that stale record. On `PUT`, an account already bound to another active tenant answers
  409, so a moved account is refused rather than misrouted. The bindings file is
  `{"schemaVersion":1,"bindings":{"<user_openid>":"<tenant id>"}}`, written atomically
  (temporary sibling, fsync, rename) and read on every request.

- `DELETE /internal/tiktok/tenants/<tenant id>` (no body): removes every binding of the tenant,
  whether it is enabled, disabled or gone from the registry. The control plane's workspace
  deletion calls it (step `unbind_relay`), because the bindings route above refuses a tenant that
  is no longer active. The same `X-Liwan-Proxy-Token`, compared in constant time; a missing or
  wrong token answers 403, another method 405, and an id outside the registry format
  (`^[a-z][a-z0-9_-]{0,62}$`) 400. It does not consult the registry. Idempotent: a tenant with no
  binding answers 200. The answer carries a count only: `{"removed": <n>}`. The control plane
  needs `LIWAN_TIKTOK_RELAY_URL` and `LIWAN_TIKTOK_RELAY_TOKEN` in its worker environment, so the
  operator publishes the relay's internal port to the host loopback for it (see
  `docs/operations/saas-commercial-runbook.md` 4.4); without them the step is recorded `skipped`.

Configuration (all operator-owned, never in Git):

- `LIWAN_TIKTOK_RELAY_HOST`: the platform's TikTok delivery host; its DNS name and TLS
  certificate belong to the edge, and Caddy serves `/tiktok/*` there only.
- `LIWAN_TIKTOK_CLIENT_KEY`, `LIWAN_TIKTOK_CLIENT_SECRET`, `LIWAN_TIKTOK_REDIRECT_URI`:
  the platform TikTok app (D1). Odoo and the operator script read them; in shared hosting
  the redirect URI is `https://$LIWAN_TIKTOK_RELAY_HOST/tiktok/oauth/callback`.
- `LIWAN_TIKTOK_RELAY_TOKEN`: the relay's own >=32-byte token, held by the relay and Odoo
  only; the relay's binding route checks it and Odoo's registration call sends it. It is
  never the guard's `LIWAN_SHARED_PROXY_TOKEN`.
- `LIWAN_TIKTOK_BINDINGS_PATH` (default shown in Compose:
  `/var/lib/liwan/tiktok-bindings.json`), on the `tiktok_bindings` named volume. The image
  creates `/var/lib/liwan` owned by `node`, so the unprivileged relay can write the volume.
- `LIWAN_TIKTOK_RELAY_PORT` (default `8090`), `LIWAN_TENANT_REGISTRY_PATH` (read-only
  registry directory mount, as for guard).

Odoo registers a connected account only when `LIWAN_TIKTOK_RELAY_URL` is set (operator
configuration, not a customer-type condition: R6): the connect callback binds the account,
deleting the channel unbinds it, and the `liwan inbox: register TikTok accounts with the
shared relay` cron retries a channel the relay refused. A relay that cannot be reached
never fails a connect or a delete. A deletion queues the unbinding
(`liwan.inbox.tiktok.unbind`), which the same cron performs after the commit and retries
until the relay accepts it.

Operator steps:

```sh
# one per platform app, after the app policy is in place
python3 deploy/tiktok_webhook.py register   # LIWAN_TIKTOK_* in the environment
python3 deploy/tiktok_webhook.py show
python3 deploy/tiktok_webhook.py delete
```

The script derives the webhook URL from the redirect URI (shared relay host, or the
tenant's own `/api/v1/inbox/hooks/tiktok` in a direct deployment), takes no secret on the
command line and prints no secret. `node --test deploy/shared` covers the relay offline;
`python3 -B -m unittest deploy/test_tiktok_webhook.py` covers the script. Neither is a
deployment: the relay's tenant hop, Caddy routing and volume permissions are only proven
by a real shared deployment.


## Public pages on the commercial host

The demo routes below describe the current co-located implementation. The approved public target is a standalone full
visitor service beside the website at OVH, not a dependency on the commercial CP or staging uptime. Hosting/session
routing remain implementation gates. See the [Saudi CRM rules](../../docs/operations/environment-bringup.md#demo-sales-delivery) for registration and explicit quote requests.
Paid conversion creates a clean Saudi workspace.

There is no self sign-up and no public price list: the team creates every customer. Add `deploy/stack/compose.yml` after the shared overlay to
serve the few public pages on the prospect host: the "find my workspace" page (`/find-workspace`, with the widget settings it reads at
`POST /api/commercial/public/human-check` and its relay `POST /api/invitations/find-workspace`), the payment return page and the marketing
site's contact form (`POST /api/commercial/public/contact`) and demo form
(`POST /api/commercial/demo/{start,resend,verify,status}`, at most 8 KiB each). Include that host in Caddy's `DOMAIN`
and set `LIWAN_PROSPECT_HOST` to the exact host in
`NUXT_CUSTOMER_COMMERCIAL_PUBLIC_ORIGIN`. Use HTTPS. The overlay connects the
web container to a named operator-provisioned private network
(`LIWAN_COMMERCIAL_CONTROL_NETWORK`) that also carries the control-plane HTTPS
ingress. Set `NUXT_CUSTOMER_COMMERCIAL_CONTROL_URL` to that ingress with a
certificate trusted by the web container. Keep the guard and Nuxt listeners
private. Caddy sets the visitor address on every request and the guard strips browser
identity headers before forwarding.

The edge (`proxy`) reaches the same ingress, for the payment webhook and the Liwan instance's calls only, on a network of its own
(`LIWAN_CONTROL_EDGE_NETWORK`), so `proxy` and `web` share no network and the guard stays the only path between them.
The overlay also serves the vendor console on `ADMIN_DOMAIN` (network `LIWAN_ADMIN_EDGE_NETWORK`), only to the client
addresses in `LIWAN_ADMIN_ALLOW` (`client_ip` syntax); unset or empty answers 404 for everyone, like `LIWAN_RESTORE_ALLOW`.
All three networks are created by the control project, which therefore starts first.
While the pool's maintenance marker exists, the webhook host and the console host answer the maintenance `503` at the
edge, after those refusals and before the rate limits.

Create a Cloudflare Turnstile widget (managed mode, hostname of the app domain) and set
`LIWAN_SIGNUP_TURNSTILE_SITE_KEY` and `LIWAN_SIGNUP_TURNSTILE_SECRET_KEY` on the control API; the contact form and the
workspace lookup fail closed without both (the widget settings answer 503, so the page shows its unavailable message and
sends nothing). The control API verifies the token against Cloudflare with the secret and the visitor's address; if Cloudflare
cannot be reached it refuses the request. The guard's CSP for `/find-workspace` alone allows `https://challenges.cloudflare.com`
for scripts, frames and connections (`deploy/shared/securityHeaders.mjs`).

The workspace lookup mails the manager's address on record, and the administrator invitation of a new customer uses the
commercial worker's SMTP setup. Verify the mail with test recipients on an authorized acceptance deployment.
