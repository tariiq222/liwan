# Shared SaaS Odoo effects (`tools/shared_saas_lifecycle`)

The physical-effect scripts the control plane worker runs for shared tenants. Each is a stdin/stdout JSON
program with a unit test; the worker adapters that call them are `apps/control-plane/src/shared/odoo-adapter.ts`
and `apps/control-plane/src/shared/admin-password-runner.ts`.

| Module | Purpose |
|---|---|
| `odoo_effect.py` | Provision one scratch Odoo database from a catalog solution and read it back. The database is a copy of the release's sealed tenant template (`deploy/release/tenant_template.py`, described in `deploy/release/README.md`), built first when it is missing; the copy gets its own `database.secret` and `database.uuid` before the policy is applied. A request may carry a founding payload (below). |
| `odoo_backup.py` | Back up and restore one tenant database and filestore. A backup is the one `deploy.backup.capture()` run while the shared Odoo keeps serving: one `candidate` artifact in the backup's own store at `<stateDir>/backups/<backupId>/store/`, beside `reservation.json`. The effect only supplies the compose transports (dump and table listings through `db`, the referenced files through `odoo`). No constant limits the size of a workspace or the time of a stage: a stream is bounded by the sizes the source or the authenticated manifest states and by the free disk, and is stopped when nothing has moved for 20 minutes (`deploy/OPERATIONS.md`, "Size, disk and time"). `reconcile` removes the plaintext directory a killed attempt left. A finished restore leaves its receipt at `<stateDir>/restore-effects/<requestId>.complete`: the identity of the approved restore (approval, backup, job digest, manifest digest, target database) and the inventory of the restored target, one row per attachment, so the receipt grows with the workspace and no reader limits its size. `subscription_effect.py` uses the restored target only when the whole receipt parses and its identity equals the request's. |
| `subscription_effect.py` | Observe and reconfigure a tenant against its subscription; missing modules are installed, none is ever uninstalled. `observe` is read-only and asks for no permit. Its optional `quiet: true` first looks once for running effect containers of the whole project (other observations excepted) and answers `runtime_writer_present` instead of reading while one runs. The schema refuses `quiet` on `reconfigure`. |
| `admin_password_effect.py` | Set the tenant administrator password for one accepted invitation. |
| `tenant_status_effect.py` | Set the tenant profile status (`active` or `suspended`) so a suspended subscription stops the tenant's users. |
| `tenant_drop_effect.py` | Final deletion of a tenant workspace in separate idempotent stages (see `docs/operations/tenant-deletion-effects.md`). `tenant_drop_files.py` is its stdlib-only file removal, also run inside the Odoo containers. |
| `provision_cleanup_effect.py` | Remove what one failed provision left behind, so the same database name can be reserved again and the project gate is free (see "Provision cleanup effect"). |
| `tenant_storage_effect.py` | Provision one tenant's object storage: bucket, IAM user, policy and secret key on OCI, wired into the tenant's `fs.storage` record (see "Tenant storage effect"). Its `drop` removes the same resources of a tenant being deleted. `oci_provision.py` is the OCI side, run only inside the one-shot `tenant-storage` container. |
| `tenant_deletion_arm_effect.py` | `arm`, `disarm` and `status` of the gate's own deletion ledger (`deletion_ledger.py`, `<stateDir>/deletion-ledger/<tenantId>.json`): the gate's record that one tenant's deletion may run, written with the gate's clock, in the local instance only. |
| `demo_effect.py` | `clone`, `rotate_credentials`, `extend` and `drop` of one disposable 24-hour demo database (`liwan_demo_<12 hex>`), cloned from the sealed golden demo template (`deploy/release/demo_template.py`). A missing template is built lazily under an advisory lock on `<stateDir>/demo-template.lock`, which only `init-host.sh` creates (shared with `deploy/release/demo_template.py build`), and writes `{"progress":true}` lines meanwhile; a missing base tenant template is refused with `demo_template_failed`, never built here. It never takes `runtime-gate` and refuses `runtime_busy` while another effect holds it. |
| `tenant_backup_effect.py` | The scheduled capture (`deploy.backup.schedule`) of one workspace, run now: request `{schemaVersion: 1, tenantId, requestId}`, `{"progress":true}` lines while it moves, then `{"state":"captured","capturedAt"}` or one `error_code`: `workspace_held`, `backup_in_progress`, `workspace_not_bound`, `workspace_retired`, `storage_insufficient`, `artifact_stalled`, `stage_ceiling`, `artifact_limit`, `object_storage_unsupported`, `provider_unavailable` or `backup_failed`. Same settings, store, class and locks as the scheduled run; no prune, no schedule state or report. A stop ends the capture and its upload and removes `<work root>/on-demand`. Only in the gate's `backup` scope (`deploy/OPERATIONS.md`, "On-demand backup of one workspace"). |
| `effect_gate.py` | The only entry to the effects above (see below). |
| `effect_schema.py` | The gate's per-effect request schemas: allowed keys, exact types, strict identifier patterns. |
| `scratch_effect.py` | Scratch-only driver used by the plans acceptance test. |
| `catalog_source.py` | Re-export of the registered catalog source resolver from `tools/liwan_cli`. |

