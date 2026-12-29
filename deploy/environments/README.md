# Environments: staging, production and local

## Host roles versus current templates

The [approved topology of 2026-12-29](../../docs/operations/environment-bringup.md#liwan-topology) is ARM Jeddah for company
Odoo/web, unified staff UI and primary CP in separately protected services; production x86 Jeddah for customers and their
local executor only; staging x86 Jeddah for on-demand isolated test CP/acceptance; existing Riyadh storage for encrypted
DB/files/config and CP recovery backups of those Saudi roles. The complete public 24-hour visitor flow is planned beside
the website at OVH in isolated services, subject to concrete cost/provider, privacy/transfer, limits, purge and logging
gates. Every customer and trial keeps separate DB/files. No vendor payload enters a
customer image, and no new resource or production operation is approved here.

The tables below describe the current **co-located templates** and their local networks/paths. “The env file is the only
per-environment input” applies to that implementation, not to a completed CP/executor split. Do not apply these templates
unchanged to the separated target, expose local CP database ports across hosts or copy CP secrets to a customer runtime.
A role-specific implementation and verified recovery are prerequisites to an authorized transition. Existing protected staging trials block destructive drain/idle stop until actual expiry and cleanup. Staging can then
return to authorized on-demand use. A standalone destination needs separate packaging/configuration and acceptance; no
hosting selector/transport is established here. Keep one new-admission destination and stable entry/CRM API delivery. Only
registration email/mobile plus demo source may reach ARM CRM; the current broader intake/lifecycle mechanism still needs
narrowing and verification. Old sessions drain in place. Never clone/migrate trial DBs or fall back into customers; paid
conversion creates a new clean Saudi workspace. Company/commercial/customer/primary-CP data stays Saudi-only.

Every environment runs the one stack definition in `deploy/stack/`. The env file is the only per-environment input.

| Project | Files, in order |
| --- | --- |
| Shared stack | `deploy/stack/compose.yml` (a template, rendered by `deploy/stack/render.py`), `deploy/stack/Caddyfile`, `deploy/stack/odoo.conf.template` |
| Control plane | `deploy/control-plane/compose.production.yml`, `compose.host-link.yml` |
| Shared worker | `deploy/control-plane/liwan-shared-worker.service`, which reads `shared-worker.env.example` (the same values as the control-plane env, see that file). The worker has no docker access: it reaches the tenant effects through `liwan-effect.socket` and `liwan-effect@.service` in the same folder, which run as the `liwan-effect` account, the only `docker` member (see the bring-up guide, A3 and A6). The unit starts only while the release permit `/var/lib/liwan-release/worker-permit` exists (`ConditionPathExists`, with `RequiresMountsFor=/var/lib/liwan-release`); the release command alone writes it ([release/README.md](../release/README.md)) |

Render without starting anything (the stack toggles below are read from the env file; `sizing.env` beside the rendered
file carries the values of `deploy/odoo_sizing.py`):

```sh
python3 -B -m deploy.stack.render <env file> > /tmp/liwan-compose.yml
docker compose --project-directory deploy -f /tmp/liwan-compose.yml --env-file <env file> \
  --env-file <sizing.env> config --quiet
```

`deploy/stack/test_golden.py` renders staging and production and compares them with the captured render of the five
layered files the stack replaced (`deploy/stack/golden/`); `golden/deltas.json` lists every intended difference.

`staging.env.example` and `production.env.example` declare the same variable names; `local.env.example` is the same
set with loopback values and both stack toggles off, for a developer machine or an acceptance harness. Copy one to a root-only file
(mode 0600, outside the checkout) and replace every `REPLACE_WITH_...` value. Local Compose also requires both Odoo inputs:

```dotenv
LIWAN_SECRET_KEYS=k1:<URL-safe base64 of 32 random bytes>
LIWAN_SECRET_KEY_ID=k1
```

Replace the angle-bracketed placeholder on the host. Nothing in the repository is a secret. `test_environments.py` renders both projects with both templates and fails when the
staging rendering differs from production anywhere except the variables marked "differs" below.

Two other env files stay separate, because the services read them directly: the control-plane env
(`control-plane/env.production.example`, path in `LIWAN_CONTROL_ENV_FILE`) and the vendor console env
(`LIWAN_VENDOR_ADMIN_ENV_FILE`). Both exist once per environment and carry that environment's own secrets.

## Rules

- Staging has no real customer data. Use test-mode payment and SMS keys only. It runs on the x86_64 host
  `liwanos-staging-x86` (owner decision 2026-12-17: staging and production are x86_64), apart from production, and follows the highest `release/19.0.X.Y.Z` tag. It waits for the
  builds that the release tag starts (each host requires its own platform). A release tag builds amd64 and arm64 in two native jobs, and staging and customers stay on amd64; use one release tag per commit; nothing follows
  `main`. Production applies only the tag its job command names (`release.py run --environment production --tag <tag>`);
  it never takes the highest tag by itself.
- The staging proof is built: the environment that serves a release signs `{tag, commit, releaseDocumentDigest,
  environment, at}` with its own Ed25519 key and publishes `/_liwan/release-proof/<commit>.json` from
  `LIWAN_RELEASE_PROOF_DIR` through the edge route of `deploy/stack/Caddyfile`. The requirement follows the tag policy,
  not the environment name: with `LIWAN_RELEASE_TAG_POLICY=explicit` — production — the pair
  `LIWAN_RELEASE_REQUIRE_PROOF_URL` and `LIWAN_RELEASE_PROOF_PUBLIC_KEY` is required and the run refuses
  `invalid_config` without it, then refuses a candidate staging did not sign as `staging_proof_missing` or
  `staging_proof_invalid`, before anything stops; the explicit staging root uses `highest`, signs without waiting on another host and refuses either incoming proof pair.
  Configure the role in the protected release file only
  ([release/README.md](../release/README.md); setup row A4.7a of
  [environment-bringup.md](../../docs/operations/environment-bringup.md)). The proof establishes that the signing
  environment served that tag, commit and release document; it does not establish that staging passed its checks, and
  the owner still confirms that before «انشر على الإنتاج».
- Each environment reads releases with its own read-only GitHub credentials (`LIWAN_GHCR_READ_USER`,
  `LIWAN_GHCR_READ_TOKEN`, optional `LIWAN_GITHUB_READ_TOKEN`; see `deploy/release/README.md`). Production holds its own
  read token, different from staging, so a leak on one host never reaches the other.
- No code or compose file tests which environment it runs in. A difference between environments is a variable or a stack toggle.
- Every long-running container carries a memory limit and the sizing plan reserves each one
  ([odoo-sizing.md](../../docs/operations/odoo-sizing.md)): on the production and staging x86 server (`e5_6ocpu_48g`, 6 OCPU / 48 GB,
  no swap) Odoo is limited to 10 GB and reserved 7.5 GB (nine workers, the most one instance runs), PostgreSQL gets 17 GB, the edge
  proxy gets 1216 MiB (`GOMEMLIMIT=1064MiB`, sized for 4,000 addresses from the 18 rate zones in `deploy/stack/Caddyfile` and the
  three commercial snippets mounted under `/etc/caddy/commercial/` in `deploy/stack/compose.yml`:
  `deploy/control-plane/Caddyfile.snippet`, `deploy/vendor-admin/Caddyfile.snippet` and
  `deploy/control-plane/Caddyfile.platform.snippet`), and the reservations leave 13.5 GB free (the figures are computed in [odoo-sizing.md](../../docs/operations/odoo-sizing.md)). PostgreSQL and
  the control database are protected from the out-of-memory killer (`oom_score_adj: -900`); live Odoo is `500`, and `restore-db`,
  `restore-odoo`, `tenant-storage` and `tenant-storage-egress` (retryable work, `800`) are killed before it.
  Staging uses the same profile as production, so it behaves like it. The old Arm staging host (12 GB, 4 GB of swap, also hosting
  the Openship panel and its edge) still runs `staging_12g`, over-committed by design within the swap and building no images
  (row A3.5 of [environment-bringup.md](../../docs/operations/environment-bringup.md)); that profile goes when the host is deleted.
- Production and staging sit behind the Openship edge on their own host: that edge runs with host networking, owns 80 and 443,
  terminates TLS (production: `liwanos.com` and `*.liwanos.com`) and forwards over HTTP to
  `127.0.0.1:18080`, where the stack's Caddy publishes on loopback only. Caddy believes the edge's `X-Forwarded-For`
  and nothing else (`LIWAN_TRUSTED_PROXIES`, the gateway of the pinned `edge` network), so every rate-limit zone still
  keys on the real client and a header the client sends cannot change it
  ([edge-rate-limit.md](../security/edge-rate-limit.md#shared-edge-behind-an-outer-edge)). The three `LIWAN_EDGE_*`
  variables stay required so a local acceptance stack can publish the same compose set on other ports.
- The owner cancelled the development server environment on 2026-11-21 (see
  [integration-rules.md](../../docs/agents/integration-rules.md)); staging and production are the only server environments.
  Bring-up: [environment-bringup.md](../../docs/operations/environment-bringup.md).

## Variables

Where a value comes from: **owner** (typed once), **host** (generated on the host, never copied between
environments), **release** (written by the release path), **fixed** (the same in both).

`LIWAN_RELEASE_PROOF_DIR` above is the only proof key this file carries: the signing key, the pinned public key and the
proof URL are release config keys (`/etc/liwan-release/<env>.env`), and
[release/README.md](../release/README.md) "Config" owns all four rules.

| Variable | Meaning | Staging shape | Production shape | Source | Differs |
| --- | --- | --- | --- | --- | --- |
| `LIWAN_IMAGE_TAG` | Tag of the images the stack runs | the release tag served by that environment | the release tag | release | no |
| `ODOO_COMMIT` | Pinned Odoo revision, from `deploy/odoo/ODOO_COMMIT` | same | same | release | no |
| `LIWAN_EDGE_BIND` | Address the stack's Caddy publishes on, required; the release's ingress probe connects to it directly, never through DNS or an outer edge | `127.0.0.1` | `127.0.0.1` | fixed | no |
| `LIWAN_EDGE_HTTP_PORT` | Published HTTP port, required | `18080` | `18080` | fixed | no |
| `LIWAN_EDGE_HTTPS_PORT` | Published HTTPS port, required | `18443` (loopback; nothing listens behind it) | `18443` (same) | fixed | no |
| `LIWAN_EDGE_SUBNET` | Subnet of the pinned `edge` network. Docker gives its gateway the first address, which `LIWAN_TRUSTED_PROXIES` must name as a `/32`. A second stack from this compose file on the same Docker host needs a different value, or the pools overlap and the network fails to create; `172.29.40.0/24` and `172.29.41.0/24` are taken by the control plane | `172.29.50.0/24` | `172.29.50.0/24` | fixed | no |
| `LIWAN_TRUSTED_PROXIES` | Outer edge Caddy trusts for `X-Forwarded-For`, as the `edge` network gateway; empty trusts nothing | `172.29.50.1/32` | `172.29.50.1/32` | fixed | no |
| `LIWAN_SITE_SCHEME` | Scheme prefix of the restore and relay site addresses (`DOMAIN` carries its own); `http://` puts them on :80 with the tenant sites | `http://` | `http://` | fixed | no |
| `LIWAN_AUTO_HTTPS` | Caddy `auto_https` mode; `off` when an outer edge terminates TLS | `off` | `off` | fixed | no |
| `DOMAIN` | Site-address list of the tenant edge: base domain and wildcard (`http://` when an outer edge terminates TLS) | `http://<env>.<base>, http://*.<env>.<base>` | `http://<base>, http://*.<base>` | owner | yes |
| `LIWAN_PROSPECT_HOST` | Public marketing, find-workspace and payment-return host; also the Host and TLS name the release's ingress probe sends to the published listener ([release/README.md](../release/README.md), "The fence during a release") | `app.<env>.<base>` | `app.<base>` | owner | yes |
| `NUXT_CUSTOMER_COMMERCIAL_PUBLIC_ORIGIN` | Public origin of that host | `https://app.<env>.<base>` | `https://app.<base>` | owner | yes |
| `LIWAN_RESTORE_DOMAIN` | Base domain under which Caddy serves the restore sites `*.restore.<value>`; equal to the control plane's `domainSuffix`, so tenant hosts are `<slug>.<value>` (`w<hex>` for a company the team creates) and restore hosts `r<hex>.restore.<value>` | `<env>.<base>` | `<base>` | owner | yes |
| `LIWAN_RESTORE_ALLOW` | Operator allowlist (`client_ip` syntax) for restore hosts; empty answers 404 | empty | empty | owner | no |
| `LIWAN_TIKTOK_RELAY_HOST` | TikTok relay host; empty disables it | empty | empty or the relay host | owner | no |
| `CONTROL_WEBHOOK_DOMAIN` | Host of the payment webhook site; the edge forwards only `POST /v1/commercial/payment-events/moyasar` there. Empty (or unset) means the reserved name `control-webhook.invalid`: nothing is exposed | empty until its DNS and edge route exist (staging and production only) | empty until its DNS and edge route exist | owner | no |
| `ADMIN_DOMAIN` | Host of the vendor console, served by the shared edge. Empty means the reserved name: nothing is exposed | empty until its DNS and edge route exist (staging and production only) | empty until its DNS and edge route exist | owner | no |
| `LIWAN_ADMIN_ALLOW` | Operator allowlist (`client_ip` syntax: CIDRs or bare addresses, space separated, never commas; one malformed entry stops Caddy from loading its whole configuration, so validate before recreating `proxy`, see `docs/operations/environment-bringup.md` D4) for the vendor console host, on top of the console's own sign-in; empty answers 404 to everyone. Change it and recreate `proxy` | empty | empty | owner | no |
| `CONTROL_PLATFORM_DOMAIN` | Host the Liwan instance calls this control plane through when it runs on a server of its own; the edge forwards only `POST /v1/liwan/events` and `POST /v1/platform/**` (without `/v1/platform/ai-provider*`) there. Empty (or unset) means the reserved name `control-platform.invalid`: nothing is exposed. The render refuses a value that is not one hostname or that another site of the edge already has | empty | empty until the Liwan host exists, then `platform.<base>` | owner | no |
| `LIWAN_PLATFORM_ALLOW` | The Liwan host's public address, the only one that host answers (`client_ip` syntax: CIDRs or bare addresses, space separated, never commas); everyone else, and everyone while it is empty, gets 404. The render refuses a malformed, `/0` or non-public entry, because one bad entry stops Caddy for every tenant. It is not the value of the control plane's `PLATFORM_API_ALLOWED_ADDRESSES`, which names the edge network's container range ([control-plane-deployment.md](../../docs/operations/control-plane-deployment.md) "Reaching the control plane"). Change it and recreate `proxy` | empty | empty until the Liwan host exists | owner | no |
| `DB_NAME` | Name of the base database | a test name (`liwan_staging`) | the production name | owner | yes |
| `DB_PASSWORD` | Password of the `odoo` runtime role (no superuser; Odoo, its release run and pgbouncer connect as it); the `db` init script creates the role from it on a fresh volume | generated | generated | host | yes |
| `DB_ADMIN_PASSWORD` | Password of the `postgres` admin role, the image bootstrap superuser used by release and lifecycle tooling only; it reaches the `db` and `restore-db` services and no other service | generated | generated | host | yes |
| `LIWAN_SHARED_PROXY_TOKEN` | Trust token between the edge tier and the guard | generated | generated | host | yes |
| `LIWAN_SESSION_KEYS` | Session signing keyring: a JSON object mapping key id to a secret of at least 32 bytes, in single quotes in the env file, e.g. `'{"k1":"<secret>"}'`; it must contain `LIWAN_SESSION_ACTIVE_KID` | generated | generated | host | yes |
| `LIWAN_SESSION_ACTIVE_KID` | Key id used for new sessions | `k1` | `k1` | owner | no |
| `NUXT_CUSTOMER_COMMERCIAL_CONTROL_URL` | HTTPS URL of the control plane API; the certificate SAN is `control-api` and no `control.*` host exists ([control-plane-deployment.md](../../docs/operations/control-plane-deployment.md) "Reaching the control plane") | `https://control-api:4187` | `https://control-api:4187` | fixed | no |
| `CUSTOMER_COMMERCIAL_ISSUER` | Issuer name the web tier signs with, different from `CONTROL_INSTALLATION_ID` | `liwan-web` | `liwan-web` | fixed | no |
| `CUSTOMER_COMMERCIAL_SERVICE_KEY` | Web tier signing key, equal to the control-plane value | generated | generated | host | yes |
| `NUXT_AI_SERVICE_URL` | Address of the AI service as the web tier reaches it; empty hides `/ai` | `http://ai:8600` | `http://ai:8600` | fixed | no |
| `AI_EGRESS_HOSTS` | Hosts `ai-egress` allows besides the platform chat providers, whose hosts the ai service publishes itself: an internal endpoint (a self-hosted Ollama), the embedding host when `AI_EMBEDDING_PROVIDER` is set, the Sentry host when a DSN is set. Comma separated `host`, `.domain` or `host:port` | empty | empty | owner | no |
| `AI_SERVICE_TOKEN` | Shared token the web tier sends to the AI service (at least 24 characters); generated by `deploy/ai/ensure_secrets.sh` | generated | generated | host | yes |
| `AI_TOKEN_KEY` | Key the web tier alone uses to open AI tokens that carry phone numbers and emails; generated by `ensure_secrets.sh` | generated | generated | host | yes |
| `NUXT_FEEDBACK_INTAKE_URL` | The vendor's Helpdesk intake for the in-product feedback form, an `https` address on port 443 (the render refuses anything else); its host is the only one `web-egress` lets `web` reach for it; empty means the form is not offered and the proxy does not allow the host | empty, or the vendor's test intake | owner | owner | yes |
| `LIWAN_FEEDBACK_KEYS_DIR` | Host directory of the intake keys file, owned by uid 1000 and mounted read-only into `web` alone at `/etc/liwan-feedback`; unset mounts a directory inside the release checkout | `/srv/liwan-staging/state/feedback-keys` | `/srv/liwan/state/feedback-keys` | host | yes |
| `NUXT_FEEDBACK_INTAKE_KEYS_FILE` | The keys file as `web` reads it: owned by uid 1000, mode 0400 | `/etc/liwan-feedback/keys.json` | `/etc/liwan-feedback/keys.json` | fixed | no |
| `NUXT_PLATFORM_CENTER_CONTROL_URL` | On the Liwan instance only: the address of the customers' control plane, `https://<CONTROL_PLATFORM_DOMAIN of that host>`. Empty hides the platform center | empty | empty | owner | no |
| `NUXT_PLATFORM_SERVICE_ISSUER`, `NUXT_PLATFORM_SERVICE_KEY` | On the Liwan instance only: the pair its platform center signs with, equal to `PLATFORM_SERVICE_ISSUER` and `PLATFORM_SERVICE_KEY` of that control plane; the key is a secret of at least 32 bytes | empty | empty | host | no |
| `NUXT_PLATFORM_CENTER_PROXY_URL` | On the Liwan instance only: `http://web-egress:3128`, the way out of `web`. With it set, the render requires `NUXT_PLATFORM_CENTER_CONTROL_URL` to be an `https` address on port 443 and adds its host to the proxy's list. Empty means direct calls, for a control plane on the same host | empty | empty | owner | no |
| `LIWAN_SECRET_KEYS` | Odoo master keyring: comma-separated `id:secret` pairs, each secret URL-safe base64 of at least 32 bytes. On upgrade, put the original master key under `k1`. | generated | generated | host | yes |
| `LIWAN_SECRET_KEY_ID` | Ring entry used for new Odoo secrets. Keep old entries until every tenant database has been re-sealed and checked. | `k1` initially | `k1` initially | host | yes |
| `ODOO_MAIL_SENDER` | The one platform sender address every tenant's mail leaves as ([odoo-mail.md](../../docs/operations/odoo-mail.md)); empty refuses all tenant mail | `no-reply@staging.liwanos.com` | owner | owner | yes |
| `ODOO_MAIL_RESERVED_DOMAINS` | Comma-separated lower-case domains no tenant may send from; the sender's domain is always reserved | owner (platform domains) | owner (platform domains) | owner | yes |
| `ODOO_MAIL_UPSTREAM_HOST`, `ODOO_MAIL_UPSTREAM_USER`, `ODOO_MAIL_UPSTREAM_PASSWORD` | Smarthost of the `odoo-mail` relay (OCI Email Delivery, Jeddah) and its credentials; the bring-up requires all three, because the platform smarthost authenticates ([odoo-mail.md](../../docs/operations/odoo-mail.md)) | owner | owner | owner | yes |
| `LIWAN_AUTHENTICA_API_KEY`, `LIWAN_AUTHENTICA_TEMPLATE_ID` | Operator's Authentica SMS account for sign-in codes, never per tenant. The bring-up requires both: the gateway uses the account only for an all-digit template id, and an incomplete pair leaves the sign-in screen offering email only ([shared/README.md](../shared/README.md)) | test account | owner | owner | yes |
| `LIWAN_ZATCA_TEST_DOCUMENTS` | `1` lets a sales journal linked to a ZATCA test environment (sandbox or simulation) issue test documents. The bring-up accepts it only for an environment named `staging` or `staging-…` ([zatca-production-readiness.md](../../docs/finance/zatca-production-readiness.md)) | `1` | empty | owner | no |
| `LIWAN_PAYMENTS_TEST_CHECKOUT` | `1` lets a payment gateway in test mode take payments, so a test card settles a real invoice. The bring-up accepts it only for an environment named `staging` or `staging-…` ([liwan_payments](../../odoo-addons/liwan_payments/README.md#test-checkouts)) | `1` while test payments are run | empty | owner | no |
| `LIWAN_TWILIO_VERIFY_SERVICE_SID`, `LIWAN_TWILIO_VERIFY_API_KEY_SID`, `LIWAN_TWILIO_VERIFY_API_KEY_SECRET` | Optional Saudi OTP backup, configured together. See [sign-in SMS](../shared/README.md#sign-in-sms-authentica). | blank | separate test service or blank | dedicated service or blank | yes |
| `LIWAN_RESTORE_REGISTRY_DIR` | The control plane's restore registry, `<LIWAN_CONTROL_STATE_DIR>/restore-registry`; unset mounts a directory inside the release checkout | that path | that path | host | yes |
| `LIWAN_DEMO_REGISTRY_DIR` | The control plane's demo registry, `<LIWAN_CONTROL_STATE_DIR>/demo-registry`, mounted read-only into `guard`, `web` and `ai` at `/etc/liwan-demo` ([shared/README.md](../shared/README.md) "Demo hosts"); unset mounts an empty directory inside the release checkout, so no demo host is served. `init-host.sh` creates the directory: run it before the variable is set, or Docker creates it for root and the effect gate refuses the whole state directory | that path | that path | host | yes |
| `LIWAN_DEMO_SITE_URL` | The marketing site's demo page (absolute https URL), which `web` links to from the sign-in page of a demo; empty shows no link | owner | owner | owner | yes |
| `LIWAN_DEMO_EXPIRED_URL` | The marketing site's page for an ended demo (absolute https URL). The guard sends a visit to an ended demo host there exactly as written, and `web` sends a signed-in visitor there when the time ends; empty, or not an absolute https URL (logged once as `demo_expired_url_invalid`), answers like any unknown host | owner | owner | owner | yes |
| `AI_DB_PASSWORD` | Password of the `liwan_ai` database role; must be set before the first start of `db`, which creates the role only on a fresh volume; generated by `ensure_secrets.sh` | generated | generated | host | yes |
| `AI_DATABASE_URL` | Control database URL of the AI service, `postgresql://liwan_ai:<AI_DB_PASSWORD>@db:5432/liwan_ai` | built from `AI_DB_PASSWORD` | built from `AI_DB_PASSWORD` | host | yes |
| `AI_KEY_ENCRYPTION_KEYS`, `AI_KEY_ENCRYPTION_KEY_ID` | comma-separated `id:secret` pairs (secret of at least the length the service checks) that encrypt tenant provider keys, and the id new keys use; `ensure_secrets.sh` writes `k1:<64 hex characters>` | generated, `k1` | generated, `k1` | host | yes (pairs) |
| `LIWAN_SHARED_ODOO_CONFIG` | Absolute path of the read-only Odoo config | `/srv/liwan-<name>/...` | `/srv/liwan/...` | host | yes |
| `LIWAN_MAINTENANCE_DIR` | Host directory mounted read-only into the proxy at `/srv/liwan-maintenance`. While the file `active` exists in it the proxy answers every site with the maintenance `503` (`Retry-After: 60`, `Cache-Control: no-store`) before any upstream; the release creates it at its `stopping` phase and removes it at `opened`. It is **not** set in the env file: the release passes the maintenance directory of the pool it upgrades (`<pool state>/maintenance`) in its own process environment to every compose invocation (`deploy/release/release.py`), and compose falls back to `./data/maintenance` in the checkout for a manual run | the pool's state, set by the release | same, set by the release | release | no |
| `LIWAN_TENANT_REGISTRY_DIR` | Directory of the tenant registry | under that environment's root | under the production root | host | yes |
| `LIWAN_COMMERCIAL_CONTROL_NETWORK` | External network joining web and the control API | prefixed `liwan_<name>_` | `liwan_` | host | yes |
| `LIWAN_ADMIN_EDGE_NETWORK` | External network joining the edge and the vendor console | prefixed `liwan_<name>_` | `liwan_` | host | yes |
| `LIWAN_CONTROL_EDGE_NETWORK` | Internal network joining the edge and the control API, so the edge and the web tier do not share the control network; Docker's network carries this name with `-pinned` after it | prefixed `liwan_<name>_` | `liwan_` | host | yes |
| `LIWAN_CONTROL_UID`, `LIWAN_CONTROL_GID` | Numeric account of the host `liwan-worker` user (`id -u liwan-worker`, `id -g liwan-worker`); the template holds a `REPLACE_WITH_WORKER_UID` placeholder | its ids | its ids | host | no |
| `LIWAN_CONTROL_CONFIG_DIR` | Control-plane config directory | under that environment's root | under the production root | host | yes |
| `LIWAN_CONTROL_STATE_DIR` | Control-plane state directory | same | same | host | yes |
| `LIWAN_CONTROL_PRIVATE_DIR` | Directory with the database password, TLS key, certificate and CA files | same | same | host | yes |
| `LIWAN_AI_PLATFORM_DIR` | Directory the control plane writes the AI platform provider file into and the `ai` service reads; `<LIWAN_CONTROL_STATE_DIR>/ai-platform`, created by `init-host.sh`. The control env file's `LIWAN_AI_PLATFORM_PROVIDER_PATH` is `<this>/platform-provider.json`. Unset, compose uses `./data/ai` in the per-commit checkout and the file is lost at the next release | under that environment's state directory | under the production state directory | host | yes |
| `LIWAN_CONTROL_ENV_FILE` | Path of the control-plane env file | same | same | host | yes |
| `LIWAN_CONTROL_MIGRATE_ENV_FILE` | Path of the env file of `control-migrate` alone, which holds the database owner role's URL (`deploy/control-plane/env.migrate.example`); no service reads it | same | same | host | yes |
| `LIWAN_VENDOR_ADMIN_ENV_FILE` | Path of the vendor console env file | same | same | host | yes |
| `LIWAN_STACK_COMMERCIAL_EDGE` | Stack toggle, exactly `true` or `false`: the public commercial host, the customer BFF and the vendor console host (the three control networks, the control CA mount and the three Caddy snippets) | `true` | `true` | fixed | no |
| `LIWAN_STACK_DB_HOST_LINK` | Stack toggle, exactly `true` or `false`: the tenant database's loopback port and `db_host` network for the release path's `pg_dump` | `true` | `true` | fixed | no |
| `LIWAN_RELEASE_TAG_POLICY` | `highest` follows the highest release tag; `explicit` applies only the tag it is given | `highest` | `explicit` | fixed | yes |
| `LIWAN_ODOO_ADMIN_PASSWD` | The `$pbkdf2-sha512$...` hash of Odoo's master password, rendered into the Odoo config (`odoo.conf.template`) with `DB_PASSWORD`; never the plain password | generated | generated | host | yes |
| `LIWAN_TENANT_STORAGE_FILES_DIR` | Directory with the files `oci_provision_key` and `oci_naming_key` (mode 0400) that the `tenant-storage` service mounts as secrets; bring-up creates them | under that environment's control directory | under the production control directory | host | yes |
| `OCI_TENANCY_OCID`, `OCI_USER_OCID`, `OCI_FINGERPRINT`, `OCI_COMPARTMENT_OCID`, `OCI_REGION`, `OCI_HOME_REGION`, `OCI_NAMESPACE`, `OCI_POLICY_MODE` | Settings of the `tenant-storage` provisioner (`tools/shared_saas_lifecycle/README.md`); no secret. Empty `OCI_REGION`, `OCI_HOME_REGION` and `OCI_POLICY_MODE` keep the defaults `me-jeddah-1` and `per_tenant` | empty | empty | owner | no |
| `LIWAN_OBJECT_STORAGE_COMPAT_HOST` | `<namespace>.compat.objectstorage.<region>.oraclecloud.com`, added to Odoo's egress allowlist; empty while tenant storage is off | empty | empty | owner | no |
| `LIWAN_DB_HOST_PORT` | Loopback port the tenant database publishes for the host `pg_dump` (`LIWAN_STACK_DB_HOST_LINK`); the release reads it from this file for the backup (the control database's `LIWAN_CONTROL_DB_HOST_PORT` is read the same way and defaults to `15432`) | `15433` | `15433` | fixed | no |
| `LIWAN_TENANT_CAPACITY` | Optional override of the tenants one pool may serve (whole number from 1 to the per-pool ceiling in `deploy/odoo_sizing.py`, 42); commented out in the production template so leaving it unset uses the single-source default from `deploy/odoo_sizing.py`; the stack render refuses a box whose plan serves fewer tenants than this | `10` | unset (uses `deploy/odoo_sizing.py`) | owner | no |
| `LIWAN_BOX_PROFILE` | The box profile of `deploy/odoo_sizing.py` whose plan sizes Odoo, PostgreSQL and every container limit (`e5_6ocpu_48g`, `jeddah_a1` or `staging_12g`); unset uses `jeddah_a1`, the 4 OCPU / 24 GB Arm box | `e5_6ocpu_48g` | `e5_6ocpu_48g` | owner | no |
| `LIWAN_SIZING_SERVICES` | The optional containers this host really runs, which the sizing plan then reserves: comma separated names from `tenant-storage`, `tiktok`, `restore` (an unknown name is refused by name); commented out in the templates, so nothing is reserved by default. Add `tenant-storage` when tenant storage is enabled (A4.15). The restore services do not fit the 4 OCPU / 24 GB box and fit `e5_6ocpu_48g`; on `staging_12g` any name makes the render refuse | unset | unset | owner | no |
| `LIWAN_SHARED_COMPOSE_FILE`, `LIWAN_SHARED_ENV_FILE` | Paths the shared worker uses for the rendered stack and this env file | same | same | host | yes |
| `LIWAN_RELEASE_PROOF_DIR` | Directory the edge serves the signed release proof from: the proxy mounts it read-only at `/srv/liwan-release-proof`, and the release config must name the same path (the release writes `<commit>.json` there after it commits) | `/srv/liwan-staging/release-proof` | `/srv/liwan/release-proof` | host (created by bring-up, 0755 root) | yes |

The feedback form reaches the vendor only with the commercial edge on. To switch it on: set the URL; create
the keys directory and, in it, the keys file, both owned by uid 1000 (the `node` user of `web`), the file with mode 0400;
the file is a JSON object `{"<tenant id>": "<key>"}` holding each tenant's intake key (a dedicated deployment without a
tenant id uses the name `default`); then recreate `web` and `web-egress`. Replace the file atomically to change a
key: `web` reads the new one on the next request. A tenant without an entry does not see the form, and a file `web` cannot
use is logged once as `[feedback] keys file unusable: <reason>`.

In hostnames `<env>` is `staging`; in paths, networks and database names `<name>` is `staging`.

Optional variables with safe defaults (AI provider and tuning, TikTok, OCI mail) are not in the templates. Add one
to both files together, with the same name, when an environment needs it.

Capacity keys owned by the sizing plan (`NUXT_ODOO_POOL_*`, `NUXT_ODOO_MAX_CONCURRENCY`,
`NUXT_SESSION_CHECK_CONCURRENCY` and `LIWAN_PROXY_GOMEMLIMIT`) are not set by hand in an environment env file:
`deploy/odoo_sizing.py` computes the `session` pool, `NUXT_SESSION_CHECK_CONCURRENCY` and `LIWAN_PROXY_GOMEMLIMIT`
from `LIWAN_BOX_PROFILE` into `sizing.env`, while the other five pools and `NUXT_ODOO_MAX_CONCURRENCY` keep their code
defaults. `deploy/stack/render.py` refuses any env file that sets one of these keys, naming it, because the release
passes the shared env file after `sizing.env`. It refuses `NUXT_SESSION_BUDGET_PER_MINUTE` the same way: the
per-session request budget is fixed in the web server and only test stacks without an edge raise it. Capacity key names may appear in an env file only on a plain comment line
with no quote or apostrophe before the key name; inline comments after a value and comment lines with an earlier quote
fail closed.
