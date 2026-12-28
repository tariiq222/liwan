# Tenant deletion effects (operator reference)

Status: implemented and proven locally against a throwaway PostgreSQL cluster and temporary directories. No real tenant, bucket, provider or production-size data was touched. The control-plane runner that sequences these stages is built separately.

The final deletion of a tenant's workspace is a set of separate stages. Each one can be called alone, observes before it acts, treats "already absent" as done, observes again and returns evidence made of states and counts. Nothing returned or logged holds a secret, file content or a name below a removed directory.

| Piece | File |
| --- | --- |
| Stages | `tools/shared_saas_lifecycle/tenant_drop_effect.py` |
| File removal (also run inside the Odoo containers) | `tools/shared_saas_lifecycle/tenant_drop_files.py` |
| Off-site backup purge | `tools/shared_saas_lifecycle/tenant_offsite_purge_effect.py` (wraps `deploy.backup`'s `purge_tenant`) |
| Telephony cell purge | `tools/shared_saas_lifecycle/tenant_telephony_effect.py` (`operation: purge`) |
| Tenant object storage removal | `tools/shared_saas_lifecycle/tenant_storage_effect.py` (`operation: drop`) |
| Tenant marker written at provisioning | `tools/shared_saas_lifecycle/odoo_effect.py` (`liwan.control.tenant_id`) |

## The plan and its digest

Every name comes from the plan the control plane sends; the effect derives nothing. The plan is refused unless `planDigest` equals the SHA-256 of its canonical JSON (keys sorted, no whitespace, non-ASCII kept as UTF-8, strings, integers, booleans and lists only).

```
plan = { schemaVersion: 1, requestId, controlTenantId, tenantId, database, filestore, host,
         customerName, controlPlaneDatabase, restoreCopies: [name], backupIds: [uuid] }
request = { action: <stage>, dryRun: bool, plan, planDigest,
            config: { schemaVersion: 1, projectName, composeFile, envFile, stateDir, domainSuffix, aiEgressDir? } }
```

A mutating stage asks for a permit (`{"permit": "<stage>"}` on stdout, `{"proceed": true}` on stdin, the same protocol as the other effects) once, before its first change. A dry run never asks. The result is `{"result": {...}}`, a refusal is `{"error_code": "<code>"}` and a non-zero exit.

## Stages

| Stage | What it does |
| --- | --- |
| `verify` | Observes recovery artifacts without changing them; may create the persistent lifecycle lock described below. Returns one verdict, `ok`, `refused` or `absent`, with the facts that decided it. A refusal is returned (`verdict: refused`, `code`), not raised, so the control plane can log every fact; plan and name errors still raise. Use it as the pre-commit gate: proceed only on `ok`. On `absent` it also returns `remaining`, the copies this host still holds of the kinds listed in [`verify` output](#verify-output); `finish` uses that as the last proof, for those kinds only (see "The copies a release leaves"). |
| `stamp_marker` | Backfills `liwan.control.tenant_id` for a tenant provisioned before the marker existed. See "The tenant marker". |
| `drop_database` | Proves identity (below), asks the permit `drop-database`, proves it again, then writes the **stamp** (`COMMENT ON DATABASE` carrying `liwan-drop <request id> <plan digest>`), closes the database the way provisioning closes it (`REVOKE CONNECT` from `PUBLIC` and the application role, `ALLOW_CONNECTIONS false`, terminate sessions), then drops the release's snapshot of the database and then the database itself, each with `DROP DATABASE ... WITH (FORCE)`, and observes that both are gone. When the database is already absent the snapshot is still dropped, under the same permit. A refused identity leaves the snapshot alone. **Resume:** a database that refuses connections whose stamp equals this request and plan digest was fenced by an earlier run after identity was proven; identity is not read again (it cannot be) and the run continues to the drop. A fenced database with no stamp or another stamp is refused (`database_fence_unproven`); a stamp on a database that still accepts connections is ignored and identity is read as usual. The stamp is read from the maintenance database (`shobj_description`), never from inside the tenant database. |
| `remove_filestore` | Refuses while the database still exists. Handles three directories under one permit: `<dataDir>/filestore/<database>` and its copies `<database>.pre` and `<database>.failed`. All three are observed first, so a link, an ambiguous name or a missing `filestore/` refuses before anything is removed. Resolves each strictly (`dataDir` is `/var/lib/odoo` inside the container, see below), renames it to `<database>.deleting-<request id>`, removes it, observes. A leftover renamed directory from a crashed run is finished (`state: resumed`). The tenant export archive lives inside the filestore and goes with it (counted as `exportFiles`). |
| `remove_restore_copies` | Only the names in `plan.restoreCopies`, each passing the same name guard as the tenant database **and carrying this tenant's marker**: a restored copy keeps the source tenant's `liwan.control.tenant_id`, which is read from inside the copy and must equal `plan.controlTenantId`. Then its database in `restore-db`, its files in `restore-odoo`, `restore-effects/<name>.json` and `classifications/<name>.json`. Never enumerates by pattern. A copy that is fenced, cannot be queried or lacks the table is `restore_copy_unreadable`; no marker is `restore_copy_marker_missing`; another tenant's marker is `restore_copy_marker_mismatch`; all change nothing. A copy whose database is already gone is finished by name (files and side files), since nothing is left to read. |
| `purge_local_backups` | Only the ids in `plan.backupIds`, each `<stateDir>/backups/<uuid>`. |
| `remove_side_files` | `credentials/<db>.json`, `classifications/<db>.json` and `<aiEgressDir>/<db>.hosts`. |

Shared evidence shapes: a file or directory removal returns `{state: absent|removed|resumed|would_remove, files, directories, bytes, exportFiles}` (a single file returns only `state`); a database returns `{state: absent|dropped|would_drop, sessionsTerminated}`. `drop_database` and `remove_filestore` return the live target in that shape at the top level and each copy beside it under `copies`, keyed by the word `verify` uses for it.

## Identity checks and refusal codes

The tenant database is dropped only when every check passes. A mismatch is a hard refusal; nothing is guessed or partially matched.

| Check | Code |
| --- | --- |
| Plan is not an object with exactly the plan keys, digest malformed, floats | `plan_invalid` |
| Digest does not match | `plan_digest_mismatch` |
| Database or filestore is not `^[a-z][a-z0-9_]{0,62}$` (the name prefix says nothing about a database being live or a copy) | `database_name_invalid` |
| `database != filestore` | `database_filestore_mismatch` |
| `postgres`, `template0`, `template1`, `odoo19`, `production`, `liwan_dev`, `liwan_ai`, or a `_`-separated segment `odoo19`, `production`, `prod`, `postgres`, `template0`, `template1` | `database_blocklisted` |
| Equals, or contains as a `_` segment, `plan.controlPlaneDatabase` | `database_is_control_plane` |
| `plan.database` is also listed in `plan.restoreCopies` | `database_is_restore_copy` |
| A restore copy name fails the database name guard (identifier shape, blocklist, control-plane database) | `restore_target_invalid` |
| Backup id is not a lowercase UUID | `backup_id_invalid` |
| Host is not a routed host of this runtime | `host_invalid` |
| The identity query cannot be read | `identity_query_failed` |
| `web.base.url` is not `https://<plan.host>` | `identity_base_url_mismatch` |
| `web.base.url.freeze` is not set | `identity_base_url_not_frozen` |
| Not exactly one `liwan.tenant.profile` | `identity_profile_count` |
| Profile is not `commercial_mode='saas'` with entitlement source `control_plane` | `identity_profile_mode` |
| `liwan.control.tenant_id` missing / different from `plan.controlTenantId` | `identity_marker_missing` / `identity_marker_mismatch` |
| Root company name differs from `plan.customerName` after NFC normalisation | reported as `checks.company: false`, **not** a refusal while the marker matches; `identity_company_mismatch` only in `stamp_marker` |
| Fenced database without this request's stamp | `database_fence_unproven` |
| `stamp_marker` on an absent database | `database_missing` |
| Restore copy: no marker / other tenant's marker / unreadable | `restore_copy_marker_missing` / `restore_copy_marker_mismatch` / `restore_copy_unreadable` |
| Filestore stage while the database exists | `database_still_present` |
| Path outside the root, relative, empty or with a bad name; a symbolic link anywhere on the path | `path_invalid`, `name_invalid`, `path_symlink` |
| Target and its renamed twin both present | `filestore_ambiguous` |
| Removal did not finish or the observation after it still sees the target | `remove_failed`, `files_still_present` |
| Fence, drop or SQL failed | `database_fence_failed`, `database_drop_failed`, `database_command_failed` |

Any other failure is reported as `tenant_drop_failed` with no detail.

## `verify` output

```
{ stage: 'verify', dryRun, database, verdict: 'ok' | 'refused' | 'absent',
  code?,                       // on refused: one of the identity_* or database_fence_unproven codes
  fenced?: bool,               // a database that already refuses connections
  checks?: { baseUrl: bool, baseUrlFrozen: bool, profileCount: int, profile: bool,
             company: bool, marker: 'match' | 'missing' | 'mismatch' },
  remaining?: [word] }         // on absent only, and always there then: the kinds listed below that this host still holds
```

`remaining` holds any of these words. An empty list is the only answer that means none of the kinds listed here is left. It says nothing about the kinds under "Not covered yet" ([below](#the-copies-a-release-leaves)):

| Word | What is still there | Where it is looked up |
| --- | --- | --- |
| `release_snapshot` | the database `liwan_pre_<first 16 hex digits of sha256(database)>` | `pg_database` in `db` |
| `filestore` | `filestore/<database>`, or what this request had renamed and not finished removing | the `odoo` container, a dry run of the removal |
| `filestore_pre`, `filestore_failed` | `filestore/<database>.pre`, `filestore/<database>.failed`, the same way | the `odoo` container |
| `restore_work` | `<stateDir>/.restore-original-<database>-*`: the decrypted artifact of a killed `restore-original` | the state directory |
| `release_work` | a release run that names this database in its copies marker, so its root-only work folder may hold a plain dump; or markers that are not provably the release's own (a link, another owner than root, writable by group or other, not of the expected shape, unreadable) | `<stateDir>/release-copies/*.json` |
| `workspace_restore_database` | the prepared or partial template database `liwan_copy_<digest>` | `pg_database` in `db` |
| `workspace_restore_filestore` | that copy's filestore | the `odoo` container, a dry run of removal |
| `workspace_restore_state` | the copy state record, including malformed records and dangling links | `<stateDir>/restore-copy-<digest>.json` |
| `workspace_restore_state_pending` | an interrupted atomic replacement of that record | `<stateDir>/.restore-copy-<digest>.json.tmp` |
| `workspace_restore_work` | decrypted artifacts or upgrade logs | `<stateDir>/.restore-copy-<digest>-*` |
| `workspace_restore_helpers` | any helper container of this copy, including stopped containers | the complete Compose project container list, filtered by the owning copy helper |

A lookup that cannot run raises its code (for example `path_symlink` for a link planted as a copy, `path_invalid` for an unreadable directory). It never reads as an empty list. A data directory of the `odoo` service without its `filestore/` is such a case (`path_invalid`): the volume may not be mounted, so it proves nothing. `remove_filestore` refuses it too, and its step retries. Only the restore stack may have no `filestore/`, because it has none before its first restore. The words for the copies (`release_snapshot`, `filestore_pre`, `filestore_failed`) come from two tables in the drop effect, `DATABASE_COPIES` and `FILESTORE_COPIES`, that the removal and the proof both walk; `filestore` is the live directory itself. A new kind of copy is one row there, plus its word in `DATABASE_COPY_WORDS` of `tenant-deletion-run.ts` when it is a database. The copy that `deploy.restore prepare` makes is proof-only: its database is a template, so it is never added to the plain removal tables. `CopyNames` derives its database, filestore, records and work prefix; the owning helper surveys its containers. Retained artifacts refuse a destructive stage with `workspace_restore_copy_requires_discard`. Run `deploy.restore status`, verify the tenant and binding state, then use the documented `discard --copy` identity checks. No automatic removal path is added.

Every deletion stage, including the final proof, holds the same per-database lifecycle exclusion as `prepare`, `upgrade` and `discard`. The persistent 0644 lock is `<stateDir>/reservations/.workspace-lifecycle-<digest>.lock`, inside the effect-owned protected reservation directory. A probe may create this bookkeeping file; it never changes customer recovery artifacts or removes the lock. Existing backup holds remain, even when the effect and operator use different backup-lock roots. An active lifecycle holder refuses with `workspace_restore_busy`; an unsafe/unavailable lock or helper survey refuses with `workspace_restore_probe_failed`. Restore rechecks the binding under exclusion before its first claim. Root operators on custom installations must supply the same `LIWAN_EFFECT_USER` used by `init-host.sh`. Finish or stop older processes before deploying this protocol: already-running older code does not acquire this lock.

`ok` with `fenced: true` means an earlier run of this request fenced it (resume); `checks` is absent then. `company` is a fact only, never a reason to refuse while `marker` is `match`.

## `stamp_marker`

Input: the usual request with `action: 'stamp_marker'`, the same plan and `dryRun`. It lives in the drop effect and not in `odoo_effect.py` because that effect owns provisioning through the Odoo shell and its job binding, while this one only ever reads the marker with the same SQL access as `verify`; the constant itself stays in `odoo_effect.py` (`TENANT_MARKER_PARAMETER`) and is imported. Provisioning writes the parameter through the ORM; `stamp_marker` inserts the row with `INSERT ... ON CONFLICT (key) DO NOTHING`, so a value already there is never overwritten (Odoo's parameter cache is not signalled: nothing reads the marker through the ORM).

It writes only when the marker is absent and the other checks pass: base URL equal to `https://<plan.host>` and frozen, exactly one profile with `commercial_mode='saas'` and the control-plane source, **and** the root company name equal to `plan.customerName` (NFC), because without a marker the name is the only link to the customer. Output: `{stage, dryRun, database, state: 'stamped' | 'present' | 'would_stamp', checks}`. A different existing value is `identity_marker_mismatch`; a failed check refuses with its code; the permit `stamp-marker` is asked only for a real write. Idempotent: a second call returns `present`.

## The tenant marker

Provisioning (`odoo_effect.py`) writes the system parameter `liwan.control.tenant_id` with the control tenant id, in the same transaction that pins `web.base.url`, and the read-back after provisioning requires it. The provision request must carry `controlTenantId` at its top level (beside `host` and `companyName`), a lowercase UUID; the provision job schema itself does not carry it. Odoo system parameters are writable only by `base.group_system` and Odoo's generic endpoints are closed (the `ir.http` guard), and no LiwanOS API takes a parameter key from a caller. This was read in code; it was not attacked.

## Tenant object storage

`remove_storage` is a step of the runner, not a stage of the drop effect: it runs the tenant storage effect with `operation: 'drop'` (see `tools/shared_saas_lifecycle/README.md`). It empties the tenant's bucket, deletes the bucket, then the keys and the IAM user whose name is derived from the tenant id, and in the `per_tenant` policy mode the policy and the group too. In the `fixed` policy mode the policy and the group are shared by every tenant and are **never** deleted; the decision is final. Every step treats "already absent" as done, so a resumed deletion finishes what an earlier run started.

The step is skipped as `storage_not_configured` only for a tenant that has no `tenant_storage` row, i.e. was never given object storage. The deployment flag (`LIWAN_TENANT_STORAGE_ENABLED`) says whether the storage loop runs, not whether a tenant has a bucket: a tenant provisioned while it was on keeps its bucket after it is switched off, and the deletion removes it anyway. A row that is there makes the step a real removal, so it cannot be skipped silently.

It runs before `drop_database`: a bucket too large for one run answers `emptying` and the step defers (`defer: storage_emptying`) until the next pass, so the database is never dropped while its objects are still there. A pass is bounded in time: the object drain stops at 60 s, the whole pass ends at 100 s, and every call's own timeout is cut to what remains, so it can never outlive the 120 s its container is given. It aborts at most 200 incomplete multipart uploads before deleting the bucket. A large bucket therefore makes real progress on every run instead of timing out, and a run that ends by its budget is not a failure that counts towards the stuck flag. The user's group memberships are removed before the user in both policy modes, because OCI refuses to delete a user that still belongs to a group; a tenant provisioned under `per_tenant` keeps its group after the mode changes to `fixed`, and only the shared policy and group of `fixed` are left alone.

The `tenant_storage` row is what makes the removal safe against the storage loop: the step marks it `operation='drop'` with no due time before it calls the effect, and a row with that operation is never claimed by the loop, so no `ensure` can recreate a bucket or a user that the drop already removed. The effect's own answer (`emptying` or `removed`) is recorded on that row with the run id and revision the step claimed. An effect answer for another run or another tenant is a `script_failed`; a row that moved on (an operator request, another runner) is `deletion_state_changed`, and the step fails and backs off instead of recording a removal that is not its own.

A finished drop also leaves `<tenant-storage>/<tenantId>.dropped` in the effect's state directory, written under the tenant lock. Every later `ensure`, `verify` or `rotate` for that tenant id refuses with `authority_lost` and creates nothing, so a run that was claimed before the tenant was disabled can never bring the bucket, the user or the policy back. Clearing the marker is an explicit re-provision the operator starts (a documented admin action: remove the file, then `ensure`); a new workspace has a new tenant id and never meets it.

## The copies a release leaves

Every release takes a snapshot of each workspace before it upgrades it: a database `liwan_pre_*` and a hard-linked `<database>.pre` next to the live files. They stay after the commit until a later release command drops them, and a rollback can leave `<database>.failed` ([release command](../../deploy/release/README.md)). The two drop stages remove the copies of the deleted workspace **by name**, derived from `plan.database`. They read no record of the release, so a copy without a record is found too, and they never edit `grace.json`: an `emergency-restore` refuses a deleted workspace before it looks for snapshots. The next prune finds the copies gone where the place still shows the token of the release; elsewhere the release lists them until an operator settles them ([a copy that is not settled](../../deploy/release/README.md#a-copy-that-is-not-settled)). Only exact names are used, because database names can share a beginning (`acme`, `acme_x`).

One kind of copy they find but cannot remove: a `.pre` whose `cp -al` was killed. `cp`, run by root, gives a directory its owner only after its content, so the directories of such a copy still belong to root (mode 0700), and the removal runs as the Odoo user in the container. (A `cp -al` that exits with an error has already given its directories their owner, so that partial copy is removed like a complete one.) The dry run says `would_remove`; the real run renames the copy to `<database>.pre.deleting-<request id>` and answers `remove_failed`, and so does every retry. The release now removes a partial copy of either kind itself, as root, before such a run ends, also under the name the deletion gave it. One that an older release tool left needs root: the runbook has the commands. The step completes by itself afterwards. No mail is sent in between.

A release run also keeps plain dumps for a while in its own root-only state (`runs/<commit>/backup`). The effect account cannot read that folder, so the run says so in the copies marker, which is there from before the first capture until after the folder is gone.

The last step, `finish`, calls `verify` again (`dryRun: true`) on the frozen plan before it marks the request `deleted` and queues the final mail. It goes on only when the verdict is `absent` and `remaining` is an empty list, and keeps both in the evidence of the step. Otherwise nothing is marked and no mail is queued:

| Answer | The step waits with |
| --- | --- |
| the database is there, or `remaining` names `release_snapshot` or `workspace_restore_database` | `database_still_present` |
| `remaining` names anything else | `files_still_present` |
| no `remaining`, or not a list of words (a tool of an older release answered) | `operation_unavailable` |
| the check could not run | failed, with the code of the check and the normal backoff |

Each of the first three alerts the vendor at once, carries the answer in its evidence and is looked at again every 15 minutes. What to do for each word is in the [runbook](saas-commercial-runbook.md), under `finish`.

`finish` changes no recovery artifact (its probe may create the lifecycle lock). It never removes a copy and never repeats a step that is done. So a request whose `drop_database` or `remove_filestore` was completed by the tool of a release that did not know the copies stays at `finish` until an operator removes them.

Left by decision, and not in `remaining`:

- the control database's own copies: its backups and its release snapshot. They hold account records and no workspace content, and the notices to the customer say so;
- what an operator made by hand: outputs of restore drills, manual dumps, exports; separate restore `--record` audit outputs may be at arbitrary external paths not inventoried in the deletion plan.

**Not covered yet**, and not in `remaining` either. These can hold a deleted workspace's data after the final mail; covering them is a follow-up:

- captures in a directory store, where one is configured: the paths in `LIWAN_RELEASE_BACKUP_STORE_ROOT` (`/etc/liwan-release/<env>.env`) and `LIWAN_TENANT_BACKUP_STORE_ROOT` (`/etc/liwan/tenant-backup.env`). They are encrypted, and no deletion purges them;
- `/var/lib/liwan-tenant-backup/work` (`LIWAN_TENANT_BACKUP_WORK_ROOT`), the work folder of the backup timer: a capture that was killed can leave a plain dump there in `capture-*`, and nothing removes it but an operator;
- `<pool state>/runs/<commit>/backup` of a run that was captured by a release tool older than the copies marker, if that run could not remove it: `finish` sees only the marker, and there is none. The list below finds it.

Prepared, interrupted and half-upgraded restore copies are covered by the six `workspace_restore_*` words above and block completion until discarded. For these cases, run `python3 -B -m deploy.restore status`. `orphan: true` means only that the registry no longer binds the tenant to the database the copy was made from. Read `tenant_state` in the same row before you remove anything:

- `retired`: the workspace is deleted or being deleted. Remove the copy with `discard --copy` for the tenant the row names;
- `unbound`: the registry does not hold the tenant, for example after `tenant-hosting --to dedicated`. The workspace can still live on another host;
- `bound_to_another_database`: the workspace lives, in another database.

In the last two, find out first whether the copy is still needed. A killed `prepare` shows as `preparing` and a failed or killed `upgrade` as `upgrading`, like one that is still running. A row in state `unproven` is not proven to be a copy these commands made and is looked into by hand. The commands and the states are in [Restore one workspace on a shared host](../../deploy/OPERATIONS.md#restore-one-workspace-on-a-shared-host-deployrestore). The two checks to make before a deletion completes are in the [runbook](saas-commercial-runbook.md), under `finish`.

### Workspaces deleted before this check existed

Already deleted requests are not automatically revisited. The commands below only list names; a current `verify` may create its lifecycle bookkeeping file. As root, from `/opt/liwan/current`, print the names to look for, one retired tenant a line (a tenant still in `deleting` is retired too):

```
python3 -B - <LIWAN_TENANT_REGISTRY_DIR>/registry.json <<'EOF'
import json, sys
from deploy.release.databases import FILESTORE_FAILED_SUFFIX, FILESTORE_SNAPSHOT_SUFFIX, snapshot_name
for row in json.load(open(sys.argv[1]))['targets']:
    if row.get('retired'):
        print(row['tenantId'], snapshot_name(row['database']), *(row['filestore'] + suffix for suffix in (FILESTORE_SNAPSHOT_SUFFIX, FILESTORE_FAILED_SUFFIX)))
EOF
```

Then list what is there and compare:

```
docker exec <project>-db-1 psql -U postgres -d postgres -Atc "SELECT datname FROM pg_database WHERE starts_with(datname, 'liwan_pre_') ORDER BY 1"
ls <LIWAN_RELEASE_ODOO_DATA_DIR>/filestore
ls -d <pool state>/runs/*/backup
ls -A <LIWAN_CONTROL_STATE_DIR>
python3 -B -m deploy.restore status --runtime-config <config dir>/shared-runtime.json
```

A name of a deleted workspace in the first two lists is a copy of its data. A `backup` folder without a run in progress can hold a dump of any workspace of that release, and a `.restore-original-<database>-*` folder holds one of that database. A row of the last command with `tenant_state: retired` is a restored copy of a deleted workspace, finished or not; `orphan: true` alone does not say that ([above](#the-copies-a-release-leaves)). Removing what is found is a separate, authorized action.

## Off-site backups

The off-site purge is the gate effect `tenant_offsite_purge_effect` (the control plane never starts `deploy.backup` itself). Request: `{action: 'purge', tenantId: <registry id>, requestId: <the deletion request id>, settleSeconds: 0..3600, dryRun?: bool}`; the gate checks `requestId` and the tenant against its deletion ledger (see Arming). It runs the backup package's `purge_tenant`: it lists current objects under `<id>/` and attempts to delete each one, waits `settleSeconds`, repeats the pass, then lists once more and fails with `offsite_not_empty` unless the prefix is empty. It refuses an empty id, a slash, anything outside `^[a-z][a-z0-9_-]{0,62}$` and `control-plane`. Only the separate prune key can delete completed objects. A missing prune key (the capture key is never a fallback) refuses the purge before any request (`offsite_purge_failed`). Unlike `prune`, `purge` does not deliberately keep any listed objects. The result is `{state: 'empty', first_pass_deleted, second_pass_deleted, delete_errors, remaining}`: counts only.

A real purge is refused with `deletion_disabled` unless the gate's own unit sets `LIWAN_TENANT_DELETION_ENABLED=true`, and asks the control plane for the permit `purge-offsite` once, before the first deletion. A dry run (`dryRun: true`) validates the tenant id and that the bucket settings are complete, then makes one read-only listing request with the prune key (a prefix no object has, under the tenant's own), deletes nothing and returns `{state: 'would_purge'}`; the preflight and the commit check run it, so a missing egress allowance (`offsite_unreachable`) or an incomplete key (`offsite_purge_failed`) stops the deletion before anything is committed. With a drill store root it checks instead that the root is a writable directory (`offsite_store_unwritable`; the network unit can write only in `tenant-telephony` and in the example `offsite-drill` path). If the control plane loses its lease, the connection ends, the gate stops the effect's process group and the effect (which turns SIGTERM into `authority_lost`) stops between two objects or during the settle wait.

The [OCI 7-day retention rule](environment-bringup.md#a44d-backup-bucket-policy) blocks deletion until seven days after each object's last modification, even while the rule is unlocked. The purge can delete objects past that window but leaves younger objects in place. The window's expiry does not delete them: retry the purge and confirm the prefix is empty. PDPL erasure text must not promise immediate off-site erasure or a deadline that the retention rule can prevent.

### The wait before the purge

A capture reads `retired` from the registry once, before its dump, and uploads much later. One that began just before access was stopped could upload after the purge had answered `empty`, and nothing lists that prefix again. So the control plane does not call the real purge until 25 hours after `stop_access` finished (`CAPTURE_DRAIN_SECONDS` in `tenant-deletion-run.ts`), measured on the database clock. No backup job lives longer than 24 hours, whatever its size (`MAXIMUM_JOB_SECONDS` in `deploy/backup/watch.py`): it is ended at that limit. When the purge runs, every such capture is over, and its final listing is the proof that the prefix is empty.

A job ended at the limit normally reports `stage_ceiling`. When the bucket refuses to abort its multipart upload, it reports a storage error instead and the parts already uploaded remain. The purge cannot see them; the bucket's lifecycle rule for uncommitted uploads is what removes them.

During the wait `purge_offsite` is `pending` with the code `captures_draining` and the end of the wait in its evidence (`until`). The step is looked at every 15 minutes, the request is not flagged stuck for it (the 24-hour rule counts only from the first attempt after the wait), and the final mail waits with it. A restarted worker or a retry does not shorten the wait, and no setting does. If the end of `stop_access` is not recorded, the step fails with `access_not_stopped` and nothing is purged. The dry runs of the preflight and the commit check do not wait.

The wait assumes that:

- every capture of a tenant runs through `python3 -m deploy.backup capture`, which is what puts it under the 24-hour limit;
- the host that captures reads the registry the control plane publishes. A host that holds a stale copy still sees the tenant as live and can start a capture later; the wait does not cover it.

The manual copy (`capture --kind candidate --db-name ... --filestore ...`) is also skipped (`retired`) for a retired tenant. A copy into the bucket is refused when `LIWAN_TENANT_REGISTRY_PATH` does not name a readable registry. Only a copy into a directory (`--store-root`) is still made without a registry, and no deletion purges that directory.

`python3 -m deploy.backup purge`, run by hand, does not have this wait. Run it only when access was stopped more than 25 hours ago.

To check workspaces that were deleted before this wait existed, list what is left under each retired tenant. The check only reads. Run it from `/opt/liwan/current` on the host that holds `/etc/liwan/tenant-backup.env`, with that file loaded (the capture key it uses cannot delete):

```
python3 -B - <<'EOF'
import json, os; from pathlib import Path; from deploy.backup.store import build_store
store = build_store(None, os.environ)
rows = json.loads(Path(os.environ['LIWAN_TENANT_REGISTRY_PATH']).read_text())['targets']
for t in sorted({r['tenantId'] for r in rows if r.get('retired')}):
    keys = store.list(f'{t}/'); print(t, len(keys), max((k.split('/')[2] for k in keys), default='-'))
EOF
```

Each line is the tenant, the number of objects and the newest capture time. Every deleted workspace must show 0; one that is still `deleting` may show more. Compare the names with the control database: `SELECT plan->'offsite'->>'prefix', deleted_at FROM tenant_deletion_requests WHERE state='deleted';`. The listing does not show the parts of an unfinished upload; list those with `oci os multipart list --bucket-name <bucket> --namespace-name <namespace>`.

## Telephony cell purge

`tenant_telephony_effect` with `operation: 'purge'` asks the telephony cell's agent to empty what the company left in the cell: `DELETE <agent>/internal/tenants/<tenantId>?database=<database>` with the cell's admin token. The request always carries `database` (the tenant's database name, `^[a-z][a-z0-9_]{0,62}$`); the schema refuses a purge without it and refuses it on every other operation. Its `requestId` is the deletion request id of the plan, which the gate checks against its deletion ledger (see Arming). Result: `{state: 'purged' | 'absent', cell_rows_deleted, queue_rows_deleted, sessions_deleted, recordings_deleted}`, or `{state: 'not_configured'}` when neither the agent address nor the token is set in the gate's environment (the step is recorded as skipped), or `{state: 'would_purge'}` for a dry run. One of the two missing, a non-http(s) address with credentials, a query or a fragment, or a token under 32 bytes or with whitespace is `telephony_settings_invalid`; an unreachable agent is `telephony_purge_unreachable`; a non-200 answer, a redirect (never followed) or a malformed body is `telephony_purge_failed`.

Like every deletion effect it is refused with `deletion_disabled` unless the flag is set in the gate's own unit (a dry run is not), and it asks the permit `purge-telephony` right before the request. A purge is still allowed after the company's own provisioning record was dropped (`operation: 'drop'`).

## Where the secrets live

The control-plane worker holds none of them, and neither does the docker-capable gate. The two purges run in a second instance of the gate, `liwan-effect-network@.service` (socket `/run/liwan-effect-network.sock`, no docker, no backup keyring), which reads `/etc/liwan/effect-network.env` (root-owned, mode 0600, the `EnvironmentFile=-` of that unit; `deploy/control-plane/effect-network.env.example`). The gate (`effect_gate.py`) passes a named list of its own environment (`EFFECT_ENV`) to the one effect that needs it and to no other, and every other variable stays behind. The deletion flag stays in `/etc/liwan/effect.env`, which both instances read.

| Effect | Variables (network gate environment only) |
| --- | --- |
| `tenant_offsite_purge_effect` | `LIWAN_BACKUP_S3_ENDPOINT`, `LIWAN_BACKUP_S3_REGION`, `LIWAN_BACKUP_S3_BUCKET`, the prune key `LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY` and `LIWAN_BACKUP_S3_PRUNE_SECRET_KEY`; for an acceptance drill, `LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT` (a filesystem store instead of the bucket) |
| `tenant_telephony_effect` | `LIWAN_TELEPHONY_AGENT_URL` (pbx-agent's private port as the host reaches it, never through the public edge) and `LIWAN_TELEPHONY_ADMIN_TOKEN` (equal to the cell's `PBX_ADMIN_TOKEN`) |

`deploy/control-plane/shared-worker.env.example` names none of them, and the deployment test `deploy/test_shared_worker_deployment.py` fails if it does; it also fails if the docker-capable unit names one. A host that still has them in `shared-worker.env` or `effect.env` is refused at the door: the worker (and any control-plane service) stops at startup with a named error, and the docker gate refuses every request with `network_secrets_present`. Move them to `effect-network.env` (A6.1d). **Do this before the release that delivers this change:** the unit installed from the previous release runs the new code as the `local` instance, so a host that still has a prune key in `/etc/liwan/effect.env` answers `network_secrets_present` to every effect (backups, provisioning, usage) from the first release on, until the keys are moved. Run the `grep` of A6.1d first; it must print nothing.

**Arming (the deletion ledger).** The secrets are out of the worker; the decision is tied to a record the worker cannot write. The gate keeps a ledger in `<state>/deletion-ledger/<tenantId>.json` (owned by `liwan-effect`, directory 0700, file 0600, written by the local gate instance only, read by both). An entry holds the `requestId`, the control tenant id, the `tenantId`, the `database`, the off-site prefix and the time the gate armed it, taken from the gate's own clock.

- Arm: in every scheduler pass while `LIWAN_TENANT_DELETION_ENABLED` is on, the runner asks the local gate to arm a request that is `deleting` (it passed its checks to get there; its entry may only have died unused), and a request that is `due` and not withdrawn once every pre-check of the preflight passes (`tenant_deletion_arm_effect`, operation `arm`; `status` and `disarm` also exist). A request blocked by a payment, a job or an undelivered notice takes none of the gate's seats. An ordinary deletion is clear at its `due` mark and is armed in the pass that follows it; one that was blocked starts its 72 hours when the block clears. The gate answers `already_armed` to a request that is armed and keeps its clock. The arm is audited as `tenant_deletion.armed`, once per entry: a pass that finds an entry with no event for the same request and `armedAt` (the audit write failed after the gate wrote the entry) writes it. When the gate has no free seat, every request it refuses in that pass (a `due` one at its preflight, a `deleting` one at the step it waits at) is stuck as `<step>:deletion_arm_limit` until a seat frees, and the pass goes on to the rest; the mark clears when the request arms. Any other refusal is logged and tried again on the next pass. Arming is refused in the network scope (`effect_scope_refused`).
- Disarm: the runner removes the entry of every request that is withdrawn (before or after access was stopped), `deleted`, or `deleting` with only `finish` left, audited as `tenant_deletion.disarmed`. A request can wait long at `finish` for an operator, and from there on nothing destructive is asked of the gate (`verify` is a dry run), so it gives its seat back and is not armed again; every step before `finish` keeps its entry and still needs it. This way, a request that will not run keeps no entry, and a finished deletion gives its seat back under the cap. The gate removes an entry only for the request that owns it.
- Wait: every real destructive request (both purges, every non-dry stage of the drop effect, storage `drop`, telephony `drop`) is refused until the entry is at least `LIWAN_TENANT_DELETION_ARM_HOURS` old (default 72, the length of the final hold `TENANT_DELETION_HOLD_HOURS`, which starts at the `due` mark, so a normal deletion sees no extra delay beyond the pass that arms it). An entry older than `LIWAN_TENANT_DELETION_ARM_TTL_HOURS` no longer counts: the runner arms the tenant again on its next pass, which restarts the clock.
- Bindings: the entry holds `tenantId`, `requestId`, `controlTenantId`, `database` and the off-site prefix, and a request must match what the effect binds, in addition to its own tenant:

  | Effect | Bound to the entry |
  | --- | --- |
  | Drop effect (every non-dry stage, `stamp_marker` included) | the plan's `requestId`, `controlTenantId` and `database` |
  | Off-site purge | `requestId`, and the off-site prefix equal to `tenantId` |
  | Telephony `purge` | `database` and `requestId` |
  | Storage `drop` | `database` only (its `requestId` is a storage claim id) |
  | Telephony `drop` | the tenant only |

  Inside the drop effect, two further checks keep a plan from naming another tenant's files: a local backup named by the plan is removed only when its store holds this tenant's directory and nothing else (`backup_tenant_mismatch`), and what is left of a restore copy is removed only when the gate's own restore record names a backup of this tenant (`restore_copy_unbound`). They are checks of the effect, not of the ledger.
- Cap: at most `LIWAN_TENANT_DELETION_MAX_ARMED` tenants (default 3) may be armed at once.
- Order of checks: schema, scope, the flag (`deletion_disabled`), then the ledger. With the flag off every real destructive request still answers `deletion_disabled`; arming works with the flag off, and dry runs ignore the ledger.

| Refusal code | Meaning |
| --- | --- |
| `deletion_unarmed` | No entry for the tenant, or the entry is past its TTL or was disarmed. |
| `deletion_arm_maturing` | The entry is younger than `LIWAN_TENANT_DELETION_ARM_HOURS`. |
| `deletion_binding_mismatch` | A key the effect binds (see the table above) differs from the entry. |
| `deletion_arm_limit` | Arming would exceed `LIWAN_TENANT_DELETION_MAX_ARMED`. |

A ledger that is a link, belongs to another account or is group- or world-writable is refused with `runtime_untrusted`. The runner asks the gate for the entry's `status` before it does anything that needs it: at the start of the identity gate (so before the first real `stamp_marker`, which the gate counts as destructive), before `stop_access` and again before `commit`. A deletion that is `unarmed` after the arm pass asked for it (alerting the vendor as `deletion_unarmed`, or as `deletion_arm_limit` when the gate was full) or still `maturing` (`deletion_arm_maturing`, quiet, looked at again after 15 minutes, and not subject to the 24 hour stuck rule: it alerts only when the gate still says `maturing` an hour past its own `matureAt`) is deferred. A request the arm pass has not yet had the chance to ask about (it was blocked a moment earlier) defers quietly as `deletion_unarmed` and is armed on the next pass. A `mismatch` (`deletion_binding_mismatch`) defers and alerts as stuck, so nothing is stopped or committed and the request stays withdrawable. A destructive effect that the gate still refuses with one of these codes after the commit fails its step and backs off like any other refusal.

Operator actions, on the host as root:

- See who is armed: `ls -l /srv/liwan/control/state/deletion-ledger/`, then `cat` an entry for its `armedAt` and `requestId`. This is a list, not proof. The worker holds the `liwan_control_app` role, so it can create a deletion request row and write the audit rows (`tenant_deletion.armed`, `tenant_deletion.disarmed`) that the console shows, and an armed tenant with a request in the console is not evidence that the customer asked. No signal outside the control database exists today that a person could trust against a compromised worker; the defences are the cap, the 72 hour delay, the operator's flag and the TTL.
- Remove an entry: `rm /srv/liwan/control/state/deletion-ledger/<tenantId>.json`. The tenant is unarmed from then on; the next pass arms it again, with a new 72 hour clock, if its deletion request is still `due` or `deleting`.
- Stop all real deletions at once: unset `LIWAN_TENANT_DELETION_ENABLED` in `/etc/liwan/effect.env`. It is checked before the ledger.
- Tune the three variables in `/etc/liwan/effect.env` (read by both gate instances); see [environment bring-up](environment-bringup.md) (A3.2, A6.1).

No alert fires when a tenant is armed yet; the operator finds out by looking at the directory. An out-of-band alert from the host checks is planned and not built.

**Residual risk.** A compromised worker can still arm any tenant and then wait out the delay; the defences are the cap, the operator's flag and a look at the ledger. It can always block deletions. Compromise of the `liwan-effect` account or of root defeats every option here. A withdrawn or finished request keeps its entry until the runner's next pass disarms it (or the TTL ends it, if the runner is down). A per-tenant approval by vendor staff, in a root-owned file, would be stronger but would make every customer deletion wait for staff; it was not chosen.

## Which gate serves which effect

The gate's command line says it: `--scope local` in the `ExecStart` of `liwan-effect@.service` and `--scope network` in `liwan-effect-network@.service`; the control-plane worker passes the same argument when it spawns the gate itself (local stack and tests, no `LIWAN_EFFECT_SOCKET`): `network` for the two purges, `local` for everything else. Spawn mode delivers the request and its scope to the gate only: the worker's `effectEnv()` passes none of the purges' settings or secrets (the bucket, the prune key, the drill store root, the telephony agent's address and token), by design, so in that mode the two purges cannot succeed (the off-site one answers `offsite_purge_failed`, the telephony one `not_configured`) and a tenant deletion stops at the preflight. The type of stdin never decides, because a child spawned from Node has a socketpair, not a pipe, and no mode serves every effect. It is an argument and not a variable on purpose: `EnvironmentFile=` wins over `Environment=` in systemd and `effect.env` is shared by both units, so an environment setting could change both. The scope check runs after the request schema check and before the deletion flag, and refuses with `effect_scope_refused`:

| Scope | Serves | Refuses |
| --- | --- | --- |
| `network` | `tenant_offsite_purge_effect` and `tenant_telephony_effect` with `operation: purge` | every other effect and every other telephony operation |
| `local` | every other effect, including the other telephony operations | the two purges |
| no argument (the unit installed before the scopes existed) | the same as `local` | the same as `local` |
| any other value | nothing | everything |

The local scope also refuses every request, before any effect, while its environment holds a secret of the two purges with a non-empty value (`network_secrets_present`; an empty `NAME=` line is not a secret, the same test as the worker's own start check). The network instance trusts only the state directories it writes in (`tenant-telephony` and `offsite-drill`, each a real directory owned by the effect account: a link or a foreign owner is `runtime_untrusted`, because systemd follows a link in `ReadWritePaths=`) and its unit hides the others (`credentials`, `backups`, `restore-registry` and the rest), so a request that reaches it cannot read them.

The worker reaches the network instance through `LIWAN_EFFECT_NETWORK_SOCKET` and never falls back to the main socket: with only the main socket configured the two purges fail with `effect_network_socket_missing` and no connection is made. The release drain waits for both instance templates. Before anything is committed, the preflight and the commit check each run a dry run of both purges through this socket (`would_purge`), so a missing network gate, a missing key, a refused scope or a gate holding the secrets defers the deletion with its code while the workspace is still withdrawable.

Network: `liwan-effect@.service` allows only loopback (`IPAddressDeny=any`, `IPAddressAllow=localhost`). The network unit ships the same two lines so a fresh install fails closed; the operator adds what the purges need in a host drop-in `egress.conf` (the bucket region's Object Storage ranges and the telephony agent's address, or `IPAddressAllow=any` on this docker-less unit, an accepted exposure). Add an OCI Audit alarm on object deletion in the backup bucket. Steps: [environment bring-up](environment-bringup.md), A6.1d.

## What is never touched

The reservation files under `<stateDir>/reservations/` (the tombstone that prevents reuse of the name), the registry row, the control-plane database and its backups, any database or directory whose name does not follow from the plan, `grace.json`, `unsettled-copies.json` and the rest of the release's state, the marks a release writes beside the copies (`filestore/.liwan-copies-*` and `public.liwan_release_copies` in the database `postgres`), `.restore-original-*` and `release-copies/` (only read), other tenants' prefixes in the bucket.

What a `deploy.restore` `prepare` or `upgrade` left on the host is not touched either. After a finished run that is the database `liwan_copy_<digest>`, its filestore and its state file. After a killed run it can be the decrypted artifact `.restore-copy-<digest>-*` in the state directory, the state file and a partial copy; after a failed or killed `upgrade` it is the copy and Odoo's log in such a directory. All of them keep the customer's data until `python3 -B -m deploy.restore discard --copy` is run for the tenant, which still works after the deletion. `python3 -B -m deploy.restore status` shows such a copy with `orphan: true` ([Restore one workspace on a shared host](../../deploy/OPERATIONS.md#restore-one-workspace-on-a-shared-host-deployrestore)).

## File removal inside the containers

The container-side module receives exactly one payload, built in one place (`tenant_drop_files.filestore_payload`): `{op, dataDir, name, requestId, dryRun, rootRequired}`. The module refuses any other key set. `dataDir` comes from `CONTAINER_DATA_DIR = '/var/lib/odoo'`, the value `deploy/shared/validate_odoo_config.py` requires of every shared and restore Odoo config and the one the other lifecycle effects use for `/var/lib/odoo/filestore/<database>`; a container without that directory refuses with `path_invalid` and never looks elsewhere.

## Dry run

`dryRun: true` runs every check of a stage and reports what it would do (`would_drop`, `would_remove`, `would_stamp`, `blockedBy`), changes nothing and asks no permit. The file stages run the same container-side resolution with `dryRun` set, so a wrong data directory, a link or a bad name is found without removing anything. The dry runs of `drop_database` and `remove_filestore` report the copies as well.

A clean dry run of all stages proves: the plan and its digest, every name guard, the identity (or the stamp-proven resume) of the tenant database, the marker of every restore copy, that every path resolves strictly under its root without links, and that each target is present or absent as reported. It does **not** prove: that the fence and `DROP ... WITH (FORCE)` will succeed (privileges, prepared transactions, replication slots), that a session or capture will not appear between the dry run and the real run, that `remove_filestore` will be allowed (while the database exists it reports `blockedBy: database_still_present` and the real run would refuse, so run the stages in order), or that the permit will be granted.

## Not proven locally

- A real bucket: versioning, object lock or cross-region replication keep earlier versions this purge cannot see; `list` shows current keys only.
- Production-size data: no timing, no large filestore, no large prefix on S3 (pagination was proven with a capped fake listing and the S3 client's own tests).
- The copies of a real release on a host: that the container's Odoo user can remove a complete `.pre`, whose owners `cp -al` keeps (it cannot remove one that a kill left partial, see "The copies a release leaves"), and that the effect account can list the state directory and read the copies marker of a real run.
- `docker compose exec` into `db`, `restore-db`, `odoo` and `restore-odoo`: the argument lists are tested, no container was started.
- Backup artifacts the control plane writes as `<backupRoot>/<id>.json` (`shared-backup.ts`) are not under `<stateDir>/backups/` and are not removed here.
- A real `drop` of a bucket and an IAM user: the OCI call shapes are read from Oracle's own SDK (`POST .../actions/batchDeleteObjects`, `GET/DELETE .../u` for multipart uploads), and are proven against the fake OCI in `test_oci_provision.py` and `test_tenant_storage_effect.py`, not against the account.

## Order of the steps and what the control plane gates (second review)

The runner calls these stages in this order: the identity gate (`verify`, then a dry run of every destructive stage and of the two network purges) in the preflight and again before `commit`; after `commit` the relay purge, then `remove_storage`, then `drop_database`, then the provider card deletion, then `remove_filestore`, `remove_restore_copies`, `purge_local_backups`, the off-site purge, `remove_side_files`, the registry rows and `finish`, which calls `verify` a last time. The relay purge, the storage removal and the card deletion are irreversible, so none of them precedes the commit, and the cards never precede the identity checks of `drop_database`.

`stamp_marker` is called by the runner only for a tenant created before `control_plane_state.marker_required_since` (written by the migration that introduced the marker requirement), only after its own dry run is clean, and its result and the plan digest are written to the audit trail and the step ledger. A newer tenant without a marker is a refusal (`marker_missing_needs_operator`) and nothing is written.

The TikTok relay's purge route (`DELETE /internal/tiktok/tenants/<tenant id>`) refuses (409 `tenant_active`) a tenant that is still enabled in the registry it reads, because the same token is held by every shared Odoo; the runner disables the target in `stop_access` before calling it.