## Founding payload of a provision

`odoo_effect` takes an optional top-level `founding` object: `supportAccount` (`name`, `login`), and optionally `profile` (company
profile fields) and `logo` (`contentType`, `dataBase64`). `effect_schema.py` owns the fields and their limits.

- `job.foundingSha256` is present exactly when `founding` is: the SHA-256 of its canonical JSON (UTF-8, sorted keys, separators `,` and
  `:`, no ASCII escaping). The effect recomputes it before the first permit. `test_odoo_effect.FoundingTests` holds a fixture with its
  digest that the control plane must reproduce.
- `observe` needs the same `founding` as `apply`: the digest is part of the job, and a job with the digest and no payload is refused. The
  control plane therefore keeps the payload, logo included, until its last observation of the provision.
- The `admin` stage creates the team account (`_liwan_ensure_support_account`) and writes the profile and logo
  (`_liwan_apply_founding`) in the transaction that writes the administrator. The values travel only on the standard input of that
  shell. The observation checks the account's state and carries no founding value.
- A profile value or logo that Odoo refuses is skipped and does not fail the job. The result of `apply`, the `.complete` file and a verified
  observation then list its name in `foundingSkipped` (names from `FOUNDING_SKIPPABLE`, never a value; an empty list when nothing was
  skipped).
