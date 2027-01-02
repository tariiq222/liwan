# Control plane database: backup and restore

The [approved topology](environment-bringup.md#liwan-topology) puts primary CP recovery on the Jeddah ARM company host;
staging's test CP is independent, and the production x86 customer host has no primary CP in the target. Backups from all
three roles go encrypted to existing Riyadh storage with scoped keys. This is an approved recovery requirement, not proof
that a bucket, scheduler or restore exists. The database artifact below is only one part: required files, configuration,
registry/runtime state and recovery keys need their own protected, tested artifacts. Do not copy company/CP credentials
to the production executor or use the co-located rebuild commands as a split-host recovery recipe. The complete public
demo planned beside the website at OVH has disposable DB/files excluded from permanent backups. Company/commercial/
customer/primary-CP data and permanent backups remain Saudi-only. Conversion creates a clean new paid Saudi workspace;
no demo content is restored or migrated into it. See the [Saudi CRM rules](environment-bringup.md#demo-sales-delivery) for registration and explicit quote requests.
Never replay historical visitor data during recovery.

The control plane's own PostgreSQL database holds every customer, subscription, order, invoice, payment attempt, invoice adjustment (credit and debit notes), audit event, the commercial outbox, the tenant registry bindings and the vendor accounts. Tenant backups (`python3 -B -m deploy.backup`, described in `deploy/OPERATIONS.md`) cover only each tenant's Odoo database and filestore. This runbook covers the other database.

Status: a scratch PostgreSQL 16 drill used the filesystem store and a database migrated to version 87. It verified database ownership and checked the runtime and health grants. Granting PUBLIC execute on the health function made `verify` fail. This is not evidence of a scheduled backup, a bucket restore, or a production recovery time.

## What is backed up

| Item | Value |
| --- | --- |
| Source | The control plane database (`liwan_control` in the local harness; the production name is the operator's). |
| Source name in the bucket | `control-plane`. Keys are `control-plane/<hourly or daily>/<UTC stamp>/`. A tenant of that name is refused. |
| Capture | `pg_dump -Fc --serializable-deferrable`, run by `python3 -B -m deploy.backup capture --control-plane`. One transaction-consistent snapshot of this one database, so no quiescence step is needed. The manifest records `SNAPSHOT`. Only a successful restore provides recovery evidence. |
| Artifact | `database.dump` alone, in the same reproducible archive as a tenant artifact, encrypted with AES-256-CBC and PBKDF2 through `openssl`. Three objects per capture (ciphertext, `checksums.sha256`, keyed manifest), the manifest last. |
| Not in the artifact | Secrets held outside the database: `CONTROL_SERVICE_KEY`, `CUSTOMER_COMMERCIAL_SERVICE_KEY`, the `ADMIN_SECRET_KEYS` ring (every key a stored value names), the payment provider keys, the tenant registry file and the shared runtime config. Keep them in the operator's secret store; a restored database is useless to a control plane that cannot read its keys. |

## Schedule, RPO and retention

Install the units from `deploy/control-plane/` on the host that can reach the control plane database. They run `/usr/bin/python3 -B -m deploy.backup.schedule control` with the environment of `/etc/liwan/control-backup.env` (mode 0600, copied from `control-backup.env.example`, whose variables are described in `deploy/control-plane/env.example`):

| Unit | Runs | When |
| --- | --- | --- |
| `liwan-control-backup@.service` with `liwan-control-backup.timer` | `python3 -B -m deploy.backup.schedule control hourly` (kept 7 days) | every 30 minutes |
| `liwan-control-backup@.service` with `liwan-control-backup-daily.timer` | `python3 -B -m deploy.backup.schedule control daily` (kept 30 days) | once a day at 02:15 UTC |
| `liwan-control-backup-check.service` with `liwan-control-backup-check.timer` | `python3 -B -m deploy.backup.schedule control check` | every 10 minutes |

```sh
install -m 0644 deploy/control-plane/liwan-control-backup@.service deploy/control-plane/liwan-control-backup.timer deploy/control-plane/liwan-control-backup-daily.timer /etc/systemd/system/
install -m 0600 deploy/control-plane/control-backup.env.example /etc/liwan/control-backup.env   # then fill it in
systemctl daemon-reload
systemctl enable --now liwan-control-backup.timer liwan-control-backup-daily.timer
```

A release holds the control database against this backup: from its backup phase to the point of no return it holds the control-plane backup lock (and every tenant's). A capture that meets the hold exits 75, writes nothing, and the scheduler defers it without treating the hold as a capture failure. The hold works only when the backup and the release use the same lock directory, `/run/liwan-backup-locks` by default (no `LIWAN_BACKUP_LOCK_DIR`). `liwan-control-backup@.service` creates it with `RuntimeDirectory=liwan-backup-locks` (mode 0700, `RuntimeDirectoryPreserve=yes`, so it survives between runs and stays visible to the release, which runs as root on the release host). `ProtectSystem=strict` leaves `/run` read-only, and `PrivateTmp` hides only `/tmp`, so the directory has to come from the unit. A scheduler on another host, or one that runs as another user or with another `LIWAN_BACKUP_LOCK_DIR`, is not covered by the hold.

Daily state is kept per UTC date under `LIWAN_CONTROL_BACKUP_STATE_DIR` (the work root plus `.state` by default). Keep it inside the service's StateDirectory and outside the temporary capture directory. A hold leaves the daily due. A confirmed transient failure permits one later retry on the same day. An interrupted or refused operation needs inspection. The next day's snapshot cannot fill yesterday's gap. A complete daily already visible in the store prevents a duplicate. The [shared scheduler runbook](../../deploy/OPERATIONS.md#scheduled-tenant-backups) covers the report directory, freshness and permissions.

The check unit is for another existing, separately scoped host; it does not authorize a new resource: it needs only the bucket variables and the alert channels in the same env file, reads the bucket and writes nothing.

```sh
install -m 0644 deploy/control-plane/liwan-control-backup-check.service deploy/control-plane/liwan-control-backup-check.timer /etc/systemd/system/
install -m 0600 deploy/control-plane/control-backup.env.example /etc/liwan/control-backup.env   # then fill in only the bucket and alert variables
systemctl daemon-reload
systemctl enable --now liwan-control-backup-check.timer
```

`deploy/control-plane/test_control_backup_units.py` pins the schedules, the Python entry point and the env file name to this section.

The scheduler captures, then prunes with the pipeline's retention rule (hourly 7 days, daily 30 days, the newest of each kind always kept), and on any failure runs `deploy/alerts.py backup_failed --database control-plane --reason ...` (email and Telegram). `check` runs `python3 -B -m deploy.backup age --control-plane` and runs `backup_stale --database control-plane` when the newest complete backup is older than 3600 seconds.

RPO. The owner's target is one hour. A dump loses everything written after the newest capture started, so the worst case is the cadence plus the capture duration. At an hourly cadence that is more than one hour, and the age (measured from the capture start) crosses 3600 seconds every hour while the next capture is still running, so `backup_stale` would fire. The 30 minute cadence of the hourly timer keeps the worst case near 30 minutes plus the dump time. Bring-up checks it: `control-backup-cadence` reads the loaded timer, drop-ins included, and fails when more than 30 minutes can pass between two starts. The daily timer is not judged.

Is a dump enough? For a one hour RPO, yes, provided the cadence is 30 minutes or less, captures complete, and the alerts are delivered. It gives no point-in-time recovery: the data between the newest dump and the loss is gone. Continuous WAL archiving would be needed for an RPO of seconds or to stop at an exact moment before a bad change. It is not built. It would take `wal_level=replica`, `archive_mode=on` and an `archive_command` that encrypts and uploads each WAL segment to the Riyadh bucket (pgBackRest or WAL-G with an S3-compatible endpoint and client-side encryption, or a small script reusing `openssl` and `deploy/s3_client.py`), periodic base backups with their own retention, a monitored archive lag, a point-in-time restore procedure (`recovery_target_time`) and a drill for it. The bucket, region, encryption and alert rules would stay the same.

Storage rules require the existing Riyadh storage, nothing leaves Saudi Arabia, encrypted before upload. The S3-compatible settings below describe the pipeline interface; they do not identify or verify a current provider or bucket. The keyring (`LIWAN_BACKUP_KEYRING_DIR`, mode 0700, one key file per id, each mode 0600 or 0400) holds the keys, and `LIWAN_BACKUP_KEY_ID` names the one new backups use. Every manifest names the key that sealed it: lose that key file and the backups under it, tenant or control plane, are unreadable. Keep the encrypted recovery bundle and its independently held passphrase according to [the recovery-key storage rule](recovery-keys.md#storage-rule); no key availability is established by this requirement.

Access. `pg_dump` runs as a role that can read every table (`pg_read_all_data` is enough), with the password in a `PGPASSFILE` of mode 0600. The dump contains customer contact data, vendor account and passkey records and audit history; treat the staging directory (`LIWAN_CONTROL_BACKUP_WORK_ROOT`, removed after each run) accordingly.

## While the control plane is lost

Rule R5 and the 2026-12-29 topology: existing customers continue ordinary work at the last authorized local state during CP loss, subject to existing restrictions and time limits. New administrative mutations fail closed when authorization is unavailable; privileged support needs validation on every request and is refused immediately if authorization is unavailable or revoked. No cached support grant is an outage fallback. The product runs without the control plane. Nothing in `odoo-addons` or `apps/web/app` imports it, and the customer workspaces keep their data, sessions and API. The local fixture `deploy/control-plane-outage/` shows authenticated customer sessions and writes with no contact to the management services; it is not a real outage test.

What stops until the control plane is back:

- The subscription pages and plan or branch changes in the customer UI (they go through the commercial BFF).
- Payments being recorded: the Moyasar webhook and return endpoints, the reconcile poll, invoices, credit notes and the outbox. A customer can still pay at Moyasar; the money is recorded only when the control plane is back (see the reconcile section).
- The commercial scheduler and the shared worker: renewals, dunning, suspension and reactivation pushes, trial endings, tenant provisioning, tenant backup and restore jobs.
- Vendor admin (`apps/vendor-admin`) and CP-backed actions in the unified staff interface. Keep its protected fallback until the separate retirement gate has passed.

What each tenant holds meanwhile: the last status and entitlement the control plane pushed. A tenant suspended for non-payment stays read-only; a vendor suspension stays a full lockout; an active tenant stays active. One limit is time: Odoo itself compares `commercial_valid_until` with today (`liwan_platform/models/entitlement_service.py`, `_liwan_effective_state`), so a tenant whose paid-through date passes while no renewal can be pushed becomes `expired`. An outage that outlasts the earliest such date locks those tenants even though they paid.

## Restore to a new instance

To preserve the selected data boundary across an interruption, save the output of
`python3 -B -m deploy.backup pin --control-plane --kind hourly` in a private file. Pass its JSON to
`restore` as `--artifact-ref`. Use `--source-db` or `LIWAN_CONTROL_BACKUP_DB_NAME` for any source database other
than `liwan_control`. A capture time shared by two kinds requires an explicit kind. Changes to the approved identity
or authenticated manifest stop the restore before database mutation. For whole-host recovery follow
[the rebuild checkpoints](../../deploy/release/README.md#rebuild-from-pinned-approvals).


Prerequisites: a PostgreSQL 16 server and matching `psql` and `pg_restore`, the repository checkout, the bucket variables and the keyring from the operator's secret store, and a private location for the new scratch directory. Do not start the API, the worker or the shared worker yet.

Use the bootstrap administrator as `--pg-user` (`liwan_control` on the shipped Compose definitions). Before restoring, use `ensure-roles.sh` without `--database` to provision `liwan_control_owner`, `liwan_control_app`, and `liwan_control_health` in the target cluster. Set the two password-file variables to private files from the operator's secret store. Roles named by the archived object ACLs must already exist in the target cluster.

Run from the repository root. Set `PGHOST` to the new server and `EXPECTED_MIGRATION` to the highest migration of the control plane build you will run (the largest number in `apps/control-plane/src/migrations/`). Choose a target database name that does not exist. Compose creates an empty `liwan_control` when the volume of a new host is first made, and a plain restore never replaces an existing database; on that host use `--replace-empty` (below) and restore straight into `liwan_control`.

```sh
export LIWAN_CONTROL_OWNER_PASSWORD_FILE=/path/to/owner-password-file
export LIWAN_CONTROL_APP_PASSWORD_FILE=/path/to/app-password-file
export LIWAN_BACKUP_KEYRING_DIR=/path/to/keyring LIWAN_BACKUP_KEY_ID=k1   # plus the LIWAN_BACKUP_S3_* variables
export PGPASSFILE=/path/to/pgpass
: "${PGHOST:?Set PGHOST to the new server}"
: "${EXPECTED_MIGRATION:?Set EXPECTED_MIGRATION to the build's highest migration}"
deploy/control-plane/ensure-roles.sh -- psql -h "$PGHOST" -U liwan_control
PYTHONPATH=. python3 -B deploy/control-plane/restore_control_plane.py restore \
  --scratch-root /var/tmp/control-plane-restore-example --target-db liwan_control_recovered \
  --owner-role liwan_control_owner --pg-host "$PGHOST" --pg-user liwan_control \
  --expect-migration "$EXPECTED_MIGRATION"
```

To restore into the empty `liwan_control` of a rebuilt host, stop the control plane services first, then add `--replace-empty` and use `--target-db liwan_control`. Only with that flag, a target that exists is renamed to a temporary name (`liwan_control_replace_<12 hex>`), checked and, when empty, dropped with a plain `DROP DATABASE` before the normal restore. The rename fails while any other session is connected, and nothing can connect to the old name after it, so no session can write between the check and the drop. Empty means none of these exists in the target itself:

- a relation outside the system schemas: tables, views, sequences, materialized views, foreign tables, indexes and composite types;
- a user schema other than `public`;
- a function, or a user-defined type (the row and array types of relations are not counted twice);
- an extension other than `plpgsql`, or a large object;
- another session connected to it.

Roles and grants that `ensure-roles.sh` set up do not count. If the rename fails, any of these exists, or the check cannot be read, the restore exits 2 naming the database and what it found, and nothing is dropped; after a failed check or a failed drop the database is renamed back to its original name. The rename back also runs when the restore is interrupted (Ctrl-C or SIGTERM) before the drop. If it fails, the error gives the temporary name so the operator can find the database and rename it. A later run with `--replace-empty` that finds no target but a leftover `liwan_control_replace_<hex>` refuses and names it: inspect it, then rename it back to `liwan_control` or drop it yourself; the tool never creates a fresh target beside it. (A restore without the flag does not look for leftovers.) The dropped database is recreated like any restore target: owner `liwan_control_owner`, no PUBLIC access, and `CONNECT` for the owner, app and health roles after verification. `control-plane-restore.json` names it in `target_db` and records `replaced_empty_database`; a later step can gate on `restore_verified` together with `target_db` equal to `liwan_control`. Without the flag an existing target is refused as before.

Every restore removes the decrypted artifact (`<scratch-root>/fetched/`, which holds the plaintext dump) when it ends, whether it was verified, not verified or refused, and on SIGINT or SIGTERM. Only `control-plane-restore.json` stays in the scratch root. SIGKILL or a power loss cannot be caught and leaves `fetched/` behind: delete it by hand.

The restore requires the bootstrap superuser and refuses missing or unsafe control roles before creating a database. It creates the target from `template0` with `OWNER liwan_control_owner` and with connections disabled. It removes PUBLIC database access and the owner's `CONNECT` before allowing superuser connections. It restores objects as `liwan_control_owner` and replays archived object ACLs in the same transaction as the data, without re-running the runtime grants migration.

The target remains isolated until every check passes. The restore then grants `CONNECT` to the owner, and to the app and health roles only from migration 87. The record names the roles opened in `control_role_connect_grantees`. `pg_restore` skips database-level ACLs when it does not create the database. If the source uses a dedicated backup role with `pg_read_all_data`, re-grant that role `CONNECT` after isolation checks and before resuming backup captures. Never grant PUBLIC `CONNECT` or `TEMP`.

If the backup predates the build, omit `--expect-migration` for the restore. Run `npm -w apps/control-plane run migrate` with the owner's `CONTROL_MIGRATION_DATABASE_URL` pointing to the restored database. If the restored schema was older than migration 87, revoke the owner's database `CONNECT` after migrating, then use the isolated verification and reopening steps below. Otherwise verify with the same connection and target options and the required `--expect-migration`. Point the runtime `CONTROL_DATABASE_URL` at the restored database as `liwan_control_app`, not as the owner or bootstrap administrator.

The script refuses missing or tampered artifacts, artifacts with tenant objects, existing targets (unless `--replace-empty` proves one empty), and protected database names such as `odoo19`, `production`, `postgres` and `template1`. It writes `control-plane-restore.json` with UTC `started_at` and `finished_at`. It exits 0 verified, 3 not verified, 2 refused. The verification reads back:

- row counts of `tenants`, `customers`, `subscriptions`, `orders`, `invoices`, `invoice_lines`, `invoice_adjustments`, `payment_attempts`, `payment_events`, `commercial_outbox`, `audit_events`, `shared_registry_bindings`, `vendor_accounts`;
- the `invoice_number_seq` position, which must be ahead of the highest issued invoice number (`NSQ-<year>-<serial>`), together with the latest invoice number;
- the highest `schema_migrations` version;
- the `service_health_states_acl` check: `service_health_states(timestamptz)` must exist from migration 77 and must not allow PUBLIC `EXECUTE`;
- valid control roles and canonical ownership: `liwan_control_owner` owns the database, the `public` schema, and its tables, views, materialized views, foreign tables, sequences and routines; the app and health roles own no objects;
- the `canonical_grants` check: database access matches the restore phase. Excess public-object grants fail at every migration, and the owner retains PostgreSQL's default owner privileges on each public object. Before migration 87, PostgreSQL's legacy PUBLIC function defaults and the documented health-role function grant are allowed, except PUBLIC `EXECUTE` on the health function itself. From migration 87, app and health grants, including direct schema `USAGE`, and the owner's default ACLs must match the migrated policy. PUBLIC may have schema `USAGE` but not `CREATE`. The record lists missing and unexpected grants in `observed.privilege_parity`.

On verification failure, `restore` exits 3 and records `restore_verified: false` and `control_role_connect_granted: false`. It leaves the recovered database in place without owner, app, health or PUBLIC `CONNECT`. As the bootstrap superuser, resolve ownership issues and normalize privileges using [database setup](../../deploy/control-plane/control-database.sql) and [migration 87](../../apps/control-plane/src/migrations/schema_087.sql) as the policy references. Do not run database setup unchanged against the isolated copy: it grants runtime `CONNECT`.

Before opening access to a repaired target, run the read-only verification in isolated mode:

```sh
PYTHONPATH=. python3 -B deploy/control-plane/restore_control_plane.py verify \
  --target-db liwan_control_recovered --isolated --pg-host "$PGHOST" --pg-user liwan_control \
  --expect-migration "$EXPECTED_MIGRATION"
```

Isolated verification rejects database grants to outside roles, including a dedicated backup login. After it exits 0, grant database `CONNECT` to `liwan_control_owner` and, at migration 87 or later, to `liwan_control_app` and `liwan_control_health`. Run `verify` again without `--isolated` before using the recovered copy. Neither invocation changes privileges.

After `pg_restore` and before it reads anything back, `restore` stamps `control_plane_state.restored_at` with the restore time in the new database and records `restored_at_stamped` in `control-plane-restore.json`. The deletion runner starts no customer's workspace deletion until `restored_at` plus 72 hours has passed: from the preflight on, a request that is `due` stays `due` (working and withdrawable) with its hold renewed to that moment and a new notice that says why, and a request that was `deleting` but not committed when the backup was taken is withdrawn by the system, its workspace reinstated, and replaced by a fresh `due` request with the same hold. The reason: a control plane restored from an older backup may have lost a customer's withdrawal of a deletion request, and replaying the old request would destroy a workspace the customer chose to keep. Within those 72 hours the customer or the vendor can withdraw again; the final hold is meant to give that time. A backup taken before the table existed (before migration 66) holds no deletion request to replay, so it stays unstamped and the record says `restored_at_stamped: false`; run the build's migration afterwards as above. `verify` (a read of an already restored database) never writes the stamp, so a database restored by hand with `pg_restore` instead of this script needs exactly `UPDATE control_plane_state SET restored_at = now() WHERE singleton = true;` run against the restored database before the control plane or its shared worker starts. A manual `pg_restore` never writes the stamp, so without that statement a withdrawal lost in the restore would not be protected.

A passing verification confirms these checks, not that the copy is current. Reconcile changes since capture before serving it.

## Reconcile after a restore up to one hour old

The restored database is the state at the capture start. Everything the old control plane did after that is missing from it, while the tenants and the payment provider kept going. Do these in order, with the workers still stopped.

1. Fix the invoice sequence first. Invoices issued in the gap carry numbers above the restored sequence, and customers may hold them (email, PDF). Issuing from the restored sequence would reuse a number. Find the highest number a customer could have received (outgoing mail logs for the window, the mail provider's sent list) and set the sequence beyond it with a margin, for example `SELECT setval('invoice_number_seq', <highest seen + margin>)`. Numbers in between are gaps that never existed in the restored books; whether a gap in invoice numbering is acceptable is a tax and accounting question for the owner, not decided here.
2. Account for payments in the window (capture start to the moment the old control plane stopped). The reconcile poll (`reconcileUnknownAttempts`, run by the commercial scheduler every `LIWAN_COMMERCIAL_RECONCILE_EVERY` ticks, default 10) looks up payment attempts in status `created`, `unknown`, `redirected` or `pending` at Moyasar, in batches of up to 20 (at most 100), and settles them through the normal order state machine. So an attempt that already existed in the backup and was paid in the gap is found and settled once the scheduler runs. It cannot find what has no row: an order or attempt created after the capture start leaves no record to look up, and a Moyasar webhook for it has nothing to match. For those, list Moyasar payments from the capture start onward in the provider dashboard, compare their ids with `payment_attempts.provider_ref`, and for each unmatched paid one decide with the owner: refund, or re-create the order and attach the payment by hand. Bank transfer claims (`bank_transfer_claims`) made in the gap are lost the same way; ask those customers to resubmit.
3. Compare tenant status. `entitlement_state.status_pushed` records what the control plane last confirmed written to Odoo, and the status worker pushes only when that differs from the wanted status (`entitlement_state.status` and `suspension_reason`, set from the subscription). After a restore these markers describe the capture time, not the tenant. If the old control plane suspended or reactivated a tenant in the gap, Odoo holds the newer status while the restored markers say it already matches, so the worker will not correct it. For every bound tenant, read its observed status and compare it with the status the restored `entitlement_state` wants. For tenants that differ, settle the payment question from step 2 first, then clear the markers so the worker asserts the wanted status again, as `finalizeVerifiedRestore` does for a restored tenant database (`forgetPushedStatus` in `apps/control-plane/src/entitlements/lifecycle.ts`):
   ```sql
   UPDATE entitlement_state SET status_pushed = NULL, status_failures = 0, status_next_at = NULL
     WHERE control_tenant_id = '<tenant uuid>';
   ```
   Clearing every tenant's markers is safe only after step 2, because a customer who paid in the gap and is still marked unpaid in the restored data would be suspended by the push.
4. Compare entitlements. A plan or branch change applied in the gap leaves Odoo on a newer commercial revision than the restored subscription. No automatic comparison exists for this direction (`reconcileAfterRestore` handles a restored tenant database, the opposite case). Any reconfigure job the restored control plane enqueues carries the restored revision, so read each tenant's observed revision and compare it before the shared worker starts.
5. Set `LIWAN_FOUNDING_ENABLED=false` in the shared worker's environment. A workspace founded from a Liwan subscription in the gap exists on the host, but the restored database does not know it and would found it a second time. Founding counts as off by itself while `restored_at` is later than the time it was switched on; a copy taken before it was first switched on has no such time, so set it off by hand.
6. Start the API, then the worker and the shared worker. Check the audit feed and the attention list in vendor admin for `payment.duplicate_charge`, failed fulfilment and pending suspensions, and re-run `check`.
7. Turn founding on again only after comparing. Subscriptions that the first pull after the restore brings are left to the team; the ones that were already waiting at the capture are not. Once the shared worker has pulled, list what has no workspace and compare each with the tenants on the host:
   ```sql
   SELECT subscription_id, founding_mode, status, stored_at FROM billing_source_subscriptions
     WHERE control_tenant_id IS NULL AND status <> 'ended' ORDER BY subscription_id;
   ```
   Set each one whose workspace exists to `billing-source-founding <id> --by-hand`, and use `--confirm` only for one that certainly has none. Then set `LIWAN_FOUNDING_ENABLED=true` and restart the shared worker.

Write down the capture start time and the time the old control plane stopped; the width of that window is the real data loss of the incident.

## Test the restore

Run an isolated restore into a scratch database on the primary CP's ARM host class at least monthly and after changes to the pipeline or schema. Use the roles, connection settings, and backup configuration above. Choose a new scratch directory and keep the JSON record:

```sh
PYTHONPATH=. python3 -B deploy/control-plane/restore_control_plane.py restore \
  --scratch-root /var/tmp/control-plane-drill-example --target-db liwan_control_scratch_drill \
  --compare-with liwan_control --pg-host "$PGHOST" --pg-user liwan_control \
  --owner-role liwan_control_owner --expect-migration "$EXPECTED_MIGRATION"
python3 -B -m deploy.backup status --record /var/tmp/control-plane-drill-example/control-plane-restore.json
```

`--compare-with` also requires the counts, the sequence and the migration version to equal the source database. Writes since capture can cause differences, so a drill against a live source can report a mismatch. Drop only the scratch database afterwards. The record holds `finished_at`, `backup_age_seconds_at_start`, `elapsed_seconds`, `rpo_ok` and `rto_ok`. `status` reports verified only if the restore passed, the one-hour RPO and four-hour RTO hold, and the record is fresh.

Offline checks: `PYTHONPATH=deploy python3 -B -m unittest deploy/test_backup.py` and `PYTHONPATH=deploy python3 -B -m unittest deploy/control-plane/test_restore_control_plane.py` (both run in the CI `static` stage). The unit files are checked by `PYTHONPATH=deploy python3 -B -m unittest deploy/control-plane/test_control_backup_units.py`.

## Not covered and still open

- The units and local checks do not establish installation, delivery or retention on a live host. Verify a real production capture, multipart upload and restored copy separately.
- The restore was timed only on a tiny scratch database. The 4 hour RTO is unmeasured for the production database.
- The `check` watchdog on the same host as the captures fails with them; install `liwan-control-backup-check.timer` on another existing host with read/alert scopes only.
- No point-in-time recovery (see above).
- Entitlement drift after a restore (step 4) and payments that left no row (step 2) are manual decisions.
