# Control plane deployment

## Approved placement and implementation boundary

The [2026-12-29 host topology](environment-bringup.md#liwan-topology) places the **primary CP on the Jeddah ARM company host**,
with Liwan Odoo/web and the unified staff interface in separately protected services. CP and company databases, credentials
and backup scopes stay separate. Production Jeddah x86 serves customer workloads and a local executor only; staging Jeddah
x86 has on-demand isolated test/acceptance control only and can simulate demos with synthetic data. The complete public
24-hour visitor service is planned beside the website at OVH in isolated services, with the topology's cost, privacy/transfer,
resource, purge and logging gates. No new resource, foreign transfer or live move is authorized here.

The compose projects, process table, networks and commands below describe the **current co-located implementation**.
The shared worker currently combines the commercial scheduler with host-local effects. It is not a ready cross-host
executor transport. Never deploy this whole CP stack to customer production to satisfy the target, expose its database or
Docker socket remotely, or copy CP secrets into the company Odoo/web or customer images. A reviewed split must preserve
request authorization, bounded effects, replay safety, release fencing and reconciliation before an authorized transition.
The unified interface requires role-specific acceptance and seven actual operating days before the protected old console
can be proposed for retirement; elapsed time alone and this document do not authorize disabling it.

The control plane is where customer creation, billing, renewals, customer notices, owner alerts and tenant suspension run. The commands below define the current co-located CP/vendor-console runtime; the approved production placement is the protected ARM role above. Files: `deploy/control-plane/compose.production.yml`, `compose.host-link.yml`, `Dockerfile`, `env.production.example`, `shared-worker.env.example`, `Caddyfile.snippet`, `Caddyfile.platform.snippet`, `liwan-shared-worker.service`, and `deploy/vendor-admin/{env.example,Caddyfile.snippet}`.

Status (2026-12-06): the definition is written and checked statically (`python3 -B -m unittest deploy/control-plane/test_production_compose.py`, and `docker compose config` renders it). The evidence recorded on this page is that static check and one staging measurement (27 seconds on staging on 2026-12-03, under "New workspace creation"). Beyond it, two statements exist and neither is a check recorded here: the owner stated on 2026-12-05 that production serves release `19.0.1.0.16` or newer and that payroll is in live use there, and the release flow record in `docs/agents/integration-rules.md` ("From task branch to each environment") says the hosts `liwanos-staging` and `liwanos-prod` were registered in the Openship panel on 2026-11-21. Not verified for this status line: that this compose definition is what production runs, which image tag and certificate it runs with, whether an image is published, and which items under "What the owner must provide" are closed. Nothing here is deployment authorization.

## Current co-located processes

| Process | Entry point | Runs as | Instances |
| --- | --- | --- | --- |
| API | `src/main.ts` (checks the role and the schema, then listens) | Compose `control-api` | One. Rate limits for invitations are in memory per instance. |
| Ordinary worker | `src/worker-main.ts` | Compose `control-worker`, profile `operator-jobs` | Off by default. With `LIWAN_TENANCY_MODE=shared` it claims nothing (`claimNext` returns null) and only expires leases; it matters in dedicated mode only. At most one. |
| Shared worker | `src/shared-worker-main.ts` via `run-shared-worker.sh` | systemd `liwan-shared-worker.service` on the host | **Exactly one.** It owns the commercial scheduler (billing, trial, cancellation and delay notices, invitation issue and re-issue, vendor alerts, free-base locks, renewals, dunning, refunds), the tenant status push to Odoo, the shared job runner and the internal effect listener. Nothing takes a lock, so a second copy would run every job twice. It runs only behind a release permit: the unit starts only while `/var/lib/liwan-release/worker-permit` exists, and the worker fails closed without a valid one (table below). |
| Migrate | `src/migrate.ts` | Compose `control-migrate`, profile `migrate` | One-shot. The only process that changes the schema; connects as `liwan_control_owner` with its own env file. |
| Admin CLI | `src/admin.ts` | Compose `control-admin`, profile `admin` | One-shot. |
| Vendor console | `apps/vendor-admin` (Nuxt server, port 3100) | Compose `vendor-console` | One. |

Why the existing shared worker stays a systemd unit: it runs `tools/shared_saas_lifecycle` effects through a Docker client and reads and writes the shared stack's host files. A container for it would need the Docker socket, which no container in this design gets. The unit was already the chosen mechanism (`saas-commercial-runbook.md`, "Running the shared worker"); the compose file does not duplicate it, and a test fails if it does.

## Current co-located network topology

```
Internet
  |  443
[edge: Caddy from the shared stack]
  |-- admin.<domain>   --admin_edge-->      [vendor-console :3100] --control_api_admin--> [control-api :4187 TLS]
  |-- <CONTROL_WEBHOOK_DOMAIN> POST /v1/commercial/payment-events/moyasar ONLY
  |                    --control_api_edge_pinned--> [control-api :4187 TLS]   (everything else on this host: 404)
  |-- <CONTROL_PLATFORM_DOMAIN> POST /v1/liwan/events, POST /v1/platform/** ONLY, from LIWAN_PLATFORM_ALLOW ONLY
  |                    --control_api_edge_pinned--> [control-api :4187 TLS]   (everything and everyone else: 404)
[web tier (shared stack)] --control_api_web--> [control-api :4187 TLS]  (signed customer BFF, invitations, contact form, workspace lookup)

[control-api] --control_data(internal)--> [control-db :5432]   (no published port)
[control-api] --control_egress--> SMTP, Moyasar, Turnstile, Telegram
[control-api] --control_egress gateway 172.29.40.1:4188 TLS--> [shared worker on the host] (admin password effect)

Host (systemd): [shared worker] --127.0.0.1:15432 (compose.host-link.yml)--> [control-db]
                                --Docker socket, /etc/liwan, state dir--> shared stack, Odoo
```

All networks except `control_egress` are `internal: true`. Only the API has a route off the host. The console cannot reach the database or the web tier's network.

## Reaching the control plane

- Web tier: `NUXT_CUSTOMER_COMMERCIAL_CONTROL_URL=https://control-api:4187`, signing with `CUSTOMER_COMMERCIAL_SERVICE_KEY` and issuer `CUSTOMER_COMMERCIAL_ISSUER`. HTTPS is required outside loopback, so the web container must trust the control CA; the overlay mounts `control-ca.pem` at `/etc/liwan-control/control-ca.pem` (outside `/etc/liwan`, which holds the read-only registry mount) and sets `NODE_EXTRA_CA_CERTS`. The existing overlay `deploy/stack/compose.yml` joins `web` to `LIWAN_COMMERCIAL_CONTROL_NETWORK`, which `compose.production.yml` creates under the same name.
- Vendor console: `NUXT_CONTROL_URL=https://control-api:4187`, signing with `NUXT_SERVICE_KEY` (= `CONTROL_SERVICE_KEY`) and `NUXT_INSTALLATION_ID` (= `CONTROL_INSTALLATION_ID`). `ADMIN_ORIGIN` and `NUXT_ADMIN_ORIGIN` are the same origin.
- Payment provider: Moyasar posts to `https://<CONTROL_WEBHOOK_DOMAIN>/v1/commercial/payment-events/moyasar`. The edge forwards that one method and path (`deploy/control-plane/Caddyfile.snippet`); the adapter checks the secret token and the account, then re-reads the payment from Moyasar.
- Liwan instance on a server of its own: it calls `https://<CONTROL_PLATFORM_DOMAIN>` for its signed events (`POST /v1/liwan/events`) and its platform center (`POST /v1/platform/**`, never `/v1/platform/ai-provider*`). The edge site is `deploy/control-plane/Caddyfile.platform.snippet`. Three checks stand in a row:

  | Check | Where | Setting | What it proves |
  | --- | --- | --- | --- |
  | Source address | edge, the real client address | `LIWAN_PLATFORM_ALLOW` (shared env file): the Liwan host's public address, space separated | the call comes from the Liwan host |
  | Path into the API | control API, the socket address | `PLATFORM_API_ALLOWED_ADDRESSES=172.29.41.128/25` (control env file): the container range of `control_api_edge_pinned`, comma separated; platform API only | the call came through the edge |
  | Caller | control API | the platform API's signature and nonce; the event's signature and id | the caller holds the key |

  Never put the Liwan host's address in `PLATFORM_API_ALLOWED_ADDRESSES`: the API sees the edge's address, so every platform call would answer 404. The API reads no forwarded header, and the edge strips them.
- The way out on that Liwan instance: Odoo needs the platform host in `ODOO_EGRESS_HOSTS` (the full list, since a value replaces the default). `web` needs `NUXT_PLATFORM_CENTER_CONTROL_URL`, `NUXT_PLATFORM_SERVICE_ISSUER`, `NUXT_PLATFORM_SERVICE_KEY` and `NUXT_PLATFORM_CENTER_PROXY_URL=http://web-egress:3128` ([environments/README.md](../../deploy/environments/README.md)); the platform center must be built to use that proxy URL, or its calls have no route off the host.
- Certificate: the API certificate is issued by an operator-private CA and its SAN must contain `control-api` (and, for the effect channel, `control-host.internal`).

## Files the API shares with the shared worker

`shared-runtime.json` names absolute host paths (`composeFile`, `envFile`, `stateDir`). The API loads it and must see the same paths, so `compose.production.yml` mounts them at identical paths: the config directory read-only, the state directory and the registry directory read-write (the API publishes registry mutations and restore routes). The compose file and env file of the shared stack are only checked for existence by the API, so an empty placeholder is mounted at those two paths; the shared stack's real env file, which holds its secrets, never enters the API container. The API and the host worker run under the same uid and gid (`LIWAN_CONTROL_UID`, `LIWAN_CONTROL_GID`, the `liwan-worker` account) so both can write those directories. The registry directory must also be traversable by the reading containers (mode `0755`), because the guard, web, tiktok-relay and ai read `registry.json` as other users.

## First deployment of the current co-located implementation

On a host run by `deploy/release/release.py` (staging, production), do steps 1 and 2 and install the unit before the first release; the release run then migrates the control database and starts `control-api` (steps 3 to 5 and 7, which stay as the manual form for a host without it) and starts the shared worker (step 8) once it has written the worker permit at its `committed` step. Steps 6 and 9 to 11 come after the first run. The order for a whole environment is in [environment-bringup.md](environment-bringup.md) section A.

1. Host preparation: the `liwan-worker` account (not in the `docker` group) and the `liwan-effect` account (the only `docker` member), and `/opt/liwan/current` as a symlink to a clone under `/opt/liwan/releases/<commit>` (`deploy/release/README.md` "Bootstrap"). Then run `deploy/control-plane/init-host.sh <shared stack env file> <liwan-shared-NAME>` (optional `LIWAN_WORKER_USER`). It creates the three control directories and the registry directory (mode 0755, because the guard, web, ai and tiktok-relay containers read it as other users; an existing registry directory without read and search access for everyone is refused, not changed), `shared-runtime.json`, `inventory-v2.json`, and in `LIWAN_CONTROL_PRIVATE_DIR` the private CA, `control-tls.*`, `effect-tls.*`, `control-ca.pem`, `control-db-password` and the two role passwords `control-db-owner-password` and `control-db-app-password` (mode 0400; no container mounts them). It never overwrites; do not create these files by hand. `control-db-password` belongs to uid 999 (the postgres user) with mode 0400 when run as root. It stops when `LIWAN_CONTROL_UID` or `LIWAN_CONTROL_GID` is not the worker account's id, and warns on stderr when a kept certificate ends within 60 days. Renewal: delete both files of the pair (the leaf `control-tls.*` or `effect-tls.*`, or `control-ca.key` and `control-ca.pem` together with both leaf pairs), run the script again, then restart the reader (`control-api`, and `liwan-shared-worker` for the effect pair). After `control-ca.pem` is replaced, also recreate `web` and `proxy` (`up -d --force-recreate web proxy` with the overlay loaded): they read it through a single-file bind mount that stays on the old file, so a Caddy reload or a plain restart of the old container is not enough.
   `shared-runtime.json` names `composeFile` (`LIWAN_SHARED_COMPOSE_FILE`); the script does not create it. `release.py` renders the shared stack into it at every activation, and again for the restored release on a rollback, always before the worker starts. It holds the shared env file's secrets, so it takes that file's owner and mode (`640 root:docker`: the effect account reads both through the group, the worker cannot). The path is read from `LIWAN_SHARED_COMPOSE_FILE` in the shared env file, by `init-host.sh` and by `release.py` alike.
2. Fill the private env files from the templates: `LIWAN_CONTROL_ENV_FILE` (`env.production.example`), `LIWAN_CONTROL_MIGRATE_ENV_FILE` (`env.migrate.example`: the owner role's URL, `control-migrate` only), `LIWAN_VENDOR_ADMIN_ENV_FILE` (`deploy/vendor-admin/env.example`), `/etc/liwan/shared-worker.env` (`shared-worker.env.example`). `CONTROL_DATABASE_URL` in the control env file and in `shared-worker.env` carries the runtime role (`liwan_control_app`); a superuser or owner URL there is refused at start, and a service that sees `CONTROL_MIGRATION_DATABASE_URL` does not start. Generate each key with `openssl rand -hex 32`; the keys are distinct. Share the payment-token ring and current ID between the control and shared-worker env files, never with the vendor console. Set the compose variables (`LIWAN_IMAGE_TAG`, the three `LIWAN_CONTROL_*` directories, `LIWAN_SHARED_COMPOSE_FILE`, `LIWAN_SHARED_ENV_FILE`, `LIWAN_COMMERCIAL_CONTROL_NETWORK`, `LIWAN_CONTROL_EDGE_NETWORK`, `LIWAN_ADMIN_EDGE_NETWORK`) in a compose env file.
3. Validate quietly: `docker compose -f deploy/control-plane/compose.production.yml -f deploy/control-plane/compose.host-link.yml --env-file <compose env> config --quiet`. Never print the rendered config: it includes values from private env files, including keyrings.
4. Database: `... up -d control-db`, wait for healthy. Then the roles: `LIWAN_CONTROL_OWNER_PASSWORD_FILE=<private dir>/control-db-owner-password LIWAN_CONTROL_APP_PASSWORD_FILE=<private dir>/control-db-app-password deploy/control-plane/ensure-roles.sh --database liwan_control -- docker compose ... exec -T control-db psql -U liwan_control`. It creates `liwan_control_owner`, `liwan_control_app` and `liwan_control_health` (no login until environment-bringup.md A6.3), hands the database and everything in `public` to the owner, and is safe to repeat; the release runs it before every migration.
5. Migrate (as the owner role): `... --profile migrate run --rm -e CONTROL_ALLOW_EMPTY_DATABASE=1 control-migrate`. It must exit 0. A fresh
   deployment passes the declaration because this database is new; without it the migration refuses an empty database.
6. Bootstrap the owner: `... --profile admin run --rm control-admin bootstrap-owner <email> "<name>" "<reason>"`. It prints a one-time enrollment link; hand it over directly, never through chat. Then `catalog-import <version> "<reason>"`, which validates the catalog itself, and publish the catalog in the console.
7. Start the API: `... up -d control-api`. Check health (below).
8. Shared worker: install the unit (`liwan-shared-worker.service` header) before the first release and do not start it; the unit carries `ConditionPathExists=/var/lib/liwan-release/worker-permit`, the release writes that permit at its `committed` step and starts the worker, and until then systemd skips every start. After the API is up (so the internal effect certificate is in use), check `systemctl is-active liwan-shared-worker` and watch for `commercial_scheduler_tick` in `journalctl -u liwan-shared-worker`.
9. Start the console: `... up -d vendor-console`.
10. Edge: with `deploy/stack/compose.yml` loaded, the shared proxy joins `<LIWAN_CONTROL_EDGE_NETWORK>-pinned` (compose network `control_api_edge_pinned`, created by the control project: its own internal network to the control API, so the edge and the web tier share no network; the web tier stays on `LIWAN_COMMERCIAL_CONTROL_NETWORK`, compose network `control_api_web`), mounts `control-ca.pem` at `/etc/liwan-control/control-ca.pem` and serves the payment webhook from `deploy/control-plane/Caddyfile.snippet`, which `deploy/stack/Caddyfile` imports. Set `CONTROL_WEBHOOK_DOMAIN` in the shared stack env file, then recreate the proxy with `up -d` (it is a container environment variable, so a reload does not pick it up). Unset, the site answers 404 to every request, including one that an outer edge forwards with `Host: control-webhook.invalid`. The site forwards only a `POST` whose raw request URI is exactly `/v1/commercial/payment-events/moyasar`; a query string, an encoded, upper-case, merged or dotted spelling, or any other method or path answers 404 at the edge. If `control-ca.pem` is missing in `LIWAN_CONTROL_PRIVATE_DIR`, `compose up` stops with a bind-source error and creates nothing on the host. The vendor console is served by the same proxy on `ADMIN_DOMAIN` (`deploy/vendor-admin/Caddyfile.snippet`, over `LIWAN_ADMIN_EDGE_NETWORK`) and only to the client addresses in `LIWAN_ADMIN_ALLOW` (Caddy `client_ip` syntax, space separated); an empty or unset list answers 404 to everyone, and an unset `ADMIN_DOMAIN` leaves a reserved name that matches no real host. The admin site decides in this order: a Host other than `ADMIN_DOMAIN` answers 404, an address outside the allowlist answers 404, then the rate limits, then the console, which receives `X-Forwarded-For` set to the client address with the other forwarded and `X-Liwan-*` headers stripped. While the pool's maintenance marker exists both hosts answer the maintenance `503` at the edge, after those refusals and before the rate limits and the console, so a webhook posted in a release window waits for Moyasar's retry ([release/README.md](../../deploy/release/README.md), "The fence during a release"). The release starts and stops `vendor-console` together with `control-api` and refuses in `prepare` with `invalid_shared_env` when `LIWAN_VENDOR_ADMIN_ENV_FILE` is unset, not absolute or not a regular file; `NUXT_ADMIN_ORIGIN` in that file must equal `https://<ADMIN_DOMAIN>`. The DNS, outer edge route and checks for both hosts are in [environment-bringup.md](environment-bringup.md) section D.

    The Liwan instance's host is served by the same proxy on `CONTROL_PLATFORM_DOMAIN` (`deploy/control-plane/Caddyfile.platform.snippet`, over `LIWAN_CONTROL_EDGE_NETWORK`). It decides in the order of the admin site: a Host other than `CONTROL_PLATFORM_DOMAIN` answers 404, then an address outside `LIWAN_PLATFORM_ALLOW` (everyone, while it is empty), then the maintenance `503`, the rate limit and the route. Only a `POST` whose raw request URI is `/v1/liwan/events` or lower-case segments of letters, digits and hyphens under `/v1/platform/` is forwarded, unchanged because the signature covers it; everything else answers 404 at the edge. Set both variables in the shared env file and recreate `proxy`; `deploy/stack/render.py` refuses a value Caddy could not load or an address that is not public. Refused calls show in the proxy's access log with their address, without headers or body. Like the other two hosts it needs its own DNS record, outer edge route and certificate name before it answers ([environment-bringup.md](environment-bringup.md) D2 and D3 describe them). Then check it once from both sides with `curl -sS -o /dev/null -w '%{http_code}\n' -X POST https://<CONTROL_PLATFORM_DOMAIN>/v1/liwan/events`: `401` from a listed address (the control API refuses the unsigned event; `404` there means the host name, the allowlist or an events secret that is not set), `404` from any other.

    `control_api_edge_pinned` has a fixed subnet (`172.29.41.0/24`, containers from `172.29.41.128/25`) and a key and name of its own, so the first release that carries it creates it beside the old `<LIWAN_CONTROL_EDGE_NETWORK>` network and a rollback still finds that one. Nothing has to be renamed or prepared. The same release renames the web tier's proxy to `web-egress`, and `up` does not remove the container of a service that is gone. Once the release is committed, the leftovers can be removed: the container (`docker ps --filter label=com.docker.compose.service=feedback-egress`), then the networks `<LIWAN_RELEASE_PROJECT>_feedback_egress` and `<LIWAN_CONTROL_EDGE_NETWORK>`.

    Exposure decision (coordinating session, 2026-11-21, from the owner's standing rules, pending the owner's confirmation): the console is served at `admin.staging.liwanos.com` and `admin.liwan.sa` through the shared edge, behind the per-environment allowlist on top of the console's own sign-in, and closed while the allowlist is empty. This is a setting: widening or narrowing access later means changing the value of `LIWAN_ADMIN_ALLOW` and recreating `proxy`, not changing code.
11. Register the webhook URL and secret token in Moyasar (test mode first).

## Fail-closed behaviour and checks after deploy

| Missing or wrong | What happens | Check |
| --- | --- | --- |
| Any required value of group 1 (`CONTROL_DATABASE_URL`, `CONTROL_INSTALLATION_ID`, `CONTROL_SERVICE_KEY` of 32 bytes or more, the three `LIWAN_CLI_*`/`LIWAN_REPOSITORY_ROOT` paths) | the process exits at start | container exit code and logs |
| `CONTROL_HOST` not loopback without TLS key and certificate | refuses to start | start-up log |
| `ADMIN_SECRET_KEYS` unset | nobody can sign in to the console | console sign-in page answers; `bootstrap-owner` fails with "ADMIN_SECRET_KEYS ... required" |
| `ADMIN_SECRET_KEYS` malformed or repeating an id, `ADMIN_SECRET_KEY_ID` missing from it, a secret equal to a service key, or `ADMIN_ORIGIN` not the https origin of `ADMIN_RP_ID` | refuses to start | start-up log |
| `PAYMENT_TOKEN_KEYS` or `PAYMENT_TOKEN_KEY_ID` missing or invalid, or a payment ring secret reused from an admin or service key | refuses to start, even if no payment adapter is configured | start-up log |
| `ADMIN_DEV_LOGIN_EMAIL` with `NODE_ENV=production` | refuses to start | never set it |
| `CUSTOMER_COMMERCIAL_SERVICE_KEY` equal to `CONTROL_SERVICE_KEY` or shorter than 32 bytes | refuses to start | start-up log |
| `INTERNAL_EFFECT_KEY` unset | every invitation acceptance answers 503 | accept a test invitation |
| Turnstile values (both) missing or invalid | the contact form and workspace lookup answer 503; the log says "human check configuration invalid" | `POST /api/commercial/public/contact` and `POST /api/invitations/find-workspace` from the web tier |
| `LIWAN_PAYMENT_PROVIDER=simulator` in production, a missing Moyasar value, or a webhook secret under 32 bytes | the payment adapter is unavailable and payment routes fail closed; the rest of the API runs | start-up log "commercial payment adapter unavailable" |
| Mail adapter incomplete | the scheduler keeps the jobs that need no mail; notices and invitations do not go out | start-up log "commercial mail adapter unavailable" |
| Neither alert channel configured | alert rows complete as `skipped: no_channel_configured`; later configuration does not replay them | send a test event, see the Telegram message |
| Shared runtime config or registry path missing, or `LIWAN_TENANCY_MODE` not `shared` | the shared worker exits with `shared_adapter_unavailable`; the API reports shared onboarding disabled | `GET /v1/context` shows `shared_onboarding_enabled` |
| A second shared worker | not detected; jobs run twice | `systemctl` shows one unit; no container runs `shared-worker-main` |
| No valid worker permit at `/var/lib/liwan-release/worker-permit` (absent; not the root-owned file the release writes, or writable by group or other; not exactly `{"commit", "state", "at"}` with `state` `committed` or `rolled_back`) | the shared worker logs `shared_worker_release_fenced`, opens no database connection, runs no migration and exits cleanly, which `Restart=on-failure` does not restart; with the unit's condition systemd never starts it without the file. Billing, notices, provisioning and the other effects wait | `ls -l /var/lib/liwan-release/worker-permit`; `journalctl -u liwan-shared-worker \| grep shared_worker_release_fenced` |
| `LIWAN_LOCAL_WORKER_PERMIT` set for the worker | never set it on a release host: it selects another permit file for the isolated local harness (`deploy/control-plane/OPERATIONS.md`), and any launcher other than the unit would read that file instead of the host's permit | `systemctl cat liwan-shared-worker \| grep UnsetEnvironment` names the variable |

Health checks:

- Database: `docker compose ... ps` shows `control-db` healthy.
- API: `docker compose ... ps` shows `control-api` healthy (the probe calls `GET /healthz`, which includes `SELECT 1`). From the web tier network, `GET https://control-api:4187/healthz` returns 200.
- Migrate: exits 0; running it again is a no-op.
- Shared worker: `systemctl status liwan-shared-worker`; `journalctl -u liwan-shared-worker | grep commercial_scheduler_tick` shows ticks.
- Service health: the platform center overview (`/platform-center`, capability `health.read`) shows every component as running, and `systemctl list-timers liwan-service-health-alert.timer` lists the host alert timer (see Service health below).
- Console: `vendor-console` healthy; the admin host serves the sign-in page; sign in with the enrollment link.
- Webhook: from outside, `POST` to another path of the control host answers 404; `GET` of the event path answers 404; a Moyasar test event reaches the log as an accepted or a named rejection (`signature_invalid`, `merchant_mismatch`, `mode_mismatch`).
- Mail and alerts: no dry-run command exists. Use test recipients on a test customer, and one Telegram test event. Turnstile is exercised by one test contact request on an authorized deployment.
- Backup: `python3 -B -m deploy.backup.schedule control check` (see `control-plane-backup-restore.md`).

## Service health

The platform center overview (`/platform-center`, capability `health.read`) has a Services section, and a service that stops raises an attention item and a host alert. The design is `docs/superpowers/specs/2026-11-22-service-health-console-design.md`. It is read only: nothing in it starts, stops or restarts anything.

What reports, into the table `service_heartbeats` (one row per component, updated in place, no history):

| Component | Written by | When | Detail |
| --- | --- | --- | --- |
| `shared_worker` | a timer of the shared worker, independent of its job loop | at start, then every 30 s | none |
| `commercial_scheduler` | the start of the scheduler tick and between its jobs (and the end, when the failed job names changed) | at most every 30 s | tick count, last billing pass, names of the jobs that failed in the last tick |
| `payment_adapter`, `mail_adapter`, `alert_channel` | the shared worker at start-up | once per start | `available`, and the error code (never its message) when not |
| `api_payment_adapter` | the control API at start-up | once per start | the same |

A heartbeat that cannot be written is logged and never stops a tick or the worker. The worker's timer does not keep the process alive and ends on SIGTERM; a worker that is stopping writes no beat. An alert channel that is not configured at all is a choice and reports nothing.

Thresholds live in one place, the SQL function `service_health_states(at)` created by the migration: `shared_worker` is stale after 2 minutes without a beat; `commercial_scheduler` after 5 minutes without a tick, or after 2 hours while a `shared_jobs` row other than an on-demand backup (`capture`, which runs beside the tick) is `running` with an unexpired `lease_until` (the tick does not run then, the same grace as a running operation; a row left `running` by a worker that stopped renewing its lease gives no grace). The scheduler beats between its jobs, so a long tick is not mistaken for a stopped scheduler; only one job that itself runs longer than 5 minutes is; adapters are `ok` or `unavailable` as recorded and never stale. Every beat is stamped, and every read judged, with the control database's own clock (`now()`), so a host whose clock is fast or slow cannot make a dead service look alive or a healthy one stale, and the console and the host alert agree. A component that never wrote a row is `never_seen`, shown plainly and never alerted on (a fresh install, or dedicated mode without the shared worker). In shared mode (`LIWAN_TENANCY_MODE=shared`) the control API registers `shared_worker` and `commercial_scheduler` when it starts (a row dated then, never overwriting an existing beat), so a worker that never started, or cannot start, is `stale` after its threshold and alerted on, which a first shared deploy needs; the mode alone decides, not whether the runtime config is readable, because a worker that cannot start for its config is exactly the case to catch. A release shows the same: it starts the API in its private start and the worker only at `committed`, after the customer ingress is open. Dedicated mode registers nothing. The console and the host alert both read that function, so they cannot disagree. The adapters of the worker are shown as unknown while the worker is stale, and are not listed as down then: the worker is.

What is shown: the platform center overview (`/platform-center`) reads `POST /v1/platform/health` (capability `health.read`): each component's state and time since its last beat, the reason codes, the scheduler's failed job names, and the workspace and operation counts. An unreadable table fails that call alone (503). A stale or unavailable component is an attention item of kind `service_down`, ahead of the customer items, named by the component, with no customer. The scheduler's owner alert (`vendor-alerts`) skips this kind: the host timer below is the only sender of a service alert, so an unavailable adapter is announced once, and it works when the worker or the mail adapter is down.

Host alert (works with the control API and the worker both down): `deploy/control-plane/service_health_alert.py`, run every minute by `liwan-service-health-alert.timer`, asks the control database with `psql` through the role `liwan_control_health` (password only through `PGPASSFILE`), which holds `EXECUTE` on `service_health_states(timestamptz)` and no table privilege: the function is `SECURITY DEFINER` with a pinned `search_path` and revoked from `PUBLIC`, because it also reads `shared_jobs` and a table grant would expose their payloads, so the host holds no read credential for the control plane's data. The operator creates the role (step A6.3) and sends the `service_down` and `service_recovered` events of `deploy/alerts.py`, one message per transition. What it already announced is kept in `/var/lib/liwan-service-health/service-health-alert.json`; a message that no channel delivered is sent again on the next run, while one that at least one channel delivered is recorded and never repeated (that run still exits 1 and the journal names the failed channel, which is the operator's to fix: the other channel is not spammed every minute). The monitor watches itself: when it cannot read the table (database down, `psql` or the credentials missing, a timeout) the run fails (exit 1) and says so in the journal, and after 3 failed runs in a row it announces once that `health_monitor` is `unavailable` (a `service_down` message) and once when it can read again (`service_recovered`); a single failed run announces nothing, and the count is kept in the state file. While it is blind, nothing else is announced or cleared. Install and variables: the unit files and `service-health-alert.env.example` in `deploy/control-plane/`, step A6.3 of `environment-bringup.md`. It is not installed on any server yet.

Not monitored: Odoo and tenant workspaces (the existing workspace check stays as it is), the edge and TLS, the database, the AI service, the ordinary worker of dedicated mode, whether the payment provider or the SMTP server answers (only whether the adapter was built), disk and backups (`deploy/alerts.py` covers them).

First action by state: `stale` worker or scheduler: `systemctl status liwan-shared-worker`, then `journalctl -u liwan-shared-worker`; a long backup, restore or provision legitimately holds the scheduler (up to 2 hours), and a release in progress stops the worker by design until its `committed` step. `shared_worker_release_fenced` at any other time means no valid permit, which only the release command writes ([release/README.md](../../deploy/release/README.md), "Refusals of the fence"): never create one by hand. `unavailable` adapter: read the one log line at start-up (`commercial payment adapter unavailable`, `commercial mail adapter unavailable`, `telegram alert channel unavailable`) and fix the environment variable it names, then restart the worker (or the API for `api_payment_adapter`).

## New workspace creation

The shared worker creates a tenant database through the provision effect in four parts, in order:

1. Copy the sealed tenant template of the served release (`CREATE DATABASE ... TEMPLATE`, about a second) and its filestore. The release builds the template in its `opened` phase, before it writes the worker permit; the rules are in [the release command](../../deploy/release/README.md#tenant-template). When the template is missing (the release's build failed, or the served release is the first one that carries templates) the effect builds it first by the same script, and that one provision takes the install time (minutes).
2. Tenant steps, each an Odoo shell in its own container: the AI state, the database's own identity together with the policy, the administrator password, the administrator and company.
3. The job's own read-back of the result, then the worker pass `onboarding-reconcile` reads the tenant back a second time, independently, before it publishes the route. Both are several Odoo shells. The second one is what separates "job verified" from "first fulfillment" in the job feed (27 seconds on staging on 2026-12-03); it is a check, not idle time, and the scheduler step runs right after it in the same pass.
4. The commercial scheduler step of the same pass starts the first fulfillment.

A provision that stays in step 1 for minutes is building the template: `journalctl -u 'liwan-effect@*'` shows one instance (the network gate, `liwan-effect-network@*`, never runs a provision), and `docker ps` shows `<project>-effect-<attempt>-install`. The next provision copies.

## Moving an existing host to the keyring (once, before the release that applies schema_086.sql)

[`schema_086.sql`](../../apps/control-plane/src/migrations/schema_086.sql) labels every stored authenticator secret and AI provider key `k1`. On a host that already runs, before that release starts the new control plane, edit the env file: set `ADMIN_SECRET_KEYS=k1:<the current ADMIN_SECRET_KEY value, unchanged>` and `ADMIN_SECRET_KEY_ID=k1`, and delete `ADMIN_SECRET_KEY`. With any other id or secret every authenticator sign-in and every AI key delivery fails. A secret that contains a comma cannot enter the ring unchanged: the comma is the list separator, so the control plane refuses to start (or reads the text after the comma as another key). Such a host cannot keep its stored values under that secret and must re-enrol its authenticators and re-enter the AI provider keys under a new secret.

## Rotating the admin keyring

The authenticator secrets (`vendor_totp.secret_box`) and the platform AI provider keys (`ai_provider.api_key_sealed`) are sealed under the `ADMIN_SECRET_KEYS` ring; each stored value names the key id that sealed it. To rotate:

1. Add the new key to `ADMIN_SECRET_KEYS`, set `ADMIN_SECRET_KEY_ID` to its id, and restart every process that reads the env file together.
2. Run `docker compose ... --profile admin run --rm --entrypoint node control-admin --import tsx src/reseal-main.ts` (the control-plane image has no npm; from a host checkout, `npm -w apps/control-plane run reseal`). It opens each value under the id it names, writes it under the current id and prints `{by_key_id, opened, failed}` separately for `admin` and `paymentTokens` (no secret); it exits non-zero unless every value opens and ends under the current id. A rerun changes nothing.
3. Take a fresh backup, remove the retired key from the ring, restart, and run the same command with `--check` (from a host checkout, `npm -w apps/control-plane run reseal -- --check`). It fences writes to all sealed columns while checking. It fails if any value cannot be verified under its ring or names a non-current key. A pass is the proof that the retired key is no longer needed by the live database; a database dump taken earlier still needs it.

## Sealing and rotating payment tokens

Before the release rehearsal, supply `PAYMENT_TOKEN_KEYS` (`id:secret,id:secret`, each secret at least 32 bytes) and
`PAYMENT_TOKEN_KEY_ID` through the private control and shared-worker env files, and for the release that applies the sealing
migration also through the migrate env file (`LIWAN_CONTROL_MIGRATE_ENV_FILE`): `control-migrate` reads the ring from its
own environment, and only when it finds a text token to seal, so both its rehearsal and its real run need it there.
Use the same dedicated ring and current ID
in the API, workers, migrator and reseal command. The local harness writes its synthetic ring only on first initialization;
for an older local runtime add a new ring to its private `runtime.env` once without replacing the file or its other keys.

Only the one-shot Node migrator (`control-migrate`, or `npm -w apps/control-plane run migrate`) can apply the
payment-token migrations. Do not apply their SQL files directly. They replace `payment_methods.provider_token` in place
and seal `payload.token` on pending `payment_token.delete` jobs in `commercial_outbox`.
Run them on the served database only while the old API and workers are stopped, after draining writes and taking the backup.
The release command rehearses on a restored copy first and runs the actual migration in its maintenance window. If a migration
rolls back, no rows are converted. After it commits, an image-only rollback is not safe: the previous application cannot read
or write the sealed format. Restore and reconcile the pre-migration backup instead. Old backups and retained WAL may still
contain plaintext; protect and expire them under the existing retention policy.

To rotate, add a new secret under a **new** ID in both env files. Stop and drain every writer before changing
`PAYMENT_TOKEN_KEY_ID`. Restart them with the same new current ID and both old and new keys still configured. The
token lock serializes concurrent saves, and each writer checks fingerprints under every configured key. An old-only writer
cannot recognise a newer key's fingerprint, so every writer must hold the full ring before any current ID changes.
Do not use mixed-current operation as a rolling cutover protocol. The lock is a domain-separated hash, not keyed to the
ring. An observer of `pg_locks` could correlate reuse of a guessed token. This depends on high-entropy provider tokens; the adapter accepts opaque values and does not verify entropy.

Before reopening ingress or starting workers, run a read-only verification against the migrated database under the effective
configuration for each reader. For a Compose deployment, use the same Compose files and project, with the private control
env file that the API and container worker receive:

```sh
docker compose ... --profile admin run --rm --entrypoint node control-admin --import tsx src/reseal-main.ts --check
```

For the host worker, run `npm -w apps/control-plane run reseal -- --check` from the deployed checkout in a one-shot
process with the worker's private environment and its routable loopback database URL. If the worker's env file omits the
admin ring, supply the matching `ADMIN_SECRET_KEYS`, `ADMIN_SECRET_KEY_ID`, `ADMIN_RP_ID` and `ADMIN_ORIGIN` to that
one-shot process only. Do not override the reader's payment ring and never copy its values into logs or command-line arguments.
Require success for each effective reader configuration. If there are no payment boxes, a successful empty census does not
prove the key bytes match; provision the same ring from the same secret store. The release driver does not pause for
this verification. The operator must keep ingress and workers fenced and run it between migration and reopening.
If erasure reports `payment_token_key_unavailable`, or the token-deletion worker logs `payment_token_delete_deferred`
with that code, restore the named key before retrying; the box is preserved. For `payment_token_operator_required`, the
remaining workspace erasure continues but the card stays inactive and sealed. Restore the correct key and retry vendor
card removal for the named method. If recovery is impossible, an authorized operator must explicitly accept that the
provider token cannot be deleted and arrange audited manual clearing of the inactive card's box and fingerprint. Never
clear either automatically on an authentication failure in the workspace erasure step.

A token-deletion job whose box cannot authenticate under a configured key fails with `payment_token_unreadable`: it strips
the outbox box and clears the removed card's token and fingerprint. A job the provider keeps refusing is given up the same
way after twelve tries or a day. A job no worker here has an adapter for is never stripped, because another deployment may
still delete its token: after 24 hours the scheduler audits it once (`payment_token.delete_adapter_unavailable`) and leaves
it pending and sealed. A pending job that carries no token fails with `token_absent` and leaves the removed card sealed.
The vendor attention item lists each unresolved job with its id, provider and reason, never the token; follow up at the
provider from that item.

To reseal, use the same Compose or host command without `-- --check` and with the same two rings. It updates each saved
card's box and fingerprint atomically and reseals pending deletion boxes. Run the same command with `--check`
and require success before removing a retired key: all saved and pending deletion boxes must open under the current ID, and
saved fingerprints must match. Take a fresh backup, remove the retired key from the live rings, restart, and repeat the
check. Retain the old key in the operator's secret store for backups made before resealing.

## Upgrade

1. Capture a fresh point with the private control backup environment loaded on the operator host. Use the
   explicit capture command below from the release checkout. The daily scheduler can return success when today's
   point already exists. Use a new private receipt path outside the work directory and the release's configured
   PostgreSQL connection. The example uses the offsite store.

   ```sh
   umask 077
   receipt="$(mktemp /var/tmp/liwan-before-upgrade.XXXXXXXX)" || exit 1
   python3 -B -m deploy.backup capture --control-plane --kind hourly \
     --db-name "${LIWAN_CONTROL_BACKUP_DB_NAME:?}" --pg-dump "${LIWAN_CONTROL_BACKUP_PG_DUMP:?}" \
     --work-root "${LIWAN_CONTROL_BACKUP_WORK_ROOT:?}" --pg-host "${LIWAN_CONTROL_BACKUP_PG_HOST:?}" \
     --pg-port "${LIWAN_CONTROL_BACKUP_PG_PORT:?}" --pg-user "${LIWAN_CONTROL_BACKUP_PG_USER:?}" \
     > "$receipt" || exit 1
   ```

   Stop on a hold, an error, a missing `artifact_ref` or a receipt whose `status` differs from `captured`.
   Retain this exact receipt. Pass its `artifact_ref` JSON to the [control restore drill](control-plane-backup-restore.md#test-the-restore)
   with `--artifact-ref` and verify a fresh isolated restore before migrating. Do not select a newer upload by time.
2. Build and tag the new images; set `LIWAN_IMAGE_TAG`.
3. Roles, then migrate first: `ensure-roles.sh` as in the first deployment, then `... --profile migrate run --rm control-migrate` (no empty-database declaration: this database is
   served and must sit on a version the new build knows, or be older than its newest migration). This order applies only
   to backward-compatible schema changes. For a breaking migration, including payment token sealing, stop and drain the
   API and workers before migrating. Migrations are advisory-locked. The release command runs
   the same migration on a restored copy of the control backup before it stops anything (`release/README.md`, "Rehearsal
   of the control migration"). The API, the workers and the admin CLI never migrate: startup requires exactly the migration history shipped in their build. A clean older history exits with `control database is at <v>, this build needs <n>: run control-migrate`. Unknown/newer recorded versions or holes refuse startup without suggesting that migrator; use a matching build or restore its consistent matching snapshot.
4. Stop the scheduler cleanly: `systemctl stop liwan-shared-worker`. It stops claiming work, finishes the mail in flight and exits (`TimeoutStopSec=300`). Do not kill it. If it does not exit, wait; a repeated stop is harmless.
5. Update the code the unit runs (`/opt/liwan/current`), then recreate the API: `... up -d control-api` (30 seconds to drain), then `up -d vendor-console`.
6. Start the scheduler again: `systemctl start liwan-shared-worker` (the unit starts only while the release permit exists). Only one scheduler runs at any time, and during steps 4 and 5 none does: renewals, notices and refunds wait and then run, nothing is lost.
7. If the ordinary worker is in use (dedicated mode only), stop it first with `docker compose stop control-worker`; it finishes the running operation (grace up to 2 hours) and never aborts one.

## Database roles

Three roles (`deploy/control-plane/control-roles.sql`, converged by `ensure-roles.sh`), and `liwan_control` stays the bootstrap superuser for tooling (`psql` inside `control-db`, `pg_dump`, creating and dropping databases):

| Role | Holds | Used by |
| --- | --- | --- |
| `liwan_control_owner` | owns the database and every object in `public`; login, no superuser, createdb, createrole, replication or bypassrls | `control-migrate` and the restore session only |
| `liwan_control_app` | login, owns nothing; `SELECT, INSERT, UPDATE, DELETE` on tables (`SELECT` only on `schema_migrations`), `USAGE` on sequences, `EXECUTE` on functions, no `TRUNCATE`, `REFERENCES` or `TRIGGER` | `control-api`, `control-worker`, `liwan-shared-worker`, `control-admin` |
| `liwan_control_health` | `EXECUTE` on `service_health_states` only; `NOLOGIN` until the operator sets a password | the host alert timer |

The runtime role cannot create, alter or drop a table, disable a trigger or replace a guard function, and cannot write the migration record. The grants and default privileges that give it that are a migration (the runtime grants migration), so every database the migrations build carries them. The one `SECURITY DEFINER` function, `service_health_states`, is owned by the owner role, pins its `search_path` with `pg_temp` last and is not executable by `PUBLIC`.

Converting a host whose control database predates the roles (staging) is in place, with no wipe and no dump: before the release, put the two password files in the private directory (`init-host.sh`), write `LIWAN_CONTROL_MIGRATE_ENV_FILE` and set `LIWAN_CONTROL_MIGRATE_ENV_FILE` in the environment file, and put the runtime role's URL into `CONTROL_DATABASE_URL` of the control env file and `shared-worker.env` (the build still serving keeps the superuser URL it started with). The release then moves the ownership while that build serves (`ensure-roles.sh`, harmless to it), and the migration applies the grants.

## Rollback

- Images: set the previous `LIWAN_IMAGE_TAG`, recreate API and console, restart the unit on the previous code. Migrations are not reversed. Image-only rollback is eligible only when the previous build ships the same complete migration history (for example a web-only handover). Otherwise restore and reconcile the matching pre-migration snapshot below before starting any previous API, worker or admin CLI; never direct an old writer to a newer schema.
- The release that introduced the roles (the runtime grants migration) is one-way. The rollback restores the snapshot taken after the roles moved the ownership, and the previous build connects as the superuser: put the superuser URL back by hand in the control env file and `shared-worker.env` before it starts. Later releases roll back as above, with the runtime role.
- Database: restore the pre-upgrade backup with `deploy/control-plane/restore_control_plane.py` and follow the reconciliation in `control-plane-backup-restore.md`.
- Never run `docker compose down -v`: it deletes `control_db_data`.

## While the control plane is down

| Component down | Tenants see | Vendor sees |
| --- | --- | --- |
| API | Existing workspaces keep working (R5: the product runs without the control plane). The subscription page, upgrade, payment start, contact form and invitation acceptance answer an error. | The console answers 503. Moyasar retries the webhook; payments are re-read once the API is back. |
| Shared worker | Workspaces work. Suspensions, renewals, notices and refunds are not applied and no mail or alert goes out, until it returns; then they run in order. Registry changes made by the API are not pushed to Odoo. A release does the same from its quiesce until `committed`: the permit is absent and these wait for it. | Console works; scheduler lag is visible by the missing `commercial_scheduler_tick`. |
| Database | Same as the API, and the worker retries on transient errors. | Console 503. Restore from backup if the volume is lost (RPO one hour, RTO four hours, owner decision 2026-11-06). |
| Console only | No effect. | No console; the API, billing and alerts continue, and Telegram and email alerts still arrive. |

Tenant registry recovery without the control plane is in `deploy/shared/README.md` (`registry-recover.mjs`).

## What this change could not do

These live in files outside this change's ownership and are listed with the exact edit each needs.

1. `deploy/ci/image.sh`: done. The `image` stage of CI builds this image with every other production image, from the `builds` list of `deploy/production-images.json` (`deploy/image_pins.py --print-builds`, the same list `deploy/ci/publish.sh` pushes). After `smoke_started vendor-admin` it runs the image's own check offline: `docker run --rm --name liwan-ci-<run id>-control-plane --network none -w /app --entrypoint sh liwan-control-plane:ci-<run id> -c 'python3 -B tools/catalog_check.py --root .'`. That is the catalog check and nothing else: no probe imports the service's own TypeScript in this stage. It runs there because a catalog is imported and published only after `tools/catalog_check.py` passes (`runCatalogCheck` in `apps/control-plane/src/shared/catalog-check.ts`; the production Compose file sets `LIWAN_REPOSITORY_ROOT=/app`), so the release's `catalog-sync` runs that check inside this image, and release .12 rolled back with `catalog_sync_failed` when the check imported a module the image had not copied.
2. `deploy/OPERATIONS.md`: add a link to this runbook next to the control plane backup section.
3. `deploy/ci/static.sh` already runs `python3 -B -m unittest deploy/control-plane/test_*.py`, which picks up `test_production_compose.py`. No change needed.

## What the owner must provide

- Domains and DNS: the admin host (`ADMIN_DOMAIN`: `admin.staging.liwanos.com`, `admin.liwan.sa`), the webhook host (`CONTROL_WEBHOOK_DOMAIN`: `hooks.staging.liwanos.com` and `hooks.liwan.sa` are suggestions until DNS exists), the outer edge routes and TLS for both (`environment-bringup.md` section D), the operator addresses for `LIWAN_ADMIN_ALLOW` (space separated, never commas), and the owner's confirmation of the vendor console exposure decision. Once the Liwan instance has a server of its own: the host for `CONTROL_PLATFORM_DOMAIN` and that server's reserved public address for `LIWAN_PLATFORM_ALLOW`.
- A private CA and the control API certificate (SAN `control-api`) and the effect channel certificate (SAN `control-host.internal`).
- A container registry account, so the three images can be published and pinned by digest.
- Secrets from the operator's store: the database password, `CONTROL_SERVICE_KEY`, `CUSTOMER_COMMERCIAL_SERVICE_KEY`, the `ADMIN_SECRET_KEYS` and `PAYMENT_TOKEN_KEYS` rings, `INTERNAL_EFFECT_KEY`, the Moyasar keys and webhook secret, the Turnstile keys, SMTP credentials, the Telegram bot token and chat id.
- The Cloudflare Turnstile site key and secret for the contact form and workspace lookup.
- The decision to publish a loopback database port for the host-run shared worker (`compose.host-link.yml`), or to move the worker's database access another way.
