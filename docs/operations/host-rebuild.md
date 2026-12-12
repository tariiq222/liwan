# Host rebuild: from a new VM to a serving host

What to do when a LiwanOS host (staging or production) is lost and a new VM takes its place. The data comes back from the
Riyadh backup bucket and the keys come back from the recovery bundle. This page orders the steps; each step names the
command or the document row that defines it. It repeats no procedure that another page owns.

Status: not drilled. No host has been rebuilt from these steps, so nothing here has a measured time against the 4 hour RTO.
The first drill must record each step's duration in this page before it is relied on. The page also needs three changes
that were open pull requests when it was written, and a step that uses one of them is marked:

| Change | What it adds | Pull request |
| --- | --- | --- |
| `restore-keys` | `python3 -B -m deploy.recovery_bundle restore-keys` | [#1137](https://github.com/tariiq222/liwan/pull/1137) |
| Registry recovery | `POST /v1/registry/recover` republishes the registry on an empty host | [#1136](https://github.com/tariiq222/liwan/pull/1136) |
| `restore-original` | `python3 -B -m deploy.backup restore-original` restores a tenant under its original database name | [#1139](https://github.com/tariiq222/liwan/pull/1139) |

Without all three the page cannot be followed. Until they are merged, the sections they add to
[recovery-keys.md](recovery-keys.md), [deploy/shared/README.md](../../deploy/shared/README.md) and
[deploy/OPERATIONS.md](../../deploy/OPERATIONS.md) exist only in those pull requests.

Two steps have no operator command today. They are written as named gaps (steps 7 and 11), and the whole list of gaps is at
the end. A rebuild cannot finish until they are closed.

Related pages: [environment-bringup.md](environment-bringup.md) (row numbers such as A3.2 come from it),
[recovery-keys.md](recovery-keys.md), [control-plane-backup-restore.md](control-plane-backup-restore.md),
[control-plane-deployment.md](control-plane-deployment.md), [release/README.md](../../deploy/release/README.md).

## What you need before you start

- The recovery bundle file and its passphrase, from the off-host store ([recovery-keys.md](recovery-keys.md), "Storage rule").
  Without them no encrypted artifact can be opened and the rebuild stops.
- The bucket access keys (capture and prune sets) and the bucket name. They are not in the bundle. They come from the OCI
  console (environment-bringup.md, "A4.4d backup bucket policy").
- The credentials the bundle does not hold: outside providers (Moyasar, Authentica, SMTP, Telegram) and `oci_provision_key`,
  re-issued in their own consoles (recovery-keys.md, "What the bundle holds").
- The commit of the release the lost host served. The host must run that release when tenants are restored (gap 1).

## Order of the steps

### 1. Bring up the new VM

Follow environment-bringup.md section A in its own order ("Order on a fresh host"), with these differences.

| Rows | On a rebuilt host |
| --- | --- |
| A1 DNS, A2 edge route | Do not move DNS yet. Both are step 13. |
| A3.1 to A3.6 | As written. |
| A3.2 `init-host.sh` | As written, but only after step 2 below is prepared. It creates the control private directory and the three control database password files that `restore-keys` replaces. |
| A4.1 to A4.3, A4.5 to A4.23 | Fill every env file from its template. Leave the rings (`LIWAN_SECRET_KEYS`, `AI_KEY_ENCRYPTION_KEYS`, `AI_TOKEN_KEY`, `ADMIN_SECRET_KEYS`, `PAYMENT_TOKEN_KEYS`) as the templates ship them. Leave `CONTROL_DATABASE_URL`, `CONTROL_MIGRATION_DATABASE_URL` and the pgpass line for `liwan_control` as placeholders until step 3. Do not run the `ensure_secrets.sh` part of A4.8 that generates `AI_TOKEN_KEY` and `AI_KEY_ENCRYPTION_KEYS`. |
| A4.4 release config | Set `LIWAN_BACKUP_KEYRING_DIR` and `LIWAN_BACKUP_KEY_ID` as the old host did, but create the keyring directory empty (mode 0700) and put no key in it. |
| A6.1c backup keyring | Create `/etc/liwan/backup-keys` and `/etc/liwan/effect.env` as the row says, but skip the `openssl rand` that writes `k1`. |
| A3.2b tenant storage files | Skip `oci_naming_key` generation. `restore-keys` writes it. |
| A4.7a release proof | Do not run `bringup.py --apply` for `release-proof-key` yet. `restore-keys` writes the signing key. |
| A5 read credentials, A6.1, A6.1d, A7 | As written. Install the units, do not start the worker. Do not install the timers of A6.4 to A6.6 yet (step 12). |
| A8 first release | Do not run it. See gap 2. |

Do not start `control-db` in this step. Its bootstrap password is read only when its volume is first created, so it must
start after step 2. (That `control-db` has not started by this point follows from this order; nothing checks it.)

### 2. Restore the keys

Needs change `restore-keys` (#1137). The preparation list is in recovery-keys.md, "Preparing a rebuilt host", and is the
authority for what the host must look like. Then, as root:

```sh
python3 -B -m deploy.recovery_bundle restore-keys --environment <staging|production> --bundle <path to the bundle> \
    [--ring-env-file <the control-plane backup scheduler's env file>]... [--dry-run]
```

Run it once with `--dry-run`, read the plan, then without. Exit 2 is a refusal that wrote nothing; recovery-keys.md lists
refusals a to f. A second run that finds everything in place exits 0.

### 3. Fix the four places the tool does not write

recovery-keys.md, "After it runs", lists four places that repeat a restored key or password. Fix each by hand:

1. `PAYMENT_TOKEN_KEYS` and `PAYMENT_TOKEN_KEY_ID` in `/etc/liwan/shared-worker.env`.
2. `CONTROL_MIGRATION_DATABASE_URL` in the file named by `LIWAN_CONTROL_MIGRATE_ENV_FILE` (A4.6).
3. `CONTROL_DATABASE_URL` in the control env file and in `shared-worker.env` (A4.6).
4. The `liwan_control` line for port `15432` in `/etc/liwan-release/pgpass`.

Then, as the same page says:

```sh
python3 -B /opt/liwan/current/deploy/release/bringup.py --environment <env> --apply
```

### 4. Start the control database and restore the control plane

Start `control-db` with the manual form of control-plane-deployment.md (step 4: `docker compose -f
deploy/control-plane/compose.production.yml -f deploy/control-plane/compose.host-link.yml --env-file <compose env> up -d
control-db`, then wait until it is healthy). Then restore from the Riyadh bucket with the commands in
control-plane-backup-restore.md, "Restore to a new instance": `ensure-roles.sh` first, then
`deploy/control-plane/restore_control_plane.py restore`. Take the bucket variables and the keyring from the files the old
host used. Keep `--target-db` at a name that does not exist; the document explains why a restore never replaces
`liwan_control`.

Do not start the API or any worker yet. If the restore exits 3 or 2, stop and use that document's recovery paragraphs.

Point `CONTROL_DATABASE_URL` at the restored database, as that document says (gap 4 covers the database name).

### 5. Reconcile the control database

Run steps 1 to 4 of control-plane-backup-restore.md, "Reconcile after a restore up to one hour old", with the workers
stopped: the invoice sequence, payments in the window, tenant status markers and entitlements. Write down the capture start
time and the time the old host stopped. The width of that window is the control plane's data loss (step 14).

### 6. Start the control API only, then republish the registry

Start the API with the manual form (control-plane-deployment.md, step 7: the same compose command with `up -d control-api`).
Then call `POST /v1/registry/recover` with a vendor session that holds `vendor.tenants.manage` and a step-up. The body is
`{"reason": "<why>"}`. deploy/shared/README.md, "Recovery on an empty or rebuilt host", says what it does and what each
refusal means. No command-line wrapper exists for the call; it is a signed management request (gap 5). If it answers
`registry_lock_unavailable`, do step 2a of that same page first.

Read back the published registry:

```sh
node /opt/liwan/current/deploy/shared/backup-binding.mjs --list "$LIWAN_TENANT_REGISTRY_DIR/registry.json"
```

It prints one id per tenant that is not retired. Keep the list: step 8 loops over it.

### 7. Start only the tenant `db` service

Gap 3: no command exists for this. `docker compose` is owned by `release.py`
(environment-bringup.md, "How it fits together": nobody runs `docker compose up` by hand next to the job). The release starts
`db` inside `start_private` (`deploy/release/release.py`), after a render of the stack and a `release.env` that a host
without a served release does not have. This step stays open until a supported command exists. The requirement is exact:
the `db` container is healthy and no container of the compose services `odoo` and `proxy`, and no `-effect-` container,
is running.

### 8. Restore every tenant under its original identity

Needs change `restore-original` (#1139). The command, its seven refusals and its exit codes are in
[deploy/OPERATIONS.md](../../deploy/OPERATIONS.md), "Restore under the original name". Run it as root for each id from
step 6, one at a time, with `LIWAN_TENANT_REGISTRY_PATH`, `LIWAN_BACKUP_KEYRING_DIR`, `LIWAN_BACKUP_KEY_ID` and the
`LIWAN_BACKUP_S3_*` variables set as for `fetch` (the values are in `/etc/liwan/tenant-backup.env`, A6.4):

```sh
python3 -B -m deploy.backup restore-original --tenant <tenant-id> \
  --runtime-config <config dir>/shared-runtime.json --record /absolute/new/path/restore-<tenant-id>.json \
  --reason "<why, one line>" [--captured-at <YYYY-MM-DDTHHMMSSZ>] [--store-root <dir>]
```

`<config dir>` is the control `config` directory that `init-host.sh` made (A3.2; for staging, `/srv/liwan-staging/control/config`). Use one new record path per tenant, for example `/var/lib/liwan-release/rebuild/restore-<tenant-id>.json`,
in a directory you create first. The state directory needs about four times the archive size free while it runs.

| Exit | Meaning | Do |
| --- | --- | --- |
| 0 | Restored and verified | Next tenant. |
| 2 | Refused, nothing created | Read the one stderr line. Fix the cause it names (binding missing, Odoo running, database or filestore already present, classification file differs) and run again. |
| 3 | Ran and failed, or ended by a signal; it removed what it created | Read `failure` and `rollback_incomplete` in the record. If `database_unconfirmed` is named, look at the database and drop it by hand if it is the half-made one. Then run again. After SIGKILL or power loss, follow the paragraph in OPERATIONS.md before running again. |
| 4 | Restored and verified, record not on disk | The JSON on stdout is the record. Save it to the path by hand. |
| 75 | Backup hold taken by a release or a capture, nothing changed | Wait for the holder to end, then run again. |

A tenant whose artifact predates a release that added a module exits 3 (gap 1). A tenant that holds an attachment in a
per-tenant bucket is reported in `bucket_references` and is not verified (gap 6).

### 9. Check each record

For every record, read `restore_verified` and `data_loss_window_seconds` (run start minus capture time). Keep the list: it
is the loss report in step 14.

### 10. Start the rest of the stack

Gap 2: no command exists for this either. `release.py run` is the only starter, and on a host with no `served.json` it
is a first deploy, which refuses while the registry lists tenants (`bootstrap_with_tenants`, `quiesce` in
`deploy/release/release.py`). It also writes the worker permit that the shared worker needs (A6.2). This step stays open.
The requirement is exact: `odoo`, `web`, `ai`, the edge services, `control-api` and `vendor-console` running and healthy, and
the shared worker started after its permit exists.

### 11. Verify

Run these in order, none before step 10 is closed:

1. `python3 -B /opt/liwan/current/deploy/release/bringup.py --environment <env> --post-run` ends `RESULT: bringup ok`
   (row C7 for production; A8.3 and A8.8 give the individual items).
2. Edge and tenant answer: the commands of A8.5 and A9.1 (`curl` of `https://app.<domain>/favicon.ico`, then of one
   restored tenant's host). No tenant readiness route is documented; the compose health checks and these
   requests are the evidence (gap 7).
3. `python3 -B -m deploy.host_checks` exits 0 with the channel configured (A6.6).
4. Backup age for every tenant id from step 6: `python3 -B -m deploy.backup age --tenant <tenant-id>` reports `stale: false`
   (A6.4). A tenant restored from an older artifact stays stale until its next hourly capture.
5. The shared worker is `active` and logs `commercial_scheduler_tick` (A8.7).

### 12. Workers and timers

Install and enable the timers of A6.3, A6.4, A6.5 and A6.6 as those rows say. The worker is started only by the release
(A6.2); nothing here starts it by hand (gap 2).

### 13. Edge route and DNS

Named manual actions, last so that no customer reaches a half-restored host: A2 (Openship credential and edge route, rows
A2.1 to A2.7) and A1 (point the host and wildcard names at the new address, rows A1.1 and A1.2). Then repeat the probes of
A8.5 over the public name.

### 14. Record what was lost

Data written between the last capture and the loss is gone. The target is one hour (RPO), from hourly captures at minute
15; there is no point-in-time recovery. Write the loss for each part:

- Each tenant: `data_loss_window_seconds` from its record (step 9). It is larger than one hour when that tenant's newest
  artifact was older than the last scheduled run.
- The control plane: the capture start time and the old host's stop time from step 5, and `backup_age_seconds_at_start` in
  `control-plane-restore.json`.
- The state directory's own contents (`reservations/`, `tenant-storage/` and the other directories of A3.2) are not in any
  backup (gap 8).

Tell the affected customers what was lost and from when. The elapsed time of the whole rebuild goes into this page as the
first RTO measurement.

## Known gaps

1. An artifact captured before a release that added a `liwan_` module cannot be restored onto a newer release: the read-back
   fails and `restore-original` exits 3. The host must run the release that took the artifact. A step that upgrades the
   restored database first does not exist (deploy/OPERATIONS.md, "Restore under the original name").
2. Starting the rest of the stack and the shared worker on a rebuilt host has no command. `release.py run` refuses a first
   deploy when the registry lists a tenant, and `restore-keys` refuses a host that has already served a release, so the
   order cannot be flipped. Needs a decision for ticket 17.
3. Starting only the tenant `db` service has no operator command. The compose project, the rendered stack and `release.env`
   belong to `release.py`, which does not run on this host yet.
4. The control plane restores into a new database name (`liwan_control_recovered` in the example). `release.py` and
   `ensure-roles.sh --database` use `liwan_control`. No page says how the next release accepts another name, or how to
   rename it.
5. `POST /v1/registry/recover` has no command-line wrapper. It needs an authorized vendor session with step-up.
6. Tenants whose attachments live in a per-tenant OCI bucket: capture refuses them today, so no artifact exists for them and
   nothing in this page restores their files.
7. No tenant readiness route is documented. Step 11 relies on health checks and the A8.5 and A9.1 requests.
8. The contents of the state directory are lost with the host (`reservations/`, `tenant-storage/`, `credentials/` and the
   rest). It is not proven that no running tenant needs them.
9. Restore time for many tenants is unmeasured. About forty tenants one after another against the 4 hour RTO is unproven,
   and `restore-original` runs one tenant at a time.
10. `restore-keys`, `restore-original` and the registry recovery are tested offline only. This page has never been run.