- A payload the schema refuses (an unknown key, a wrong type or size, a control character, a team login equal to the administrator's)
  refuses the whole request before anything is reserved.

Without `founding` the workspace has no team account, and the result and the `.complete` file have no `foundingSkipped`.

## On-demand tenant backup: known limit

`tenant_backup_effect` reports progress for every block it copies, hashes or dumps, every uploaded part and every file downloaded from an external
bucket. The archive step reports only after each whole file, so one file stays silent until it is written. The worker ends a capture that says nothing for
30 minutes (`CAPTURE_SILENCE_MS` in `apps/control-plane/src/shared/odoo-adapter.ts`), before the gate's own 45 (`SILENCE_LIMIT`). At an assumed local disk
speed of 100 MiB/s, only a single file above about 175 GiB takes that long. The operator then sees `shared_effect_timeout`; the scheduled copy has no
silence limit and still covers the workspace.

## Provision cleanup effect

`provision_cleanup_effect.py` (`clean_up`, `local` scope only) is the one supported way to remove the leftovers of a provision that failed
half-way. The operator asks for it with `operation-retry --clean-up` (`deploy/control-plane/OPERATIONS.md`). The worker builds the request
from the job row: the job, its digest and business key, the attempt, its fence, the control tenant, the host and, for a founded job, the
execution proof with the proof's own fence. Nobody types a database name, and only the job's own `liwan_scratch_<32 hex>` name is accepted.

Everything runs under the project's runtime lock, in this order. A run that stopped at any point is finished by the next one:

1. the database;
2. the filestore directory;
3. the credential file, `<stateDir>/credentials/<database>.json`;
4. the classification file, `<stateDir>/classifications/<database>.json`;
5. the interrupted write of a founded job, `<stateDir>/founding-executions/<database>.pending`;
6. the reservation, `<stateDir>/reservations/<database>.json`, which is the proof that the steps before it belong to this attempt;
7. the runtime gate, which moves to `<stateDir>/runtime-gate-history/<attemptId>` and is not erased.

The founding admission and its `.stopped` receipt stay. Before its first change the effect asks for one permit, `{"permit":"clean-up"}`, and
takes only the exact answer `{"proceed":true}`, also for a founded job. It then proves everything again. When nothing is left it asks for no
permit and every step reports `absent`. `dryRun: true` runs the same checks and reports what would go. The control side never sends it.

| Code | Meaning |
|---|---|
| `provision_completed` | The `.complete` file exists: the workspace was built. It is never removed here. |
| `provision_attempt_mismatch` | The gate, the reservation or the `.pending` record belongs to another attempt. |
| `provision_gate_unreadable` | The gate is there and its `owner.json` is missing or cannot be read. |
| `provision_unreserved` | Something is left and no reservation of this attempt proves whose it is. |
| `state_unreadable` | Reading `.complete`, the gate or its owner, the reservation, `.pending`, the credential or the classification failed with anything but "not found". It is not taken as absent, and nothing changes. |
| `runtime_requires_intervention` | Another effect holds the runtime lock. |
| `runtime_writer_present` | An effect or template container, an SQL statement or a filestore copy still works on the database. |
| `writer_observation_invalid` | The check for live writers gave no clear answer. |
| `database_still_present`, `files_still_present` | A removal was reported done and the thing is still there. |
| `filestore_ambiguous`, `path_invalid`, `path_symlink` | The path is not the plain directory or file it must be. |
| `authority_lost` | The control side did not give the permit, or the effect was stopped. Ask again. |

The remaining codes name the command or the input that failed. Anything else is `provision_cleanup_failed`.

Limits:

- Copies a release made of the half-built database are neither removed nor reported: the database `liwan_pre_<hash>` and the filestore
  directory `<database>.pre`. They stay until the release prunes them. A rollback in that window brings the database back without its
  reservation, and the cleanup then refuses it as `provision_unreserved`.
- The `filestore/` root of the Odoo volume is required only while the job's database exists: without the root the cleanup refuses `path_invalid`
  and changes nothing. A failure that left only the gate, a torn reservation or a reserved attempt that failed before the clone is cleaned
  without the root.
- If a cleanup stops right after the database drop and `filestore/` is gone at the rerun, the rerun reports the filestore absent and removes the
  reservation. If that directory comes back later, the next provision of the same name stops on `existing_target_refused` (the control plane
  shows `shared_effect_unverified`) and the cleanup of that attempt refuses `provision_unreserved`. Only then does the operator remove the
  leftover directory `filestore/<database>` by hand, after checking that no database of that name exists, and ask for the cleanup again.

## Tenant storage effect

`tenant_storage_effect` (operations `ensure`, `verify`, `rotate` and `drop`) keeps no
state of its own: OCI (resources, key ids and ages) and the tenant's `fs.storage` records (`tenant_files`, and `tenant_files_next`
during a rotation) are the truth, and every call reconciles them, so a repeated or interrupted call is safe. One operation per
tenant at a time (an advisory lock file in the effect-owned `tenant-storage` state directory, created by `init-host.sh`; a second call answers `operation_in_progress`).

`drop` is the other direction of `ensure`, and it belongs to this effect: the tenant deletion runs it as its own step before the
database goes (`remove_storage` in `docs/operations/tenant-deletion-effects.md`). It empties the tenant's bucket, aborts the incomplete
multipart uploads that would keep it non-empty, deletes it, then deletes the keys, the user's group memberships and the IAM user of that
name, plus the policy and the group in the `per_tenant` mode; the `fixed` policy and group serve every tenant and are never deleted.
Memberships go in both modes, because OCI refuses to delete a user that still belongs to a group (409) and a tenant provisioned under
`per_tenant` keeps its member group after the mode changes. Every step treats "already absent" as done, so a resumed deletion finishes
what an earlier run started. The object batch goes to `POST
/n/<namespace>/b/<bucket>/actions/batchDeleteObjects` (`{"objects": [{"objectName": ...}]}`, answered `deleted` and `failed`; a `failed`
entry is accepted only with status 404).

A finished `drop` (`state: removed`) writes `<tenant-storage>/<tenantId>.dropped` in the state directory, while it still holds the tenant
lock. From then on `ensure`, `verify` and `rotate` refuse with `authority_lost` and create nothing: a run claimed before the deletion
disabled the tenant cannot bring a bucket, a user or a policy back. Clearing the marker is an explicit re-provision the operator starts, a
documented admin action (remove the file, then `ensure`); a new workspace gets a new tenant id and never shares the marker. A `drop`
itself stays allowed, so a resumed deletion finishes.

