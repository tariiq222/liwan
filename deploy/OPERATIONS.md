# Isolated checks and manual backup

Host placement is owned by the [approved 2026-12-29 topology](../docs/operations/environment-bringup.md#liwan-topology):
ARM Jeddah company Odoo/web plus separately protected primary CP and unified staff UI; production x86 Jeddah customer
workloads and a scoped local executor; on-demand isolated staging x86 test CP/acceptance. The complete public 24-hour demo is planned beside the website
at OVH in isolated services, gated on cost/provider, privacy/transfer, resources, purge and logging; temporary trial DB/files
are excluded from permanent backups. DB/files/config from the
three Saudi host roles require encrypted off-host backups in existing Riyadh storage, independently recoverable keys and restore evidence.
The wrappers below do not implement this split or prove storage readiness. The one-stack/local-network descriptions apply
to the current co-located implementation. Do not turn them into a remote CP/Docker connection or place vendor payload in
customer images. Keep sessions in their original destination, including protected staging trials, until expiry/cleanup; no drain or idle
stop before clearance. One destination admits new visitors. See the [Saudi CRM rules](../docs/operations/environment-bringup.md#demo-sales-delivery) for registration and explicit quote requests.
Never clone/migrate demo
DBs or fall back into customers. Paid conversion creates a clean new Saudi workspace with no demo content. Company,
commercial, customer and primary-CP data and permanent backups stay Saudi-only.

These tools are operator wrappers. They do not start, stop, restore, schedule,
or delete services. Local success is not production assurance.

Production sizing (Odoo workers, PostgreSQL connections, pgbouncer pools and the
memory budget for the x86 6 OCPU / 48 GB server, `--profile e5_6ocpu_48g`) is computed, not typed:
[operations/odoo-sizing.md](../docs/operations/odoo-sizing.md) records the
arithmetic and `deploy/odoo_sizing.py` reproduces it (`--render odoo` prints the
`[options]` lines, `--render json` prints the whole plan with its invariants).
The stack applies the box-level envelope: `deploy/stack/render.py` exports the container ceilings from the plan as `sizing.env` and renders
`deploy/stack/odoo.conf.template` with the worker and memory budget.

## Odoo image

Build the Odoo image from the repository root with the pinned upstream source
revision:

```sh
docker build -f deploy/odoo/Dockerfile \
  --build-arg ODOO_COMMIT="$(cat deploy/odoo/ODOO_COMMIT)" \
  --build-arg LIWAN_REVISION="$(git rev-parse --short HEAD)" \
  -t "liwan-odoo:${LIWAN_IMAGE_TAG:-dev}" .
```

Release tags: any `release/*` tag push makes the `publish` workflow sign a production release document, so `release/*` tags must be restricted to the owner by a GitHub tag ruleset (a repository setting, not yet applied).

`LIWAN_IMAGE_TAG` selects the image tag used by Compose. `ODOO_COMMIT` selects
the immutable upstream Odoo revision fetched during the image build. The
Odoo source and LiwanOS addons are baked into the image and made read-only at
runtime; only `/var/lib/odoo` is writable customer data. Every container start
passes through `/opt/liwan/odoo_secure.py`, including provisioning shell runs.
The image replaces Debian's unpatched `wkhtmltopdf` with the architecture-
specific, vendored `wkhtmltox 0.12.6.1-3 bookworm` package after verifying the
matching entry in `deploy/odoo/vendor/SHA256SUMS`. The build fails when the
current architecture has no matching vendored package.

## Observed layout (this machine, 2026-09-06)

This is a description of paths that existed when the wrappers were written. It
is not a claim that backups, DNS, or a customer deployment are in place.

### Local development (canonical, do not target from these wrappers)

| Piece | Path / value |
| --- | --- |
| LiwanOS checkout | `/Users/tariq/code/liwan` on `main`; this worktree is `/Users/tariq/code/الاصلاحات` on `codex/الاصلاحات` |
| Odoo source (read-only) | `/Users/tariq/code/odoo`, `odoo-bin`, `.venv/bin/python` |
| Core `base` | `/Users/tariq/code/odoo/odoo/addons/base` (next to `odoo-bin`, not under extra `addons/`) |
| Extra official addons | `/Users/tariq/code/odoo/addons` (`project`, `hr`; no `base` here) |
| Odoo config | `/Users/tariq/code/odoo/odoo.conf` |
| Config `db_name` | `odoo19` (forbidden as a wrapper target) |
| Config `http_port` | `8069` (forbidden as a wrapper port) |
| Config `data_dir` | `/Users/tariq/code/odoo/.local` |
| Filestore | `/Users/tariq/code/odoo/.local/filestore/<dbname>` (includes `odoo19` and historical scratch names) |
| PostgreSQL | `localhost:5432`, peer/ident as the local OS user; databases include `odoo19` and many `liwan_*` scratch names |
| Default Nuxt | port `3000` (`apps/web/playwright.config.ts` still defaults `E2E_BASE_URL` to `http://localhost:3000` if unset — the E2E wrapper exists so that default is never used) |

### The stack definition (`deploy/stack/`)

One stack is deployed everywhere: `deploy/stack/compose.yml` (a compose template), `deploy/stack/Caddyfile` and
`deploy/stack/odoo.conf.template`. There is no other compose file for the shared stack and no per-environment copy; a
dedicated customer is an environment (one pool, one tenant) behind the same guarded edge. The environment's env file
(`deploy/environments/<name>.env.example` is the tracked shape; the real file lives on the host) is the only difference:

- Structure is chosen by two values, exactly `true` or `false`, that `deploy/stack/render.py` reads before compose does:
  `LIWAN_STACK_COMMERCIAL_EDGE` (the public commercial host, the customer BFF and the vendor console host: the three control
  networks, the control CA mount and the three Caddy snippets) and `LIWAN_STACK_DB_HOST_LINK` (the tenant database's loopback port
  and `db_host` network for the release path's `pg_dump`). A missing, unknown or non-boolean toggle stops the render.
- `LIWAN_RELEASE_TAG_POLICY` is `highest` (the environment follows the highest release tag) or `explicit` (it applies only the tag
  `release.py run --tag` gives); an environment is any `/etc/liwan-release/<name>.env`, there is no fixed list of names.
- Sizing is not typed: the renderer exports the container ceilings and PostgreSQL settings from `deploy/odoo_sizing.py`.
- The plan counts Odoo's gevent (websocket) process: its memory at `limit_memory_hard` (`limit_memory_hard_gevent` stays unset) in the
  Odoo container ceiling, and its own pool `db_maxconn_gevent` (one connection is the permanent `LISTEN imbus`) in the client and
  PostgreSQL totals. The AI service's worst case (`AI_STATE_CONNECTIONS_PER_PROCESS`, mirrored from `apps/ai-service`) is added to
  PostgreSQL `max_connections`; the scheduled `liwan_ai_service.cleanup` sweep builds its own pools and is not counted by default.
- With `--profile pgbouncer` the mounted `pgbouncer.ini` (compose config `pgbouncer_ini`) serves tenant databases per transaction and the
  `postgres` database per session, where Odoo's `LISTEN imbus` and `cron_trigger` live. The profile stays opt-in.
- The Odoo config is rendered, not hand-written: `release.py` fills `deploy/stack/odoo.conf.template` from `DB_PASSWORD`,
  `LIWAN_ODOO_ADMIN_PASSWD` (the `$pbkdf2-sha512$...` hash of Odoo's master password, never the plain one) and the sizing plan into
  `<LIWAN_SHARED_ODOO_CONFIG>.next`, validates it with the candidate's `deploy/shared/validate_odoo_config.py`, and renames it into
  place when it activates the release (same owner and mode). A live file that was not rendered by this command (the first release
  of an environment that had a hand-written one) is adopted only if it says what the render says: otherwise the release stops in
  prepare with `odoo_config_drift` and names the differing option names (a secret by presence only); move the old file aside and
  rerun, or make it match. The restore profile's config (`LIWAN_RESTORE_ODOO_CONFIG`, from `deploy/shared/odoo.restore.conf`) stays an
  external file, validated the same way.
- Tenant storage: the `tenant-storage` service and its allowlist egress proxy sit under the compose profile `tenant-storage`; the
  release lists the services it starts, so `up` never starts them, and the control plane's effect runs the one-shot. Its two secret
  files (`oci_provision_key`, `oci_naming_key`, mode 0400, owner 10001) are under `LIWAN_TENANT_STORAGE_FILES_DIR`, which bring-up
  creates (the naming key is generated once; the OCI API signing key is never created by a tool).

Render and review with `python3 -B -m deploy.stack.render deploy/environments/<name>.env.example`. Compose always runs with
`--project-directory <checkout>/deploy`, and the release renders the stack into its run directory. The services:

| Service | Image | Data |
| --- | --- | --- |
| `db` | `pgvector/pgvector:pg16` (postgres 16 plus the `vector` extension) | volume `db_data` → `/var/lib/postgresql/data` |
| `odoo` | `liwan-odoo:${LIWAN_IMAGE_TAG}` | baked Odoo and LiwanOS addons; volume `odoo_data` → `/var/lib/odoo` (`data_dir`); filestore inside the volume at `filestore/${DB_NAME}` |
| `web` | apps/web image | listens on container port `3000` |
| `ai` (profile `ai`, optional) | apps/ai-service image | LiwanOS AI service on container port `8600`, no published port; release control state in the `liwan_ai` database, tenant run state in schema `liwan_ai` of each tenant database under the `liwan_ai` role |
| `proxy` | `liwan-caddy:${LIWAN_IMAGE_TAG}` from `deploy/proxy/Dockerfile` | `80`/`443`; official Caddy plus `http.handlers.rate_limit` |

Every Compose service drops all Linux capabilities (`cap_drop: [ALL]`) and none can gain privileges
(`no-new-privileges`), except `proxy`: it runs as the non-root `caddy` user (uid 10002) and keeps only
`NET_BIND_SERVICE` (owner decision 2026-10-31, issue #26) to bind `80`/`443`. `proxy`, `web`, `ai` and `db` also
have a read-only root filesystem with `tmpfs` for `/tmp` (Caddy's `/config` too, Postgres' socket directory too);
the writable state stays in the named volumes. `db` starts as the `postgres` user. `odoo` keeps a writable root
filesystem until its read-only boot has a recorded check. `deploy/test_container_hardening.py` guards the pins,
the non-root users and these settings.

Upgrading a deployment whose `caddy_data` volume was created by the earlier root proxy: the volume holds the issued
certificates and is owned by root, so the non-root proxy cannot write it and would request new certificates (Let's
Encrypt rate limits apply). Before starting the new proxy, once, hand the volume to uid 10002 using the pinned proxy image:
`docker compose run --rm --no-deps --user root --cap-add CHOWN --entrypoint chown proxy -R 10002:10002 /data`
(the stack already mounts `caddy_data` on `/data`, so the same command applies).
A fresh volume needs nothing: it is initialised from the image directory, already owned by `caddy`.

Database roles: the `db` service bootstraps as `postgres` (password `DB_ADMIN_PASSWORD`, which reaches `db` and `restore-db` and no other service); that admin role is for tooling (create, drop, grants, extensions, dump, restore). Three session rules keep tenant-controlled code out of a superuser session (a tenant can plant functions, triggers, defaults, check constraints and index expressions in its own database, and they run with the power of whoever touches the table). One: `postgres` works in database `postgres`, where `odoo` can create nothing persistent. Two: inside a tenant database `postgres` runs two fixed scripts, the bootstrap (`tenant_bootstrap_sql` in `deploy/release/tenant_postgres.py`: `pg_trgm`, then `GRANT CREATE ON SCHEMA public` to `odoo`) and `deploy/ai/tenant_schema.sql`; both are catalog DDL and ACL only, start with `SET search_path = pg_catalog` and name every schema, so a function planted in schema `public` cannot shadow a call. Three: whatever reads or writes tenant tables, or creates tenant objects, logs in as the owning role, `odoo` for schema `public` and `liwan_ai` for schema `liwan_ai`; a session that authenticated as a plain role cannot become a superuser. The documented exception to rule two is `pg_dump`: the backup dumps each tenant database as the admin role, and code execution in `pg_dump` was fixed in PostgreSQL 16.4 (CVE-2024-7348), so the `db` image and the host client must be 16.4 or later. The pinned image digest has not been checked against that floor in the repository: the operator checks it (`docs/operations/environment-bringup.md`, A3.4b) before a release and whenever the digest changes. Odoo and pgbouncer connect as the plain role `odoo` (password `DB_PASSWORD`), which `deploy/db/init-runtime-role.sh` creates on a fresh `db_data` volume with no superuser, createdb, createrole, replication or bypassrls. Running Odoo as the admin role is refused by Odoo itself. This limits what a compromised Odoo process can do to the server (no OS commands or file reads through PostgreSQL, no role or database changes, no reading of schema `liwan_ai`); it does not isolate tenants from each other, because `odoo` still connects to every tenant database of the cluster and owns the tables in it. An existing volume made with the old `odoo` superuser is not converted by provisioning or by the release: see the cutover row in `docs/operations/environment-bringup.md`. The runtime role is named `odoo` on every supported stack: `deploy/ai/tenant_schema.sql` grants schema `liwan_ai` access to the literal role `odoo`, and the AI service bootstrap logs the warning `ai_queue_writer_role_absent` when no role besides the schema owner holds `USAGE` on the tenant schema, because Odoo's inserts into `ai_outbox` and `ai_knowledge_queue` would then fail at run time.

A dedicated customer is an environment of `deploy/release/release.py`: one pool holding one tenant, its Odoo `[options]` file the validated `LIWAN_SHARED_ODOO_CONFIG` of the bring-up guide (A4.7), and its tenant databases the pool members. See `deploy/release/README.md`.

The public origin is set by the shared provision effect (`tools/shared_saas_lifecycle/odoo_effect.py`, through `_liwan_set_public_origin` in `liwan_platform`), which pins and freezes `web.base.url`; nothing re-pins it after a `DOMAIN` change of a dedicated environment yet, so that change is not supported until the single stack definition replaces the Compose files.

To back up a Compose customer, the operator must supply **host paths** for
`pg_dump` output and for `<data_dir>/filestore/<db_name>` after copying or
mounting the volume themselves. This tool does not `docker exec`, `docker cp`,
`docker compose stop`, or read secrets from `deploy/.env`.

### What the database log keeps

Every PostgreSQL server that a Compose file under `deploy/` starts (`db`, `restore-db`, both `control-db` definitions, the
telephony `cell-db` and the outage fixture), and the `db` of a managed bundle (`tools/liwan_cli/managed_bundle.py`), runs with `log_min_error_statement=panic` and `log_error_verbosity=terse`. By
default a failed statement is logged whole, with its values, and its `DETAIL` line repeats the row. With the two settings the
log keeps the error line itself (`ERROR:  duplicate key value violates unique constraint "..."`) and drops the `STATEMENT`,
`DETAIL`, `HINT`, `QUERY` and `CONTEXT` lines. The other ways a value could get in stay at PostgreSQL's defaults, off:
`log_statement=none`, `log_min_duration_statement=-1`, `log_parameter_max_length_on_error=0`.
`deploy/test_container_hardening.py` refuses a server without the two settings or with any other `log_*` one, and the managed
probe (`tools/liwan_cli/managed_probe.py`) refuses a bundle whose `db` has any other command.

One gap stays: the error line can quote a value itself. An error of class 22 quotes the input it could not read
(`invalid input syntax for type integer: "..."`) and a PL/pgSQL `RAISE` says what its author wrote. PostgreSQL has no
setting that withholds them, so treat this log as confidential. Odoo's own log withholds them
(`odoo-addons/liwan_platform/sql_error_log.py`), and it is the one that names the SQLSTATE, table and constraint of a failure.

The settings are arguments of the server, so they take effect when Compose recreates the container: the first release that
carries them restarts PostgreSQL once. A PostgreSQL that neither these files nor a managed bundle start needs both set by its
operator.

### First administrator of a non-SaaS workspace

A customer-hosted (`commercial_mode` = `non_saas`) install starts with one account, `base.user_admin`, which is vendor support and
can invite nobody. `deploy/seed_first_admin.py` sends the customer's first administrator the ordinary invitation, with the system
administrator role. Shared SaaS and managed dedicated workspaces (`saas`) get theirs from provisioning: there the step changes
nothing and needs no variable. Run it from the checkout after `deploy/seed_legacy_policy.py` and
`deploy/seed_branding.py`, with the deployment's own Compose file and env file options and `db` set to its database:

```sh
FIRST_ADMIN_NAME='<full name>' FIRST_ADMIN_EMAIL='<mailbox>' \
  docker compose run --rm --no-deps --pull never -T -e FIRST_ADMIN_NAME -e FIRST_ADMIN_EMAIL \
  --entrypoint /usr/local/bin/liwan-odoo odoo shell -c /etc/odoo/odoo.conf -d "$db" --no-http < deploy/seed_first_admin.py
```

| Variable | Value |
| --- | --- |
| `FIRST_ADMIN_NAME` | Full name of the customer's first administrator |
| `FIRST_ADMIN_EMAIL` | The administrator's mailbox, which receives the invitation and becomes the login |

Outgoing mail comes first: a sender (`mail.default.from`, or `email_from` in the Odoo configuration), an outgoing server
(`ir.mail_server`, or `smtp_server` in the Odoo configuration) and the public address in `web.base.url`, which the link in the email
starts from. Pin that address in an Odoo shell on the same database:

```python
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
env['liwan.tenant.profile'].search([]).with_context(**{OPERATOR_CONTEXT: True})._liwan_set_public_origin('<public host>')
env.cr.commit()
```

The step exits with an error that names what is missing and creates nothing. It waits up to two minutes for the email to leave; if it
does not, the invitation is cancelled and the step can run again. Interrupting it cancels the invitation too. Another run cancels an invitation that expired unaccepted (72 hours),
whose email failed, or whose email was still pending ten minutes after it was issued (the run that issued it was killed), and sends
a new one, to a corrected mailbox if the variable changed. A mailbox of the vendor support account, or one that already belongs to
an account, is refused. While an invitation can still be accepted it
invites nobody and says when that one expires; once a customer account administers the workspace it invites nobody and says so. The link
is only in the email, never in the output or the log.

## Rotate Odoo stored-secret keys

The `LIWAN_SECRET_KEYS` ring is deployment-wide, not per tenant.
**Every tenant database must pass before a key is retired.** This ring is
separate from the backup artifact encryption keyring.

**Prerequisite for re-seal and release smoke:** the PostgreSQL 16 bootstrap
lets the `odoo` login suppress SQL statement text in error, duration, and sampled
logs. For an existing volume without the grant, run this as the PostgreSQL
administrator in the `postgres` database, not as a superuser in a tenant database:

```sql
GRANT SET ON PARAMETER log_min_error_statement, log_min_duration_statement,
                       log_statement_sample_rate, log_transaction_sample_rate TO odoo;
```

Before starting the sealed-value transaction, each script sets and verifies
`log_transaction_sample_rate = 0` in its shell session. Then it sets and verifies
`log_min_error_statement = 'panic'`, `log_min_duration_statement = -1`, and
`log_statement_sample_rate = 0` for that transaction only. Ordinary Odoo logging
is unchanged. Tenant clusters must
not use `log_statement = 'mod'` or `'all'`: those settings can log ciphertext in
successful UPDATE statements independently of these protections. The scripts
refuse to proceed with unsafe settings or missing grants. Run the
[cutover preflight](release/README.md#odoo-secret-keyring-cutover) as the real
`odoo` login before downtime.

Schedule a maintenance window. Fence the deployment's writers: drain old Odoo
processes and the shared worker, and pause tenant provisioning, restores, and
other direct writers. Do not run a release in parallel. **Only after the writer
fence is in place**, take the authoritative [release tenant inventory](release/README.md#the-fence-during-a-release):
`node "$checkout/deploy/shared/backup-binding.mjs" --list "$registry"` (`--databases` prints every database the
registry binds, retired tenants included, one per line), where
`registry` is the deployed `LIWAN_TENANT_REGISTRY_DIR/registry.json` file. Include
suspended tenants and any additional offline tenant database that can return to
service. The retirement proof is the census of every tenant **plus the writer
fence**: no process can still write using the retired id, and the inventory
cannot change during proof.

Before and after **each** step, record the effective `LIWAN_SECRET_KEY_ID` and
ring ids using the probes below, not by reading the env file. Note the expected
transition; stop if any effective configuration differs from it. Probe a stopped
service as soon as it is recreated, before reopening writes.

1. Add the new `id:secret` pair to `LIWAN_SECRET_KEYS` in the shared env file and
   set `LIWAN_SECRET_KEY_ID` to the new id. Keep the previous entry. The active
   Compose model for new containers must now show both ids and the new current id.
2. Recreate every process that receives that env together, not `compose restart`.
   Refresh the worker's resolved Compose copy as shown below while it is fenced.
   Verify the live Odoo service, a new one-off, and the worker model all agree.
3. Run [the re-seal script](odoo/reseal_secrets.py) on every database. Then check
   all databases with both keys still present. Compare counts, record databases
   expected to be empty, and stop on any nonzero exit.
4. Take a fresh [encrypted backup](#automated-encrypted-backups-owner-decisions-2026-11-06)
   of each tenant database. Older database backups may still need the retired
   key; protect it off-host for those backups. To bring one back with
   [`deploy.restore`](#restore-one-workspace-on-a-shared-host-deployrestore), re-add its key first: `prepare` and
   `upgrade` refuse the backup without it (`sealed_key_missing`). After any other restore, re-add it then. Re-seal before
   serving the restored database.
5. Remove the retired entry, refresh the worker copy, and recreate all readers
   together again. Verify the retired id is absent in all effective rings. Run
   the check and release smoke again per database, using the smoke's nonempty
   assertion wherever step 3 found values. Compare the results to step 3.
   If any check fails, keep the writer fence, restore the previous ring
   configuration, and investigate before attempting retirement again.

Use the active [release bundle](release/README.md#the-stack-and-the-odoo-config).
Set `checkout`, `project`, `bundle`, `shared_env`, and `release_env` to their
active paths or names, and `worker_compose` to `LIWAN_SHARED_COMPOSE_FILE` (the
worker's `composeFile` in `shared-runtime.json`). Use the active pool's release
environment, including `LIWAN_MAINTENANCE_DIR`. Exported shell variables override
Compose env files. Strip exported ring variables from host commands and check for
stale overrides in service launch environments. Do not print resolved config or
pass any key material on the command line.

```sh
active_compose() {
  env -u LIWAN_SECRET_KEYS -u LIWAN_SECRET_KEY_ID \
    docker compose --project-directory "$checkout/deploy" -p "$project" \
    -f "$bundle/compose.yml" --env-file "$bundle/sizing.env" \
    --env-file "$shared_env" --env-file "$release_env" "$@"
}

ring_ids='import os, re, sys
current = os.environ.get("LIWAN_SECRET_KEY_ID", "").strip()
entries = [entry.partition(":") for entry in os.environ.get("LIWAN_SECRET_KEYS", "").split(",")]
ids = [label.strip() for label, _, _ in entries]
if (current not in ids or len(ids) != len(set(ids))
    or any(not sep or not re.fullmatch(r"[a-z0-9_-]{1,32}", label.strip()) for label, sep, _ in entries)):
    sys.exit("Invalid effective ring labels")
print("LIWAN_SECRET_KEY_ID:", current, "ring ids:", ",".join(sorted(ids)))'

# Effective ring in the existing service, in new one-offs, and in the worker's copy:
active_compose exec -T odoo /opt/venv/bin/python -c "$ring_ids"
active_compose run --rm --no-deps --pull never -T --entrypoint /opt/venv/bin/python odoo -c "$ring_ids"
env -u LIWAN_SECRET_KEYS -u LIWAN_SECRET_KEY_ID \
  docker compose -p "$project" -f "$worker_compose" --env-file "$shared_env" \
  run --rm --no-deps --pull never -T --entrypoint /opt/venv/bin/python odoo -c "$ring_ids"
```

The release normally refreshes the worker copy at activation and rollback.
During rotation, refresh the same file from the active Compose model, with the
same ownership, permissions, and atomic replacement. Run this as the authorized
host operator, with `worker_compose` verified against `shared-runtime.json`:

```sh
: "${worker_compose:?}" "${shared_env:?}"
( umask 077
  temporary=$(mktemp -- "$worker_compose.XXXXXX") &&
    active_compose --profile '*' config --format json --output "$temporary" &&
    chown --reference="$shared_env" "$temporary" &&
    chmod --reference="$shared_env" "$temporary" &&
    mv -fT -- "$temporary" "$worker_compose"
)
```

For each explicit database name `db`, use the same shell invocation as the
release. Keep `--no-http` and do not use the restore-only service:

```sh
rotation_shell() {
  active_compose run --rm --no-deps --pull never -T \
    -e "LIWAN_COMMERCIAL_CONFIG=/run/liwan-runtime/classifications/$db.json" \
    "$@" --entrypoint /usr/local/bin/liwan-odoo \
    odoo shell -c /etc/odoo/odoo.conf -d "$db" --no-http
}
rotation_shell -e LIWAN_RESEAL_CHECK=0 < "$checkout/deploy/odoo/reseal_secrets.py"
rotation_shell -e LIWAN_RESEAL_CHECK=1 < "$checkout/deploy/odoo/reseal_secrets.py"
# Post-retirement smoke for databases expected to contain sealed values:
rotation_shell -e LIWAN_SMOKE_REQUIRE_SEALED=1 < "$checkout/deploy/odoo/upgrade_smoke.py"
```

The re-seal command scans every declared sealed field, including archived and
disabled rows. Its JSON census reports `by_key_id` (labels read before any
rewrite), `opened` (authenticated values), and `failed` (unopenable values,
including malformed values). It never prints plaintext, ciphertext, or key
material. It writes only sealed rows that need a new label and commits only after
a successful scan. A rerun leaves their stored values unchanged. Check mode
writes no sealed values or key material; Odoo shell startup may still write
unrelated registry defaults. A check fails on any unreadable value or noncurrent
label; a stale label can fail with `failed: 0`.

Release smoke reports `UPGRADE_SMOKE_SEALED inspected=<count>` and fails if a
stored label is absent from the ring, naming only its id. A separate ORM count
for each declared sealed field rejects any mismatch with the number inspected,
including partial misses. Provider and connection states do not filter the
counts. Smoke does not replace the authenticated check. For a database independently verified empty
in step 3, run smoke without `LIWAN_SMOKE_REQUIRE_SEALED=1` and confirm the
reported count is still zero.

## LiwanOS AI

The `ai` service (`apps/ai-service`, port `8600`, `/healthz`) is optional and off by default: it sits under the Compose profile `ai`, so it does not exist unless `COMPOSE_PROFILES=ai` is set. Only `web` reaches it, through `NUXT_AI_SERVICE_URL=http://ai:8600`; it publishes no port. In the shared overlay it sits on `guard_web` (reachable from `web`), `database` (reaches `db`) and `ai_internal`, all three internal, while `ai-egress` sits on `ai_internal` and `edge`; it reads the same read-only tenant registry as `guard` and `web`.

AI state has two parts. The `liwan_ai` database holds release control state only: the deployment `state_id` (`ai_state_schema`) and the generation draining flags (`ai_generations`). It holds no tenant content. Each tenant's runs and LangGraph checkpoints live in schema `liwan_ai` inside that tenant's own database, so a tenant backup, restore or deletion carries its AI state with it.

The stack runs the service in shared mode: it maps a tenant id to its database from the tenant registry (`LIWAN_TENANCY_MODE=shared`, `LIWAN_TENANT_REGISTRY_PATH=/etc/liwan/registry.json`), and an unknown tenant is refused with 403 before any connection. A database name must match `^[a-z][a-z0-9_]{0,62}$`; the service refuses to start otherwise.

Provisioning creates each tenant database empty and isolates it before any install: `tenant_isolation_sql` in `deploy/release/tenant_postgres.py` revokes `CONNECT` from `PUBLIC`, grants it to `odoo` and fails if `PUBLIC` still holds it. The admin role `postgres` runs all of it (the `db` image's bootstrap superuser, password `DB_ADMIN_PASSWORD`, reached over the container's local socket); `odoo` is a plain login role (see "Database roles" above). Provisioning then runs the tenant bootstrap in the still empty database (`pg_trgm`, then `CREATE` on the tenant's `public` schema for `odoo`), grants `odoo` `CONNECT` on the `postgres` database, and applies `deploy/ai/tenant_schema.sql`, all before the install. Then, when the `ai` profile is enabled, runs the operator bootstraps that create the tables in schema `liwan_ai` of that database, after the control state:

```sh
docker compose exec -T db psql -U postgres -d postgres -v ON_ERROR_STOP=1 -v tenant_db="$DB_NAME" < ai/tenant_schema.sql
docker compose run --rm -T ai python -m liwan_ai_service.store --initialize-control
docker compose run --rm -T ai python -m liwan_ai_service.store --initialize-tenant "$DB_NAME"
```

The control bootstrap runs once per deployment, and the tenant bootstrap once per tenant. The runtime validates state and never runs DDL.

The role `liwan_ai` can connect to each tenant database and use (with CREATE) schema `liwan_ai` there. It holds no grant on any Odoo table or sequence and loses its own schema-`public` privileges, so it can read no Odoo table; PostgreSQL still gives every role USAGE on schema `public` and EXECUTE on functions through `PUBLIC`, and Odoo grants nothing on its tables to `PUBLIC`.

The `ai` container has no direct internet access: it sits on internal networks only, and every outbound call, Ollama included, goes through `ai-egress`, a Squid forward proxy that allows CONNECT to port 443 for the hosts in `AI_EGRESS_HOSTS` (comma separated; `host:port` allows exactly that port for a local model server such as `ollama:11434`) and denies everything else, logging each refusal by host. When `AI_EGRESS_HOSTS` is empty, `deploy/ai/egress_hosts.sh` derives it from `AI_PROVIDER` (and `AI_BASE_URL`) (for `anthropic` it always resolves to `api.anthropic.com`, because that provider ignores `AI_BASE_URL`); put its output on that line of the environment file and restart `ai-egress`. It also adds the embedding host (`AI_EMBEDDING_PROVIDER`, `AI_EMBEDDING_BASE_URL`) when it differs from the chat host; an `AI_EGRESS_HOSTS` you set yourself is kept as it is, so list the embedding host there too.

Tenants' own provider hosts are not listed in `AI_EGRESS_HOSTS`. A tenant on its own key may use a named provider or the generic `openai_compatible` one with an `https` base URL (port 443, no credentials, a public host name). When a key is saved or removed, and once at startup for the tenant databases it serves, the `ai` service writes the hosts that key needs into one file per tenant database, `<database>.hosts` (one lowercase hostname per line, written atomically), in the named volume `ai_tenant_hosts`: mounted read-write at `/egress` in `ai`, read-only in `ai-egress`. At save the service refuses a base URL whose host resolves to any private, loopback, link-local, CGNAT, multicast or reserved address (422 `ai_base_url_not_public`, field `base_url`); inside the internal network a public name does not resolve, so there the proxy is the check (without `AI_TENANT_EGRESS_DIR`, that is without a proxy, an unresolved host is refused at save). `ai-egress` reads those files at start and every `AI_EGRESS_WATCH_SECONDS` (default 5) seconds: when they change it renders the configuration again, has squid check it, and reloads squid with SIGHUP; an invalid line is logged (`ai-egress: skipping invalid tenant host`) and skipped, and a configuration squid rejects is not applied. Tenant hosts allow CONNECT to port 443 only, and squid denies the connection when the host does not resolve or resolves to a private address (checked at connect time, so a name that later resolves privately is refused as well). Static `AI_EGRESS_HOSTS` entries may resolve privately (a local model server), but like tenant hosts never to a loopback, unspecified or link-local (cloud metadata) address or to the proxy's own addresses. The server's public address is not known inside the container and is not refused by these rules. Squid holds a resolved address for at least 60 seconds even when its record says TTL 0 (`negative_dns_ttl`, also its floor for positive answers) and at most 5 minutes. A new key's host is therefore reachable a few seconds after the save. To withdraw a tenant's host by hand, delete its `.hosts` file from the volume.

Notes on this mechanism. (1) A published tenant host is reachable by any request the `ai` container makes, not only by that tenant's calls; this is acceptable because a tenant's key is only ever sent to its own host, and the host stays limited to port 443 and to public addresses. Per-tenant proxy authentication does not exist: it is a known limit to lift at scale. (2) An operator who lists an internal dotted host on port 443 in `AI_EGRESS_HOSTS` (for example `llm.corp.example`) makes it allowed by the static rule, which squid evaluates before the tenant rules, so a tenant base URL naming it is reachable too; in a sovereign single-tenant deployment that is the intended way to reach an internal model server, and elsewhere such a host should not be listed on 443. (3) The private-destination check is squid's `dst` ACL, evaluated when it connects. It denies a host when any address it resolves to is private; this was confirmed on the live image with a name that has one public and one private address. That a name which resolves privately only later (DNS rebinding) is refused rests on squid connecting to the address set it just checked, as it does through its own DNS cache; a time-varying DNS answer was not reproduced. (4) At start `ai-egress` has squid check the configuration; if the tenant files make it invalid it starts with the static hosts only and logs `starting with the static hosts only`, and the watcher applies the tenant hosts once the files are valid. (5) The watcher is supervised by the entrypoint and restarted with a log line if it stops. (6) After upgrading a deployment that already has tenant schemas, run `--initialize-tenant <db>` for each (idempotent): it adds the `key_base_url` column; until then reading the tenant configuration fails.

Platform provider: the `ai` service reads the providers and models LiwanOS pays for from one JSON file, `AI_PLATFORM_PROVIDER_FILE` (`revision`, `margin_bps`, `providers`, `models`, `routes`; the format is in `apps/ai-service/README.md`, "Platform provider"), never from its environment. In a dedicated or customer-hosted deployment `deploy/ai/platform_provider.py` writes it to the path given on its command line, so the operator runs `python3 ai/platform_provider.py .env <LIWAN_AI_PLATFORM_DIR>/platform-provider.json` (default `data/ai`, relative to `deploy/`) to put the file in the directory Compose mounts into `ai` (**mode `600`, owned by uid 10001**: the writer must run as root, otherwise the writer exits non-zero without writing and says so, unless `LIWAN_AI_PLATFORM_FILE_UNOWNED=1` accepts an unowned file where bind-mount ownership is ignored, such as Docker Desktop; replaced atomically, `revision` raised only when a value changes, no value printed; `deploy/.env` is read close to how Compose reads it: the last assignment of a name wins and a trailing ` # comment` is not part of the value, but a value that is only a comment is treated as empty (Compose would keep it literally), so the writer refuses it; it refuses to write the file, naming `AI_MODEL`, when it is empty), from the operator variables `AI_PROVIDER`, `AI_MODEL`, `AI_API_KEY` and `AI_BASE_URL` of `deploy/.env` (a single-model file: one provider, one model, `routes.default`; every capability and quality level uses that model), plus the optional `AI_STREAM_USAGE`, `AI_PRICE_INPUT` and `AI_PRICE_OUTPUT` (USD per million tokens, at most five decimals) and `AI_MARGIN_BPS` (0 to 10000, default 0); no container receives them. `deploy/stack/compose.yml` mounts the directory read-only at `/etc/liwan-ai` (override the host directory with `LIWAN_AI_PLATFORM_DIR`); the directory is mounted, not the file, so an atomic replacement is seen. To change the provider, edit the variables and run `python3 ai/platform_provider.py .env data/ai/platform-provider.json` from `deploy/`: the service checks the file every 5 seconds, rebuilds its models when the content is valid (an invalid model entry is dropped with a logged reason and its routes fall back; only a structural error or an unusable `default` rejects the file), and otherwise keeps the last valid configuration and logs the rejection by reason (never the key). A missing file starts `ai` unconfigured (no platform provider; the control plane writes the real one later); an invalid file stops `ai` at start, naming the field. In shared SaaS (`deploy/stack/compose.yml`) the directory is `LIWAN_AI_PLATFORM_DIR`, which the control plane writes (`LIWAN_AI_PLATFORM_PROVIDER_PATH`, an absolute path to `platform-provider.json` in that directory) when the vendor saves the provider in the vendor console (AI provider page): the same one-way, file-based pattern as the tenant registry, so the product keeps running on the last configuration when the control plane is down. The control plane runs as its own user and writes the file **mode `640`** (the dedicated file is mode `600` owned by 10001, see above); give the directory the group of uid/gid 10001 (for example `chgrp 10001` with the setgid bit) so `ai` can read it and no other user can. `LIWAN_AI_PLATFORM_DIR` has a default (`./data/ai`) in the shared overlay too, so `tools/shared_acceptance_live` keeps rendering; if it points at a directory without `platform-provider.json`, `ai` starts unconfigured until the control plane writes the file. On a host prepared with `deploy/control-plane/init-host.sh` the directory is `<LIWAN_CONTROL_STATE_DIR>/ai-platform`, created empty and setgid with group 10001. A custom endpoint chosen in the vendor console must be a public https address on port 443: ai-egress opens no other port for a published host, so the control plane refuses another port with `invalid_base_url_port`. The vendor console page needs `vendor.ai.manage` (owner only by default); the control plane contacts providers only at public addresses, except for the self-hosted Ollama preset, and audits every save, model list and connection test (preset, host, outcome, never the key). The public hosts of every configured platform provider are published to `ai-egress` by the service itself as one `platform.hosts` file (one host per line) in the tenant-host volume, so a new public provider needs no `AI_EGRESS_HOSTS` edit; an internal host (a self-hosted Ollama) still does.

Variables (see `deploy/ai/.env.example`): `AI_PROVIDER` (`anthropic`, `openai`, `ollama`, `openrouter` or `openai_compatible`, which needs `AI_BASE_URL`), `AI_MODEL` (required once enabled; `deploy/ai/platform_provider.py` refuses to write the file when it is empty), `AI_API_KEY` (required for anthropic/openai/openrouter/openai_compatible), `AI_BASE_URL`, `AI_STREAM_USAGE` (optional `true`/`false`: ask the provider's stream for token counts; a custom `AI_BASE_URL` is not asked unless this is `true`, and then its calls carry no token counts and the token limits cannot be enforced), `AI_OPENROUTER_REFERER` and `AI_OPENROUTER_TITLE` (optional, openrouter only), `AI_RUN_RETENTION_DAYS` (default 30), `AI_DB_PASSWORD`, `AI_SERVICE_TOKEN`. The last two are generated by `deploy/ai/ensure_secrets.sh`, run when `COMPOSE_PROFILES` in `deploy/.env` contains `ai`; other variables stay operator-set, so a deployment that never enables AI needs none of them. `AI_DEV_INSECURE` is not a deployment variable: see the note after the enabling steps.

OpenRouter: set `AI_PROVIDER=openrouter`, `AI_API_KEY` to the OpenRouter key and `AI_MODEL` to an OpenRouter model id such as `anthropic/claude-sonnet-4.5`; the optional `AI_OPENROUTER_REFERER` and `AI_OPENROUTER_TITLE` are sent as `HTTP-Referer` and `X-Title` for attribution. Any other OpenAI-compatible endpoint needs only `AI_PROVIDER=openai` with `AI_BASE_URL`.

Enabling:

1. `AI_DB_PASSWORD` and `AI_SERVICE_TOKEN` are generated by `deploy/ai/ensure_secrets.sh`, run once when `COMPOSE_PROFILES` in `deploy/.env` contains `ai`: a name that is absent or empty gets a 64-character hex value written into `deploy/.env` (mode `600`), a value that already exists is kept byte-for-byte, and no value is ever printed. An existing `AI_DB_PASSWORD` must stay URL-safe (hex or base64url) because it is placed inside `AI_DATABASE_URL`, the control database URL, which you set to `postgresql://liwan_ai:<AI_DB_PASSWORD>@db:5432/liwan_ai`. `AI_SERVICE_TOKEN` is at least 24 characters; `web` sends it as `X-Liwan-Service-Token` (`NUXT_AI_SERVICE_TOKEN`) and the service rejects any other caller. `AI_TOKEN_KEY` is generated the same way and given to `web` only (`NUXT_AI_TOKEN_KEY`): it opens the tokens that carry mobile numbers and emails past the provider, so the `ai` service never holds it; rotating it leaves the tokens already in conversations unrestored. Set `AI_DATABASE_URL` to `postgresql://liwan_ai:<AI_DB_PASSWORD>@db:5432/liwan_ai` after reading the generated password from `deploy/.env`.
2. In `deploy/.env` set `COMPOSE_PROFILES=ai`, `NUXT_AI_SERVICE_URL=http://ai:8600`, `AI_MODEL`, the provider variables (written to the platform provider file by `deploy/ai/platform_provider.py`) and `AI_DATABASE_URL`. `AI_SERVICE_TOKEN` and `AI_DB_PASSWORD` come from step 1; Compose refuses to start the `ai` service when the token is empty, and so does the service itself. `AI_DATABASE_URL` is mandatory: the service refuses to start without it (only `AI_ALLOW_MEMORY_STATE=true` allows in-memory state, for development). A claimed write whose executor crashed is never executed twice: after the stale window the run reports `failed` and only a new user message continues it.
3. Bootstrap the AI state once per deployment and once per tenant: `python -m liwan_ai_service.store --initialize-control` (`docker compose run --rm -T ai python -m liwan_ai_service.store --initialize-control`), then `--initialize-tenant <db>` for each tenant. Both are idempotent; run them in that order when the `ai` profile is enabled; a tenant database created by another route still needs the tenant schema and the tenant bootstrap described under Database isolation below.
4. The release starts `ai` with the other services. Without `NUXT_AI_SERVICE_URL` the `/ai` page stays hidden; outside development an AI URL with an empty token also keeps it hidden (the server logs one line naming the variable).

AI prepaid balance (spec 2026-11-10 §5.4): the release that enforces `ai.balance.granted` refuses every new paid run of a SaaS tenant whose delivered total is 0 — only the free allowance pays, and `ai.allowance.monthly` is 0 at launch — so confirm the total before upgrading a tenant database to it. A tenant holding the key with a positive value (a paid `ai_topup`, which the control plane adds and pushes with the entitlement) or a non-zero `ai.allowance.monthly` keeps working; a tenant that holds 0 is refused `403 ai_balance_empty` for every new run until one arrives, and an Odoo upgrade triggers no redelivery: the control plane's reconcile only corrects the values of a tenant that already holds the three AI keys. The trial allowance is spendable only while `ai_trial_start` and `ai_trial_end` are set on `liwan.tenant.profile`, and the delivery that pushes them is not built yet, so a tenant without a top-up has no assistant at all. Enforcement spends only what the usage recorder reports (next paragraph); every AI run is refused while the recorder is unavailable. A `non_saas` deployment has no balance and is never blocked by it.

AI usage recorder (issue #557, one path in every mode): once a run ends, `web` reports its provider calls (the usage ledger, which is the prepaid balance: each charged row records `charge_paid`, the part taken from `ai.balance.granted`, and the rows are never deleted by any job) to `POST /api/v1/ai/usage/service` as the technical account `liwan_ai.user_ai_usage`, so a logout, an expired cookie or a revoked `ai.use` during a run no longer drops its rows. The same route serves shared, dedicated and `non_saas` deployments. The old session route `POST /api/v1/ai/usage` and the cookie spool in `web` are gone. Credential: one deployment root secret, `LIWAN_AI_USAGE_KEY` (64 hex characters), held by `web` and `odoo` only (`deploy/stack/compose.yml`; never `ai`, the guard, the relay or `restore-odoo`). `deploy/ai/ensure_secrets.sh` generates it locally with `openssl rand -hex 32` when it is empty in `deploy/.env` (mode `600`, never echoed or logged); no Odoo shell and no key stored in a tenant database are involved. The bearer on the wire is `hex(HMAC-SHA256(key=root, msg="liwan-ai-usage/v1\n" + database))`, computed by `web` for the tenant database and recomputed by Odoo for its own, so one tenant's value is refused in another database and a restored copy under a different name cannot be billed. Account: active but with no password and no sign-in, in no user type so it is not a seat, holding the one capability `ai.usage.record` and nothing else. The bearer is accepted by Odoo only on that one route, forwarded by `web` and the shared guard only on that exact `POST` target, and never sent with a session cookie. The route validates each batch's `user_id` as an internal user (a leaver's calls still count) of `user_company_id`, so a row cannot be attributed to another user or company; a re-sent batch is settled by `(user_id, conversation_id, call_id)`. The route carries no feature gate of its own (the empty probe still needs the assistant in the policy) and passes the tenant lifecycle guard in every state, a suspension included: a call already made is always recorded. A row is admitted only against its own turn: the start row in `liwan.ai.audit` that the row names in `turn_id`, a message, setup or help row of the same user, company, conversation and billing. The user's own session writes that row before the AI service is asked, the AI service keeps its id in the run state and names it on every call it reports, and the server stamps its `billing` (the tenant's provider mode for a paid message, `setup` for a free agent). A row that names no such turn is refused with 422 `not_found` on `items.<i>.turn_id` and waits like any other refused row. Fail closed: before every run and every resume `web` requires a well-formed root and a healthy recorder, probed with an empty `{"items": []}` report (cached about ten minutes per tenant, re-probed at most every 15 seconds while refused); a missing or malformed root in `web` or `odoo`, a refused probe or a 401/403 on a real report makes the assistant answer 503 `ai_unavailable` before the audit row is written and before any tool runs, and Odoo itself refuses to start a run when it holds no well-formed root. The log shows one line by class and count, `UsageRecorderUnavailable`. Rows Odoo has not accepted yet wait in `web`'s memory, kept per tenant, and are retried by a timer and when the next AI run of that tenant ends, within an hour, and sent once more when `web` receives SIGTERM; rows still unaccepted when the process exits are lost (a refused or unreachable Odoo is logged by status or class and row count, never silently). No durable store exists yet; a durable usage outbox is a separate later task. Rotate by replacing the value (`deploy/ai/write_env_secret.sh`, mode `600`) and recreating `odoo`, then `web`; AI runs answer 503 while the two disagree, and rows still in the old `web` process's memory are lost at its restart, so rotate when idle.

AI usage recorder, blast radius and incident procedure (issue #557): the bearer can only add usage rows, and only within bounds the route enforces in `liwan_ai/models/ai_usage.py`. A row is one provider call, and no per-row number tighter than the AI service's own wire contract (100,000,000 per count) is safe: the per-run input ceiling is checked between calls and `input_tokens_per_run=0` disables it, so a legitimate call can exceed any configured ceiling and refusing it would lose real usage. The abuse bound is therefore aggregate and tenant-wide, counted under the recorder lock over every company: at most 600 rows and at most 200,000,000 tokens (two maximal rows, so any valid row fits an empty window) in the last minute; `called_at` no older than 24 hours (the web spool gives a row up after one hour) and no more than 5 minutes ahead. Refusals are a structured 422 (`items.<i>.<field>`, or `items` when one request alone is above the token ceiling and must be split) or a 429 `rate_limited` with `retry_after_seconds`. The numbers are single-sourced in `packages/contracts` `AI_USAGE_SERVICE_LIMITS` and a test compares them with Odoo and with the AI service contract. `web` splits its requests by the same ceiling and never discards a row because of a refusal: a row leaves its spool only when Odoo has it (200, or 409 for a row already held under another company) or at the spool age bound (one hour, counted in a log line, the last resort because this process keeps no durable store); a refused row is kept, logged loudly (`KEPT ...`) and retried by a timer and when the next AI run of that tenant ends on that `web` process, at most once a minute per row (the timer reuses that tenant's last request, so after a registry or release change the rows wait for its next run), and a 429 or a 401/403 backs every row off. "Never dropped" means never dropped because of a refusal: the process and per-tenant row bounds still evict the oldest rows, each with a counted log line. Admission and insertion are serialized per recorder with a row lock on the recorder's own user row (`lock_for_update(allow_referencing=True)`, ORM, no SQL, no `sudo()`): a request that finds it held is refused at once with a 429 (`retry_after_seconds: 1`), so parallel requests cannot each spend the same budget. What a leak exposes: the holder of one derived bearer also needs the internal network or the proxy token, and can then add usage rows in that one tenant within the bounds above, which can use up that tenant's whole prepaid balance; they can read nothing and cannot sign in. The holder of the root secret has the same reach in every tenant of the deployment. The root is never in the tenant registry, the browser, the AI service, the control plane or a tenant database. If you suspect a leak or abuse: (1) replace the root with `deploy/ai/write_env_secret.sh` and recreate `odoo`, then `web`, at once; (2) find the rows: they were created by the user `liwan_ai_usage` (`create_uid`) after the suspected time; (3) there is NO route or capability to void usage rows yet. Removing them today is an operator database intervention (delete from `liwan_ai_usage` where `create_uid` is the recorder and `create_date` is in the suspect window, after a backup, in a maintenance window). Deleting the rows alone does not refund them: the balance is the tenant's running total `liwan.tenant.profile.ai_paid_total`, not a sum over the remaining rows, so reconcile that total to the verified ledger in the same window (`UPDATE liwan_tenant_profile SET ai_paid_total = (SELECT COALESCE(SUM(charge_paid), 0) FROM liwan_ai_usage)`) and check the tenant's balance before unblocking it. A voiding path (a capability plus an audited route that archives rows) is a follow-up of #557 and is not built. The browser's `Authorization` header is dropped by the dedicated proxy on every path (`legacyTenantResponse`), by `tenantTransport` (which sends only an explicit option) and by the shared guard (which passes only the server's header on the one POST target).

`AI_DEV_INSECURE=true` removes the service token requirement, so it is for development only. The service accepts it only together with `AI_ALLOW_MEMORY_STATE=true` and no `AI_DATABASE_URL`, and it must stay unset in any deployment.

Do not rotate `AI_SERVICE_TOKEN` or `AI_DB_PASSWORD` casually. The token is one shared secret: rotating it means restarting `web` and `ai` together, otherwise the old token still held by `web` is rejected and `/ai` fails until both run the same value. The password belongs to the `liwan_ai` role on a fresh `db_data` volume and to `AI_DATABASE_URL`, so rotating it needs the role, the URL and the `ai` service updated together. Re-running `deploy/ai/ensure_secrets.sh` never rotates either one.

Upgrading to the multi-provider platform file: the `ai` service accepts only the new format (`revision`, `margin_bps`, `providers`, `models`, `routes`) and refuses to start on the old single-provider file, so the file must be rewritten before the new `ai` container starts. Dedicated and customer-hosted installs: run `python3 ai/platform_provider.py .env data/ai/platform-provider.json` as root from `deploy/` first; it rewrites the file from the same `AI_*` variables and raises the revision. Shared SaaS: start the new control plane first; after its migrations it rewrites `platform-provider.json` from the stored configuration when the file is missing or differs (a configuration carried forward from the old single provider is written as it was, unpriced, so its calls report tokens and no cost until the vendor prices and tests the model), and only then restart `ai`. The vendor console shows `Delivered` only when the file is in the new shape and holds the stored revision.

Tenant provider keys: a tenant administrator may run the AI on the tenant's own provider key (AI settings page). The key is stored only in that tenant's `liwan_ai.ai_tenant_config`, encrypted inside PostgreSQL with `pgcrypto` (AES-256), which `deploy/ai/tenant_schema.sql` installs in schema `liwan_ai`. The secret is `AI_KEY_ENCRYPTION_KEYS` (`id:secret` pairs) with `AI_KEY_ENCRYPTION_KEY_ID` naming the one new keys use; `ensure_secrets.sh` generates `k1` once and never rotates it. Every ciphertext records its key id. To rotate: add a new pair (`k1:<old>,k2:<new>`), set `AI_KEY_ENCRYPTION_KEY_ID=k2`, restart `ai`, then run `docker compose exec ai python -m liwan_ai_service.tenant_config --rotate` (it prints counts only and exits 1 if a tenant failed). Keep the old pair while any backup taken before the rotation may still be restored: restoring a tenant needs every key id its ciphertext names. Without the keyring the tenant-key mode answers `ai_key_unavailable` and the platform provider keeps working.

Knowledge retrieval (AI phase 5): the assistant can search company records through a vector index kept in each tenant's `liwan_ai` schema. It needs three things. First, the `db` image must be `pgvector/pgvector:pg16` (pinned by digest in `deploy/stack/compose.yml`); on an existing deployment, replace the image and restart `db`, the data volume is unchanged because the image is the official `postgres:16` plus one extension. Second, the `vector` extension must exist in each tenant database. The `liwan_ai` role is not a superuser and the extension is not marked trusted, so the extension is created by the privileged tenant step (`deploy/ai/tenant_schema.sql`, run as the `postgres` admin role by the tenant provisioning), not by the service. Third, the embedding provider, set in `deploy/.env`: `AI_EMBEDDING_PROVIDER` (`openai` for any OpenAI-compatible endpoint, or `ollama`), `AI_EMBEDDING_MODEL`, `AI_EMBEDDING_BASE_URL` (optional) and `AI_EMBEDDING_API_KEY` (optional for `ollama`). With `AI_EMBEDDING_PROVIDER` unset, knowledge is off and the search tool answers `knowledge_unavailable`; nothing else changes. The embedding host also leaves through `ai-egress`, so add it to `AI_EGRESS_HOSTS` when it differs from the chat provider host. After upgrading to this release, run `--initialize-tenant <db>` again for each tenant (idempotent; it creates the queue and index tables). A tenant administrator then switches knowledge on in the AI settings page (section Knowledge). Changing `AI_EMBEDDING_MODEL` makes old vectors stale (a search compares only rows of the configured model): use the same page's "rebuild the index" action, which clears the cursors and re-queues every declared record.

Retention: each tenant keeps runs for its own `retention_days` (1 to 365, AI settings page). `AI_RUN_RETENTION_DAYS` is only the window a tenant starts with when its schema is bootstrapped; the scheduled cleanup deletes each tenant's runs past its own window.

Database isolation: the service connects as the dedicated role `liwan_ai`, which owns the `liwan_ai` control database and can connect to each tenant database with USAGE and CREATE on schema `liwan_ai` only. It is neither the `postgres` admin role nor `odoo`, and holds no grant on any Odoo table or sequence, having lost its own schema-`public` privileges, so it can read no Odoo table; PostgreSQL still gives every role USAGE on schema `public` and EXECUTE on functions through `PUBLIC`, and Odoo grants nothing on its tables to `PUBLIC`. `deploy/ai/init-db.sh` (mounted into `/docker-entrypoint-initdb.d/20-liwan-ai.sh`) runs on a fresh `db_data` volume only and, when `AI_DB_PASSWORD` is non-empty, creates the role and database, revokes `CONNECT` on `liwan_ai` from `PUBLIC`, and revokes `CONNECT` on every other existing database from `PUBLIC` and from `liwan_ai`. Every tenant database is closed to `PUBLIC` by the shared isolation step above on every creation path: the operator `tenant.create`, shared provisioning and restore in `tools/shared_saas_lifecycle` and the restore check in `python3 -B -m deploy.backup verify`. Each creates the database with the same recipe as Odoo (`tenant_create_database_sql`: `unicode`, `LC_COLLATE 'C'`, `template0`). `deploy/ai/tenant_schema.sql` then grants `CONNECT` selectively: when the `liwan_ai` role exists it grants `CONNECT` there, creates schema `liwan_ai`, grants `odoo` `USAGE` on it (the AI bootstrap, which runs as `liwan_ai`, grants the two queue tables `ai_outbox` and `ai_knowledge_queue` to the one role besides the owner that holds that `USAGE`, so Odoo can append to them; the database owner is the admin role and never receives them), and revokes `public` from the role; it does nothing when the role does not exist. Its `search_path` is pinned to `pg_catalog` (rule two of "Database roles"). A tenant database created by another route needs the isolation step first, then the same script once: `docker compose exec -T db psql -U postgres -d postgres -v ON_ERROR_STOP=1 -v tenant_db="<tenant_db>" < ai/tenant_schema.sql`, then the tenant bootstrap below.

Existing `db_data` volume (init scripts do not rerun): create the role and database once, by hand, with the password passed as a psql variable:

```sh
docker compose exec -T db psql -U postgres -d postgres -v ON_ERROR_STOP=1 -v ai_password="$AI_DB_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE liwan_ai LOGIN PASSWORD %L', :'ai_password') \gexec
CREATE DATABASE liwan_ai OWNER liwan_ai;
REVOKE CONNECT ON DATABASE liwan_ai FROM PUBLIC;
SELECT format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', datname) FROM pg_database WHERE datname <> 'liwan_ai' \gexec
SELECT format('REVOKE CONNECT ON DATABASE %I FROM liwan_ai', datname) FROM pg_database WHERE datname <> 'liwan_ai' \gexec
SQL
```

Then, for each tenant database, apply `ai/tenant_schema.sql` as shown above and run the control and tenant bootstraps:

```sh
docker compose run --rm -T ai python -m liwan_ai_service.store --initialize-control
docker compose run --rm -T ai python -m liwan_ai_service.store --initialize-tenant "<tenant_db>"
```

(`docker compose exec` forwards the host shell's `AI_DB_PASSWORD` through the `-v` argument, so export it first; the value never appears in SQL text.)

- Retention cleanup of old runs: `docker compose exec ai python -m liwan_ai_service.cleanup`, scheduled by the host cron; it visits every tenant database in the directory. The same sweep applies the offboarding events and deletes a leaver's conversations once the tenant's leaver retention (default 30 days) has passed.
- Memory and offboarding: employee and company notes live in `liwan_ai.ai_memory`. Odoo reports a user's deactivation and reactivation through `liwan_ai.ai_outbox`, the only table of the AI schema its database role may write (`INSERT`), granted by `--initialize-tenant`; the service drains it before every run, so a leaver's notes are gone before any later request. After upgrading the AI service, run `--initialize-tenant` again for every tenant, with the AI role that owns schema `liwan_ai` (the `ai` container's own credentials). On an empty schema it creates the tables at the release's schema version. On a schema an older release created it applies the missing schema steps in order, each in one transaction together with its version number in `ai_tenant_schema.schema_version`, so an interrupted run continues from the last finished step. On a schema already at the release's version it only validates and changes nothing, so it is safe to repeat. It never repairs a schema edited by hand: that one is refused, by the command and by the service, with `ai_state_incompatible` naming the version found and the version expected. Until the command has run, the service refuses that tenant the same way.
- Stopping `ai`, or never enabling the profile, changes nothing else: `web`, `odoo` and `proxy` do not depend on it (works in `saas` and `non_saas`).
- Threat model: the service holds no LiwanOS credential (no Odoo session or token, no `odoo` database password), only its own database role and the shared service token; all LiwanOS data reaches it per request through `web`, under the caller's own permissions.

## Isolated Odoo / E2E (`deploy/check_isolated.py`)

Fail-closed. Every isolation value is a required flag. There is no default
database, port, or base URL.

```sh
python3 deploy/check_isolated.py odoo \
  --worktree /absolute/worktree \
  --addons-path /absolute/worktree/odoo-addons \
  --stock-addons /Users/tariq/code/odoo/addons \
  --python /Users/tariq/code/odoo/.venv/bin/python \
  --odoo-bin /Users/tariq/code/odoo/odoo-bin \
  --odoo-conf /Users/tariq/code/odoo/odoo.conf \
  --scratch-db liwan_scratch_example \
  --scratch-lifecycle CREATE_NEW_SCRATCH \
  --http-port 8169 \
  --with-oca \
  --modules liwan_core,liwan_platform,liwan_api,liwan_document_service,liwan_directory,liwan_documents,liwan_approval_service,liwan_notify,liwan_operations,liwan_ai,liwan_chat,liwan_integrations_sa,liwan_meetings,liwan_payments,liwan_tasks,liwan_ai_notify,liwan_integrations_notify,liwan_integrations_payments,liwan_orders,liwan_payments_notify,liwan_customers,liwan_products,liwan_crm,liwan_crm_meetings,liwan_crm_tasks,liwan_integrations_customers,liwan_payments_customers,liwan_payments_products,liwan_inbox,liwan_crm_inbox,liwan_pmo,liwan_meetings_pmo,liwan_operations_pmo,liwan_tasks_pmo,liwan_hr,liwan_hr_inbox,liwan_finance,liwan_purchase,liwan_api_account,liwan_hr_expense_finance,liwan_hr_finance,liwan_pmo_finance,liwan_products_account,liwan_appointments,liwan_sales,liwan_sales_crm,liwan_sales_finance,liwan_helpdesk,liwan_helpdesk_crm,liwan_helpdesk_documents,liwan_helpdesk_inbox,liwan_helpdesk_sales,liwan_helpdesk_tasks,liwan_telephony,liwan_inventory,liwan_api_stock,liwan_inventory_finance,liwan_inventory_sales,liwan_subscriptions,liwan_sales_subscriptions,liwan_subscriptions_finance,liwan_healthcare,liwan_queue \
  --test-tags /liwan_core,/liwan_platform,/liwan_api,/liwan_document_service,/liwan_directory,/liwan_documents,/liwan_approval_service,/liwan_notify,/liwan_operations,/liwan_ai,/liwan_chat,/liwan_integrations_sa,/liwan_meetings,/liwan_payments,/liwan_tasks,/liwan_ai_notify,/liwan_integrations_notify,/liwan_integrations_payments,/liwan_orders,/liwan_payments_notify,/liwan_customers,/liwan_products,/liwan_crm,/liwan_crm_meetings,/liwan_crm_tasks,/liwan_integrations_customers,/liwan_payments_customers,/liwan_payments_products,/liwan_inbox,/liwan_crm_inbox,/liwan_pmo,/liwan_meetings_pmo,/liwan_operations_pmo,/liwan_tasks_pmo,/liwan_hr,/liwan_hr_inbox,/liwan_finance,/liwan_purchase,/liwan_api_account,/liwan_hr_expense_finance,/liwan_hr_finance,/liwan_pmo_finance,/liwan_products_account,/liwan_appointments,/liwan_sales,/liwan_sales_crm,/liwan_sales_finance,/liwan_helpdesk,/liwan_helpdesk_crm,/liwan_helpdesk_documents,/liwan_helpdesk_inbox,/liwan_helpdesk_sales,/liwan_helpdesk_tasks,/liwan_telephony,/liwan_inventory,/liwan_api_stock,/liwan_inventory_finance,/liwan_inventory_sales,/liwan_subscriptions,/liwan_sales_subscriptions,/liwan_subscriptions_finance,/liwan_healthcare,/liwan_queue

python3 deploy/check_isolated.py e2e \
  --worktree /absolute/worktree \
  --addons-path /absolute/worktree/odoo-addons \
  --scratch-db liwan_scratch_example \
  --scratch-lifecycle CREATE_NEW_SCRATCH \
  --base-url http://127.0.0.1:3100 \
  --odoo-url http://127.0.0.1:8169 \
  --ws-url ws://127.0.0.1:8169/websocket
```

`--with-oca` appends the pinned OCA addons (`deploy/oca-addons.json`, fetched with `python3 -B tools/oca_addons.py fetch`):
`liwan_finance` depends on them, so the `odoo` check cannot install it without them.
`--stock-addons` is the official extra addons directory (`project`, `hr`).
Core `base` is not there; it is validated as `<odoo-bin-dir>/odoo/addons/base`
and prepended on `--addons-path`. Passing the core `odoo/addons` directory as
`--stock-addons` is rejected.

E2E `--base-url` / `--odoo-url` / `--ws-url` must be loopback
(`127.0.0.1`, `localhost`, or `::1`) with an explicit non-default port.
HTTP(S) URLs may not carry a path, query, or fragment. The websocket URL path
must be exactly `/websocket`. Remote hosts are refused.

Refuses: `odoo19` / `production` / `postgres` names, names without `scratch`,
scratch names without `--scratch-lifecycle CREATE_NEW_SCRATCH`, ports
`80/443/3000/5432/8069/8072`, non-loopback URLs, credentialed URLs, relative
paths, missing liwan/project/hr/base manifests, `shell=True`.

`--scratch-lifecycle CREATE_NEW_SCRATCH` is an operator attestation only. The
wrapper does not query PostgreSQL, does not `createdb`/`dropdb`, and does not
verify that the database is new, empty, or unused. A name containing `scratch`
plus this token is not a proven new database.

The E2E wrapper overwrites `E2E_BASE_URL`, `NUXT_ODOO_URL`, `NUXT_ODOO_DB`, and
`NUXT_PUBLIC_WS_URL` from flags. Inherited `http://localhost:3000` or `odoo19`
values are discarded, not used as fallbacks.

Quality integration: merge `deploy/verification-checks.json` only after replacing
every `REPLACE_WITH_*` token. Leave `required: true`. Do not introduce `${ENV}`
substitution.

## Manual candidate copy (`capture --kind candidate`)

A one-off copy of one database, produced by the same package as the scheduled
backups and encrypted the same way. `capture` stages the dump and the objects
under `--work-root`, encrypts the archive with the current backup key, uploads it to the
store, and writes the manifest last; `fetch` brings it back as `database.dump`,
`objects.index`, `objects/` and `manifest.json`. The snapshot manifest carries
`consistency: "SNAPSHOT"` and `recovery_ready: false`, or the capture fails
without a success manifest. A copy into the bucket (no `--store-root`) needs
`LIWAN_TENANT_REGISTRY_PATH` to name a readable tenant registry, and the command
refuses without it. `status: skipped` means that no copy was made: the tenant was deleted.

### How a capture copies a running tenant

Odoo keeps running during a capture; nothing is stopped. The sequence is the
same for the release, the CLI, the timer and the vendor console:

1. `pg_dump -Fc --serializable-deferrable` writes `database.dump` as one
   snapshot of the database.
2. The package reads `ir_module_module` and `ir_attachment` back out of that
   dump with the `pg_restore` beside the configured `pg_dump`
   (`--data-only --schema=public --table=<table>`), so the list of files comes
   from the dump's own snapshot and never from the live database. A dump that
   holds a module in `to install`, `to upgrade` or `to remove` is refused at
   once: run the capture again when the module change is done.
3. Exactly the objects those attachment rows name (`store_fname`) are read
   from the filestore, each opened by key without following a link, and each
   compared with the `file_size` and the SHA-1 `checksum` the dump holds for it.
   A file nothing references is not read and is not part of the backup.
4. If a referenced object is missing or differs, the dump and the objects are
   discarded and the sequence starts again from a new dump, three times in all.
   A referenced file disappears only when its row was deleted after the snapshot
   and Odoo's garbage collection then ran, and a new dump no longer references
   it. If the third attempt still falls short the capture is refused with
   `the capture was refused after 3 attempts: N referenced object(s) missing and
   M altered` and no manifest is written. The message carries counts, never a
   file name. A tenant in this state has lost an attachment: its captures stay
   refused until the attachment is repaired.

`SNAPSHOT` is the only value `consistency` takes. It means one database snapshot
plus every object that snapshot references, each verified against the checksum
inside the dump. It does **not** mean the tenant was quiet, it does not cover an
object written after the snapshot, and it is **not** recovery-ready: only
`verify` or `drill` proves a copy restores.

### Size, disk and time

No constant limits the size of a workspace. The bounds come from the workspace:

- A capture first asks the server for the size of the tenant's database. The admin role asks it in database
  `postgres`, through the `psql` beside `pg_dump`, and reads nothing inside the tenant's database. The work disk
  must have twice that size free, plus 512 MiB. Once the dump exists, its own rows state the files, and the disk
  must hold two copies of the dump and the files before the first of them is copied. A refusal is
  `storage_insufficient`. Rows that state a wrong size cost that tenant its own capture: a file is never copied
  past the stated size, and no stage writes into the last 512 MiB of the disk.
- The manifest states `plaintext_bytes`, `contents_object_count`, `contents_object_bytes`, `attachment_count` and
  `database_bytes`. A restore writes exactly those files and bytes: one more is `archive_limit`, one less `archive_invalid`.
- A restore checks both disks before it reserves or fetches anything, and again before it creates the database. The
  state disk needs the larger of two copies of the opened artifact, or one copy and the tar of the files. The Docker
  disk needs the database, 1 GiB of write-ahead log and the files. On a host where both are one disk, the sum of the
  opened artifact, the tar and the target must fit: for 10 GiB of files and a 2 GiB database, about 35 GiB.
- A stage that moved nothing for 20 minutes is ended (`artifact_stalled`), in the console and on the host. A job that
  moves too slowly to finish is ended too (`stage_ceiling`): a capture or a console restore may take one hour, plus one
  second for each 2 MiB of its workspace (`SLOWEST_BYTES_PER_SECOND` and `CEILING_FLOOR_SECONDS` in `deploy/backup/watch.py`).
  For 10 GiB of files and a 2 GiB database that is 2 hours 42 minutes; the job, its database calls and its uploads included.
  It is never more than 24 hours, whatever the size, for a capture and for a console restore (`MAXIMUM_JOB_SECONDS`, same file).
  Only bytes moved count as progress, never time spent working. The worker ends an effect that reports nothing for 30 minutes (`shared_effect_timeout`), and the
  gate does the same after 45 minutes if the worker does not. A stage of `restore-original` is the one exception:
  it may take the whole four hours of the RTO.
- The registry-bound scheduler and release can copy mixed local and external attachments with a
  [trusted tenant binding](#registry-bound-external-attachments). An unsupported object-storage reference
  is refused as `object_storage_unsupported` (exit 5). Resolve the binding or storage code before retrying.

### Run a capture and a fetch

```sh
export LIWAN_BACKUP_KEYRING_DIR=/absolute/path/to/keyring   # mode 0700; one key file per key id, each 0600 or 0400
export LIWAN_BACKUP_KEY_ID=k1                                # the key this capture is encrypted with
python3 -B -m deploy.backup capture --tenant <source-name> --kind candidate \
  --db-name customerdb \
  --filestore /absolute/data_dir/filestore/customerdb \
  --store-root /absolute/storage \
  --work-root /absolute/private/capture-volume \
  --pg-dump /opt/homebrew/bin/pg_dump \
  --pg-host 127.0.0.1 \
  --pg-port 5432 \
  --pg-user tariq
python3 -B -m deploy.backup fetch --tenant <source-name> --kind candidate \
  --store-root /absolute/storage --destination /absolute/empty-parent/backup-id
```

`--tenant` is the source name the artifact is stored under
(`<source-name>/candidate/<UTC stamp>/`), a lowercase registry-shaped id
(`^[a-z0-9][a-z0-9_-]{0,62}$`); with `--db-name` and `--filestore` the database
and filestore are the ones named, never the registry's. Omit `--store-root` to
use the bucket and its `LIWAN_BACKUP_S3_*` credentials. A `candidate` artifact
is outside the retention windows: `prune` keeps it as an unrecognised object and
only `purge` deletes it.

### Backup keyring and rotation

Every manifest names the key that sealed its artifact (`key_id`, inside the
authenticated payload, format `odoo-pg-bucket-v4`). A fetch, drill or restore
opens the artifact with the key file of that id and fails by id when the file is
not in `LIWAN_BACKUP_KEYRING_DIR`. A manifest of an earlier format
(`odoo-pg-bucket-v2`, `odoo-pg-bucket-v3`) is refused by that name before anything
is downloaded: restore such an artifact with the release that wrote it. The vendor
console reports it as `backup_format_retired`. A remote `age` check needs listing access only. It measures structural
completeness and time, and cannot authenticate a backup. When expired copies would be removed,
`prune` also needs the backup keyring to authenticate the surviving manifest for each affected kind.
Keep this on the capture host. The independent watcher receives no keyring or deletion credentials.

To rotate: add a new key file (`umask 077; openssl rand -hex 32 > "$LIWAN_BACKUP_KEYRING_DIR/k2"`),
set `LIWAN_BACKUP_KEY_ID=k2` in every env file that carries it
(`/etc/liwan-release/<env>.env`, `/etc/liwan/tenant-backup.env`, `/etc/liwan/control-backup.env`,
`/etc/liwan/effect.env`, the shared worker env) and restart the services that read
them. New captures use `k2`; older artifacts stay restorable while `k1` stays in
the directory. Artifacts are never re-encrypted. Then re-export the recovery bundle (`docs/operations/recovery-keys.md`).

```sh
python3 -B -m deploy.backup keys --store-root /absolute/storage   # or the bucket variables
```

`keys` prints the current id and, per key id, how many complete artifacts of every
source and kind name it and whether its file is in the ring. The label is read
from the manifest's plain JSON (a restore authenticates it), so the count guides
retirement and is not evidence about one artifact. A key file can be retired when
its count is zero; keep a copy of every key off the host until then.

### Operator evidence required

1. `LIWAN_BACKUP_KEYRING_DIR` (mode `0700`) holding one file per key id, each
   mode `0600` or `0400` with one line of 16 to 1022 bytes, and
   `LIWAN_BACKUP_KEY_ID` naming the file captures use. Without the file an
   artifact names, it cannot be fetched.
2. A restore test (`verify` or `drill`). The capture will not claim one was done.
3. Filestore path must be `<data_dir>/filestore/<db_name>`, and `pg_restore`
   must sit beside the `--pg-dump` binary.
4. `--work-root` and `--store-root` must be absolute, and the fetch destination
   must not already exist (no overwrite/delete).
5. No password flag. Do not put secrets on the argv list: libpq reads
   `PGPASSFILE` and `PGPASSWORD` from the environment.

### What the manifest pins

The manifest records the bytes it copied, computed on the copy in the output
directory:

| Field | Meaning |
| --- | --- |
| `database_sha256` | SHA-256 of `database.dump` |
| `contents_sha256` | SHA-256 of `objects.index` |
| `contents_object_count` | number of objects under `objects/` |
| `contents_object_bytes` | sum of their sizes |

`objects.index` is one `<object sha256>  <key>` line per object in sorted key
order. Its digest changes when an object's bytes or key change, or an object is
added or removed. To reproduce it by hand, from inside `objects/`:

```sh
find . -type f | sed 's|^\./||' | LC_ALL=C sort | while read -r f; do echo "$(shasum -a 256 "$f" | cut -d' ' -f1)  $f"; done | shasum -a 256
```

A manifest without these four fields, or with another `consistency` than
`SNAPSHOT`, is not a backup manifest and is refused by `verify`.

The filestore path itself must not be a symlink. Under it, a symlink (at the
file or at a parent directory) or a special file (fifo, socket, device) where
an attachment should be is not an object: the capture counts it as missing and
is refused as above. The copy never carries links. `verify` refuses a link or a
special file in a backup directory and refuses a symlinked `database.dump`.

### One backup per database

A run takes a non-blocking `flock` on `<db_name>.lock` and holds it until it
exits, on every path including failure. A second run for the same database,
whatever its store, is refused at once with `another backup of database
<db_name> is already running (lock <path>); refusing a concurrent run`, the
reason `backup_in_progress` in its JSON and exit code 75 (busy: try again
later). The scheduled run reports such a database as busy: it raises no
`backup_failed`, and a daily copy that is due stays owed for the next run. Runs
for different databases do not wait on each other. The lock is released if the
process dies.

The lock file lives in `/run/liwan-backup-locks/` (`LIWAN_BACKUP_LOCK_DIR`
overrides it for a caller that is not root, and an unset, unusable default is
refused naming that variable; there is no fallback to `/tmp`). The directory is
created `0700` when absent and refused unless the current user owns it and no
group or other can write to it; the lock file itself is created `0644` and
opened read-only because `flock` needs no write access. The directory sits
outside `/tmp`, so a service with `PrivateTmp` and a release see the same
files: `liwan-tenant-backup.service` provides it with `RuntimeDirectory`
(`RuntimeDirectoryPreserve=yes`, so it survives the oneshot). A release holds
`<db_name>.hold` exclusively from the start of its own captures until it commits or rolls back,
and a capture takes the same file shared first: a capture that meets a release
exits `75` (held), writes nothing and is not an alert. NFS is not supported for
the lock directory, since an exclusive `flock` on NFS needs a file opened for
writing.

### Verifying the copy

`verify` compares `database.dump`, `objects.index` and `objects/` with the
manifest before it can report `restore_verified: true`. A mismatch is listed
in `checks.backup_integrity_mismatches` (`database_sha256`, `contents_sha256`,
`contents_object_count`, `contents_object_bytes`), the object counts are in
`checks.objects_expected` and `checks.objects_actual`, the objects the index
names that the directory lacks are in `checks.missing_objects`, and
`restore_verified` is `false`.

`recovery_ready` is always false in the manifest.

### What this tool will not do

- restore over the live database (`verify` restores into a new scratch database)
- schedule itself; retention runs only when `prune` is invoked
- delete artifacts except beyond the retention windows (`prune`) or for a
  retired tenant (`purge`)
- stop or start Odoo, PostgreSQL, Nuxt, Caddy, or Compose
- drain sessions or certify that the tenant was quiet
- backup `odoo19` / `production` / `postgres`
- claim RPO or RTO; a verified restore is `verify`'s separate record

## Restore and verification (`verify`)

Restore a candidate backup into a new scratch database and a new filestore
directory. Supply absolute paths to the PostgreSQL client tools:

```sh
ODOO_ROOT=/Users/tariq/code/odoo
WORKTREE=/Users/tariq/code/liwan/.worktrees/phase-0-reliability
ODOO_CONF=/absolute/path/to/scratch-only.conf
# Use a separate scratch config, never the live/upstream config. Disable
# configured tests and log files; CLI flags below override DB, data and ports.
export PYTHONDONTWRITEBYTECODE=1
ODOO_PYTHON="$ODOO_ROOT/.venv/bin/python"
PGHOST=${PGHOST:-127.0.0.1}; PGPORT=${PGPORT:-5432}; PGUSER=${PGUSER:-tariq}
# Set PGPASSWORD through the environment when local PostgreSQL auth requires it;
# do not put a password on an argv list.
PGBIN=$(dirname "$(command -v pg_dump)"); WORK=$(mktemp -d)
# The restore refuses a superuser: it connects as a plain role with CREATEDB (see "Restore drill").
RESTORE_USER=${RESTORE_USER:-liwan_drill}
# The pinned OCA repositories come last (liwan_finance depends on them).
OCA_PATH=$(cd "$WORKTREE" && python3 -B tools/oca_addons.py path --check)
"$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" -c "$ODOO_CONF" \
  --addons-path="$ODOO_ROOT/odoo/addons,$ODOO_ROOT/addons,$WORKTREE/odoo-addons,$OCA_PATH" \
  --db_host="$PGHOST" --db_port="$PGPORT" --db_user="$PGUSER" \
  -d liwan_drill_src_scratch --db-filter='^liwan_drill_src_scratch$' \
  --data-dir="$WORK/data" --without-demo=all \
  -i liwan_core,liwan_platform,liwan_api,liwan_document_service,liwan_directory,liwan_documents,liwan_approval_service,liwan_notify,liwan_operations,liwan_ai,liwan_chat,liwan_integrations_sa,liwan_meetings,liwan_payments,liwan_tasks,liwan_ai_notify,liwan_integrations_notify,liwan_integrations_payments,liwan_orders,liwan_payments_notify,liwan_customers,liwan_products,liwan_crm,liwan_crm_meetings,liwan_crm_tasks,liwan_integrations_customers,liwan_payments_customers,liwan_payments_products,liwan_inbox,liwan_crm_inbox,liwan_pmo,liwan_meetings_pmo,liwan_operations_pmo,liwan_tasks_pmo,liwan_hr,liwan_hr_inbox,liwan_finance,liwan_purchase,liwan_api_account,liwan_hr_expense_finance,liwan_hr_finance,liwan_pmo_finance,liwan_products_account,liwan_appointments,liwan_sales,liwan_sales_crm,liwan_sales_finance,liwan_helpdesk,liwan_helpdesk_crm,liwan_helpdesk_documents,liwan_helpdesk_inbox,liwan_helpdesk_sales,liwan_helpdesk_tasks,liwan_telephony,liwan_inventory,liwan_api_stock,liwan_inventory_finance,liwan_inventory_sales,liwan_subscriptions,liwan_sales_subscriptions,liwan_subscriptions_finance,liwan_healthcare,liwan_queue \
  --http-port=8169 --http-interface=127.0.0.1 --workers=0 --max-cron-threads=0 --stop-after-init
export LIWAN_BACKUP_KEYRING_DIR="$WORK/backup-keyring" LIWAN_BACKUP_KEY_ID=k1
(umask 077 && mkdir "$LIWAN_BACKUP_KEYRING_DIR" && openssl rand -hex 32 > "$LIWAN_BACKUP_KEYRING_DIR/$LIWAN_BACKUP_KEY_ID")
python3 -B -m deploy.backup capture --tenant liwan_drill_src_scratch --kind candidate \
  --db-name liwan_drill_src_scratch --filestore "$WORK/data/filestore/liwan_drill_src_scratch" \
  --store-root "$WORK/store" --work-root "$WORK/capture" --pg-dump "$PGBIN/pg_dump" \
  --pg-host "$PGHOST" --pg-port "$PGPORT" --pg-user "$PGUSER"
python3 -B -m deploy.backup fetch --tenant liwan_drill_src_scratch --kind candidate \
  --store-root "$WORK/store" --destination "$WORK/backup"
python3 -B -m deploy.backup verify --backup-dir "$WORK/backup" --target-db liwan_drill_restored_scratch \
  --target-filestore "$WORK/restored-data/filestore/liwan_drill_restored_scratch" \
  --pg-restore "$PGBIN/pg_restore" --psql "$PGBIN/psql" \
  --pg-host "$PGHOST" --pg-port "$PGPORT" --pg-user "$RESTORE_USER"; echo exit=$?
```

Success writes `restore-verification.json` beside the backup with
`"restore_verified": true` and no missing attachment files, and exits `0`; a
copy that cannot be verified exits `3`. This is a separate verification record;
the tool never changes `manifest.json`, so its capture-time
`consistency: "SNAPSHOT"` claim remains unchanged.

Start Odoo against the restored scratch database without `-i`, `-u`, or
`--stop-after-init`, then check its health endpoint:

```sh
"$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" -c "$ODOO_CONF" \
  --addons-path="$ODOO_ROOT/odoo/addons,$ODOO_ROOT/addons,$WORKTREE/odoo-addons" \
  --db_host="$PGHOST" --db_port="$PGPORT" --db_user="$RESTORE_USER" \
  -d liwan_drill_restored_scratch --db-filter='^liwan_drill_restored_scratch$' \
  --data-dir="$WORK/restored-data" --http-port=8169 --http-interface=127.0.0.1 \
  --workers=0 --max-cron-threads=0 &
RESTORED_PID=$!
sleep 25; curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8169/web/health
```

The expected response is `200`. Stop only that process with
`kill "$RESTORED_PID"; wait "$RESTORED_PID"` after the check. Delete one
SQL-referenced attachment from the fetched filestore and repeat the restore
into another scratch database to prove the verifier returns exit `3` and names
the missing file in `missing_attachment_files`:

```sh
STORE_FNAME=$("$PGBIN/psql" --host="$PGHOST" --port="$PGPORT" --username="$PGUSER" \
  -d liwan_drill_src_scratch -At \
  -c "SELECT store_fname FROM ir_attachment WHERE store_fname IS NOT NULL ORDER BY store_fname LIMIT 1")
test -n "$STORE_FNAME"
rm -- "$WORK/backup/filestore/$STORE_FNAME"
python3 -B -m deploy.backup verify --backup-dir "$WORK/backup" --target-db liwan_drill_restored2_scratch \
  --target-filestore "$WORK/restored-data/filestore/liwan_drill_restored2_scratch" \
  --pg-restore "$PGBIN/pg_restore" --psql "$PGBIN/psql" \
  --pg-host "$PGHOST" --pg-port "$PGPORT" --pg-user "$RESTORE_USER"; echo exit=$?
```

After the drill, drop the three scratch databases created above and remove only
the temporary `$WORK` directory. Never reuse an existing database or filestore.

## Automated encrypted backups (owner decisions 2026-11-06)

The scheduled path is `python3 -B -m deploy.backup`: `capture` in the two
retention kinds (`hourly`, `daily`), `prune` for retention, `age` for the RPO
check and `status` for the drill record. The manual candidate above is the same
package with `--kind candidate`. The owner decided (2026-11-06): **RPO 1 hour, RTO 4 hours**, hourly
backups kept **7 days**, daily backups kept **30 days**, **encrypted before they
leave the server**, stored in an **S3-compatible bucket in Riyadh** (Oracle Object
Storage), and restore is performed by support on request.

| Concern | Where it lives |
| --- | --- |
| Schedule and retention | `python3 -B -m deploy.backup` (`capture`, `prune`, `status`) |
| Encryption | `deploy/backup/artifact.py` (`encrypt_file`/`decrypt_file` through the `openssl` CLI) |
| Offsite transport | `deploy/s3_client.py` (SigV4; a real S3 store and a filesystem store) |
| Restore drill | `python3 -B -m deploy.backup drill` (restores the newest artifact into a scratch database) |
| Alerts | `deploy/alerts.py` (email and Telegram, eighteen events) |

Keep credentials and private configuration outside the repository. The scheduler environment names the bucket and keyring.

```sh
LIWAN_BACKUP_S3_ENDPOINT   # the Object Storage endpoint, for example the Riyadh namespace host
LIWAN_BACKUP_S3_REGION     # the Object Storage region
LIWAN_BACKUP_S3_BUCKET     # the backup bucket
LIWAN_BACKUP_S3_ACCESS_KEY # capture key (Customer Secret Key): put, get and list; it cannot delete
LIWAN_BACKUP_S3_SECRET_KEY # capture key secret
LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY # prune key: the only key that may delete; read by prune and by the off-site purge (the network effect gate, /etc/liwan/effect-network.env) alone
LIWAN_BACKUP_S3_PRUNE_SECRET_KEY # prune key secret; no fallback between the two key sets
LIWAN_BACKUP_KEYRING_DIR # mode 0700; one file per key id ([a-z0-9_-]{1,32}), each mode 0600 or 0400 with one strong line (for example 32 random bytes as hex)
LIWAN_BACKUP_KEY_ID # the id of the key new captures use
LIWAN_TENANT_REGISTRY_PATH # absolute path to the trusted shared tenant registry snapshot
```

### Scheduled tenant backups

The default `liwan-tenant-backup.timer` starts a run at minutes 15 and 45 of every UTC hour. The same
`python3 -B -m deploy.backup.schedule` module serves control captures and checks
([control runbook](../docs/operations/control-plane-backup-restore.md)). Keep their service accounts, environment files,
timeouts and independent checks separate. A tenant's binding comes from the published registry. Suspension keeps it in
the schedule. Retirement removes it. A failed source does not prevent work on the remaining sources.

On a cold start, the live scheduler waits once per run, under its existing scheduler lock, for an explicitly
configured loopback PostgreSQL listener (`127.0.0.1` or `::1`). It uses `pg_isready` beside the configured `pg_dump`,
with a one-second probe and a two-second process limit, for at most 60 seconds; only startup rejection or no response
is polled again. This precedes every capture and daily attempt marker and counts against the control run's existing
20-minute budget. A stop, exhausted wait, unavailable tool or unknown probe result fails the run and reports the
unreached sources without spending a daily attempt. Readiness proves only that the listener accepts connections;
credentials, schema, attachment storage and copy failures retain their existing capture rules. No capture is retried
by this wait. Unspecified, non-loopback and libpq-redirected (`PGHOSTADDR` or `PGSERVICE`) connections retain the
existing immediate capture behavior. Independent freshness checks do not wait for PostgreSQL.

Daily capture is due at 02:15 UTC (05:15 Riyadh), once per source and UTC date. A release hold defers it. A confirmed
temporary storage failure permits one retry on a later tick that day. A disk without room (`storage_insufficient`) leaves the copy owed, with an alert each time. Any other permanent error, unclear interrupted attempt or
exhausted retry requires inspection. A missed UTC date is recorded separately. If delivery fails or is interrupted, a later run retries the dated notification. The next day's capture does not repair a missed day. Keep the state directory
between invocations. The remote daily timestamp is checked so a second tick need not take a duplicate. A cleanup failure
is reported separately. Freshness is measured after an attempt even when capture fails, within the service's time budget.

**One hour is a target.** The prior copy must cover the interval until a new upload completes. The scheduler measures
that gap, including time spent waiting behind other tenants, and reports a breach even if the new copy is fresh by then.
It cannot claim a measured gap without the previous observation. An hourly timer exceeds 3600 seconds by the duration
of a capture, so the timer starts every 30 minutes. There is no continuous WAL archive or point-in-time recovery. Keep checking independent observations after
a missed cycle. A short drill on a single tenant cannot establish whole-host RTO.

**The cadence rule.** Twice the largest interval between two timer starts must fit in the RPO of 3600 seconds
(`deploy/backup/cadence.py`), so the calendar may not pass 30 minutes between starts. Bring-up reads the loaded timers,
drop-ins included: `tenant-backup-cadence` and `control-backup-cadence`. A drop-in may shorten the cadence; write its
calendar as a minute list (`*-*-* *:15,45:00 UTC`), because bring-up refuses a form it cannot read. A tick during an active
service does not start a parallel run and is lost, so a whole run over all tenants must end within 30 minutes. Size the
host for that: add up `duration_seconds` in `<work-root>/tenant-runs/<tenant>.json`. Keep the size-based service limits.
For the control database the rule judges `liwan-control-backup.timer` alone, the one that keeps the RPO; the daily timer
neither fails nor satisfies it. The two items parse `systemctl show --property=TimersCalendar`, one
`{ OnCalendar=... ; next_elapse=... }` line per entry, as captured on staging (systemd 255). No captured host has a timer with
several entries; that case follows systemd's documented form.

**Storage cost.** Every copy is full and the 7-day and 30-day windows do not thin it, so copies kept per tenant rise from
198 (168 of the `hourly` kind and 30 daily) to 366 (336 and 30), and upload traffic doubles. This stays so until a
thinning follow-up exists.

**A host that already runs the hourly timer.** No `init-host.sh` run and no env file change is needed.

1. Check that the capture durations in `<work-root>/tenant-runs/*.json` sum well under 30 minutes. If they do not, stop:
   the host cannot meet the RPO with any calendar.
2. Reinstall the timer:
   `install -m 0644 /opt/liwan/current/deploy/control-plane/liwan-tenant-backup.timer /etc/systemd/system/`.
3. Look for an old drop-in with `systemctl cat liwan-tenant-backup.timer` and remove it. This includes the stopgap
   `liwan-tenant-backup.timer.d/30min.conf`: it is harmless if left, but it would hide a later change of the shipped cadence.
4. `systemctl daemon-reload && systemctl restart liwan-tenant-backup.timer && systemctl reset-failed liwan-tenant-backup.service`.
   The restart itself starts a capture (the timer is `Persistent=true`), so do not start a second one by hand.
5. `systemctl list-timers liwan-tenant-backup.timer` shows the next start at minute 15 or 45. The first run may still
   report `backup_stale` once, because the previous copy can be up to an hour old. After two starts the service exits 0.

The 7-day periodic and 30-day daily windows remain unchanged. A single complete inventory feeds each prune. With the
separate prune identity, only the expired, recognized members are eligible. The newest complete copy of each kind is
retained. Before the first deletion, authenticate each affected survivor and verify the listing, size and
ciphertext digest. Budget bandwidth for these reads and private space for them in the work root. A missing key, changed
object or failed transfer prevents deletion. The independent age probe does not download the archive. Unknown or incomplete objects need operator review.
Retired-tenant purge remains a separate authorized operation.

The run captures the tenant with the oldest newest-artifact first (a tenant with none, or whose age cannot be read, first of all), so a tenant a
release held leads the next run; a tenant whose last run failed, did not finish or took longer than an hour goes after the others, so it cannot starve them.
The unit has no total time (`TimeoutStartSec=infinity`): each capture has the ceiling its size allows (`stage_ceiling`, see "Size, disk and time"), a stage that stands still is ended after
20 minutes under its own name, and the timer starts no second run while one is active. Once a run has lasted an hour, every tenant still
waiting in it is reported once, within a minute and while another tenant is still captured (`backup_stale` when its newest artifact is past the RPO, `backup_failed` otherwise) and is still captured.
A tenant's record says `started` before its first capture, so a run that was killed leaves it behind the others next time. On `systemctl stop` the
run records the tenant in flight as failed, raises `backup_failed` for it and for each tenant not reached, and exits 1 (`TimeoutStopSec=300` leaves it the
time). Once that signal came no capture starts, even if a failing upload turned it into an ordinary error. The UTC daily obligation remains due for that date if execution is interrupted before capture. A refusal with a name is in the alert (`hourly capture failed: object_storage_unsupported`).
Each run writes the tenant's duration, `database_bytes` (the encrypted database written by that
run) and `object_bytes` (the total size of all the tenant's objects at the last capture, not what the run copied) to
`<work-root>/tenant-runs/<tenant>.json` (the latest run only; records of tenants no longer in the registry are removed);
`python3 -B -m deploy.backup status --record <drill record> --work-root <work root>` lists them under `tenant_runs`, so a growing capture time
shows before a whole run outgrows the 30 minutes between two starts.

Run capture from this checkout with the repository's Node version on PATH. The CLI
uses the tenant's published registry binding to derive the database and filestore.
Suspension does not stop backups for a tenant that still has a binding. Point `--data-dir` and the PostgreSQL connection options at the same trusted
deployment; keep that scheduler configuration and the registry outside tenant control.
The CLI refuses a missing or pending registry, a missing tenant, and a linked filestore.
The tenant keeps running during the capture (see "How a capture copies a running tenant").
For example:

```sh
python3 -B -m deploy.backup capture --tenant <tenant-id> --kind hourly \
  --work-root /path/to/private/capture-volume --data-dir /path/to/odoo-data \
  --pg-dump /path/to/pg_dump --pg-host <host> --pg-user <role>
```

The capture uses a private temporary directory for the dump and archive, then removes
it on exit. Size the test environment's disk for the copied database and filestore, the archive,
and its ciphertext at once. Ciphertext is uploaded in parts of up to 32 MiB (at most
10,000 parts). A keyed HMAC binds the tenant, backup kind, timestamp, digests and
lengths. The manifest carries this tag and is written last. Test multipart completion and its
no-overwrite condition against the selected provider before scheduling captures.

### On-demand backup of one workspace

A person with the grant can ask the control plane for a backup of one workspace now. The shared worker passes the request to
`liwan-tenant-backup-now.socket`, and `liwan-tenant-backup-now@.service` runs the scheduled capture for that workspace alone
(`tools/shared_saas_lifecycle/tenant_backup_effect.py`, behind the effect gate with `--scope backup`). It reads the environment file of the scheduled
backup, writes to the same store as an `hourly` copy and takes the same locks. The scheduled run prunes the copy by the same 7-day rule.
It prunes nothing, writes no run record, daily state or report, and never holds the prune key. Installation: A6.4b in
[environment bring-up](../docs/operations/environment-bringup.md).

- One capture at a time per host (`MaxConnections=1`). A database the scheduled run is copying answers `backup_in_progress`, and one a release holds
  answers `workspace_held`; nothing waits.
- The disk of the work root must hold two captures at once, the on-demand one beside the scheduled one. When it does not, the later one is refused with
  `storage_insufficient`; a daily copy refused for that raises its alert and stays owed for the next run.
- While an on-demand capture copies a database, a scheduled run reports it as busy (see "One backup per database"). `backup_stale` is still raised if the newest copy is
  past the RPO at that moment.
- Closing the stream (a release drains the worker, the person loses the grant, the workspace is being deleted) ends the capture, aborts its upload and removes its
  files on the host. The job then ends as failed. One case leaves something in the bucket: a stop after the upload has finished and before the manifest is written leaves
  one encrypted object without a manifest. It is never offered for a restore, the retention prune keeps it, and the purge of the deleted workspace removes it.
  A release waits until the unit has ended. The staged files are in `<work root>/on-demand`, which the next on-demand run
  empties first if a killed one left something there.
- The answer is a time or one word, never a path, a bucket or a database name. The gate discards the detail of a `backup_failed`: run
  `python3 -B -m deploy.backup capture` for that tenant with the same environment file, or read the alert of the next scheduled run.

### Evidence for the vendor console

Create a dedicated `backup-reports` directory under the host's `LIWAN_CONTROL_CONFIG_DIR` with owner root, the group
of the control API and mode 0750. The production API already sees that tree read-only. Use the **literal absolute**
path in `LIWAN_BACKUP_REPORT_DIR` in both scheduler env files, the control API env file and the authorized drill
environment. For example use `/srv/liwan/control/config/backup-reports` in production. For staging or a different
installation add the matching `ReadWritePaths=` entry under `[Service]` to a drop-in for the protected control capture
unit. Grant access only to that report directory. Do not mount the work root, archive store, keyring, tenant-storage
configuration or credentials into the API. Configure the report path and reload the affected units together.
During an upgrade replace both control service units and reload systemd when switching the release checkout. The former
shell command is gone. A rollback to earlier code also requires the corresponding earlier units.

The platform center page `/platform-center/backups` shows this evidence through `POST /v1/platform/backups` (capability
`backups.read`), for workspaces and for the control database. A summary can show an offsite capture, a local
store, a local manual job, or a historical restore check. These have different meanings. Unknown, stale (over 90 minutes),
foreign or incomplete evidence is never a new proof. Compare the tested snapshot timestamp with the latest capture.
The report does not authorize any operation. Missing report configuration leaves scheduling and recovery independent
of the console. Use a dedicated read-only copy of the watched host's published registry for
`LIWAN_HOST_WATCH_EXPECTED_REGISTRY_PATH` on the watcher. Refresh it atomically after registry changes.
The comparison flags missing entries. The operator must still maintain `LIWAN_HOST_WATCH_BACKUP_SOURCES`.
For independent evidence, configure `LIWAN_HOST_WATCH_REPORT_DIR` on the watcher, writable by the watcher alone.
Mirror only the resulting `<source>.watch.json` files atomically into the matching environment's report directory
via a trusted operator-controlled transfer. No database or application credentials are needed on this route. Missing,
mismatched or old evidence cannot prove current coverage. A check older than 15 minutes is shown with its time and unknown status. The directory is local to each host, and setting a path
does not by itself arrange a transfer between hosts.

### Registry-bound external attachments

The registry resolves the tenant before any external object access. Set `LIWAN_TENANT_BACKUP_STORAGE_CONFIG` on the
capture or recovery host to a private absolute JSON file without symlinks, owned by root or the executing operator
(mode 0600). Provide the path to the tenant scheduler, release process and authorized recovery commands. Do not put
it in the console, control API or the local effect gate. Keep independent operator copies of the settings and
recoverable credentials outside the protected host. The key bundle does not recreate external IAM grants.

Each environment needs its own bindings. The following values illustrate the schema only. Replace every placeholder.
Supply only the relevant roles to each process. Keep source read access separate from destination write access.

```json
{
  "schema_version": 1,
  "tenants": {
    "acme": {
      "database": "liwan_acme",
      "source": {
        "endpoint": "https://example.compat.objectstorage.me-jeddah-1.oraclecloud.com",
        "bucket": "liwan-files-acme",
        "access_key": "<source-read-access-key>",
        "secret_key": "<source-read-secret-key>"
      },
      "original": {
        "endpoint": "https://example.compat.objectstorage.me-jeddah-1.oraclecloud.com",
        "bucket": "liwan-files-acme",
        "access_key": "<original-runtime-access-key>",
        "secret_key": "<original-runtime-secret-key>"
      },
      "drills": {
        "liwan_acme_scratch": {
          "endpoint": "https://drill.compat.objectstorage.me-riyadh-1.oraclecloud.com",
          "bucket": "liwan-drill-acme",
          "access_key": "<isolated-drill-access-key>",
          "secret_key": "<isolated-drill-secret-key>"
        }
      }
    }
  }
}
```

The source must match the registered database and the provisioned `tenant_files` S3 endpoint and bucket in the dump.
During credential rotation, finish or resolve any staged storage record before capture.
The artifact contains the referenced local files and external objects under separate keys. Missing or mismatched data
fails the capture. Use a new, empty destination per scratch restore, distinct from every live location. A drill requires
the exact scratch database name in `drills`, a destination hostname distinct from all live endpoints, and a dedicated
scratch PostgreSQL cluster with a role separate from the Odoo runtime. Set `LIWAN_BACKUP_DRILL_ODOO_SHELL` to a
regular operator-owned executable at an absolute unlinked path without group or other write permission. This launcher
is a deployment boundary. It receives three arguments in order: the scratch database name, a private temporary data
directory and the isolated destination hostname. It must execute the matching release's `odoo-bin shell` for that
database and directory with `--no-http --workers=0 --max-cron-threads=0`, no other tenants, private logs, and network
access restricted to the scratch database and that exact isolated endpoint. Supply its private database connection
configuration locally. The process inherits only the executable path, locale and timezone settings. Forward stdin
unchanged without recording it, since it includes the destination credential. Do not echo the script or enable shell
tracing. Fail closed when the network boundary cannot be enforced. A new one-run database marker, ORM rebinding,
streamed attachment checks and the shell result are required before `odoo_bucket_verified` can be true.
The restored scratch database closes to connections after verification. Never boot that scratch copy against a live storage configuration.
An original-name restore must verify the runtime binding and credentials before activation. When a bucket already
contains data, stop and reconcile. The one exception is the move of a workspace to another host, which keeps its live
bucket with [`--keep-bucket`](#moving-a-workspace-with-its-bucket---keep-bucket). A failed restore that was filling an empty
bucket can leave unconfirmed objects for manual inspection. Do not delete or overwrite them on retry. A local manual
console job has no network credentials and must refuse unsupported external attachments. Its local candidate does not
cover a lost host.

## Restore drill

`python3 -B -m deploy.backup drill` authenticates the newest manifest for one
tenant before downloading its artifact, then restores it
into a **new scratch database** (same checks: Liwan
modules installed, none stuck mid-transition, every referenced attachment present, and
the dump and the objects matching the digests in the artifact's own `manifest.json`),
measures the backup's age at drill start against the 1-hour RPO and the elapsed
restore time against the 4-hour RTO, and writes an atomic record. Both budgets must
pass for a verified result. `status --record` also requires a record that finished
in the last hour; it reports the backup's current age separately. Use a fresh private
scratch directory and an explicit PostgreSQL role with permission to create the
scratch database. The role must be a plain login role with `CREATEDB`
(`CREATE ROLE liwan_drill LOGIN CREATEDB PASSWORD '...'`): a tenant dump runs the tenant's
own functions as whoever restores it, so a superuser, or a role that can become one, is
refused before anything is created. Schema `liwan_ai` is left out and listed under
`not_covered`. The scratch database and restored files remain for inspection. With the optional
report directory configured, offsite drills using the real clock publish a minimal result for their exact source.
Per-source locks serialize exercises that share this evidence. Measurement begins before listing the store.
A failed exercise invalidates previous success and raises `restore_drill_failed` via the configured alert channels.
Treat an inaccessible report directory as missing evidence and investigate delivery errors directly. A CLI
result describes the actual restore, even when a secondary report cannot be published.

```sh
python3 -B -m deploy.backup drill --tenant <tenant-id> \
  --scratch-root /path/to/private/drill --target-db liwan_restore_scratch \
  --pg-host <scratch-host> --pg-user <scratch-role>
```

## Restore under the original name (`restore-original`)

`python3 -B -m deploy.backup restore-original` rebuilds one tenant on a host that lost its database and filestore: it
restores the tenant's newest retention artifact under the database name and filestore that the published registry binding
names, into the live `db` service, with the same recipe as the console restore (`deploy/backup/tenant_restore.py`). It is
**not yet drilled on a host**: the tests fake compose and PostgreSQL, so run it first on staging and record the time it
takes before relying on it for an incident.

```sh
python3 -B -m deploy.backup restore-original --tenant <tenant-id> \
  --runtime-config <config dir>/shared-runtime.json --record /absolute/new/path/restore-<tenant-id>.json \
  --reason "<why, one line>" [--captured-at <YYYY-MM-DDTHHMMSSZ> | --artifact-ref '<JSON from pin>'] \
  [--keep-bucket] [--store-root <dir>]   # --keep-bucket needs --artifact-ref
```

Run it as root, with `LIWAN_TENANT_REGISTRY_PATH`, `LIWAN_BACKUP_KEYRING_DIR`, `LIWAN_BACKUP_KEY_ID` and the
`LIWAN_BACKUP_S3_*` variables set as for `fetch`. There is no flag for another database, another artifact kind or the
control plane; `--captured-at` picks an older retention artifact and a `candidate` copy is refused. Only the `db`
service of the stack should be running: the command starts nothing, and how the stack is started before and after it
belongs to the host rebuild runbook. The state directory holds the decrypted artifact while the command runs, so it needs
about twice the size of the archive free, the Docker disk needs the size of the workspace, and one disk that is both needs the sum ([Size, disk and time](#size-disk-and-time)).

It refuses, with exit 2 and nothing created, written or removed, unless every one of these holds, checked in this order:

1. The tenant has a published, non-retired binding in the registry.
2. The authenticated manifest names this tenant.
3. Nothing else holds the database: the exclusive backup hold is taken without waiting. A release or a running capture
   holding it ends the run with exit 75 and no change.
4. Odoo is not running at all: no container of the compose `odoo` or `proxy` service, and no `-effect-` container of the
   project, is in any state but `exited` or `dead` (a running, restarting, paused or created one refuses). Whether the
   registry enables the tenant does not matter: the shared Odoo takes its databases from `CONNECT` grants, and its cron
   would act on the half-restored database as soon as the restore grants `CONNECT` to `odoo`.
5. The database is absent from `pg_database` and `/var/lib/odoo/filestore/<database>` does not exist.
6. `<state dir>/classifications/<database>.json` is absent, or is byte for byte the classification provisioning writes.
7. The artifact is fetched and decrypted into a private work directory under the state directory, and then its own
   `db_name` equals the binding's database and its digests match. A work directory
   `.restore-original-<database>-*` left by a killed run is removed first when it is a real directory owned by the user
   running the command with mode 0700, and refused by name otherwise; the work directory of another database is never touched.
8. The storage record in the dump equals the `original` bucket, endpoint and runtime keys of the
   [trusted binding](#registry-bound-external-attachments), or neither exists. The bucket is empty. With `--keep-bucket` it
   need not be empty: it must already hold every external object of the artifact. That flag also needs a configured
   `original` bucket and `--artifact-ref`, both checked at the start of the run, and a storage record in the dump.

Pass the exact JSON from `python3 -B -m deploy.backup pin --tenant <id> --kind hourly` to `--artifact-ref` to
prevent a newer capture from superseding a selected restore point. Use it instead of `--captured-at`. A timestamp
shared by two kinds requires the explicit kind in `pin`. In a recovery environment with no published registry,
`pin` can accept an independently recorded `--source-db` when the registry path is unset. The original-name
restore still requires the actual published binding.

The command then reserves the record, creates the database as the admin role, closes it to `PUBLIC`, restores the dump
as the runtime role `odoo` (so every object belongs to `odoo` and the grants name the roles of this host), restores the AI
schema, unpacks the files into the filestore with the same member checks as the console restore, and reads the result back:
every module of the current release installed and none stuck, every referenced attachment present with its size and SHA-1,
no digest mismatch. Once the artifact is fetched, which can take a long time, it repeats checks 4 and 5 (no `odoo`, `proxy`
or `-effect-` container that can run, and no database or filestore of that name) immediately before the database is
created, and that both disks still have room, because the hold keeps out releases and captures only, not a provisioning effect for the same name.
Last before the create it reads the registry again: a tenant that was retired, unbound or bound to another database meanwhile is refused. It checks
the `odoo` and `proxy` containers once more before the classification file is written. A refusal at either point removes
what the run created and ends with exit 3. Only then is the
classification file written, last. For external attachments, configure the [trusted binding](#registry-bound-external-attachments) first.
A nonzero `bucket_references` requires verified runtime binding and matching read-back evidence for every external object.

If a stage or the read-back fails, the command drops the database and removes the files this run created, never anything
that existed before it, and exits 3 with the failure in the record. The database is dropped only when this run's own create
stage succeeded. A create that times out, or is ended by a signal, may or may not have run its `CREATE`, and nothing proves
a database of that name is this run's, so it is never dropped on a guess: `database_unconfirmed` is named in
`rollback_incomplete`, a line says so on stderr, and the operator looks at the database and drops it if it is the half-made
one. A create that could not start docker (`command_unavailable`) ran nothing and records nothing about the database. Exit 0 means restored and verified. Exit 4 means restored and verified but the final record could not be written:
the record is the JSON on stdout (`record_written` is false in it) and the file at `--record` still says `started`.

SIGTERM, SIGHUP (a dropped ssh session) and SIGINT end the run through the same clean-up: the running stage container is
force-removed, what the run created is removed, the decrypted work directory is deleted, the record says
`failure: {stage: terminated, reason: <signal>}` and the exit is 3; further signals are ignored while it cleans up. SIGKILL
(or a power loss) leaves everything as it was: the `started` record, the decrypted artifact and files of the customer in
`<state dir>/.restore-original-<database>-*`, and whatever database and files had been created, with `CONNECT` granted to
`odoo`. Do not start Odoo (if Odoo is started between the two checks anyway, its cron acts on the restored database, and may
send queued mail, before the second check rolls the restore back; that cannot be undone); delete the work directory (`rm -rf` that one directory, it holds customer data), drop the
database and remove `/var/lib/odoo/filestore/<database>` by hand, then run the command again. The next run also removes
its own database's stale work directory, but never the database or the files.

The record (`--record`, a new file, no secret in it) and the same JSON on stdout hold the tenant, database, artifact key and
capture time, the operator (`SUDO_USER`, else `LOGNAME`), the reason, the host, start and end times, the elapsed seconds,
the data-loss window (run start minus capture time), the checks and `restore_verified`. `bucket_mode` names the rule the
run applied to the attachment bucket, in the reserved record and in the final one: `empty` (the default) or `keep`
(`--keep-bucket`). `bucket_objects_verified` counts the external objects read back from the bucket and found equal to the
artifact, and a verified restore has as many as `bucket_references`. The HTTP readiness probe stays a
runbook step after the stack is started.

Known gap: the read-back requires every module of the release the host runs now (`tools/catalog_check.py
--release-modules`). An artifact captured before a release that added a `liwan_` module is therefore restored, found
short of that module, removed again and reported with exit 3, so the host must run the release that took the artifact.
Restoring onto a newer release needs a step that upgrades the restored database first; this command has none yet.

### Moving a workspace with its bucket (`--keep-bucket`)

Use `--keep-bucket` only to move one workspace to another host while it keeps its bucket and its bucket-scoped key, with the
old copy locked. Never use it for disaster recovery, and never to get past a bucket that is not empty: that refusal means
stop and reconcile.

The order is fixed:

1. Lock the old copy: revoke `CONNECT` on its database from the Odoo runtime role (`odoo`) and, where the AI role
   `liwan_ai` exists, from it too, and end the sessions both still hold. The capture connects as another role, which must
   keep its access.
2. Capture the tenant on the old host, as in [Scheduled tenant backups](#scheduled-tenant-backups). Take a
   `daily` or an `hourly` artifact, because `pin` refuses a `candidate`; a daily one is kept 30 days, an hourly one 7.
3. Pin that capture. `<stamp>` is the `captured_at` inside the `artifact_ref` that the capture printed, so a later scheduled
   capture cannot take its place. The JSON that `pin` prints is the same reference.
4. Restore on the new host with that JSON.

```sh
python3 -B -m deploy.backup capture --tenant <tenant-id> --kind daily \
  --work-root /path/to/private/capture-volume --data-dir /path/to/odoo-data \
  --pg-dump /path/to/pg_dump --pg-host <host> --pg-user <role>
python3 -B -m deploy.backup pin --tenant <tenant-id> --kind daily --captured-at <stamp>
python3 -B -m deploy.backup restore-original --tenant <tenant-id> \
  --runtime-config <config dir>/shared-runtime.json --record /absolute/new/path/restore-<tenant-id>.json \
  --reason "<why, one line>" --keep-bucket --artifact-ref '<JSON from pin>'
```

`--keep-bucket` without `--artifact-ref` is refused, with `--captured-at` too: the newest artifact may predate the lock, and
every row written between that capture and the lock would be lost while the restore still verifies. The command cannot check
that the pinned capture came after the lock. The operator does: compare the time the lock was complete with the
`captured_at` in the pin.

Before the record is reserved and the database is created, the command reads every external object of the artifact in full
from the bucket and compares its size and SHA-256 with the artifact, so allow time for downloading all of them. Other
objects in the bucket do not matter. One object that is missing, altered or unreadable refuses the run with exit 2, nothing
created, written or removed, and the reason `kept_bucket_unproven`; the message gives counts, never an object key. HTTP
429, 502, 503 or 504 from the provider, or a timeout, stops the run at once, also with exit 2 but without that reason: run
the command again. Every other failed read (HTTP 403, 408 or 500, a refused or reset connection, a truncated body) is
counted as `of another size or unreadable` under `kept_bucket_unproven`. That count may therefore be a passing provider
fault: run the command again before treating the bucket as damaged.

In this mode the command never writes to the bucket and never deletes from it, also when the restore fails and is rolled
back. The objects are not read again after the database is created.

Two hard rules hold for the old copy, and the command checks neither:

- `CONNECT` on its database stays revoked from `odoo` and `liwan_ai`. An old copy that runs again writes to, and deletes
  from, the bucket the new host serves.
- Retiring it never touches the bucket: the bucket belongs to the new host. Never retire the old copy with a tenant
  deletion. Its `remove_storage` step empties and deletes the bucket, then deletes the keys and the IAM user named after the
  tenant id, and the move keeps that id
  ([Tenant object storage](../docs/operations/tenant-deletion-effects.md#tenant-object-storage)). Drop the old database and
  filestore by hand.

Once the new host is live, its own cleanup may delete objects the old copy still references. From then on the old copy is
not a complete way back; the final artifact, captured after the old copy was locked, is what holds every byte.

## Restore one workspace on a shared host (`deploy.restore`)

`python3 -B -m deploy.restore` works on one tenant while every other one, and the tenant itself, goes on: no command stops,
restarts or recreates a service. Today it builds, upgrades, shows and removes a restored copy beside the live database. Putting the
copy in the place of the live workspace is not built yet: never swap the databases by hand. What can still work in a workspace that is
closed for maintenance is in [Before the database is switched](control-plane/OPERATIONS.md#before-the-database-is-switched).
`deploy.restore` is **not yet drilled on a host**. Never use `restore-original` for a workspace that still exists.

```sh
python3 -B -m deploy.restore prepare --tenant <tenant-id> --runtime-config <config dir>/shared-runtime.json \
  (--captured-at <YYYY-MM-DDTHHMMSSZ> | --artifact-ref '<JSON from pin>') \
  --record /absolute/new/path/prepare-<tenant-id>.json --operator "<who>" --reason "<why, one line>" [--dry-run]
python3 -B -m deploy.restore upgrade --tenant <tenant-id> --runtime-config <config dir>/shared-runtime.json \
  --record /absolute/new/path/upgrade-<tenant-id>.json --operator "<who>" --reason "<why, one line>" [--dry-run]
python3 -B -m deploy.restore status --runtime-config <config dir>/shared-runtime.json [--tenant <tenant-id>]
python3 -B -m deploy.restore discard --copy --tenant <tenant-id> --runtime-config <config dir>/shared-runtime.json \
  --record /absolute/new/path/discard-<tenant-id>.json --operator "<who>" --reason "<why, one line>" [--dry-run]
```

Run it as root with the variables `restore-original` needs; `upgrade`, `status` and `discard` need only `LIWAN_TENANT_REGISTRY_PATH`.
Run `prepare` and `upgrade` from the served checkout (`/opt/liwan/current`): the release's own records must name that checkout
(`not_served_checkout` otherwise).

- **`prepare`** restores the named backup into the database and filestore `liwan_copy_<digest>`; the digest is the first 16 digits of
  the SHA-256 of the live database's name. The database is a template from its first moment, so neither the web hosts nor the cron of
  the shared Odoo see it. Captures go on meanwhile, and no release starts on this host, whichever tenant the run is for; the same holds
  for `discard`. One `prepare` or `upgrade` runs on a host at a time, whichever tenant it is for, so that two cannot fill the disk together. What a
  killed run left behind counts as one too: while a process, a container or a database session of another tenant's copy may still be
  writing, both commands are refused (`restore_in_progress`, exit 75) and name that copy, `liwan_copy_<digest>`. Wait for it to end, or
  find its tenant with `status` and run `discard --copy` for it; neither command touches it, and `status` and `discard` are never kept out. A
  process that a killed run of the same tenant left keeps both commands out too, because it may still start a container: wait for it to end,
  or run `discard --copy`, which removes the container it works in. The `restore-db` and `restore-odoo` services count as nothing here. `prepare` is
  refused (`storage_insufficient`, also with `--dry-run`) when the finished copy would bring the Docker disk to the default level of
  the `disk_high` alert (85%), because the copy stays for days beside workspaces that keep writing.
  `liwan-host-checks.timer` sends that alert for the filesystem of `LIWAN_HOST_CHECKS_INODES_PATH`
  ([alerts](#alerts-owner-decisions-2026-11-06)); watch any other disk yourself (`df -h`) for as long as a copy is kept. A dry run names a finished copy before it
  asks about the disk; beside the remains of a killed run it reports a full disk in `storage` and exits 0, because the run removes
  them first and asks again. `prepare` is also refused while a release of this host is unfinished or halted (`release.py status`
  shows a `run` or `halted` record): end that first, with `release.py run` or `release.py rollback`. A bucket object the backup names and the bucket
  lacks is put back; none is overwritten. The record holds the capture time, the data-loss window and `report`: the rows of every
  table that has any, live and in the copy, and how many of the live ones were created since the capture (null for a relation
  table, which carries no time). A live database that cannot be read leaves its numbers null, named in `report.unavailable`, and
  the copy stays. `prepare` decides about the modules, the AI state and the secret keys of the backup exactly as `upgrade` will about the
  copy, before a database exists, so `upgrade` refuses none of them later from the same release and with the same Odoo key ring. How the copy
  routes its attachments (`storage_unknown`, `storage_routed`) only `upgrade` asks. `upgrade_required` holds the plan.
- **`upgrade`** brings the copy to the release this host serves. Run it after every `prepare` and after a release the copy has lived
  through. A copy is upgraded once by the served release before it can be used, also when every module already has the running version:
  access rules, views and scheduled jobs change without a version, and a backup does not say which release it came from. Only a copy
  whose state says that this release upgraded it answers `current` and is not touched. `--dry-run` shows the `plan` and changes nothing:
  `older` modules to raise, `missing` ones to install (what the catalog of the release installs in every workspace, never a test-only
  addon), `forgotten` ones the product removed, `reload`, and `ai`. It takes the release's own steps (`deploy/release/tenant_upgrade.py`:
  `-u base -i <modules>`, the log guard, the smoke script) in one-off containers that join the `database` network alone, without proxy, mail
  server or AI provider; `docker compose config` proves that first (`isolation_unproven` otherwise, also on a Compose too old for
  `!override`). While Odoo runs, the copy's object storage takes no new file, so nothing in the live
  workspace's bucket is written; new files stay in the copy's own filestore. An attachment that was in the bucket keeps its bytes or fails the upgrade
  (`external_attachments_changed`); one the upgrade removed is counted in `external_attachments.removed` of the record: look at that
  number before the copy is used. It is refused with `storage_insufficient` unless the Docker disk has room for the database once more
  under the 85% level.
- **`status`** changes nothing. It shows the state of each copy (`preparing`, `ready`, `upgrading`, `removing`, `unproven`, `none`), its source backup
  and capture time, and `age_seconds` since it was ready. `preparing` is a run that is still working or one that was killed.
  `upgrading` is the same for an upgrade, or one that failed, with its target and start in `upgrade`. `upgrade_required` is what
  `prepare` found the upgrade has to do, null once it is done, and `upgraded` names the release a `ready` copy was brought to.
- **`discard --copy`** removes the copy, its files, its helper containers and any decrypted work directory of that tenant, and
  nothing else. With no copy it says so and exits 0.

**An older backup is inspected before any switch.** CI proves the upgrade from the last release tag only. A backup does not record its
release, so an older copy may have gone through a chain of migrations nobody has proven together. The upgrade runs on the copy only,
and neither command switches anything; when migrations ran, the command says this on stderr and in `notice` of the record. Look
through the copy (the smoke script, the row counts of the `prepare` record, the customer's own checks) before it is used.

**AI state.** On a host that serves AI, `upgrade` first runs the AI service's own `--initialize-tenant` on the copy, before Odoo changes
anything: `plan.ai` is `upgrade` (an older schema), `create` (the backup has none) or `none`. When that step fails and the AI state is
proven to be what it was, the upgrade is refused (`ai_upgrade_failed`, exit 2, with a record) and the copy is `ready`, as before.
When it cannot be proven, the copy stays `upgrading`. On a host without AI (no `ai` service, or an empty `AI_DATABASE_URL`) the AI
state of the copy is left as it is, and the record says `ai: not_served`.

What `prepare` and `upgrade` refuse for a difference to the release, always before any write; the code starts with `artifact_` for a
backup and with `copy_` for a copy where the table shows `*_`:

| Code | What it found | What to do |
| --- | --- | --- |
| `*_newer` | A module is newer than the running code; Odoo never downgrades. The host was rolled back, or runs an older release than the backup | Release the host forward, then run it again |
| `*_module_unknown` | An installed module the running code does not have or can no longer install, and the product does not list as removed | Find out whose it is; nothing upgrades it. Restore on a host whose release has it |
| `*_removed_not_forgettable` | A module the product removed, in a database already past the migration that forgets it | Report it: a new `liwan_api` migration has to forget it (`docs/migrations.md`) |
| `*_unsettled` | A module is half changed | Copy: `discard --copy`, then `prepare`. Backup: choose another restore point |
| `*_state_unknown`, `*_version_unreadable` | A module state or version nobody knows, or an AI state nobody read | Choose another restore point; report it |
| `*_not_a_workspace` | `base` or `liwan_platform` is not installed | Check the backup and the tenant; choose another restore point |
| `*_no_tenant_profile` | The tenant profile is missing, and an upgrade cannot make one | Choose another restore point |
| `release_modules_inconsistent` | The release contradicts itself: it requires or removed something it does not ship, or still ships | A fault of the release, not of the backup: report it and restore after the next release |
| `ai_state_partial` | Some of the AI tables, their version or their checkpoints are missing | Choose another restore point |
| `ai_state_newer` | The AI state is newer than the AI service of this host | Release the host forward, then run it again |
| `ai_state_unsupported` | The AI checkpoints or the state format are older than the service, and nothing brings those forward | Report it: the AI service needs an upgrade path first |
| `ai_upgrade_failed` (`upgrade` only) | The AI service refused or did not finish. With exit 2 the copy is as it was | Check the AI service of the host and run `upgrade` again; when it repeats, report it. With exit 3: `discard --copy`, then `prepare` |

The other refusals, also before any write:

| Code | What it found | What to do |
| --- | --- | --- |
| `sealed_key_missing` | Stored secrets are sealed under an Odoo key that has left `LIWAN_SECRET_KEYS`; the message names the key ids, and `k1` also stands for secrets from before they named their key | Put the retired key back first: add its `id:secret` pair to the ring and keep the current key id, as steps 1 and 2 of [the rotation](#rotate-odoo-stored-secret-keys) do. Then run it again. `discard` and a new `prepare` do not help |
| `no_served_release` | The release command on this host has served no release yet, or its record names no commit | Run a release (`release.py run`), then run it again |
| `served_release_unreadable` | The configuration or the records of the release command cannot be read | Run it as root; check `release.py status` and repair what it names |
| `served_release_unknown` | No environment, or more than one, of the release command runs the compose project of `--runtime-config` | Give the `shared-runtime.json` of the stack; give each environment its own project |
| `served_release_inconsistent` | The served record, the `current` link and the release environment file name different releases | End or repeat the release (`release.py status`), then run it again |
| `not_served_checkout` | The command runs from another checkout than the one the host serves | Run it from `/opt/liwan/current` |
| `stack_not_served_release` | The compose file of the stack runs another `odoo` or `ai` image than the served release | Bring the stack in line with a release, then run it again |
| `tenant_retiring` | The registry marks the tenant `retired` | Nothing is restored for it; `discard --copy` removes what is left |
| `release_in_progress` | A release of this host is unfinished or halted | End it with `release.py run` or `release.py rollback`, then run it again |
| `restore_in_progress` | Another run, or a helper a killed one left, may still write | Wait for it to end; `status` finds its tenant, and `discard --copy` removes its remains |
| `storage_insufficient` | The disk has no room for the copy or for its upgrade | Free disk space (`df -h`), discard copies no longer needed, then run it again |
| `artifact_stalled` | A stage of `prepare` moved nothing for too long | Check the disk and the store, then run it again |
| `backup_format_retired` | The backup has a manifest format this release does not read | Choose a newer restore point, or restore with the release that wrote it |
| `object_storage_unsupported` | The workspace keeps files in a bucket this run has no usable access to | Resolve its storage binding and variables, then run it again |
| `bucket_objects_altered` | Objects of the bucket differ from what the backup names, or could not be confirmed | Nothing is overwritten: check the bucket, or choose another restore point |
| `copy_exists` | The tenant already has a finished copy | Use it, or `discard --copy`, then `prepare` |
| `copy_unproven` | Something has the name of a copy and nothing proves who made it | See **Unproven copy** below |
| `copy_of_another_tenant` | The copy of this database was made for another tenant | See **Copy of another tenant** below |
| `no_copy` (`upgrade`) | The tenant has no copy on this host | `prepare` first |
| `copy_unfinished` (`upgrade`) | The copy was never finished, or is being removed | `discard --copy`, then `prepare` |
| `copy_half_upgraded` (`upgrade`) | An earlier upgrade did not end well | `discard --copy`, then `prepare` |
| `copy_in_use` (`upgrade`) | A container of an earlier run of this copy is still there | Wait for it to end and run it again, or `discard --copy` |
| `isolation_unproven` (`upgrade`) | `docker compose config` does not show that the containers would reach the database alone | Check the compose file and the Compose version (`!override`), then run it again |
| `storage_unknown` (`upgrade`) | The object storage settings of the copy cannot be read | Check the database server; when it repeats, `discard --copy`, `prepare` again and report it |
| `storage_routed` (`upgrade`) | The copy sends the attachments of a model, a field or a setting to an object storage by name, which the upgrade cannot hold back | This copy cannot be upgraded here: report it |

A stage named in a refusal without a code (`copy-ai failed`) could not be read: nothing was assumed and nothing changed.

A killed `prepare` or `discard` is finished by running `discard --copy` again, also when the tenant is gone by then; the next
`prepare` cleans up as well. Each run needs a new `--record` path, outside the state directory and the lock directory: the
record of a killed run still says `started`. A full disk does not stop `discard`. When the database cannot be dropped, its
filestore stays with it.

**Half-upgraded copy.** An `upgrade` that failed, was stopped or was killed after it began leaves the copy `upgrading`. It is never
upgraded again (`copy_half_upgraded`): run `discard --copy`, then `prepare` again. A new `prepare` alone removes it too. When the new copy
fails in the same way, a third one will as well: the cause is in the backup or the release, so read the log and report it. The live
workspace is not involved. The record names the `stage` and `reason`; Odoo's output is in the private directory
`<state dir>/.restore-copy-<digest>-*` until the discard, and it holds customer values: read it on the host and do not copy it out.

**Workspace that is being deleted.** `prepare` and `upgrade` are refused (`tenant_retiring`, exit 2, also with `--dry-run`) once the published
registry marks the tenant `retired`. They read it at the start, and again under the lifecycle exclusion before `prepare` claims any copy artifact and before `upgrade` changes the
copy; a registry that cannot be read refuses too. What the deletion's `stop_access` step changes for a run before, during and after it, and
the two checks for a copy, are in the [deletion runbook](../docs/operations/saas-commercial-runbook.md#ما-العمل-حين-تتوقف-خطوة-finish).

**Workspace that is closed for maintenance.** `workspace-maintenance --on` disables the workspace's route and leaves its database
where it is. No command here reads that state: `prepare`, `upgrade`, `status` and `discard` work the same with the workspace open or closed, and
`upgrade` changes the copy alone, so it needs no maintenance. Let a running one end before the database is switched.

**Orphan copy.** Deletion detects prepared, failed and interrupted copies and refuses destructive stages while their artifacts remain. Final proof also defers completion and its mail for the six `workspace_restore_*` kinds in the [effect contract](../docs/operations/tenant-deletion-effects.md#verify-output); it never automatically removes them. Run `status`, verify identity and `tenant_state`, then use `discard --copy --tenant <tenant-id>` with its required runtime, operator, reason and new external record path. `retired` means deleted or being deleted; `unbound` and `bound_to_another_database` can mean the workspace still lives elsewhere, so determine whether the copy is needed before discarding it.

Prepare, upgrade, discard and every deletion stage hold the same protected persistent per-database lock under `<stateDir>/reservations`. A proof may create its 0644 bookkeeping file; do not remove it. The existing backup locks are still required and are separate. A deletion reporting `workspace_restore_busy` waits for the holder; `workspace_restore_copy_requires_discard` requires the identity-verified discard; `workspace_restore_probe_failed` requires repairing the protected path, permissions or complete container survey. Root on a custom installation must use the installation's `LIWAN_EFFECT_USER` (default `liwan-effect`). Finish or stop older restore processes before rollout: older running code does not participate. Arbitrary external `--record` audit outputs are not inventoried or removed by deletion. Full procedure: [deletion runbook](../docs/operations/saas-commercial-runbook.md#ما-العمل-حين-تتوقف-خطوة-finish).

**Unproven copy.** Something with a copy's name that no readable state file and no matching database comment prove is
refused (`copy_unproven`) and left alone, by both commands. Find out who made it before removing it by hand. While a
state file nobody can read, or a work directory `<state dir>/.restore-copy-<digest>-*` without a state file, is on the host, a tenant
without a copy of its own gets this refusal in place of "no copy": the remains may be its own.

**Copy of another version of these commands.** When the message says `the state is of another version`, another release made the copy and
no command of this one touches it: `status` shows it as `unproven`, and the others answer `copy_unproven`. Remove it with the commands of the
release that made it: `discard --copy` runs from any checkout, so run it from `/opt/liwan/releases/<commit>`, then `prepare` again from the
served one. When that checkout is gone, remove the copy by hand, as root and with no `restore` container of that digest left: the
database `liwan_copy_<digest>` (`ALTER DATABASE ... IS_TEMPLATE false`, then `DROP DATABASE ... WITH (FORCE)`), the filestore of that name, the
directories `<state dir>/.restore-copy-<digest>-*`, and last the state file `<state dir>/restore-copy-<digest>.json`.

**Copy of another tenant.** When a database name was bound to another tenant after the copy was made, `prepare` and `discard` for the
new one are refused (`copy_of_another_tenant`). Run `discard --copy` for the tenant `status` names.

| Exit | Meaning |
| --- | --- |
| 0 | Done, or nothing to do (`upgrade`: also `current`, and a dry run that would pass) |
| 2 | Refused: nothing was made, and at most the remains of a killed run were removed; also a dry run that finds the run would be refused. `upgrade`: also `ai_upgrade_failed` with the copy as it was, the one refusal that has a record |
| 3 | Failed; the live workspace is as it was. `rollback_incomplete` (`prepare`) and `not_removed` (`discard`) name what is still there. `upgrade`: `copy_status` says `upgrading` (half-upgraded: `discard --copy`, then `prepare` again) or `ready`. A `ready` copy whose record has every entry of `checks` true was upgraded, and only its last write to disk is unsure; with any entry false it was not touched. Either way run `upgrade` again: it answers `current` or upgrades |
| 4 | Done, but the record could not be written: the JSON on stdout is the record |
| 75 | Try again later: a release or `restore-original` holds the database; another `prepare`, `upgrade` or `discard` of this tenant, or a `prepare` or `upgrade` of any tenant while this is one of them, runs, or a killed one left a helper that may still write (`restore_in_progress`); a release of this host is unfinished or halted (`release_in_progress`, `prepare` and `upgrade` only) |

Exit 6 (halted between two steps) is kept for the switch and is not used yet.

## Alerts (owner decisions 2026-11-06)

Alerts reach the owner by **email and Telegram** (never WhatsApp). `deploy/alerts.py`
emits eighteen events covering failed backup, backup older than the RPO, disk above the
threshold, container unhealthy, restore drill failed, deploy failed (rolled back, deploys
halted), deploy rollback failed (service left in maintenance), vendor service down and
recovered, TLS certificate under 14 days, inodes at 80%, PostgreSQL connections at 80%,
stuck queues, stuck crons, gateway (Paymob or Moyasar) checkouts left unresolved for a day,
a daily SMS budget nearing or reaching its limit, a database granted to the runtime role
that the registry does not bind, and a check that could not run. A channel
that fails to deliver is reported, never silently dropped, and one failing channel
does not stop the other. The bot token, chat id and SMTP credentials are environment
values the owner provides. A release or the hourly prune sends one `check_failed` (`kept_copies`) when a copy a release kept can neither be dropped nor
shown to be gone; [A copy that is not settled](release/README.md#a-copy-that-is-not-settled) says who acts.

The measuring checks (`tls_expiring`, `disk_high`, `inodes_high`, `db_connections_high`, and `queue_stuck`,
`cron_stuck`, `checkout_unresolved`, `sms_budget_high` per tenant, and `database_unbound` once) are run together by
`python3 -B -m deploy.host_checks`, started by `liwan-host-checks.timer`. One failing check does not stop the others. The run exits non-zero
when an alert was not delivered, a check could not measure, or no alert channel is configured, so the unit
shows failed. `disk_high` (85% used, reserved blocks counted as used) and `inodes_high` (80%) measure the one filesystem of
`LIWAN_HOST_CHECKS_INODES_PATH`. After a run in which every check ended well it calls the optional
`LIWAN_HOST_CHECKS_HEARTBEAT_URL` (https, a secret, never printed). The run remembers what it announced
(the unit's `StateDirectory`): the same alert for the same check and target is sent again only after 24 hours,
or earlier when its value changes, and a cleared condition is forgotten, so a standing problem does not repeat every
five minutes. An early re-send on a changed value applies to the counted events (stuck queues, stuck crons, unresolved
checkouts), to `database_unbound` (its names) and to `check_failed` and `backup_failed`; the certificate days, disk, inode and connection percentages and a
backup's age change on every run, so their changes are not news (inodes going from 81% to 99% stays silent for up to
24 hours). A damaged or unreadable state file is announced as `check_failed` (`state_file`), the run goes on with
an empty memory and exits non-zero, and the file is rewritten only after that announcement was delivered (otherwise it
stays damaged and the next run announces it again). A state file that cannot be written (read-only filesystem, unwritable
directory) is announced alone: the run withholds every other alert, because nothing could remember them, still runs the
checks and exits non-zero. After the first database timeout the other database checks of that run are not run.

`database_unbound` asks PostgreSQL which databases the runtime role `odoo` is served (the same two rules the release
applies, `database_owner_rejected` and `unbound_database_granted` in `deploy/release/tenant_postgres.py`) and compares them with
every database the registry binds, retired tenants included (`node deploy/shared/backup-binding.mjs --databases "$registry"`).
It names a database only once it was first seen longer ago than its worst case, because provisioning clones and grants a tenant database before
the registry is published: `PROVISIONING_WORST_CASE_SECONDS` (`deploy/host_checks.py`, 1005 seconds, about 17 minutes: the clone, two Odoo shells, the password check and the AI setup, each at its timeout) for any database, and for a template build (`liwan_template_*_build`) the build's worst case (`BUILD_WORST_CASE_SECONDS`,
about 45 minutes). The build of a golden demo template (`liwan_demo_template_*_build`) has `DEMO_BUILD_WORST_CASE_SECONDS` (`deploy/release/demo_template.py`, about 85 minutes). PostgreSQL keeps no creation time and the host-checks role cannot read file times, so the state file records when each such database was first seen and forgets it when it is gone. A failed build drops its own database,
so an older one is a stray like any other. It clears when the databases are gone. A registry or a query that cannot be read is `check_failed` (`bound_databases` or `unbound_databases`) and
fails the run, never a clean result. A live 24-hour demo (`liwan_demo_<12 hex>`) is bound by the demo registry, which the checks read when
`LIWAN_DEMO_REGISTRY_PATH` is set in `host-checks.env`: it raises no alert, an orphan demo database does, and no other check looks at a demo.
An orphan is found by its name too, so one whose drop stopped halfway (closed, its grants revoked) is still reported.
The example file sets the variable; add it to an older `host-checks.env` before demos are turned on, or every live demo is reported. A demo registry that is there and cannot be trusted
is `check_failed` (`demo_registry`); it binds nothing and stops no other check. What to do is in [A database that is not bound](#a-database-that-is-not-bound).

The two Oracle VMs watch each other (owner decision D1, 2026-12-11), with no third server and no hosted
service. `python3 -B -m deploy.host_checks watch`, started by `liwan-host-watch.timer` on the OTHER host,
probes the watched host's public health addresses (HTTPS with a valid certificate, answer 2xx) and the
freshness of its newest tenant and control plane backups in the bucket (the same age check as the backup
run). It opens no database, reads no registry of the watched host, and alerts through its own
`LIWAN_ALERT_*` channels. What to probe is in its own env file (`host-watch.env.example`:
`LIWAN_HOST_WATCH_NAME`, `LIWAN_HOST_WATCH_URLS`, `LIWAN_HOST_WATCH_BACKUP_SOURCES`, plus the bucket read
key). It probes the listed sources. With the expected registry configured, a missing source also raises a coverage alert.
A redirect from a health address counts as a failure. It does not consume the heartbeat of the watched host and runs no listener: a host whose timer alone
stopped, while its endpoints still answer, is not noticed by it. If both hosts go down together (a
Jeddah-wide outage), nobody watches. Neither timer has been installed on a live host.

The operator procedure and the per-alert first action are in
[operations/saas-commercial-runbook.md](../docs/operations/saas-commercial-runbook.md) §5.

### Daily SMS budgets

Each tenant has separate daily SMS limits for sign-in (`signin`) and mobile verification
(`verify_mobile`). Each limit is three times the seat count, with a minimum of 50.
Unlimited plans use the number of active users who count toward seats. Failed sends count.
The per-user limit remains ten sends per purpose per day. The counters reset at midnight UTC.

The host check reports the latest recorded level for each purpose. The warning threshold is
80%. The first refusal at the limit raises the level to `reached`. A given day, purpose and
level are announced once per tenant, without the usual 24-hour reminder. Check whether a
staff rollout or repeated requests caused the increase, then check the SMS provider balance.
The tenant SMS limit leaves email sign-in available. Mobile verification needs its own SMS
budget and can resume after the reset.

## Edge proxy recovery (`liwan-edge-recover.timer`)

Docker Compose does not restart a container that turns `unhealthy` while its process stays alive. `python3 -B -m deploy.edge_recover`,
started every minute by `liwan-edge-recover.timer` (`deploy/control-plane/liwan-edge-recover.service` and `.timer`), watches the shared
stack's `proxy` container (Caddy) by its Compose labels (`com.docker.compose.project` from `LIWAN_RELEASE_PROJECT` and
`com.docker.compose.service=proxy`) and restarts it when Docker reports `unhealthy`.

- **When it restarts:** only when Docker reports `unhealthy`. A `healthy` or `starting` container, a container with no healthcheck, or a
  missing container is never restarted and raises no alert (exit 0). Because the timer runs every minute, recovery happens within about
  two minutes of Docker marking `proxy` unhealthy.
- **Bounded restarts and alerts:** restarts are bounded to at most 3 in any rolling 30 minutes (`LIWAN_EDGE_RECOVER_MAX_RESTARTS`,
  `LIWAN_EDGE_RECOVER_WINDOW_SECONDS`), tracked in `/var/lib/liwan-edge-recover/state.json` (`StateDirectory=liwan-edge-recover`). Each
  restart attempt is recorded before `docker restart` runs (if the state file cannot be written, no restart is attempted and the run
  exits non-zero). The first restart attempt of an incident sends one `container_unhealthy` alert through `deploy/alerts.py` stating
  that the edge proxy was restarted (or that the automatic restart failed or timed out). Repeated runs during the same incident try
  within the bound without sending a second alert. Once the bound is reached, automatic restarts stop and one alert states that the
  edge needs a person. A `healthy` run always ends the incident, so the next incident restarts and alerts normally, while the 30-minute
  restart history still bounds a container that flaps healthy between hangs.
- **Undelivered alerts:** an alert that no channel delivered (delivery failure or a killed run) stays owed after the incident ends. Each
  `healthy` run sends it late until a channel delivers it. If a new incident starts first, its own alert carries the owed one and names
  the time it was due, so the owner gets one message. A run killed between delivering an alert and recording it repeats that alert once.
  While the state file cannot be written, no alert is sent and every run that owes one exits non-zero.
- **Docker failures:** a failed or timed-out `docker ps` or `docker inspect` command exits non-zero, writes a line to the journal,
  changes no state and restarts nothing; it is never read as `healthy` or `unhealthy`. A failed or timed-out `docker restart` keeps
  its recorded attempt toward the bound, still sends the incident alert once if this incident has not alerted yet, writes a line to the
  journal and exits non-zero.
- **Impact of a restart:** restarting `proxy` resets every per-address rate budget held in memory by Caddy and drops all open sockets
  (in-flight HTTP requests, SSE streams and WebSocket connections must reconnect). During a release `proxy` is stopped on purpose; if
  the watcher restarts it in that window, the release's maintenance marker still answers 503 before any upstream. An operator who wants
  no interference stops `liwan-edge-recover.timer` for the release and starts it again after.

Install and enable on the host (as root, adjusting `/opt/liwan/current` if needed):

```sh
install -m 0644 /opt/liwan/current/deploy/control-plane/liwan-edge-recover.service \
  /opt/liwan/current/deploy/control-plane/liwan-edge-recover.timer /etc/systemd/system/
install -m 0600 /opt/liwan/current/deploy/control-plane/edge-recover.env.example /etc/liwan/edge-recover.env
# Edit /etc/liwan/edge-recover.env: set LIWAN_RELEASE_PROJECT and at least one complete LIWAN_ALERT_* channel.
systemctl daemon-reload
systemctl enable --now liwan-edge-recover.timer
```

Inspect the timer and its last runs:

```sh
systemctl list-timers liwan-edge-recover.timer
journalctl -u liwan-edge-recover.service -n 50 --no-pager
```

Disable the timer (for example during manual edge debugging):

```sh
systemctl disable --now liwan-edge-recover.timer
```

Implemented and covered by offline unit tests (`python3 -B -m unittest deploy.test_edge_recover`); not yet installed on a live host.

## A database that is not bound

Raised by the `database_unbound` alert, or by a release that stops with `unbound_database_granted: <names>` or
`database_owner_rejected: <names>`. The runtime role `odoo` can be served those databases, but the tenant registry binds none of
them. Odoo's cron walks every database it is served, and one that is behind the code (a half-built clone, a leftover from a
failed provisioning, a manual copy) stalls cron for every tenant. The release refuses with nothing to recover. `database_owner_rejected`
is refused in the prepare step with nothing stopped. `unbound_database_granted` is refused at the capture step, after the worker was drained:
only the worker was stopped and it gets its permit back (a tenant being provisioned holds `CONNECT` before the registry binds it, so the prepare step does not assert it).
Both write the candidate to `failed.json`, so the next `run` answers `nothing to do` until `rollback` clears it. The alert is the same finding on a running host. The alert waits until a database was first seen more than
`PROVISIONING_WORST_CASE_SECONDS` ago (about 17 minutes, so the fifth five-minute run), so a tenant being provisioned does not fire it; a database still there after that is a stray.

1. List what the role can reach and compare with the registry (as the admin role):

   ```sql
   SELECT datname FROM pg_database WHERE has_database_privilege('odoo', oid, 'CONNECT') AND NOT datistemplate;
   ```

   ```bash
   node "$checkout/deploy/shared/backup-binding.mjs" --databases "$registry"
   ```

   A database in the first list and not in the second is the one named in the alert or the refusal. The first list also
   shows `postgres` and the databases of every tenant; those are expected.
2. Confirm it is not a tenant: no tenant in the registry names it, and it is not the database of a tenant that is being
   provisioned right now. A database that appears in the registry later is no longer reported.
   A `liwan_demo_<12 hex>` or `liwan_demo_template_*_build` database is what a killed demo effect or template build left behind. It
   holds sample data only, and the next release drops it with its files ("24-hour demos" in the release README).
   The old database of a workspace moved by `tenant-hosting --to dedicated` is its rollback copy: keep it protected and read-only for the retention explicitly recorded before an authorized move; removal needs a separate owner-approved scope ([transition safety gates](../docs/operations/environment-bringup.md#e2-safe-stop-and-rollback-boundaries)). The console's seven operating-day gate is not permission to delete this data. Revoke its `CONNECT` instead.
3. Remove it, through the tenant drop effect when it belongs to a tenant that was removed, or by hand as the admin role
   (`DROP DATABASE "<name>"`) after step 2. Do not grant it, bind it in the registry or add it to a list to make the
   release or the alert pass: it would then be served and run cron like a tenant.
4. After a refusal, run `rollback` first: the candidate is recorded in `failed.json` and `run` does nothing for it until `rollback` clears it. Then run the release again. For the alert alone, wait for the next `liwan-host-checks.timer` run; it clears when the database is gone.

## A control migration refused with `customer_hosted_with_shared_binding`

Raised by `control-migrate` at version 104, which changes nothing when it refuses. In a release this is the rehearsal, so the run ends with
`control_migration_rehearsal_failed` and the served control database is untouched. The tenants the message names are recorded as
`customer_hosted` but have a row in `shared_registry_bindings`. That row is permanent, and this upgrade records every tenant that has one at
that moment as `shared_managed`. This is what the upgrade does once, not a lasting rule: a workspace handed over later with
`tenant-hosting --to dedicated` keeps its row and is correctly `dedicated_managed`; never change that by hand. A deleted `customer_hosted`
workspace with such a row is settled by the upgrade itself and is not named. A live one, or one being deleted, needs a person:

1. Run the SQL of the message on the control database (`liwan_control`). It has the ids filled in:

   ```sql
   UPDATE tenants SET hosting_model = 'shared_managed' WHERE id IN (<ids from the message>);
   ```

2. Repeat the upgrade. For a release run `rollback` first, which clears the recorded candidate, then run the release again.

**This version has no supported hand-over for a workspace the customer really hosts while it holds a shared binding.** After the upgrade it is
recorded as `shared_managed`, and nothing an operator can run takes it out of the published registry or records it as `customer_hosted` again:

- No operator client sends a registry mutation: the vendor console does not forward `POST /v1/registry/mutations`, and no admin command sends one
  for such a workspace.
- `tenant-hosting --to dedicated` hands over only a workspace that runs here, because the workspace itself must confirm its suspension, and it
  records `dedicated_managed`.
- A hand edit of `hosting_model` publishes nothing, so the workspace stays in the published file, and in releases and scheduled backups, until
  another publication; it also makes the workspace's deletion answer `tenant_hosted_elsewhere`.

Leave the workspace as `shared_managed` and report it to engineering.

## Error reporting (historical 2026-11-18 deployment decision)

The Contabo/Sentry deployment below was cancelled (see [tooling server history](../docs/operations/tooling-server.md)).
Its former foreign-host exception is not current authorization: the 2026-12-29 target limits the foreign placement option
to the isolated public demo. Company/commercial/customer/primary-CP error and recovery data stays in Saudi Arabia.
The DSN/scrubbing behavior described here remains source implementation, with reporting disabled by default; it proves no
active collector. Verify and approve a Saudi destination before enabling reporting for those workloads. Demo logs have
their own privacy/purge safeguards and cannot carry business data or be forwarded through a broader CRM payload.

| Item | Decision |
| --- | --- |
| Former host | Cancelled Contabo/Sentry service; no active error-collector destination is established by this document |
| Projects | `liwan-odoo`, `liwan-web`, `liwan-ai-service`, one DSN each |
| Retention | 30 days |
| Scope | Errors only. No tracing, profiling, session replay or source maps. |
| Scrubbing | Mandatory before send. The request is reduced to method, path and user agent; the user is the user id only; no bodies, cookies or local variables; identifiers are withheld; log events use their templates only. |
| Switch | The DSN is optional per runtime and unset by default. Empty means nothing is initialised or sent, so customer-hosted installs make no vendor connection (R5, R8). |
| Configuration | DSN values come from deployment configuration supplied by the owner and are never committed. |

Variables (all empty by default, see `deploy/.env.example` and `deploy/ai/.env.example`): Odoo `LIWAN_SENTRY_DSN`,
`LIWAN_SENTRY_ENVIRONMENT`; web `NUXT_SENTRY_DSN`, `NUXT_SENTRY_ENVIRONMENT` (release from `LIWAN_RELEASE_ID`; browser events
use the same-origin `/api/error-reports` tunnel, so the Caddy CSP is unchanged); ai-service `AI_SENTRY_DSN`,
`AI_SENTRY_ENVIRONMENT` (set both or neither). In shared hosting Odoo and the ai service leave only through their egress
proxies, so the Sentry host must be added to each allowlist before a DSN is set there.

## Gateway checkout reconciliation

Each tenant is its own merchant at its gateway (Paymob or Moyasar), and one cron of `liwan_payments`
(`ir_cron_reconcile_gateway_checkouts`) asks the gateway about every
checkout that is still `draft`, `pending` or `error`. What the cron asks, when, and what it accepts as a
capture is in the addon's [Reconciliation](../odoo-addons/liwan_payments/README.md#reconciliation). This
section is what an operator does with its warning.

**Where the warning goes.** One line at `WARNING` in the tenant's Odoo log, logger
`odoo.addons.liwan_payments.models.payment_transaction`. That line is not delivered to anyone. What reaches
the owner is the alert event `checkout_unresolved` of the Alerts section above: `deploy/alerts.py` counts,
per tenant database, the Paymob and Moyasar checkouts the cron still asks about (`online_redirect`, no parent
transaction, a gateway reference, state `draft`, `pending` or `error`) that were created more than a day
ago (`--max-age-seconds`, default 86400) and less than 7 days ago (`--window-seconds`, default 604800), reading
`payment_transaction` and `payment_provider` only. The window is there because nothing closes an abandoned checkout
by itself: it is announced during its first week and then drops out of the count, so a checkout still unresolved
after a week is no longer reported by this alert (only its hourly log lines remain), and a real stuck one has been
announced daily by then.
`liwan-host-checks.timer` runs it for every tenant the registry binds. The alert gives the count; the
per-checkout detail stays in the log lines described below.

**What it says.** The message is a JSON object with exactly five keys and nothing else: no amount, payer,
merchant reference or gateway text.

| Key | Meaning |
| --- | --- |
| `tenant_database` | The tenant's Odoo database, the database the log line comes from. |
| `company_id` | The company the checkout was started for. |
| `provider_order_id` | The Paymob order id, or the Moyasar invoice id: look it up in the merchant's own Paymob account, or in the merchant's own Moyasar dashboard by invoice id. |
| `transaction_id` | The `payment.transaction` id in that database. No page or route looks a transaction up by this id; `GET /api/v1/payments/orders/<id>` lists the payments of one online order with both ids. |
| `reason_code` | Why the inquiry did not confirm the capture: one of the codes in the table below. |

**When it is written.** From a day after the checkout was created, every inquiry that does not confirm a
capture writes one line, so an unresolved checkout yields at most one line an hour. A mismatch (order,
amount, currency, company, changed checkout) is written at any age.

**Why, and what to do.**

| `reason_code` | Meaning | Handling |
| --- | --- | --- |
| `pending`, `not_captured` | Paymob's last transaction of the order is pending, or is neither captured nor pending (a decline). | Nothing is recorded and nothing is due. Check Paymob before asking the customer to pay again; a capture that shows up later is recorded by the cron or by the signed callback. |
| `inquiry_failed` | The request failed: an HTTP error including 404, a timeout, or a reference that is not a numeric Paymob order id. | Check that the gateway is on for the company and that its keys are valid at Paymob. The cron keeps asking; a non-numeric reference warns hourly for good. |
| `invalid_response` | The answer is not a transaction object with the fields the cron checks. | Check the gateway's status; the cron keeps asking. |
| `order_mismatch`, `amount_mismatch`, `currency_mismatch` | The answer names another Paymob order or merchant reference, or another amount or currency than the checkout. | Never settle it by hand. Compare the checkout with the merchant's Paymob account and hand the discrepancy to Finance. |
| `company_mismatch` | The checkout's invoice or order belongs to a company other than the checkout's. | Nothing is settled; hand it to Finance. |
| `checkout_changed`, `already_posted` | The provider or the checkout changed under the inquiry, or the checkout already carries a payment while it is not `done`. | Finance reads the transaction; the cron settles nothing. |
| `settlement_deferred`, `capture_not_confirmed` | The capture was recognized but not settled: the row was busy, or the settlement did not complete. | The cron asks again; a warning that repeats goes to Finance. |

**Moyasar.** The webhook URL to register in the merchant's Moyasar dashboard is `https://<tenant host>/payment/moyasar/webhook`. The webhook secret token is set on the Moyasar webhook in the merchant's dashboard and entered in the same gateway's settings in LiwanOS; a callback without the matching token settles nothing, and the cron still recovers the payment from the invoice. The codes above apply with "Moyasar invoice" for "Paymob order".

**Rules.** Check the original merchant account and the transaction in Paymob before asking a customer to
pay again or recording a refund. A capture that matches its checkout is recovered by the cron or by the
signed callback, never by a parallel manual payment. Finance handles a discrepancy and an external
refund through its authorized workflow. No action stops the polling of one checkout: never clear its
reference or force a transaction state to silence the warning.

**The backlog.** The cron picks up every Paymob or Moyasar checkout older than a day that is still `draft`,
`pending` or `error` when it first runs, including the errored ones that were never inquired before.
Expect one line per unresolved checkout, written for 10 checkouts per run (40 an hour) and for more
only when younger checkouts leave slots free, and repeated hourly until a capture is confirmed. A
recovered capture on an order that has already expired or was cancelled is recorded with the amount due
back, not refunded automatically.

## Unresolved (do not invent answers)

| Topic | Status |
| --- | --- |
| Retention | Decided by the owner (hourly 7 days, daily 30 days) and enforced by `python3 -B -m deploy.backup prune`; not yet exercised against a real bucket. |
| Encryption at rest / in transit for backup files | Implemented as AES-256-CBC with PBKDF2 through the `openssl` CLI, with SHA-256 of plaintext and ciphertext pinned in the manifest. The manifest's HMAC authenticates its metadata and checksums before the drill reads the archive. The HMAC uses a separate key derived from the passphrase of the key the manifest names (`key_id`, inside the authenticated payload). |
| Offsite / object-storage replication | Implemented (`deploy/s3_client.py`); no real bucket has been written yet, so it is unproven live. |
| RPO | Decided: 1 hour. Proven by a drill only when the drill record exists. |
| RTO | Decided: 4 hours. Proven by a drill only when the drill record exists. |
| Compose volume export procedure | Not implemented; operator must present host paths. |
| Point-in-time PostgreSQL recovery | Not implemented (`pg_dump -Fc` only). Full snapshots start every 30 minutes; a run that takes longer than that loses the next start and can exceed the one-hour target. Monitor measured gaps. |
| Routing of the gateway reconciliation warning | The log line itself is not routed; the `checkout_unresolved` alert counts what stays unresolved past a day and the host-checks timer sends it. Source only, not run against a live tenant; see [Gateway checkout reconciliation](#gateway-checkout-reconciliation). |

## Verification of these files

Use mock tests only. Do not run a real dump, restore, or Odoo/E2E wrapper except
`--help`:

```sh
python3 -m unittest discover -s deploy -p test_operations.py
ruff check deploy/check_isolated.py deploy/test_operations.py
python3 deploy/check_isolated.py --help
python3 -B -m deploy.backup --help
```

The production sizing, the backup pipeline, the restore drill, the alerts and the
image pins have their own offline suites:

```sh
PYTHONPATH=deploy python3 -m unittest deploy.test_odoo_sizing deploy.test_s3_client \
  deploy.test_backup deploy.test_restore_drill deploy.test_alerts \
  deploy.test_image_pins deploy.environments.test_environments
```
