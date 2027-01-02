# Local control-plane runtime (acceptance only)

## Placement and authority

Use the [approved host roles](../../docs/operations/environment-bringup.md#liwan-topology): primary CP and company services
share ARM Jeddah with separate DB/services/credentials; customer production x86 owns only customer workloads and the local
executor; staging x86 is on-demand isolated control/test/acceptance. The complete public demo is planned beside the website
at OVH in isolated services, under concrete cost/provider, privacy/transfer, resource, purge and logging gates. The local harness and co-located Compose commands below do not
implement cross-host effects or authorize deployment. Never supply primary CP DB access, Docker access or a broad service
key to company Odoo/web, a customer image or a staff account to bridge the gap.

During CP loss, preserve ordinary customer work at its last authorized local state and existing limits. Refuse new
administrative mutations without authorization and refuse privileged support when validation is unavailable or revoked.
Keep the ownership-checked stop behavior below: finish admitted work, preserve records and retry only after it finishes.
Retire the old console only after role acceptance and seven actual operating days of the unified interface, with a
separately authorized retirement action. All three roles require encrypted DB/files/config backup and recovery evidence
from existing Riyadh storage; the harness proves neither these artifacts nor achieved RPO/RTO. Only the standalone demo
has a bounded foreign-placement design exception; company/commercial/customer/primary-CP data and permanent backups stay
Saudi-only. See the [Saudi CRM rules](../../docs/operations/environment-bringup.md#demo-sales-delivery) for registration and explicit quote requests.
Never clone/migrate trial DBs, fall back into
customers or interrupt original-destination sessions, including protected staging trials, before expiry/cleanup. Paid
conversion creates a clean new Saudi workspace. No standalone hosting selector/transport is implemented here.

This is a local management-service harness, not production hosting. It creates a dedicated PostgreSQL 16 Compose resource only; API and worker run natively on the host under a narrow PID-owning supervisor. No Docker socket is mounted. Control PostgreSQL is isolated from customer databases. Customer runtime/managed adapter and customer readiness are not implemented by this harness.

## Prerequisites / observed version

Use Node 22 or newer (`.nvmrc` pins the repository's version). The scripts use the `node` on PATH unless `LIWAN_NODE_BIN` names another `bin` directory. Dependencies are installed in this worktree with the lockfile. The Odoo interpreter used if the worker reaches the existing CLI is `LIWAN_CLI_PYTHON` (default: `python3` on PATH). This executor has an empty version-2 inventory, so it performs no target operation.

Recheck host ports immediately before use: control DB `127.0.0.1:55432`, API `127.0.0.1:14179`. Do not use ports 5432/5433/5434/5436. The DB is one dedicated container in Compose project `liwan-saas-control-local`, runtime database name `liwan_control` (not the contract suggested `liwan_control_scratch_p1runtime`), image `postgres:16` pinned to the observed local image digest. There is no automatic pull/build/update; `pull_policy: never` fails if the pinned image is not already cached. The digest records this Docker local image identity only, not portable registry provenance.

## Bootstrap / start / status / stop

```sh
export LIWAN_CONTROL_HOME="$HOME/.local/share/liwan-saas-control-local"
export LIWAN_NODE_BIN=/path/to/node/bin  # optional; defaults to the node on PATH
LIWAN_CONTROL_HOME="$LIWAN_CONTROL_HOME" LIWAN_NODE_BIN="$LIWAN_NODE_BIN" deploy/control-plane/init-local.sh
LIWAN_CONTROL_HOME="$LIWAN_CONTROL_HOME" LIWAN_NODE_BIN="$LIWAN_NODE_BIN" deploy/control-plane/run-local.sh
# From another terminal:
LIWAN_CONTROL_HOME="$LIWAN_CONTROL_HOME" deploy/control-plane/status-local.sh
LIWAN_CONTROL_HOME="$LIWAN_CONTROL_HOME" deploy/control-plane/stop-local.sh
```

Bootstrap creates synthetic local-only DB/service-key material (the bootstrap superuser's password, and one password each for the database owner role and the runtime role: `control-database-url` is the runtime URL the API and workers use, `control-migration-database-url` the owner URL only the migration reads; a home made before the roles lacks these files and is initialized anew) under a mode-0700 directory, files mode 0600, plus an empty strict-v2 operator inventory, private state/log directories and a scratch worker permit `worker-permit` (`{"commit": <HEAD of the checkout>, "state": "committed", "at": <UTC time>}`). No secrets are printed. Existing private files, ports, the dedicated container/network/volume, or conflicting runtime resources cause fail-closed refusal; never rerun bootstrap over existing data. Do not add an arbitrary target to this inventory. Control API binds loopback plaintext only, matching `getConfig()` and BFF guards; Compose PostgreSQL publishes loopback only on its dedicated network. The API/worker do not run in containers. Host-native execution accesses no Docker socket; no service-discovery bridge to a container customer runtime is implemented here.

`run-local.sh` validates the exact Compose project/service/config path, immutable local image ID, loopback port mapping, named volume, and private network before reusing an existing healthy DB; it refuses missing-container/retained-volume, stopped, unhealthy, or mismatched resources without recreating them. It creates a DB only when the expected container, volume, and network are all absent. It waits for `pg_isready`, creates the database roles and applies existing versioned migrations as the owner role (`ensure-roles.sh`, then the one-shot migrate command), then starts independent API/worker processes with recorded PID, exact argv, process start-time and generation ownership. When `runtime.env` sets `LIWAN_TENANCY_MODE=shared` it also starts exactly one more child, `shared-worker` (`src/shared-worker-main.ts`), which owns the commercial scheduler and the tenant status push to Odoo; a dedicated runtime starts only api and worker, as before. Duplicate start is refused. For a dead-generation recovery, `run-local.sh` requires exactly the expected record set (nine records for a dedicated generation, twelve when `shared-worker.*` is present), coherent generation markers, distinct recorded PIDs that are all absent, and no API listener, then, under one inherited private advisory lock held from generation reservation through complete runtime/API/worker owner-record publication, then explicitly releases it before readiness/steady-state waits; child processes close the inherited descriptor, and the supervisor trap releases it before nested stop. Recovery atomically renames the full process-record directory into a unique archive without signaling or deleting records; it requires ESRCH-only proof twice plus repeated listener checks immediately before archival. Mixed, partial, live/reused/uncertain, symlinked, or unexpected records fail closed. Runtime stop never falls back to archival. Status validates every owner and health; stop verifies all owned records before sending signals, and refuses uncertain identity/partial stop. The shared worker is supervised like api and worker: it gets its own pid/start/generation records, `status-local.sh` and `local-process.sh status runtime` require them in a shared runtime (read from `runtime.env` by `runtime-tenancy.sh`, the one reader of the mode) and whenever a record exists, so a shared runtime whose scheduler was stopped alone reports failure, and `stop runtime` stops it before the supervisor. Each child gets `LIWAN_STOP_SECONDS` (default 30) after SIGTERM and is never killed; the shared worker gets 60 s more (`SHARED_WORKER_INFLIGHT_SECONDS`, equal to `SCHEDULED_MAIL_SEND_TIMEOUT_MS`), because it finishes the mail in flight and starts no further job or message once it is signalled. A child that still misses its deadline makes `stop runtime` exit 11 with every owner record kept (records are deleted only after all children have exited), so the same stop can be repeated; a child that outlives it must be ended by the operator, after which the repeated stop archives the dead owner records and completes. **Stopping a busy worker:** the ordinary worker runs one operator job at a time (tenant create/entitle, backup, upgrade, restore, health; a job may take up to 2 hours) and a job cannot be interrupted or resumed: a worker that dies mid-run leaves its mutation `needs_intervention` and the tenant with it. On SIGTERM the worker therefore claims nothing more, finishes the operation in flight and exits; nothing is aborted or killed. If it is still running when its budget ends, `stop runtime` and `local-process.sh stop worker` read the running operation from the control database and exit **14** with `Worker is finishing operation <id> (<type>)`; every owner record is kept (exit 11 stays the plain timeout, also used when no running operation is found or readable). Wait for the operation to end, then repeat the same stop; a repeated SIGTERM is harmless because the worker keeps its handler. There is no systemd unit for the ordinary worker, so no `TimeoutStopSec` to align (the shared worker's unit keeps `TimeoutStopSec=300`, above its 90 s budget). Each repeated stop archives the owner records of children that already exited (a copy under `processes-archive-mixed-*`). Neither entrypoint migrates: both run as the runtime role and exit with `control database is at <v>, this build needs <n>: run control-migrate` on an older schema. Health success is `GET /healthz` → HTTP 200 and includes a database `SELECT 1`. The handler is designed to return unavailable when DB is down, but a database-down response was not successfully measured in this session. Logs are private at `$LIWAN_CONTROL_HOME/logs/`; scripts never print their contents or service key/DSN. Supervisor PID/child records are used for status and ownership-checked stop. Stop leaves the DB container, named volume, synthetic credentials, inventory, state and logs intact. Never use `docker compose down`, `down -v`, `dropdb`, `docker rm`, or prune for this harness.

Worker permit of the harness. The shared worker is admitted by the same check as on a server (`apps/control-plane/src/shared/release-admission.ts`), reading a scratch permit instead of the host's: `runtime.env` exports `LIWAN_LOCAL_WORKER_PERMIT=<LIWAN_CONTROL_HOME>/worker-permit`. Without a valid file there the worker logs `shared_worker_release_fenced`, opens no database connection, runs no migration and exits at once. Delete the file, or make it invalid, to watch a running worker finish its admitted work and exit; a worker that was fenced does not recover when the file returns and has to be started again. Bootstrap refuses to overwrite an existing `worker-permit`. The variable is for this harness only: never set it on a release host, where the systemd unit unsets it so the worker reads `/var/lib/liwan-release/worker-permit` ([release/README.md](../release/README.md)).

If stop reports an ownership mismatch or timeout, do not signal another PID; keep records and inspect process ancestry manually. No customer-facing activity is safe to infer from these local health checks.

## Local checks

```sh
LIWAN_CONTROL_HOME="$LIWAN_CONTROL_HOME" LIWAN_NODE_BIN="$LIWAN_NODE_BIN" deploy/control-plane/test-local.sh
```

This fail-closed wrapper requires the isolated control DB, refuses to run while the API/worker supervisor is active, creates only a new test DB named by `TEST_DB` in `test-local.sh` (the recorded successful 13/13 database-backed run used `liwan_control_scratch_p1tests2`; no `p1tests3` database was created) in that dedicated instance, verifies it differs from the runtime URL, and retains that DB and a private log. It runs the control-plane TypeScript build and tests with `CONTROL_TEST_DATABASE_URL` set for the new scratch DB. Logs are not echoed; inspect only locally if needed and do not paste credential-bearing data. No test command may target `odoo19` or a customer DB. The latest unconfigured run passed 3 unit tests while skipping the opt-in PostgreSQL integration suite. A prior ownership-stop attempt exited 10 because a child PID identity check refused signaling after a mismatch; subsequent fresh checks found task-owned processes exited. That is not database-outage evidence.

## Bootstrap access / audit

`apps/control-plane/src/admin.ts` CLI writes actor/action/subject/reason audit records. Its supported commands are `bootstrap-owner`, `reset-account`, `catalog-import`, and `approve-restore`. Do not put service-key or database-password values on argv. `bootstrap-owner` and `reset-account` print a one-time enrollment link to stdout; send it by hand and never paste it into chat tools. Give a written reason for every command. This local bootstrap is not a production operator identity or audited handoff design.

Credential rotation for this local harness is not automated. A synthetic DB password and service key were rotated after a diagnostic `docker inspect` printed the previous synthetic DB password as part of an environment dump. The output disclosed no production/customer secret. Rotation used psql password input (not argv), atomically replaced private credential files/DSN/runtime environment with mode 0600, and in-process authentication checks confirmed new password accepted and old password rejected; only booleans were emitted. At approximately 03:29 local session time, the owner ran `docker compose ... up -d --force-recreate control-db` without required human authorization. This replaced the old DB container; its named volume remained mounted afterward, and the PostgreSQL runtime and two earlier scratch databases were accessible on the replacement. The old container ID was not retained, so prior container/volume continuity was not independently verified. The current container uses `POSTGRES_PASSWORD_FILE`; a secret-safe check found no `POSTGRES_PASSWORD` value environment entry. Do not infer forensic erasure or unchanged-container continuity from that check. New/old password authentication checks emitted only `new_auth_accepted=true` and `old_auth_rejected=true`. No customer/production credential or endpoint was involved. Do not paste old tool output or secrets into chat/logs; the harness cannot retract already emitted output.

## Break-glass commands

These host-side commands of `apps/control-plane/src/admin.ts` talk only to the control database and the engine, so they work while the Liwan instance is unreachable. Run them as `npm -w apps/control-plane run admin -- <command> ... --operator <name>`, or on a production host as `docker compose -f deploy/control-plane/compose.production.yml run --rm control-admin <command> ... --operator <name>`. Every one of them:

- requires `--reason "<3-1000 characters>"` and `--operator <name>` (letters, digits, `.` `_` `@` `-`, up to 64; `operator` and `system` are refused). There is no default: a command without `--operator` is refused before it reads or writes anything. The audit actor is `cli:<name>`;
- checks every argument before it writes anything, so a wrong id fails with a message and changes nothing;
- accepts `--dry-run`: it runs the same checks and reads, prints what it would do, and writes nothing, not even an audit row;
- treats an already completed change as a replay, except for the explicit replacement receipt described below;
- records the change and prints a result without credentials (`entitlement-grant` writes a second row when it turns automatic renewal off, and its dry run prints more lines: application ids and what the grant would end).

| Command | Arguments | What it does |
| --- | --- | --- |
| `suspend` | `<tenant-id> --reason ...` | Suspends the tenant as the vendor: the full lockout, which a payment or a source's own status never lifts. The tenant id is the control tenant id. A tenant billing feeds has its subscription suspended; a tenant the Liwan instance (`billing_source`) or the team (`manual`) feeds has no subscription, so its entitlement status goes to `suspended` with reason `vendor` instead. A tenant billing feeds without a subscription, an `ended` tenant and a tenant suspended for non-payment are refused. So is a tenant not hosted on the shared runtime (`tenant_hosted_elsewhere`), on a dry run too. The workspace itself is locked by the shared worker, which runs one job at a time, so a suspension, a vendor lockout included, can wait up to 30 minutes behind a running delivery of any workspace. |
| `resume` | `<tenant-id> --reason ...` | Lifts a vendor suspension. For a billing tenant by the vendor route's own rule (an overdue invoice puts the subscription back to past due with a fresh grace period); for a `billing_source` or `manual` tenant the entitlement status returns to `active`. A non-payment suspension is not the vendor's to lift (`not suspended by the vendor`); an `ended` tenant and one not hosted on the shared runtime (`tenant_hosted_elsewhere`) are refused. |
| `operation-retry` | `<operation-id> --reason ...` | Asks for a stuck shared job in `needs_intervention` to be reconciled by observation; the worker never re-executes it. This covers `provision`, `backup` and `restore` jobs, and a stopped delivery (`reconfigure`) of a workspace the Liwan instance feeds: see [Settle a stopped delivery](#settle-a-stopped-delivery). Any other `reconfigure` job is refused. A legacy `operations` id is refused (`legacy operations cannot be retried from the host; retry shared jobs only`). |
| `operation-retry --clean-up` | `<operation-id> --clean-up --confirm <operation-id> --reason ...` | For a `provision` job that failed half-way. The worker removes what the job's last attempt left on its host and then queues the same job again. A job that a Liwan subscription founded, or whose order was cancelled or refunded, is cleaned and never queued again. The id is repeated in `--confirm` on purpose. See [Clean up a failed provision](#clean-up-a-failed-provision). |
| `operation-cancel` | `<operation-id> --confirm <operation-id> --reason ...` | Asks for a stuck shared job to be closed as failed; the worker closes it only when the effect is observed absent. The id is repeated in `--confirm` on purpose. |
| `actor-grant` | `<liwan-user-id> --issuer <trusted-issuer> --subject <account-uuid> --capability <capability> --reason ...` | Gives a Liwan user a capability on the platform API (`workspaces.read`, `workspaces.suspend`, `workspaces.deletion.withdraw`, `workspaces.admin_contact.manage`, `workspaces.support.enter`, `operations.manage`, `releases.read`, `backups.read`, `backups.start`, `health.read`, `ai_provider.manage`, `audit.read`). An unknown capability is refused before anything is written. |
| `actor-revoke` | `<liwan-user-id> --issuer <trusted-issuer> --subject <account-uuid> --capability <capability> --reason ...` | Ends the user's active grant of the capability; the row stays as history. A user who never held the capability is an error (usually a typo); one whose grant is already revoked gets `already revoked`. |
| `actor-revoke-all` | `--confirm revoke-all-platform-grants --reason ...` | Ends every active platform grant across all issuers in one transaction. See [Replacing the Liwan instance](#replacing-the-liwan-instance) before using it. |
| `deletion-withdraw` | `<customer-id> --reason ...` | Withdraws the customer's open deletion request as the vendor route does. Refused once the deletion has passed its point of no return (`deletion_in_progress`). |
| `billing-source-adopt` | `<tenant-id> <liwan-subscription-id> --reason ...` | Hands the workspace to the Liwan instance as its billing source (`handOver`): the stored Liwan subscription is bound to the tenant and feeds its entitlement from now on, and billing's renewal is parked. Only a settled zero-total billing workspace, or a `manual` one, is taken; money open in billing, an ended or already bound subscription and an unknown tenant are refused with `handOver`'s own message. Needs `LIWAN_BILLING_SOURCE_MAPPING` (`billing_source_unavailable` otherwise). The source switch and the audit row are written in one transaction; a tenant that already follows this subscription gets `already adopted`. |
| `billing-source-activate` | `<liwan-subscription-id> --valid-until <YYYY-MM-DD> --reason ...` | Keeps a suspended Liwan subscription active until that day (today or later, UTC), or until a later `founding` or `active` snapshot or `billing-source-deactivate`. It never overrides an ended subscription. A live activation with another date is superseded; the same date gives `already activated`, and a subscription the source already keeps active gives `already active`. |
| `billing-source-deactivate` | `<activation-id> --reason ...` | Ends a live manual activation (`revoked`); the subscription is evaluated again and is suspended when the source says so. An activation that already ended gives `already revoked`. |
| `billing-source-founding` | `<liwan-subscription-id> --confirm\|--by-hand\|--retry\|--stop-retry --reason ...` | Decides whether a stored Liwan subscription that is not bound yet may create its workspace by itself. `--confirm` allows it (also for a row left to the team) and skips only the check that the customer already has a workspace; every other check still holds the row. `--by-hand` keeps it for `billing-source-adopt`. The two mode flags apply to an unbound subscription; `--retry` and `--stop-retry` act on the original bound founding as described below. Exactly one flag is required. A mode change writes the mode only; the shared worker acts on its next pass, and only while `LIWAN_FOUNDING_ENABLED` is on. A bound subscription (`billing_source_founding_subscription_bound`), an ended one and an unknown one are refused; the same mode gives `already set`. |
| `entitlement-grant` | `<tenant-id> --permanent --apps all\|<app-id,app-id>\|all,<app-id> [--replaces billing\|billing_source] --reason ...` | Gives ONE tenant a permanent entitlement with no end (no valid-until date, no expiry push, no renewal) for the applications chosen, with platform limits unlimited. `--apps all` covers every application the latest published catalog release sells. One the release installs without selling is opened only by name, alone or beside the sold ones: `--apps all,<app-id>`. The reason: `sellable:false` marks an application as not offered, so running the command again after a release must not silently open unreleased applications. This is how the Liwan company's own workspace keeps its entitlement without a zero-price order. `--permanent` is required (a dated grant is not offered). An unknown app id is refused with the list of valid ids, before any write. A tenant that already follows `manual` gets a new release only when the applications differ (`already granted` otherwise). A tenant billing or the Liwan instance feeds is refused unless `--replaces` names its exact current source; the grant then switches the source to `manual` in the same transaction (for `billing`, billing's renewal is parked first). `--replaces billing` also ends a running trial, whatever its date: no later expiry, lock, renewal or charge follows, no email is sent to the customer, and `trial_used_at` stays, so the customer has no second trial. It turns automatic renewal by saved card off, with an audit row of its own; the card stays. It refuses a billing tenant with anything unsettled and names it: a suspension by the vendor (run `resume` first), an overdue invoice, a pending cancellation, a change or checkout not applied yet, an open free-base lock (it settles by itself in a few minutes), and money in flight (an unpaid order, an open invoice, a transfer under review, a refund not paid out), because the grant stops billing's own jobs from finishing it. An abandoned unpaid trial checkout blocks the grant until the trial date voids it. Repeating the same command, `--replaces` included, is safe. `deadlock detected` means a checkout or a trial change ran at the same moment: nothing was written, run the command again. `--dry-run` lists the resulting application ids, the trial end date, the renewal and the automatic renewal it stops, and the read-only state it lifts. The tenant must exist, have been provisioned (a state row) and not be `ended`. The tenant's `manual` entitlement is skipped by billing's renewal, expiry and trial sweeps. |
| `entitlement-reconfigure-retry` | `<tenant-id> <job-id> --confirm <tenant-id>/<job-id>/<attempt-id>/<fence>/<payload-digest> --reason ...` | Requeues the SAME quarantined ordinary permanent manual entitlement job for the normal worker and its original receipt protocol; it creates no job, cancels nothing and changes no release, fence, journal or receipt. Read the tenant id, id, attempt_id, fence and payload_digest from that exact `shared_jobs` row before constructing `--confirm`; the confirmation must match every field of the current quarantine. Requires a named `--operator` and reason. Refuses commercial sources, AI pushes, trial-end jobs, restores, unknown or changed identities, missing or conflicting receipt-operation evidence, running or completed jobs, stale/revoked authorization, a changed binding, disabled operations, an inactive/retired workspace or suspended manual entitlement (including a vendor suspension), open maintenance/deletion or another pending delivery. It never lifts a suspension: an authorized operator must resolve that separately with the existing controls before retrying. The newest manual release and its current binding are checked by the existing delivery authority. A dry run performs the same checks without a queue or audit write. Concurrent identical requests queue once and append one audit; the same confirmation is a no-op while that request is still queued and cannot authorize a later attempt. `tenant_busy` means another writer holds a required lock: inspect it and run the command again with freshly read confirmation. Maintenance stays blocked until the normal worker verifies the job; this command never opens maintenance itself. |
| `tenant-export` | `<tenant-id> > move.json` | Prints, as one JSON line, what another control plane needs to adopt a workspace: its id and name, its route and database name, its applied release and its coverage revision; no customer, administrator, storage record or secret. It reads only, so it takes no `--reason`, `--operator` or `--dry-run`. The workspace must be on the shared runtime (`tenant_hosted_elsewhere`), an active SaaS workspace (`tenant_not_active`) with its operations on (`tenant_operations_unavailable`) and its route enabled (`tenant_binding_unavailable`), without an open deletion request (`workspace_deletion_open`), fed by `manual` (`tenant_source_not_manual`), with its newest grant applied (`tenant_release_not_applied`), suspended by `suspend` and confirmed by the workspace (`tenant_suspension_unconfirmed`), with no job, restore publication or storage run open (`tenant_job_open`) and no status push running (`tenant_status_push_running`: run it again). Send only the command's own output to the file: `npm --silent -w apps/control-plane run admin -- tenant-export ...`, or `docker compose ... run --rm -T control-admin tenant-export ...`. Take the hash there with `sha256sum move.json`. |
| `tenant-adopt` | `<tenant-id> --sha256 <hash of move.json> --reason ... < move.json` | On the other control plane: records the exported workspace with the same tenant id, route, applied release and coverage revision, and publishes its route. It arrives suspended; `resume` opens it, once its database is restored there. The file comes on standard input (`run --rm -T` with Docker) and its bytes must match `--sha256` (`export_digest_mismatch`); a file that is not an export or names another tenant is refused (`export_invalid`, `export_tenant_mismatch`). Needs the shared runtime of this host configured (`shared_adapter_unavailable`). Nothing that exists is replaced: `tenant_id_taken`, `tenant_binding_taken` (slug, host, host label or database in use, or held by an onboarding or a restore) and `release_id_taken` refuse. A second run with the same file gives `already adopted`; one with another export of the same workspace is refused (`tenant_adopted_from_another_export`). Afterwards a storage request (`tenant_operations_unavailable`) and an invitation resend or a change of the administrator's address (`not_ready`) are refused on the adopted workspace: rotating its storage key would delete the key the old copy still needs for the way back, and the storage effect compares only the bucket's name, not whether this host reaches that bucket. |
| `tenant-hosting` | `<tenant-id> --to dedicated\|shared --reason ...` | `--to dedicated` hands a workspace over to its own host, under the conditions of `tenant-export`: its route is disabled and leaves the published registry, so releases, scheduled backups and routing here stop for the old copy, and `suspend`, `resume`, grants, jobs, registry changes and a deletion refuse it. `--to shared` takes it back exactly as it was, still suspended; it needs the `manual` source, the confirmed suspension and no open deletion. No data is moved or deleted, and the command does not touch the old database. Before `--to dedicated`, revoke CONNECT on it from the runtime roles and end their sessions ([transition safety gates](../../docs/operations/environment-bringup.md#e2-safe-stop-and-rollback-boundaries)): otherwise its crons keep running on the bucket both copies use, and the next release refuses with `unbound_database_granted`. Never drop that database because of a `database_unbound` alert: it is the only copy to go back to. Before `--to shared`, suspend or stop the other copy and grant CONNECT back. A successful run and a dry run print a second line that reminds of this. Refused when no workspace would be left in the registry (`registry_would_be_empty`), when the workspace has no route (`tenant_binding_unavailable`) and when its hosting model and its route disagree (`tenant_hosting_inconsistent`). `tenant-adopt` and `tenant-hosting` answer `registry_publication_incomplete` while an earlier publication is unfinished: run `registry-recover`, then the command again. |
| `workspace-maintenance` | `<tenant-id> --on [--artifact-time <ISO time>] --reason ...` or `<tenant-id> --off [--outcome restored\|reopened] --reason ...` | `--on` closes ONE workspace while its database is switched to a restored copy: its route is published disabled, its host answers 403, everyone in it is signed out, and this control plane sends it nothing. No other workspace is touched. It reports success only 315 seconds after the maintenance began, when the effects that were started in the workspace before, and whose gate is alive, have ended, and prints how many seconds it waits (a scheduled backup and a `deploy.restore` run have no gate and can go on longer); run on a maintenance that is already open, it waits for what is left of them. `workspace_maintenance_ended` means someone ran `--off` during the wait: leave the database alone and run `--on` again. A dry run does not wait. Then follow [Before the database is switched](#before-the-database-is-switched). `--artifact-time` records the capture time of the copy. Work asked for meanwhile waits where it was asked for (a paid order keeps its place with no attempt counted and no refund, a status, an entitlement, an AI balance and a trial deadline stay in their rows) and becomes a job after `--off`. `--off` opens the workspace again, records how it ended (`reopened` unless told otherwise) and has the workspace's status pushed again; a trial deadline that was kept back is sent at once and a second line says so. If that line says the workspace is closed for another maintenance by now, leave it: the `--off` of that one sends the deadline. If it says the deadline goes out with the order being delivered and that order is cancelled later, the deadline is still owed: run `--off` again to send it, unless the workspace is closed for another maintenance by then, whose own `--off` sends it. If it says the deadline could still not be sent, or the command died, run `--off` again: it answers that no maintenance is open and sends what is still owed, and nothing otherwise. `--off` changes neither the hosting model, the tenant status, the operations switch nor the entitlement. A workspace that is already closed, or has no open maintenance, is left as it is and the command says so: `--off` never opens a route that something else disabled. `--on` refuses, writing nothing: `tenant_not_found`, `tenant_hosted_elsewhere`, `workspace_deletion_open`, `tenant_retiring`, `tenant_not_active`, `tenant_binding_unavailable` (no route, or one already disabled), `tenant_job_open` (a job queued or running, or a restored copy waiting for its route), `tenant_job_needs_intervention` (settle the job first: `operation-retry` settles a stuck `backup` or `restore`, and `operation-cancel` closes either once its effect is observed absent; both refuse a stuck `reconfigure`; `entitlement-reconfigure-retry` can requeue an eligible ordinary manual grant with its exact quarantine confirmation, and the workspace remains blocked until the worker verifies it; other reconfigure kinds remain refused) and `tenant_storage_run_open` (a run is due or waits for its next try). `tenant_busy`, `registry_lock_unavailable`, `tenant_status_push_running` and `tenant_admin_password_running` name something that is under way for a moment and say so: nothing was changed, run the same command again. While it is open, `POST /v1/registry/mutations`, `tenant-export` and `tenant-hosting` refuse the workspace with `workspace_maintenance_open` and a deletion that falls due waits (`no_workspace_maintenance`). So are these actions of the team, which would act on the workspace or its manager and are asked for again after `--off`: extending or reopening a trial, sending the manager's invitation again, changing the manager's address, and `resume` of a subscription with an overdue invoice whose trial end was never settled (all `tenant_binding_unavailable`), `entitlement-grant` (`the tenant has no enabled workspace binding to deliver to`), a backup (`workspace_not_ready` on the platform API, `tenant_unavailable` in the console), a restore approval (`tenant_unavailable`), the publication of a restored copy (`tenant_binding_unavailable`) and a storage request (`tenant_operations_unavailable`). A deletion the customer asks for is refused too (`tenant_binding_unavailable`). `suspend` and any other `resume` are recorded and reach the workspace after `--off`. If the command died, run it again: `registry_publication_incomplete` means its change was committed and the published file was not, so run `registry-recover` and then the same command. A `registry_lock_unavailable` that does not go away is the lock file a killed command left: [release it](../shared/README.md) with `--release-lock` first. |

Every `billing-source-*` command checks the change it would record under `--dry-run` and writes no audit row. For founding `--retry`, this validates the local operator request only: the worker's physical observation and current source deadline are checked later and may refuse it. No source key or shared-runtime configuration is added to `control-admin`.

**Founding retry integration gate (task 03.03): do not authorize real customer retries from this candidate.** Schema 110 depends on the real schema 109 from the paired-demo work; the branch deliberately contains no replacement 109. The source eligibility read is a point-in-time decision. Fresh reads at claim and owned permits do not make termination/refund marking atomic with the remote effect. A source-issued execution exclusion/consume contract is a separate integration gate; no such lease is implemented here.

`billing-source-founding <id> --retry --operator <name> --reason ...` records one pending request for the same immutable provision job. The worker owns the source key and observes before it acts: an exact present effect requests the existing observation-only recovery; absence permits the same job to be queued only with no started event, matching payload/onboarding/founding digests and binding, current original authority, the same source revision, no retirement or delivery, and founding enabled without the global pause. Partial, unknown and started effects are refused. It records approval/refusal on `billing_source_founding_retries` and the audit trail. Queued and running retries re-read eligibility outside DB locks and pin its original deadline under locks. Nothing resets the source's 72-hour failure clock, creates a second job, deletes a workspace or issues a refund. During this founding recovery episode, intermediate pending feedback is neither inserted nor dispatched, even when the local outbox was missing or pending: the source can already own the failure episode. Existing failed and true delivered feedback still flow. A sender rechecks the durable request marker after acquiring its per-subscription session lock; recovery drains already-running pending sends, releases that lock, then reads eligibility. A visible unconfirmed pending send refuses approval (`founding_retry_feedback_unconfirmed`). A timed-out remote request is not proved completed by that local barrier and remains part of the remote-exclusion acceptance gate. Genuine source/business revisions still refuse. `operation-retry` without `--clean-up` keeps its observation-only behavior.

If the source refuses delivery with `delivery_deadline_reached`, the delivery outbox keeps its newest body and its timestamp, stays unacknowledged for that refused request and records `last_error=delivery_deadline_reached`, with no further scheduled attempt (`next_attempt_at=infinity`). A `delivery_failed` issue whose subject starts `subscription:<id>:delivery-deadline:` records only the configured source endpoint fingerprint, exact refused request fingerprint and timestamp, never the address or payload. This is a settlement hold, not a successful delivery or an ordinary stale packet: later body updates, resend, recovery restamp and competing send failures cannot clear it. Usage and other subscriptions continue. If the source or failure episode changed and cannot be distinguished, keep the hold for reconciliation; this package provides no automatic or manual-clear bypass. Reconcile the actual effect and inactive route through the source exclusion/closure contract before deciding settlement. Neither the hold nor its issue authorizes a refund or proves that a physical writer stopped.

`--stop-retry` idempotently stops a request that is still `pending`, including one the team is stopping for settlement; it changes only the request and audit. The worker changes it to `checking` before observation and resumes that stage after a stop. Checking or approved requests cannot be stopped by this command (`founding_retry_stop_unavailable`); it never claims to stop a physical writer. A stopped pending request leaves the original job quarantined and preserves all workspace data and the failure clock.

Founding stops by itself in two cases, and resumes when the shared worker has run once with `LIWAN_FOUNDING_ENABLED=false` (30 seconds are enough) and is then started with `true` again. A build already started finishes meanwhile. A subscription stored while founding was off stays with the team for good: after turning it on, list those with `SELECT subscription_id FROM billing_source_subscriptions WHERE control_tenant_id IS NULL AND founding_mode = 'by_hand' AND status <> 'ended';` and use `billing-source-founding <id> --confirm` for each one that should get its workspace by itself.

- The two newest foundings failed one after the other: the issue `founding_failed` with the subject `founding:paused` is open, and new subscriptions wait. Find the cause first (the effect gate, usually), because a started, partial or unknown founding cannot be executed again through this operation. Recovering one of the two with `operation-retry` also ends the pause.
- The control-plane database was restored: follow steps 5 to 7 of [Reconcile after a restore](../../docs/operations/control-plane-backup-restore.md#reconcile-after-a-restore-up-to-one-hour-old).

### Settle a stopped delivery

A `reconfigure` job of a `billing_source` workspace stops in `needs_intervention` when its delivery failed and nobody knows whether the workspace
got the change. It is retried by itself after 5, 15 and 60 minutes; then, or at once when its release was withdrawn, the issue `delivery_failed`
waits for you and no later change reaches the workspace. Run `operation-retry <operation-id> --operator <name> --reason ...`, with `--dry-run`
first. A user with `operations.manage` can ask for the same through the platform API. The shared worker then reads the workspace, writes nothing to
it, and records one outcome on `shared_job_recoveries` and in the audit event `shared_job.recovery_completed`:

- `verified`: the workspace runs the whole change. The release is recorded as applied, the job is closed, and a waiting change goes out.
- `not_applied`: the workspace does not run this change. The job is closed as `failed`; whatever the subscription still needs is delivered
  next. A suspended workspace gets it once it is active again.
- `still_needs_intervention`: the workspace runs something else, or only a part of the change. Nothing changes. Compare
  `observed_revision_id` and `observed_digest` of the audit event `shared_job.recovery_observed` with the releases of the workspace.
- `failed`, with the code in `error`: nothing changes. Fix the cause and ask again.

The command prints a code of this table when the request is refused at once; the same checks run again in the worker. Both APIs answer a
settlement refusal with 409 `shared_job_not_recoverable`, `shared_job_forbidden` with 403, and `tenant_operations_unavailable` with 409.

| Code | Meaning |
| --- | --- |
| `shared_job_not_recoverable` | The job is not in `needs_intervention`, or it is not a delivery of `billing_source`: a job of another source, an AI balance push and the repair of a restored workspace are refused. |
| `shared_effect_may_still_run` | The attempt is not surely over: it ended less than 115 seconds ago, the scheduler still resumes it, no record says that it ended, or another job of the workspace runs. Wait and ask again. |
| `runtime_writer_present` | An effect container still runs on the host, of any workspace. Wait for it, or find the orphan, and ask again. |
| `tenant_ended` | The workspace has ended; the recovery closes the job by itself. |
| `tenant_binding_mismatch` | The workspace's route is disabled, for maintenance for example. |
| `stale_target` | The release recorded as applied is no longer the one this job started from. |
| `shared_job_identity_corrupt` | The stored job does not match its digest or its release. Do not ask again. |
| `shared_lease_lost` | The job was taken up again while the workspace was read. Look at its new state. |
| `shared_job_forbidden` | The user who asked no longer holds the grant, or another user's request for this job is still pending. |
| `tenant_operations_unavailable` | The workspace is not a SaaS workspace with its operations on. |
| `request_invalid` | The host's effect gate is older than this control plane. Update the host. |

Two things to know before you ask:

- A release of the same content that failed five times in a row is authored again only once in 24 hours, so a fresh one after `not_applied` can
  wait that long.
- `verified` on the first delivery of a workspace does what a normal one does: Liwan hears `delivered`, and the invitation of the
  administrator of a founded workspace is queued.

### Clean up a failed provision

`operation-retry <operation-id> --clean-up --confirm <operation-id> --operator <name> --reason ...` records one request on
`shared_job_recoveries`, bound to the attempt the job has now. `--dry-run` makes the same checks and writes nothing. The shared worker does
the rest: it observes the workspace, and if the workspace is there and verified it completes the job and removes nothing. Otherwise it runs
`provision_cleanup_effect` ([what it removes and its refusal codes](../../tools/shared_saas_lifecycle/README.md#provision-cleanup-effect)),
observes that nothing is left, and records the outcome:

- `requeued`: the same job is queued again, runs under a new attempt and keeps its route. This is the outcome while the order is live and for
  a setup a vendor account asked for (if that account lost its grant meanwhile, the job waits in the queue until it has it again). A first trial
  whose order is less than 72 hours old is then delivered by itself. An older one gets its workspace, and its order stays a stalled activation.
  It is also the outcome while the customer has an unpaid first order, such as the replacement of a transfer finance rejected: the job waits in
  the queue and runs once that order is paid. If the customer will not pay it, cancel that order before the clean-up: the outcome is then
  `cleaned` and the route is retired.
- `cleaned`: the job will not run again, stays in `needs_intervention`, and the worker retires its route, so releases and scheduled backups stop
  listing a database that is gone. The address stays taken. Two kinds of job end here:
  - a job that came from a Liwan subscription. The closure of its founding execution, which an interrupted write had kept open, finishes in a
    later worker pass, and the route is retired after it. End that subscription in Liwan and open a new one with another address;
  - a job whose order was cancelled, refunded or reversed, with no open first order of that customer left. This is the usual end of a paid order:
    the recovery of paid orders cancels and refunds it once its setup is stuck. No later order of this customer record can be delivered: it
    fails with `provision_needs_intervention`, and a paid one is cancelled and refunded. To sell to this customer again, create a new customer
    record (New client in the console, or `POST /v1/commercial/customers`; the same administrator email is accepted) and place the order
    there. It gets its own workspace and its own address. The invitation and the delivery of the purchased entitlement were not tested for two
    customer records that share one administrator email.
- `verified` or `still_needs_intervention`: the workspace was there, so nothing was removed.
- `failed`, with the code in `error`: fix the cause and ask again. A stopped clean-up is finished by the next request.

These codes come from the control side, when the command is run or later from the worker. They are checked again at the effect's permit and while it runs:

| Code | Meaning |
| --- | --- |
| `shared_job_not_recoverable` | The job is not in `needs_intervention`. |
| `cleanup_operation_unsupported` | The job is not a `provision`. |
| `cleanup_attempt_missing` | The job never ran, so it left nothing. |
| `cleanup_attempt_changed` | The job has run again since the request. Look at the new failure first. |
| `cleanup_route_enabled` | The workspace's route is enabled. |
| `cleanup_onboarding_active` | The onboarding is active or being activated. |
| `tenant_retiring` | The workspace is being or has been deleted, or its setup was already cleaned and its route retired. |
| `shared_job_cleaned` | The clean-up of this attempt already ended `cleaned`. The outcome is final, for `operation-retry` with and without `--clean-up`. |
| `cleanup_founding_unproven` | A subscription founded the workspace and no execution of this attempt, still undelivered, proves it. A founding that never started belongs to `billing-source-founding --retry`. |
| `shared_job_recovery_pending` | Another kind of request for this job is pending. Wait for its outcome. |
| `effect_not_proven_absent:<state>` | The host reported the clean-up done and the observation after it was not `absent`. |

Between `requeued` and the new copy of the template the workspace is listed for releases and scheduled backups and has no database. A release or a
scheduled capture in that window fails for that database. Wait until the setup has finished before a release. If it failed again, clean it again.
For a job that waits for a payment, that window lasts until the customer pays.

After `requeued`, a job whose order was cancelled or is never paid stays `queued`, and its workspace stays listed without a database: that tenant's
scheduled capture fails, and so do the releases of that host (`backup_failed`), until the job is settled. `operation-retry`, with and without
`--clean-up`, refuses it because it is not in `needs_intervention`. What settles it is the next paid first order on the SAME customer record: the
waiting job then runs and builds the workspace. An unpaid order that is still open must be paid, or cancelled before another is placed. A new
customer record does not help here: it gets a workspace of its own and leaves the old job queued.

A first order opened after the outcome `cleaned` and before the route was retired keeps the route listed for as long as it is open. Cancel that
order while it is unpaid and use a new customer record. The worker then retires the route by itself.

`SELECT state,error,completed_at FROM shared_job_recoveries WHERE job_id='<operation-id>'` shows the outcome. Do not remove the files, the
database or the runtime gate by hand to make a retry pass. The one exception, a leftover filestore directory, is among the limits of the effect.

`workspaces.support.enter` requires an explicit grant in each authority: this command grants the control-plane capability only.
In the Liwan workspace, assign `platform_center.workspaces.support.enter` through a custom role, together with its required
`platform_center.workspaces.read`; its named capability group is
`liwan_platform_center.group_cap_platform_center_workspaces_support_enter`. No manager, platform administrator, system administrator,
legacy support group or root account receives support entry automatically. The Liwan grant must be assigned in the working company;
branch inheritance does not supply it. Schema migration 112 expands the allowed capability names without creating any grant.

A capability grant alone opens no customer session. Support-ticket issuance and visit authorization must still verify both current
grants, customer approval and the exact target workspace; they must require a visit reason and resolve the staff name from the trusted
staff record. The operator's grant reason records why the capability was granted; it is not a visit reason.

None of these commands starts, confirms or runs a tenant deletion or a restore.

### Before the database is switched

**The command that switches the database does not exist yet** ([Restore one workspace on a shared host](../OPERATIONS.md#restore-one-workspace-on-a-shared-host-deployrestore)). Stop after step 3 and never swap the databases by hand.

An effect (a password being set, a status push, a usage observation, the preflight of a withdrawn deletion, an on-demand backup) can go on in a workspace after its row or lock in the control database is gone. `workspace-maintenance --on` therefore waits 315 seconds from the start of the maintenance: the longest of them, the password (200 seconds and 75 to stop it), and 40 for the query before it starts.

The wait covers every effect whose gate is alive. It does not cover an effect whose gate was itself killed, a container that outlived a failed `docker kill`, or the steps a deletion's preflight runs with `docker compose exec` inside the database and Odoo containers. Two more things work in a workspace without a gate, so the wait does not cover them either: the scheduled backup (`liwan-tenant-backup.service`), which also captures a workspace that is closed for maintenance, and the helper containers of a `deploy.restore` run. The control plane has no Docker access and cannot see them, so check on the host after `--on` has reported success and before you touch the database:

1. No effect unit and no backup is running; this must print nothing:

   ```bash
   systemctl list-units --no-legend --no-pager --plain --state=active,activating,deactivating,reloading,maintenance 'liwan-effect@*.service' 'liwan-effect-network@*.service' 'liwan-tenant-backup-now@*.service' 'liwan-tenant-backup.service'
   ```

   The backup timer starts the next run at minute 15 or 45, so an empty answer holds only for the moment.
2. No effect container and no helper container of `deploy.restore` runs in the shared project; this must print nothing:

   ```bash
   docker ps --filter label=com.docker.compose.project=<shared project> --format '{{.Names}}' | grep -E -e '-effect-|-restore-[0-9a-f]{16}-'
   ```

   Both lists are of the whole host: a name there may belong to another workspace. Wait until it is gone rather than guess whose it is.
3. End the sessions that are still open on the workspace's database, as the PostgreSQL administrator. This also ends the database work a `docker compose exec` step left behind:

   ```sql
   SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='<workspace database>' AND pid<>pg_backend_pid();
   ```

## Private support visits

The [vendor broker](../../vendor/web-layer/SUPPORT_BROKER.md) is off by default.
Configure the control API with the matching `SUPPORT_ENTRY_SIGNING_KEY_ID` and
`SUPPORT_ENTRY_SIGNING_KEY` as specified by the [entry contract](../../packages/commercial-contracts/src/support-entry.ts).
Use a separate pair per environment. Only the control API needs the private seed. Provision the corresponding public keys
in the [customer Odoo service](../../odoo-addons/liwan_platform/README.md). Never paste the seed into a public-key map.
Install the protected account and the trusted customer database-to-workspace mapping before enabling issuance.

The staff launch page lives at
`/platform-center/workspaces/support/<workspace UUID>` in the vendor build. Require both the direct staff assignment
and its matching platform grant. A fresh request obtains the trusted employee name and original assignment fingerprint.
The control API checks the active binding and both original grant identifiers for each request. The ticket is redeemable
once within 60 seconds. The visit ends within 30 minutes. Keep the source browser origin configured identically as
`LIWAN_SUPPORT_BROKER_BROWSER_ORIGIN` on the vendor server and `LIWAN_SUPPORT_BROWSER_ORIGIN` on the customer web server.
The browser handoff requires HTTPS, same-site navigation and a fresh target session. Use the registered primary host.
The handoff refuses a cross-site custom domain, a demonstration, a restore host or a browser already signed into the target.

Verify refusal after revoking either original grant and after switching customer support off and on. A failed live check
ends the visit. To suspend the feature, first disable issuance and drain the broker, which discards its in-memory references.
Do not reuse an old broker instance or session store across a replacement. Follow the replacement steps below, including
revocation before the swap and explicit rematching. Verify denial with an old cookie before reopening admission.

## Replacing the Liwan instance

A grant belongs to one trusted service issuer, one permanent account UUID and one capability. The signed user number must also match. A reused number cannot establish identity. Only the vendor instance issues account subjects. The authenticated capabilities response identifies the current account. An authorized administrator can check the subject on the corresponding user record. Obtain the service issuer from the trusted deployment configuration.

1. Before replacing or restoring the Liwan database, close platform admissions and stop new staff grant changes. Drain affected platform workers and confirm that no capture is running. Keep the old instance fenced throughout the change. If a prior effect is uncertain, reconcile it against the original request and its receipt before proceeding.
2. Preview `actor-revoke-all --confirm revoke-all-platform-grants --operator <name> --reason "<change reference>" --dry-run`. During the freeze, run the same command without `--dry-run`. Confirm the revocation count and the `platform_actor.all_revoked` audit receipt. Each affected grant retains its own history. Every confirmed invocation records a receipt, including a zero count. If the result is uncertain, inspect audit history and active grants before trying again. A later invocation would also revoke any intervening new grants.
3. Keep admissions closed on a failed transaction, an unexpected active grant or a missing receipt. The initial identity migration also revokes unresolved numeric grants. Preserve their historical records without assigning them to the new account. Keep earlier captures and operation requests tied to their original authority.
4. Verify the replacement instance, invalidate previous sessions and check the trusted signing configuration. Match each authorized employee to their current account, permanent UUID and intended capabilities. Reissue individual grants using the new command arguments. A rollback also requires a fresh match. Never restore an old list by user number.
5. Verify refusal of an old signed identity and a queued action from an ended grant, then verify the new approved account. Admissions and workers may resume after these checks. Reconcile outstanding operations before submitting any new request. A new grant cannot resume a request made under its predecessor.

## Evidence boundary

`/healthz` and local DB/API/worker process supervision prove only that local management components run. This setup has an empty inventory and does not establish user authentication, grants/BFF wiring, customer service, separate customer DB/filestore, TLS/domain, backups, restore, isolation, business record/attachment path, RPO/RTO, or production deployment. A Compose or native runtime failure is not permission to weaken bind-address/TLS or inventory guards.

## Control plane database backup

The control plane database (`liwan_control` in this harness) holds every customer, subscription, order, invoice, payment attempt, credit note, audit event and the outbox. It is backed up by the same encrypted pipeline as the tenants (`python3 -B -m deploy.backup`, source name `control-plane`): `python3 -B -m deploy.backup.schedule control hourly|daily|check` runs one capture, the retention prune or the freshness check, and raises `backup_failed` / `backup_stale` with the label `control-plane`. `deploy/control-plane/restore_control_plane.py restore` restores the newest backup into a new database and verifies it. Configuration is the `LIWAN_CONTROL_BACKUP_*` block of `env.example`. Nothing here schedules the script: the cron or timer entry, the bucket and the keys are the operator's (tenant backups are scheduled by `liwan-tenant-backup.timer`, see `deploy/OPERATIONS.md`, "Scheduled tenant backups"). Its prune step needs the separate prune key `LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY` and `LIWAN_BACKUP_S3_PRUNE_SECRET_KEY`; the capture and `check` steps never read it. The schedule, retention, restore steps and the reconciliation after a restore are in [docs/operations/control-plane-backup-restore.md](../../docs/operations/control-plane-backup-restore.md). A local harness restore is a drill only; it proves the mechanism, not production recovery.

Before restoring to a fresh cluster, provision `liwan_control_owner`, `liwan_control_app` and `liwan_control_health` with `ensure-roles.sh` (omit `--database`). Run `restore` with the bootstrap administrator as `--pg-user` and a target database name that does not exist. The restore creates the database for `liwan_control_owner` and restores objects as that role. `--owner-role`, if supplied, must name `liwan_control_owner`.

Before creation the script refuses missing or unsafe control roles and requires a bootstrap superuser connection. It creates the target from `template0` with connections disabled. It removes PUBLIC database access and withholds the owner, app and health roles' `CONNECT` before allowing superuser connections. It replays archived object ACLs in the same transaction as the data, without re-running the runtime grants migration. Only after every restore check passes does it grant `CONNECT` to the owner, and to the app and health roles only from migration 87. Older copies open for the owner alone to run forward migrations.

`control-plane-restore.json` records UTC `finished_at`, `control_role_connect_granted`, and `control_role_connect_grantees`. `service_health_states_acl` rejects PUBLIC `EXECUTE`, requires the function from migration 77, and requires app `EXECUTE` from migration 87. `canonical_grants` rejects excess grants at every version and checks the ACL policy of the captured schema. The owner must own the database and its public schema, relations and routines, and retain PostgreSQL's default owner privileges. The app and health roles must not own objects. PUBLIC `USAGE` on schema `public` is allowed but not required; PUBLIC `CREATE` is forbidden. For older captures, run forward migrations and verify before starting the current services.

A failed parity check records `restore_verified: false` and `control_role_connect_granted: false`, exits 3, and leaves the database isolated. Resolve drift as the bootstrap superuser and run `verify --isolated` before granting `CONNECT`. See the [disaster runbook](../../docs/operations/control-plane-backup-restore.md#restore-to-a-new-instance) for the repair sequence. To check the record against the recovery and freshness budgets, run `python3 -B -m deploy.backup status --record <scratch-root>/control-plane-restore.json` from the repository root.

## Owner alerts (email and Telegram)

The shared worker's `vendor-alerts` job tells the owner about commercial events so the vendor console's attention list need not be opened to find out. It reads durable facts (billing notices, audit events, credit notes, trial outcomes, the attention list), queues one `vendor.alert` outbox row per fact and delivers each row to every configured channel. The row's dedupe key names the fact, so a restart or a re-run never repeats an alert.

| Variable | Meaning |
| --- | --- |
| `LIWAN_VENDOR_ALERT_EMAIL_TO` | The one owner address. Email also needs the `LIWAN_MAIL_*` adapter. |
| `LIWAN_ALERT_TELEGRAM_BOT_TOKEN`, `LIWAN_ALERT_TELEGRAM_CHAT_ID` | The same names `deploy/alerts.py` reads: one bot serves infrastructure and commercial alerts. Set both or neither; one alone is logged as an unavailable channel. |
| `LIWAN_TENANT_DELETION_ENABLED` | Kill switch of the final workspace deletion (shared worker). Default off; only the exact value `true` turns it on. Off: the runner records the plan and "would do" lines (dry-run effects) once an hour and deletes nothing. |
| `LIWAN_TENANT_STORAGE_ENABLED` | Per-tenant object storage on OCI (shared worker and control API). Default off; only the exact value `true` turns it on. On: the worker gives each enabled SaaS tenant with an active onboarding its own bucket, IAM user and key (`tenant_storage_effect`, one run at a time in a loop beside the job loop), and the console route `/v1/shared/tenants/<id>/storage` accepts `ensure` and `rotate`. Needs the `tenant-storage` compose service and the OCI settings of `tools/shared_saas_lifecycle/README.md`; off, tenants keep local storage and the route answers 503. |
| `LIWAN_VENDOR_ALERT_EMAIL`, `LIWAN_VENDOR_ALERT_TELEGRAM` | `off`, `0`, `false` or `no` turns that channel off. Unset means on when configured. |
| `ADMIN_ORIGIN` | Existing; the messages link to `<origin>/customers/<id>` or `<origin>/overview`. Without it there is no link. |

Behavior to know when operating it:

- A channel that fails is retried with the outbox backoff (1, 2, 4 ... 60 minutes) up to 12 attempts and then the row is `failed` with the reason. The other channel is never held back, and a channel that already took a message is not sent it again.
- A `failed` alert is given up, not lost: it is listed in the console's attention list as `alert_failed` (the event kind and the channel error), and the worker reopens it with a fresh 12-attempt budget once a day has passed since the give-up, so fixing the channel is enough for it to be delivered — the channels that already took the message are not sent it again, and the item leaves the list when the row is delivered.
- With no channel configured, the rows are completed with `skipped: no_channel_configured` and a log line; configuring a channel later does not replay them.
- A burst collapses: more than 5 alerts of one kind within an hour become one summary line (at most one per kind per hour); the held facts are never announced individually. Kinds that need the owner (a bank transfer to confirm, a failed or stuck refund, a stuck workspace) are never collapsed.
- Only facts from the last 72 hours are announced, so a fresh install or a long worker outage does not flood the owner.
- A workspace left closed by `workspace-maintenance --on` is announced after one hour and once more for each further 24 hours it stays closed, whatever its age, with who closed it, why, and how many paid orders wait for it. The alerts stop with `--off`.
- Messages are plain text (no Telegram parse mode, plain email), customer-supplied text has control characters removed and is length-capped, and the bot token is never logged: errors are recorded as short codes such as `telegram_http_401`.

## Billing archive before the D4 drop

The old billing engine's tables are dropped by the D4 migrations. Before that, the records are exported to a folder that can be read without Liwan code. The tool is `apps/control-plane/src/billing-archive`. It only reads the database. It uploads nothing and sends nothing anywhere.

### Order, and why the role must be short-lived

The read-only role in step 1 must not exist while a control backup is taken or restored. The release's backup and restore verification (`deploy/release/release.py` needs `restore_verified: true`) runs `restore_control_plane.py`, whose `canonical_grants` check counts any column, schema or sequence grant to a role outside owner, app and health as unexpected (see [control-plane-backup-restore.md](../../docs/operations/control-plane-backup-restore.md)). A backup captured while the role existed also carries `GRANT ... TO liwan_billing_archive`, and `pg_restore --single-transaction` without `--no-acl` aborts when that role is missing on the restore side. So the role lives only for the export and its verification:

1. Stop the backup timers: `sudo systemctl stop liwan-control-backup.timer liwan-control-backup-daily.timer`. Keep this window short, because `liwan-control-backup-check.timer` raises `backup_stale` when no fresh backup exists.
2. Stop `control-api`, `control-worker` and `liwan-shared-worker` (step 3).
3. Create the role (step 1), write the password file (step 2), `export` (step 3), `verify` and `verify --against` (step 4), and `test-data-report` (step 7: it reads the database, so it runs here, before the role is dropped).
4. Right away, run `DROP OWNED BY` and `DROP ROLE`, delete the password file and `unset BILLING_ARCHIVE_DATABASE_URL` (step 5).
5. Restart the timers and take a fresh backup (`sudo systemctl start liwan-control-backup@hourly.service`). Do not start a release before it exists.

A backup captured while the role existed must not be the restore source of the D4 release rehearsal. Use the fresh one from step 5.

Alternative, an owner choice: export from a restored scratch copy of the control database instead of the live one. The timers then keep running and the role never touches the live database, but the copy must be restored from a backup taken after the services stopped, or rows written since are missing from the archive.

### 0. How the command runs on the control host

The production image has no npm and a read-only root filesystem, so the tool runs through the `control-admin` service (profile `admin`), like the reseal command in [control-plane-deployment.md](../../docs/operations/control-plane-deployment.md). The database is reachable only on the internal `control_data` network, so the tool must run inside the compose project. The archive folder is a host directory mounted into the container. `LIWAN_CONTROL_UID` and `LIWAN_CONTROL_GID` are values in the compose env file, not shell variables: read them from that file first. Define this once in the shell on the control host (bash), from the deployed checkout:

```sh
LIWAN_CONTROL_UID=<uid from the compose env file>
LIWAN_CONTROL_GID=<gid from the compose env file>
ARCHIVE_HOST_DIR=<absolute host directory>   # storage inside the Kingdom
sudo install -d -m 0700 -o "$LIWAN_CONTROL_UID" -g "$LIWAN_CONTROL_GID" "$ARCHIVE_HOST_DIR"
archive() {
  docker compose -f deploy/control-plane/compose.production.yml -f deploy/control-plane/compose.host-link.yml \
    --env-file <compose env> --profile admin run --rm -T \
    -v "$ARCHIVE_HOST_DIR":/archive -e BILLING_ARCHIVE_DATABASE_URL \
    --entrypoint node control-admin --import tsx src/billing-archive/main.ts "$@"
}
```

- Inside the container the archive lives under `/archive`. `--out` must be an absolute path, so use `/archive/<name>`; the folder must not exist yet.
- The destination is on storage inside the Kingdom and owner-only (mode `0700`, owned by the control account). Copying it elsewhere is the operator's job, and the copy must also stay inside the Kingdom.
- `-e BILLING_ARCHIVE_DATABASE_URL` without a value passes the variable from the shell, so the connection string is never on a command line.
- `verify <dir>` without `--against` needs no database. It runs the same way.

### 1. Make a read-only role

`liwan_control_owner` has no `CREATEROLE`, so run this as the bootstrap superuser `liwan_control`, inside `control-db`. Pick a password of letters and digits only (it goes into a URL) and read it without echo, in the same shell as step 2:

```sh
read -rs ARCHIVE_PW   # type it, nothing is shown
docker compose ... exec -T control-db psql -U liwan_control -d liwan_control -v ON_ERROR_STOP=1 <<SQL
CREATE ROLE liwan_billing_archive LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD '${ARCHIVE_PW}';
GRANT CONNECT ON DATABASE liwan_control TO liwan_billing_archive;
GRANT USAGE ON SCHEMA public TO liwan_billing_archive;
SQL
(umask 077; archive grants --role liwan_billing_archive > ~/.billing-archive-grants.sql)   # the archive folder is owned by the control uid, so the file lives in the operator's home
less ~/.billing-archive-grants.sql      # read it first
docker compose ... exec -T control-db psql -U liwan_control -d liwan_control -v ON_ERROR_STOP=1 < ~/.billing-archive-grants.sql
rm ~/.billing-archive-grants.sql
```

`grants --role` prints the exact `GRANT` lines for the archived columns and the sequence, from the tool's own registry. Do not write them by hand and do not build them from `schema.json`: derived values (`seller_resolved`, `seller_source`, `file`) are not database columns, and the extra grants the export needs (`payment_receipts(content)`, `control_plane_state(restored_at)`) are inside that output. The role gets `SELECT` on listed columns only: no credential column such as `payment_methods.provider_token`, and no `INSERT`, `UPDATE`, `DELETE`, `CREATE` or `TRUNCATE`. It can still read the raw JSON columns of the outbox payload, the audit metadata, the billing-source write-backs and the billing-source subscription snapshots, whose portal links carry customers' tokens (the tool strips them from the archive), so treat the role as sensitive and drop it right after verification (step 5).

### 2. Keep the connection string out of the shell history

Write it to a file only the operator can read, from a here-doc, never as an argument:

```sh
umask 077
cat > ~/.billing-archive.env <<ENV
BILLING_ARCHIVE_DATABASE_URL=postgresql://liwan_billing_archive:${ARCHIVE_PW}@control-db:5432/liwan_control
ENV
unset ARCHIVE_PW
set -a; . ~/.billing-archive.env; set +a
```

The file is deleted in step 5.

### 3. Export

Stop `control-api`, `control-worker` and `liwan-shared-worker` (the shared-mode scheduler, a host systemd unit) before the export. The export reads in one read-only transaction that holds a single snapshot for its whole run. The stop is what makes the recorded `--against` result final: none of the three may start again before the D4 drop migrations run (step 8), or a row written after it is in no archive.

```sh
archive export --out /archive/<name> --label <text>
```

`<text>` is a free label for the run, for example `before-d4-production`. The command prints the `sha256` of `manifest.json`; record it.

### 4. Verify

```sh
archive verify /archive/<name>
archive verify /archive/<name> --against
```

- `verify <dir>` works from the files alone: checksums, row counts, totals, links between records and receipt hashes. It needs no role.
- `verify <dir> --against` also reads the live database in a new snapshot and lists every difference by table and id. For the comparison it writes a scratch export, by default a hidden sibling of the archive (owner-only, removed afterwards). `--scratch <dir>` names another absolute path inside the mount.

Exit codes: `0` ok, `1` verification failed, `2` usage or error.

A killed `verify --against` can leave `.billing-archive-against-*` in the archive directory: remove it.

### 5. Drop the role

As soon as step 4 passes, remove the role and the password file, before anything else. `DROP OWNED` comes first: the role still holds its column grants, and `DROP ROLE` refuses while it does.

```sh
docker compose ... exec -T control-db psql -U liwan_control -d liwan_control -v ON_ERROR_STOP=1 <<'SQL'
DROP OWNED BY liwan_billing_archive;
DROP ROLE liwan_billing_archive;
SQL
rm ~/.billing-archive.env
unset BILLING_ARCHIVE_DATABASE_URL
```

Then restart the backup timers and take the fresh backup (see "Order"). `control-api`, `control-worker` and `liwan-shared-worker` stay stopped.

### 6. What to check and record

Read the output, then record these in the release notes of the change:

- The row counts per table and the excluded rows (draft invoices, receipts whose file was deleted) with their reasons. Take them from `tables` and `exclusions` in `manifest.json`, not from the printed output.
- `data_checksum` from `manifest.json`.
- The `sha256` of `manifest.json` itself, as printed by `export` (check it with `sudo sha256sum "$ARCHIVE_HOST_DIR"/<name>/manifest.json`; the folder is owner-only for the control uid).
- The full output of `verify <dir> --against`, with the date. It must have been produced after `control-api`, `control-worker` and `liwan-shared-worker` were stopped.
- The `anomalies` list and the separate `null_references` counts.

The two lists mean different things:

- `anomalies` are real problems (`unresolved_reference` and the other kinds). An empty list is the expected, normal result. Any anomaly needs a written reason, or a fix and a new export, before the drop.
- `null_references` are counts of empty reference columns. They are information, not problems. Record them; they do not stop the drop.

### 7. Test data only

A database may hold test data only. This is a judgement a person makes. The report helps. It reads the database, so run it inside the role window (see "Order", before step 5); no role is needed afterwards, but record its output:

```sh
archive test-data-report [--go-live YYYY-MM-DD]
```

It prints counts, signal names and at most 5 example ids. It never prints customer data and never decides. Read it, decide, and record the output and the decision. Signals that point to real money (live Moyasar successes, live saved cards) need a human answer before the database is treated as test data. A succeeded bank transfer is marked unknown: the tool cannot tell a test transfer from a real one.

### 8. The rule

The D4 drop migrations do not run on a live control database when any of these holds:

- `verify <dir>` or `verify <dir> --against` exited non-zero, or the `--against` run was made while `control-api`, `control-worker` or `liwan-shared-worker` was running.
- Any of those three started again after the recorded `--against` run.
- Any anomaly has no written reason.
- `data_checksum`, the manifest `sha256` and the `--against` output are not yet recorded.

A database with test data only may be dropped after the test-data report and the decision are recorded.

### 9. After the drop

Prove the kept archive is the recorded one. This needs no database and no role (the role no longer exists):

```sh
archive verify /archive/<name> --expect <data_checksum from the release notes> --expect-manifest <manifest sha256 from the release notes>
```