Before reading the tenant's `fs.storage` record, a `drop` asks whether the database still exists: a database that is gone is not read at
all (the OCI names come from the tenant id), and any other failure of the observation is raised rather than read as "gone", because that
would skip the `bucket_mismatch` check over a stale record that points at another bucket.

| Answer | Meaning |
|---|---|
| `result` with `state: pending_key`, `stage`, `retryAfterSeconds` | the key is stored but a new OCI key needs about 7 minutes; call `verify` (or `ensure`) again after that. No call waits |
| `result` with `state: active`, `stage: verified` | a real write and read through the stored key worked; only now is the storage the attachment default |
| `result` with `state: emptying`, `stage: objects_removed`, `objectsDeleted`, `retryAfterSeconds` | a `drop` spent its budgets and the bucket still holds more (the object drain stops at 60 s, the whole pass ends at 100 s and its calls never outlive it, all inside the effect's 120 s container timeout) or aborted its cap of 200 uploads; the next call continues |
| `result` with `state: removed`, `stage: resources_removed`, `objectsDeleted`, `keysDeleted` | a `drop` emptied the bucket and removed every resource of this tenant |
| `error_code` | `oci_refused`, `oci_unreachable`, `key_not_valid` (not working 15 minutes after issue), `store_failed`, `limit_reached`, `bucket_mismatch` (the stored record names another bucket: never overwritten), `bucket_still_present` (a `drop` that deleted the bucket and then still saw it), or an effect code (`request_invalid`, `operation_in_progress`, `authority_lost`, `script_failed`) |

Stages: `key_stored` (pending), `verified` (active), `objects_removed` (emptying) and `resources_removed` (removed). The control plane records the answer on the tenant's row (`requestId` is the id of one
run, a fresh uuid per run). The request carries no resource name: the container derives `lw-<24 hex>` from an HMAC of the tenant id with the
naming key, and uses it for the bucket, the IAM user and (per tenant) the group and policy. Policy mode `OCI_POLICY_MODE`:
`per_tenant` (default; one group and one policy per tenant, `target.bucket.name = '<bucket>'`) or `fixed` (one shared policy comparing
`request.user.name` with `target.bucket.name`; unproven on the real account, test it there before relying on it).

The secret key is readable only when OCI creates it. It travels in memory from the container's stdout to the stdin of the Odoo
script that writes `fs.storage`, and is in no answer, log or exception (tests prove it); the gate relays this effect's stdout to the worker.

Who calls it: the shared worker of the control plane (`apps/control-plane/src/shared/tenant-storage.ts`), in a loop of its own beside the job loop
(one run at a time, so a run never holds back a backup, restore or reconfiguration), off unless `LIWAN_TENANT_STORAGE_ENABLED=true`. It adds a `tenant_storage` row for each enabled SaaS tenant whose onboarding is active and
runs `ensure`; a `pending_key` answer schedules `verify` after `retryAfterSeconds`; failures back off (1 minute doubling to an hour) and stop
after six failed runs since the last `active` (a pending answer does not clear the count), until an operator asks again. An operator reads or requests work at `GET`/`POST /v1/shared/tenants/<id>/storage`
(`operation`: `rotate` or `ensure`, with a `reason`; each request is audited as `tenant_storage.requested`; a rotation of a tenant that never stored a key answers 409 `tenant_storage_not_ready`). The product (`odoo-addons`, `apps/web`) does not depend on it, and a tenant outside
SaaS gets no row and keeps local storage.

What bring-up must provide (nothing here edits Compose or host files):

- A compose service `tenant-storage` (profile-gated, never started by `up`), with `logging: driver: none`: the container prints the new secret key on its stdout (the one moment it can be read), and the default `json-file` driver would write it to the host disk: the image that holds this repository's `tools/` and the
  `openssl` binary, entrypoint `python3 -E -s -B -m tools.shared_saas_lifecycle.oci_provision`, `stdin_open` off (the effect pipes the
  request), no published port, on an internal network whose only route out is an allowlist forward proxy (`HTTPS_PROXY`) that permits
  CONNECT to `identity.<home region>.oci.oraclecloud.com:443` and `objectstorage.<region>.oraclecloud.com:443` and nothing else.
