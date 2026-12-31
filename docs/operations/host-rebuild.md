# Host rebuild: from a new VM to a serving host

## Select the lost role before using a command

The [2026-12-29 topology](environment-bringup.md#liwan-topology) separates recovery responsibilities:

| Lost role | Recovery boundary |
| --- | --- |
| ARM company/primary CP | Restore CP DB and its keys/config separately from company DB/files/config; keep administrative mutations fenced until reconciliation and privilege checks pass. Customer x86 workloads keep ordinary work at their last authorized state. |
| Production x86 customers/executor | Restore the affected customer DB/filestore and required runtime config under original identities; restore only the executor's scoped material. Do not deploy primary CP or company data to this host. |
| Staging x86 test/acceptance | Restore isolated test control/runtime configuration with synthetic data on demand. Protect existing staging trials in place until actual expiry and cleanup; no production customer data is copied here. |

The separate public demo planned alongside the website at OVH is not recovered by cloning trial DBs or importing
customer/company backups. Keep sessions at their original destination until expiry and cleanup. Temporary DB/files are
excluded from permanent backups. Paid conversion creates a new clean Saudi workspace with no demo content. See the [Saudi CRM rules](environment-bringup.md#demo-sales-delivery) for registration and explicit quote requests.
Verify both intakes before activation.

All three Saudi roles require encrypted off-host artifacts in existing Riyadh storage, independent recovery keys and a recorded
restore drill. Storage readiness, complete configuration backup and an achieved RPO/RTO are unverified until measured.
The two-call sequence below is the **existing co-located rebuild path**, not a split-host implementation. In particular,
steps that restore both CP and every tenant on one host, rebuild local registry paths or start a shared worker cannot be
applied unchanged to the target. A reviewed role-specific recovery procedure and an authorized window must precede such
operations. Preserve the stop/halt/rollback checks below; do not work around them or introduce a second writer.

The existing procedure for loss of a co-located LiwanOS environment is retained below. It expects the relevant encrypted artifacts in Riyadh storage and an independently held recovery bundle; neither availability is asserted here. This page orders the steps; each step names the
command or the document row that defines it. It repeats no procedure that another page owns.

Status: not drilled. No host has been rebuilt from these steps, so nothing here has a measured time against the 4 hour RTO.
The first drill must record each step's duration in this page before it is relied on.

The two `release.py rebuild` calls (steps 4 and 10) are owned by the "Rebuild" section of
[deploy/release/README.md](../../deploy/release/README.md): the order of the calls, the record paths and the refusal codes are
defined there and are not repeated here.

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
- The release tag the lost host served, for `--tag` in steps 4 and 10. The highest tag is not necessarily the one the lost
  host served. The "Rebuild" section of [deploy/release/README.md](../../deploy/release/README.md) names where to find it: the
  newest `release-...` catalog version in the restored control database and staging's job history. The control database is
  restored only in step 5, so the first call needs an independently preserved served-tag record or an owner-named tag.
  Do not assume staging job history survives or that the panel is on staging: the actual owner and its off-host configuration
  recovery must be recorded (gaps 7 and 8). The host must run the artifact's compatible release when tenants are restored
  (gap 1).

## Recovery mode

Follow steps 1 to 3 in either mode. For approved, pinned recovery, use [the journaled rebuild procedure](../../deploy/release/README.md#rebuild-from-pinned-approvals)
in place of the manual calls in steps 4 to 10. The same finance review in step 6 and per-tenant inspection in step 9 apply.
Continue at step 11 only after the verified release is serving. The rest of this guide describes the operator-managed procedure.

## Order of the steps

### 1. Bring up the new VM

Follow environment-bringup.md section A in its own order ("Order on a fresh host"), with these differences.

| Rows | On a rebuilt host |
| --- | --- |
| A1 DNS, A2 edge route | Do not move DNS yet. Both are step 13. Production follows the section C differences instead: its stack's own Caddy terminates TLS on ports 80 and 443 with no Openship edge (C2), so rows A2.1 to A2.7 do not apply and its step 13 is DNS only. |
| A3.1 to A3.6 | As written. |
| A3.2 `init-host.sh` | As written, but only after step 2 below is prepared. It creates the control private directory and the three control database password files that `restore-keys` replaces. |
| A4.1 to A4.3, A4.5 to A4.25 | Fill every env file from its template. Leave the rings (`LIWAN_SECRET_KEYS`, `AI_KEY_ENCRYPTION_KEYS`, `AI_TOKEN_KEY`, `ADMIN_SECRET_KEYS`, `PAYMENT_TOKEN_KEYS`) as the templates ship them. Leave `CONTROL_DATABASE_URL`, `CONTROL_MIGRATION_DATABASE_URL` and the pgpass line for `liwan_control` as placeholders until step 3. Do not run the `ensure_secrets.sh` part of A4.8 yet: it would generate `AI_TOKEN_KEY` and `AI_KEY_ENCRYPTION_KEYS`. Step 3 runs it for the values the bundle does not hold. |
| A4.4 release config | Set `LIWAN_BACKUP_KEYRING_DIR` and `LIWAN_BACKUP_KEY_ID` as the old host did, but create the keyring directory empty (mode 0700) and put no key in it. |
| A6.1c backup keyring | Create `/etc/liwan/backup-keys` and `/etc/liwan/effect.env` as the row says, but skip the `openssl rand` that writes `k1`. |
| A3.2b tenant storage files | Skip `oci_naming_key` generation. `restore-keys` writes it. |
| A4.7a release proof | Do not run `bringup.py --apply` for `release-proof-key` yet. `restore-keys` writes the signing key. Set the verifying pair (`LIWAN_RELEASE_REQUIRE_PROOF_URL`, `LIWAN_RELEASE_PROOF_PUBLIC_KEY`) and copy the other environment's `.pub` as the row says; `release-proof-public-key` and `release-proof-egress` read them. |
| A5 read credentials, A6.1, A6.1d, A7 | As written. Install the units, do not start the worker. Do not install A6.3, A6.4b and the timers of A6.4 to A6.6 yet (step 11). |
| A8 first release | Do not run it. A rebuilt host is brought up by steps 4 and 10, not by a first deploy. |

Do not start `control-db` in this step. Its bootstrap password is read only when its volume is first created, so it must
start after step 2. Step 4 starts it. (That `control-db` has not started by this point follows from this order; nothing
checks it.)

### 2. Restore the keys

The preparation list is in recovery-keys.md, "Preparing a rebuilt host", and is the
authority for what the host must look like. Then, as root:

```sh
python3 -B -m deploy.recovery_bundle restore-keys --environment <staging|production> --bundle <path to the bundle> \
    [--ring-env-file <the control-plane backup scheduler's env file>]... [--dry-run]
```

Run it once with `--dry-run`, read the plan, then without. Exit 2 is a refusal that wrote nothing; recovery-keys.md lists
refusals a to f. A second run that finds everything in place exits 0. A ring file given with `--ring-env-file` outside the default paths leaves
`post-run-recovery-record` MISSING, because that check reads only the default files: see A6.1e, which puts the control-plane
scheduler's ring in `/etc/liwan/control-backup.env`.

### 3. Fix the four places the tool does not write

recovery-keys.md, "After it runs", lists four places that repeat a restored key or password. Fix each by hand:

1. `PAYMENT_TOKEN_KEYS` and `PAYMENT_TOKEN_KEY_ID` in `/etc/liwan/shared-worker.env`.
2. `CONTROL_MIGRATION_DATABASE_URL` in the file named by `LIWAN_CONTROL_MIGRATE_ENV_FILE` (A4.6).
3. `CONTROL_DATABASE_URL` in the control env file and in `shared-worker.env` (A4.6).
4. The `liwan_control` line for port `15432` in `/etc/liwan-release/pgpass`.

Three values the bundle does not hold are still placeholders: `AI_SERVICE_TOKEN`, `AI_DB_PASSWORD` and `LIWAN_AI_USAGE_KEY`
(recovery-keys.md, "What the bundle holds"). `AI_DATABASE_URL` carries `AI_DB_PASSWORD`. Generate them now, before step 4,
because the `db` volume that step creates reads `AI_DB_PASSWORD` only once, when it is first initialised, and creates the
role `liwan_ai` only if it is set then. Run the new-host commands of A4.8 with the `sed` list cut to those three names:
`ensure_secrets.sh` leaves the rings that `restore-keys` wrote byte for byte, and the `awk` step of that row rewrites
`AI_DATABASE_URL`. Without this, `shared-ai-usage-key` stays MISSING and `post-run-ai-role`
fails.

Then, as the recovery-keys.md page says:

```sh
python3 -B /opt/liwan/current/deploy/release/bringup.py --environment <env> --apply
```

This also enables `liwan-snapshot-prune@<env>.timer` (row A6.8). It changes nothing on a host that is being rebuilt, but its unit shows
failed every hour while the rebuild waits: see "Rebuild from pinned approvals" in the README for what it answers and how to silence it.

Then make the verification record that `post-run-recovery-record` reads (row A6.1e). The host lost its record with the
rest of `/var/lib/liwan-release`, and `--apply` does not write it. Do not export a new bundle: use the one from step 2.
Download one tenant artifact and one `control-plane` artifact from the bucket as recovery-keys.md, "Bring-up step", item 3
says (the `control-plane` one must be sealed with the control-plane backup scheduler's ring), and run `verify` once per
artifact (item 4 there):

```sh
install -d -m 0700 /var/tmp/recovery-work
python3 -B -m deploy.recovery_bundle verify --bundle <path to the bundle> \
    --artifact <directory of one fetched artifact> --work-dir /var/tmp/recovery-work
```

Each run that succeeds adds its source to the record and exits 0. The bring-up check also compares the record with the keys
now on the host, so do not change a key between this step and step 14.

### 4. First `release.py rebuild` call

```sh
python3 -B /opt/liwan/current/deploy/release/release.py rebuild --environment <env> --tag release/19.0.X.Y.Z
```

The first call prepares the release, starts only `db` and `control-db`, creates the control roles and ends with
`RESULT: waiting <commit> restore` (exit 3, no halt record). That `<commit>` names the directories of the next steps. The
README's "Rebuild" section lists when this call is refused (`rebuild_host_serves`, `halt_record_present`, `run_unfinished`).
No application starts and no worker permit is written. `<pool state>` below is
`/var/lib/liwan-release/<env>/pools/default/state`. Create the record directory now:

```sh
mkdir -p <pool state>/runs/<commit>/restore
```

### 5. Restore the control plane

Restore from the Riyadh bucket with `deploy/control-plane/restore_control_plane.py restore` as in
control-plane-backup-restore.md, "Restore to a new instance". The roles already exist (step 4), so skip its `ensure-roles.sh`
command. Take the bucket variables and the keyring from the files the old host used. A rebuilt host holds an empty
`liwan_control`, so restore into it:

```sh
PYTHONPATH=. python3 -B deploy/control-plane/restore_control_plane.py restore \
  --target-db liwan_control --replace-empty --scratch-root <pool state>/runs/<commit>/restore/control \
  [the other options of that document: --owner-role, --pg-host, --pg-user, --expect-migration]
```

`--scratch-root` must be a path that does not exist yet. Its record,
`<pool state>/runs/<commit>/restore/control/control-plane-restore.json`, is what the second call reads: without
`restore_verified: true` and `target_db` `liwan_control` it refuses with `control_restore_unverified`, and without the record
with `control_restore_missing`. Do not start the API or any worker. If the restore exits 3 or 2, stop and use that document's
recovery paragraphs. It also covers a restore that is older than the build (migrations) and the isolated verification.

### 6. Reconcile the control database

Run steps 1 to 5 of control-plane-backup-restore.md, "Reconcile after a restore up to one hour old", with the workers
stopped: the invoice sequence, payments in the window, tenant status markers, entitlements and founding switched off. Its
step 7 turns founding on again, once the shared worker runs and has pulled. Write down the capture start
time and the time the old host stopped. The width of that window is the control plane's data loss (step 15).

### 7. Republish the registry

On the host, from the control-plane compose project (the production control-plane files), run the command
deploy/shared/README.md calls "Host command for a rebuilt host", in "Recovery on an empty or rebuilt host":

```sh
docker compose <compose files> --profile admin run --rm --pull never -T control-admin registry-recover "<reason>"
```

It needs no vendor session and no step-up, and the control API does not have to run: `control-admin` depends on `control-db`
only. That page says what each refusal means and what to do when the call answers `registry_lock_unavailable` (its step 2a). It
revalidates an ordinary commercial onboarding in `activating` with an enabled binding against the local installation,
its durable verified provision and current commercial authority. That interrupted activation needs no early shared
worker. A revoked or mismatched owner still answers `shared_onboarding_forbidden`; other readiness, tenant and founding
gates retain their refusals. See that page for the exact conditions and gap 9 below for the verification boundary.

Read back the published registry:

```sh
node /opt/liwan/current/deploy/shared/backup-binding.mjs --list "$LIWAN_TENANT_REGISTRY_DIR/registry.json"
```

It prints one id per tenant that is not retired. Keep the list: step 8 loops over it.

### 8. Restore every tenant under its original identity

The command, its refusals and its exit codes are in [deploy/OPERATIONS.md](../../deploy/OPERATIONS.md), "Restore under the
original name". Only `db` runs after step 4, which is what that command needs. Run it as root for each id from step 7, one at
a time, with `LIWAN_TENANT_REGISTRY_PATH`, `LIWAN_BACKUP_KEYRING_DIR`, `LIWAN_BACKUP_KEY_ID` and the `LIWAN_BACKUP_S3_*`
variables set as for `fetch` (the values are in `/etc/liwan/tenant-backup.env`, A6.4). The record path is fixed, because the
second call reads it there:

```sh
python3 -B -m deploy.backup restore-original --tenant <tenant-id> \
  --runtime-config <config dir>/shared-runtime.json --record <pool state>/runs/<commit>/restore/<tenant-id>.json \
  --reason "<why, one line>" [--captured-at <YYYY-MM-DDTHHMMSSZ>] [--store-root <dir>]
```

`<config dir>` is the control `config` directory that `init-host.sh` made (A3.2; for staging, `/srv/liwan-staging/control/config`).
A tenant with no record at that path makes the second call refuse with `tenant_restore_record_missing`. The state directory
needs about twice the archive size free while the command runs, the Docker disk needs the size of the workspace, and one disk that is both needs the sum. Exit codes (0, 2, 3, 4, 75) and what to do after each
are in the OPERATIONS.md section above.

A tenant whose artifact predates a release that added a module exits 3 (gap 1). For external attachments, confirm the storage binding and compare the verified count with `bucket_references` (gap 2).

### 9. Check each record

For every record, read `restore_verified` and `data_loss_window_seconds` (run start minus capture time). Keep the list: it
is the loss report in step 15.

### 10. Second `release.py rebuild` call

Run the same command line as in step 4, with the same `--tag`. It checks the control record and every tenant record before it
changes anything (the refusal codes are in the README's "Rebuild" section, among them `restored_version_refused` from
`deploy/odoo/restored_version_check.py`: see gap 1). Then it upgrades, starts the stack, probes every enabled tenant, opens,
and writes `served.json` and the worker permit. A halt before the open, and a failure during or after the control
migration, have their own recovery in the README; follow it there.

### 11. Service alert and timers

Install and enable A6.3 (the service health alert), the timers of A6.4, A6.5 and A6.6 and the on-demand backup socket of A6.4b as those rows say. A6.3 needs the
first release done, because the role login it describes is given after the first release. Steps 12 and 14 need the timers:
`bringup.py` counts `liwan-control-backup`, `liwan-control-backup-daily`, `liwan-tenant-backup`, `liwan-host-checks` and
`liwan-host-watch` as readiness items, and `tenant-backup-now` for the socket. The worker is started only by the release (A6.2); nothing here starts it by hand. The certificate check of `liwan-host-checks.timer` connects to the public name, so it alerts on every run until DNS moves in step 13. That is expected.
`snapshot-prune-timer` is a readiness item too; `bringup.py --apply` installs and enables it (A6.8), so run that again if you disabled it.

### 12. Verify on the host

Everything here runs on the host and reaches no public name, so no customer is involved. Run these in order, none before
step 10 has ended `committed` and step 11 has installed the timers:

1. `python3 -B /opt/liwan/current/deploy/release/bringup.py --environment <env>` (no `--post-run`) ends
   `RESULT: bringup ok`. It reads the units, the timers, the keys and the config.
2. The host-only rows that `--post-run` reads, each by the command of its row: A8.2a, A8.2b, A8.3 (its `status` and
   permit commands; step 14 runs its `--post-run` command), A8.3a, A8.4, A8.4a, A8.4b, A8.7, A8.8, A4.4a and A3.4b. `--post-run` cannot be
   limited to some items, so these rows are how a failure is found before DNS moves.
3. Backup age for every tenant id from step 7: `python3 -B -m deploy.backup age --tenant <tenant-id>` reports `stale: false`
   (A6.4). A tenant restored from an older artifact stays stale until its next scheduled capture.
4. The compose health checks (`docker ps`) show every container of the stack healthy. No tenant readiness route is
   documented (gap 3).

### 13. Edge route and DNS (existing implementation)

Named manual actions, last so that no customer reaches a half-restored host: A2 (Openship credential and edge route, rows
A2.1 to A2.7) and A1 (point the host and wildcard names at the new address, rows A1.1 and A1.2). On production, with the stack's own Caddy (C2),
A2 does not apply: step 13 is DNS only, and the certificate is issued after DNS. Step 14 holds the checks
that need the public name. Recover the actual recorded panel/edge owner before routing; do not infer placement from the old staging diagram (gaps 7 and 8).

### 14. Verify through the public names

Run these in order, after step 13 and after the edge answers with its certificate:

1. `python3 -B /opt/liwan/current/deploy/release/bringup.py --environment <env> --post-run` ends `RESULT: bringup ok`
   (row C7 for production; A8.3 and A8.8 give the individual items). Three of its items are not host-only.
   `post-run-edge-answer` (A8.5) is a `curl` of `https://<LIWAN_PROSPECT_HOST>/favicon.ico` with a valid certificate, so it
   needs step 13. `release-proof-egress` (A8.2c) requests the proof URL of the other environment (A4.7a), so it needs that
   environment up and does not depend on this host's DNS. `post-run-recovery-record` needs the record made in step 3.
2. Edge and tenant answer: the commands of A8.5 and A9.1 (`curl` of `https://app.<domain>/favicon.ico`, then of one
   restored tenant's host). The compose health checks of step 12 and these requests are the evidence (gap 3).
3. `python3 -B -m deploy.host_checks` exits 0 with the channel configured (A6.6). Its certificate check connects to the
   edge address in `LIWAN_HOST_CHECKS_TLS_HOST`, so it needs step 13 too.

### 15. Record what was lost

Data written between the last capture and the loss is gone. The target is one hour (RPO), from captures every 30
minutes (minutes 15 and 45); there is no point-in-time recovery. Write the loss for each part:

- Each tenant: `data_loss_window_seconds` from its record (step 9). It is larger than one hour when that tenant's newest
  artifact was older than the last scheduled run.
- The control plane: the capture start time and the old host's stop time from step 6, and `backup_age_seconds_at_start` in
  `control-plane-restore.json`.
- The state directory's own contents (`reservations/`, `tenant-storage/` and the other directories of A3.2) are not in any
  backup (gap 4).

Tell the affected customers what was lost and from when. The elapsed time of the whole rebuild goes into this page as the
first RTO measurement.

## Known gaps

1. An artifact captured before a release that added a `liwan_` module cannot be restored onto a newer release: the read-back
   fails and `restore-original` exits 3, and the second `rebuild` call refuses with `restored_version_refused` when a tenant
   has a module newer than, or missing from, the checkout. The host must run the release that took the artifact. A step that
   upgrades the restored database first does not exist (deploy/OPERATIONS.md, "Restore under the original name").
2. External attachments require [trusted storage bindings](../../deploy/OPERATIONS.md#registry-bound-external-attachments).
   A missing original IAM credential, changed storage binding, or occupied bucket requires manual reconciliation.
   Local tests do not verify the operator's OCI permissions, or prove that a complete offsite copy exists for a particular tenant.
3. No tenant readiness route is documented. Steps 12 and 14 rely on health checks and the A8.5 and A9.1 requests.
4. The contents of the state directory are lost with the host (`reservations/`, `tenant-storage/`, `credentials/` and the
   rest). It is not proven that no running tenant needs them.
5. Restore time for many tenants is unmeasured. About forty tenants one after another against the 4 hour RTO is unproven,
   `restore-original` runs one tenant at a time, and the README states that the time `release.py rebuild` needs for `-u` and
   the probes on about 40 tenants is not measured either.
6. `restore-keys`, `restore-original` and the registry recovery are tested offline only, and `release.py rebuild` itself has
   not been drilled on a host (its steps are covered by fake-command tests, `deploy/release/test_rebuild.py`). This page has
   never been run.
7. The older recovery sequence lacks an independently escrowed served-tag record available before CP recovery. Do not assume the panel or its job history is on the lost host: its actual owner and a protected off-host configuration backup must be recorded. The newest catalog version in the control
   database is readable only after step 5, which needs the first call. B7 says staging follows the highest release tag, but
   the README says the highest tag is not necessarily the one the host served. The owner has to name the tag.
8. Panel, edge, server records and release-job recovery require their own protected configuration artifacts and verified owner placement. A2 assumes a reachable panel and does not install or restore it. The historical panel placement is not the new target allocation.
9. Registry recovery recognizes a still-authorized ordinary commercial onboarding interrupted after its verified route
   enable without starting the worker. It checks the exact local installation, onboarding, provision job and receipt,
   enabled binding, tenant and locked current commercial proof. It does not authorize a revoked, unpaid, mismatched or
   quarantined onboarding, or manufacture a source-founding confirmation. Unconfirmed source-founded routes retain their
   existing quarantine. Regressions cover these publication gates; a complete host rebuild, including the worker permit
   and `require_restored` sequence, remains undrilled (gap 6). Inspect the restored snapshot rather than assuming that
   any particular backup contains an eligible interrupted activation.