- Environment (settings only, no secret): `OCI_TENANCY_OCID`, `OCI_USER_OCID` (the dedicated provisioning user, used for nothing else),
  `OCI_FINGERPRINT`, `OCI_COMPARTMENT_OCID`, `OCI_REGION` (`me-jeddah-1`), optional `OCI_HOME_REGION` (IAM writes go to the home
  region), `OCI_NAMESPACE`, `OCI_POLICY_MODE`.
- Two files, never environment variables, mode 0400 and owned by the container user: `/run/secrets/oci_provision_key` (the API signing
  key; `OCI_KEY_FILE` overrides) and `/run/secrets/oci_naming_key` (random bytes, kept for the life of the deployment: changing it
  changes every name; `OCI_NAMING_KEY_FILE` overrides). The container refuses a file that group or other can touch.
- The shared Odoo must reach `<namespace>.compat.objectstorage.<region>.oraclecloud.com` (add it to its egress allowlist), and the
  OCA `fs_storage`, `fs_attachment` and `fs_attachment_s3` addons must be installed in the tenant database.

The provisioning identity can mint a key for any tenant and delete any bucket; an OCI Audit alert on IAM operations and bucket
deletion is a condition before production, and the backup target belongs to another compartment under another identity.
Its own grant is `manage policies in compartment id <the storage compartment>` (the bucket compartment, `OCI_COMPARTMENT_OCID`),
never the tenancy root: each tenant's policy is created there, and a tenancy-level grant leaves `ensure` answering `oci_refused`.

## Effect gate

`python3 -E -s -B -m tools.shared_saas_lifecycle.effect_gate` supervises one effect per connection, so the networked
worker needs no docker access. systemd starts it per socket connection as the `liwan-effect` account; local stacks and
tests spawn it with `--scope` and their own stdin and stdout. Wire protocol, JSON lines on stdin and stdout:

- in line 1 `{"effect": "<module name>"}` from the fixed map of the effects (`EFFECTS` in `effect_gate.py`); in line 2 the request (at most 65536
  bytes, 1 MiB for `odoo_effect`, whose founding payload may hold a logo; no `config` field, matching the effect's schema in `effect_schema.py`: only the keys the control plane sends,
  exact types and sizes, a strict full-match pattern for every identifier, and no `/`, backslash, NUL or `.`/`..`
  value outside the named free-text fields (names, logins, the password, the issuer, the founding profile), the founding logo and the data-only
  `compiler_version`, which is an integer or an ASCII label of at most 64 characters with at most one `/` and
  every `/`-separated part starting with a letter or digit; anything else is `request_invalid`
  and no effect starts). The gate adds `config` from the file named by its own `LIWAN_SHARED_RUNTIME_CONFIG`, except in the `backup` scope,
  whose effect uses none of it.
  Later lines, such as `{"proceed": true}`, go to the effect.
  The peer keeps the connection open until the final line: stdin EOF means it hung up.
- out: the effect's lines unchanged, then `{"exit": <code>}` (128 plus the signal number when a signal ended it).
- refusal: `{"error_code": <code>}` then `{"exit": 2}`, with `request_invalid`, `effect_unknown`, `config_forbidden`,
  `runtime_unconfigured`, `runtime_invalid`, `runtime_untrusted`, `effect_scope_refused`, `network_secrets_present`, `deletion_disabled`, `deletion_unarmed`,
  `deletion_arm_maturing`, `deletion_binding_mismatch`, `deletion_arm_settings_invalid` or `effect_start_failed`. The drop effect adds, inside its
  own stages, `backup_tenant_mismatch` and `restore_copy_unbound` (below).
- trust rule: the config file, `composeFile`, `envFile` and all their ancestor directories belong to root or the gate's
  account and are not group or other writable; `stateDir` may be group-writable only with the sticky bit and its effect
  subdirectories belong to the gate's account and are not writable by group or other (`backups` is 0750: the worker
  reads manifests there and cannot write; `classifications` is 0755). A real `tenant_drop_effect` run (`dryRun` not `true`), a real
  `tenant_storage_effect` `drop`, a real `tenant_offsite_purge_effect` and a real `tenant_telephony_effect` `drop` or `purge` also need
  `LIWAN_TENANT_DELETION_ENABLED=true` in the gate's own environment: all destroy a tenant's resources.
- armed ledger: after the flag and the trust rule, every one of those real requests also needs the gate's own entry for its tenant in
  `<stateDir>/deletion-ledger` (written earlier by `tenant_deletion_arm_effect` `arm`, never by the caller): `deletion_unarmed` when there is none
  or it is past its TTL, `deletion_binding_mismatch` when the request's `database`, deletion `requestId`, control tenant id or off-site prefix differ
  from the entry's (the storage `requestId` and the telephony `drop` are not bound), `deletion_arm_maturing` until `LIWAN_TENANT_DELETION_ARM_HOURS`
  (default 72) have passed on the gate's clock. The entry dies after `LIWAN_TENANT_DELETION_ARM_TTL_HOURS` (default the delay plus 14 days) and at
  most `LIWAN_TENANT_DELETION_MAX_ARMED` (default 3) are live at once (`deletion_arm_limit` on the arm); a malformed setting is
  `deletion_arm_settings_invalid`. The arm effect is `local` scope only and works with the flag off; dry runs never read the ledger; the network
  instance only reads it. A link, a foreign owner or a group-writable entry or directory is `runtime_untrusted`.
  The destructive set is what is left after the listed safe operations (`SAFE_OPERATIONS`: storage `ensure`, `verify`, `rotate`; telephony `ensure`,
  `verify`, `suspend`, `resume`), so an operation added to the schema is a deletion until it is classified; the drop effect and the off-site purge
  have no safe operation. A test keeps every effect and operation classified.
- the drop effect binds what the ledger cannot: `purge_local_backups` refuses (`backup_tenant_mismatch`) any listed backup whose
  `backups/<id>/store/` does not hold exactly this plan's tenant directory (the backup effect captures into `store/<tenant id>/candidate/<stamp>/`;
  the reservation holds no tenant), before it removes any of them, and a missing backup is done. `remove_restore_copies` proves every copy before
  it removes any: a copy whose database exists must carry this tenant's marker; a copy whose database is gone is finished by name only when the
  gate's own record `restore-effects/<name>.json` names (by `backupId`, the one fact it holds) a local backup of this tenant, or when nothing of it
  is left; anything else is `restore_copy_unbound`. The record is removed last so a resumed run still has it.
- scope: `--scope local|network|backup` on the gate's command line says which effects this instance serves (never the environment, which an
  `EnvironmentFile=` line could override). `network` serves only `tenant_offsite_purge_effect` and the `purge` operation of
  `tenant_telephony_effect` (the two that need the network and hold their own secrets) and trusts only the `tenant-telephony` and
  `offsite-drill` state directories (a link or a foreign owner there is `runtime_untrusted`); `backup` serves only `tenant_backup_effect` and reads no
  runtime config; `local` serves everything else. `local` and `backup` refuse to run while their
  environment holds one of the network purges' secrets with a non-empty value (`network_secrets_present`); no argument is `local` (the unit installed before the scopes
  existed has none, and it is the docker unit), whatever stdin is: a gate the worker spawns gets `--scope` explicitly from `effect-channel.ts`, and no
  mode serves every effect; any other value serves nothing. A request outside the scope is refused with `effect_scope_refused` after the schema check and before the deletion flag.
  systemd runs the scopes as three socket-activated instances, `liwan-effect@.service` (docker, loopback only),
  `liwan-effect-network@.service` (no docker) and `liwan-tenant-backup-now@.service` (root without docker, one connection at a time). The two purges'
  secrets and the backup's settings pass from the gate's environment to their own effect only (`EFFECT_ENV`).
- the effect runs with an explicit minimal environment in its own process group; on hang-up or SIGTERM the group gets
  SIGTERM, then SIGKILL after 60 seconds.

Run the unit tests from the repository root:

```sh
python3 -B -m unittest discover -s tools/shared_saas_lifecycle -p 'test_*.py'
```

The opt-in Docker lifecycle stack (compose project, Caddy edge, vendor Odoo/web, browser journeys, fault and
restore acceptance) was removed when the vendor console moved to `apps/vendor-admin` and every vendor call began
to require an account session. Its recipe and dated evidence stay in Git history and in
`docs/verification/shared-first-tenant-acceptance.md` and `docs/verification/shared-restore-acceptance.md`.
A replacement live stack must serve `apps/vendor-admin` on a vendor host and sign in with the control plane
account model (see `apps/vendor-admin/README.md` and `tools/vendor_admin_local_check.mjs`).
