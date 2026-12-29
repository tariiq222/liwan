# Recovery keys: the escrow bundle

Scope follows the [approved host roles](environment-bringup.md#liwan-topology): company/primary CP on ARM, customer
runtime/executor on production x86, on-demand isolated test/acceptance on staging x86. Keep independent recovery scopes and
least-privilege access for each. The collector below reads the **current co-located configuration layout**; it neither
splits that layout nor proves that all three target roles have recoverable files/configuration. Do not install every
CP key on customer hosts merely to satisfy this collector. Inventory the required material by role, back up the necessary
DB/files/config encrypted to existing Riyadh storage, escrow keys independently and rehearse each restore before relying
on the new topology. The public demo planned beside the website at OVH uses disposable DB/files excluded from permanent
backups; never clone or migrate them. Conversion creates a clean paid Saudi workspace. Only registration email/mobile and
demo-source identification go to ARM CRM through a scoped API. Existing broader intake/lifecycle code is not this target.
Commercial/company/customer/primary-CP recovery material stays Saudi-only. No resource or transfer is authorized here.

A backup artifact is encrypted, and a restored control database is useless without the rings that seal its stored values. If the host is lost, the keys on it are lost too. `deploy/recovery_bundle.py` collects the whole recovery set into one passphrase-encrypted file, kept off the host, and proves that file can open a real backup.

Status: implemented and covered by offline tests (`deploy/test_recovery_bundle.py`, real `openssl`, no server). The bring-up item `post-run-recovery-record` reads the verification record and compares its fingerprints with the keys now on the host (`environment-bringup.md`, row A6.1e). `verify` proves the bundle opens a backup; `restore-keys` (below) writes its keys back onto a rebuilt host. Neither has been run on a staging or production host. `restore-keys` is covered by offline tests only and is not yet drilled on a host.

## What the bundle holds

The set is collected by name. Export refuses when any item is missing, blank or still a `REPLACE_WITH` or `change-me` placeholder, and the error names the item, never a value.

| Item | Where export reads it |
| --- | --- |
| Backup key ring (every key file of every ring below) and the current key id | `LIWAN_BACKUP_KEYRING_DIR` and `LIWAN_BACKUP_KEY_ID` in the release config `/etc/liwan-release/<environment>.env`, plus the same two variables in `/etc/liwan/tenant-backup.env` (scheduled tenant backups), `/etc/liwan/effect.env` (console backups), `/etc/liwan/shared-worker.env` and `/etc/liwan/control-backup.env` (control-plane database backups) when those files exist and name a ring. A file that is absent is skipped; one that is a link or cannot be read is refused. The control-plane backup scheduler's environment has no fixed path (it is the scheduler's own private environment): when it is not one of the files listed here, name it with `export --ring-env-file <absolute path>` (repeatable). A file named that way must exist and name a ring, or export refuses |
| `LIWAN_SECRET_KEYS`, `LIWAN_SECRET_KEY_ID` | the shared env file named by `LIWAN_SHARED_ENV_FILE` |
| `AI_KEY_ENCRYPTION_KEYS`, `AI_KEY_ENCRYPTION_KEY_ID` | the shared env file (restoring a tenant needs every key id its AI provider-key ciphertext names) |
| `AI_TOKEN_KEY` | the shared env file (it opens the AI tokens already stored in conversations; a new value leaves them unreadable) |
| `ADMIN_SECRET_KEYS`, `ADMIN_SECRET_KEY_ID`, `PAYMENT_TOKEN_KEYS`, `PAYMENT_TOKEN_KEY_ID` | the control env file named by `LIWAN_CONTROL_ENV_FILE` in the shared env file |
| `control-db-password`, `control-db-owner-password`, `control-db-app-password` | the directory named by `LIWAN_CONTROL_PRIVATE_DIR` in the shared env file |
| `oci_naming_key` | the file of that name in the directory named by `LIWAN_TENANT_STORAGE_FILES_DIR` in the shared env file (generated once and never replaced: a new value renames every tenant's bucket, IAM user and policy) |
| Release proof signing key | the file named by `LIWAN_RELEASE_PROOF_KEY_FILE` in the release config |

Each ring is checked as the services read it: `id:secret` pairs, ids of `[a-z0-9_-]{1,32}`, secrets of at least 32 bytes, no repeated id, and the current id inside the ring. Each backup keyring is opened with the same code the backup pipeline uses, so a directory that is not mode 0700 or a key file with a wrong mode is refused. The bundle keeps the union of the backup rings and records which source named which key ids. Two rings that give one key id different content are refused, because artifacts sealed under that id could not all be opened. Tenant, console and control-plane backups can use a different ring from the release config, which is why every source is read. A scheduler that seals with a ring none of the listed files names, and that is not given with `--ring-env-file`, yields a bundle that cannot open the artifacts the scheduler captures. Key material is carried as bytes (base64 inside the bundle), so a key file that is not text is kept exactly and is never printed.

Not in the bundle, on purpose: secrets that are shared between processes or issued by a provider and can be replaced without losing data. They are `CONTROL_SERVICE_KEY`, `CUSTOMER_COMMERCIAL_SERVICE_KEY`, `INTERNAL_EFFECT_KEY`, `AI_SERVICE_TOKEN`, `LIWAN_AI_USAGE_KEY`, `LIWAN_SESSION_KEYS` and `LIWAN_SHARED_PROXY_TOKEN` (rotate by restarting the processes that hold them), the database role passwords of the tenant database and of the AI role (the roles are not in a dump, and a new volume gets new ones), the control CA and TLS keys (re-issued), and the credentials of outside providers: the backup bucket access keys, Moyasar, Authentica, the SMTP and mail relay passwords, the Telegram bot token, and `oci_provision_key` (the OCI API signing key, re-issued in the OCI console).

## Bring-up step

Do this once the keys exist, before the first customer, and again whenever the section below says so. Run it on the host as root.

1. Export. The command prompts for the passphrase twice (at least 16 bytes; use a long passphrase, because the bundle can be attacked offline):

   ```sh
   python3 -B -m deploy.recovery_bundle export --environment production --output /root/recovery-bundle.enc \
       [--ring-env-file <the control-plane backup scheduler's env file>]
   ```

   Give `--ring-env-file` for the control-plane backup scheduler's environment file whenever it is not one of the paths in the table above.
   The output file is new (an existing file is never overwritten) and mode 0600. On a volume that cannot hard-link (FAT or exFAT, such as a USB drive) it is created and written in place instead. For a script, pass `--passphrase-fd N` to read the passphrase from an inherited file descriptor. It is never an argument and never an environment variable. The bundle names the environment it was exported for.
2. Store the bundle by the storage rule below, then remove `/root/recovery-bundle.enc` from the host.
3. Download one real backup artifact of each of two sources from the bucket: a tenant, and `control-plane` (that database is what `ADMIN_SECRET_KEYS` and `PAYMENT_TOKEN_KEYS` protect, so the bundle must be shown to open it too). The `control-plane` artifact must be sealed with the scheduler's ring: the `key_id` in its `manifest.json` must equal `LIWAN_BACKUP_KEY_ID` in the scheduler's env file. The kind does not tell a scheduler capture from a release capture, because a release also captures the control plane as `hourly`. If the scheduler and the release config name the same ring, any `control-plane` artifact proves it. If their key ids differ, the id tells them apart. (The same id with different content in the two rings is already refused by `export`.) The record carries `artifacts.control-plane.key_id` and `backup_sources` (each source's current id and key ids), so the two can be compared afterwards. For each: its `manifest.json` and `artifact.tar.enc`, both from the same `<source>/<kind>/<stamp>/` prefix, into one directory. (`deploy.backup fetch` is not used here: it needs the host keyring and writes the decrypted tree.)
4. Prove the bundle opens it; run `verify` once per artifact. Copy the bundle back for the run, then remove it again. `--work-dir` must be an existing, empty directory (mode 0700, yours) on a disk, not in memory:

   ```sh
   install -d -m 0700 /var/tmp/recovery-work
   python3 -B -m deploy.recovery_bundle verify --bundle /root/recovery-bundle.enc \
       --artifact /root/fetched-artifact --work-dir /var/tmp/recovery-work
   ```

   `verify` reads no host env file and no keyring. It rebuilds the backup keyring from the bundle in a private scratch directory (in memory where the host has `/dev/shm`; only the bundle's own small key material goes there), authenticates the manifest, decrypts the archive, checks the digests and the inner manifest, extracts it in `--work-dir`, and removes everything it wrote there. The work directory needs free space for about three times the artifact size (the ciphertext copy, the decrypted archive and the extracted tree exist together at the peak). SIGTERM, SIGHUP and Ctrl-C stop the run with one line, exit 2, and the same cleanup; a signal that arrives while the files are being removed waits until the removal is done, so a second Ctrl-C cannot leave a half-removed tree. A signal that was ignored when the command started (`nohup` ignores SIGHUP) stays ignored. Only SIGKILL or a power loss can leave decrypted data in `--work-dir`; delete it by hand.
5. On success it writes the verification record (it adds the artifact to the record of the same bundle, see below) and exits 0. Any failure exits 2 and writes no record.

### Drill on another machine

Run `verify` on a laptop or a scratch host with `--no-record`. Nothing is written to the fixed record path, so the run proves the bundle and the artifact but produces no bring-up record. Only a run on the host, against that host's record directory, writes the record.

### The verification record

Fixed path: `/var/lib/liwan-release/recovery-key-verification.json` (constant `VERIFICATION_RECORD_PATH` in `deploy/recovery_bundle.py`), mode 0600; it is the only place a record is written, and where the bring-up item `post-run-recovery-record` looks. The directory must already exist; `verify` does not create it. The record holds no secret:

```json
{
  "contract": 2,
  "verified_at": "2026-12-11T09:30:00Z",
  "environment": "production",
  "bundle_version": 2,
  "bundle_created_at": "2026-12-11T09:00:00Z",
  "artifacts": {
    "control-plane": {"tenant": "control-plane", "kind": "hourly", "captured_at": "2026-12-11T080000Z", "key_id": "k1", "verified_at": "2026-12-11T09:30:00Z"},
    "tenant": {"tenant": "acme", "kind": "hourly", "captured_at": "2026-12-11T080000Z", "key_id": "k1", "verified_at": "2026-12-11T09:20:00Z"}
  },
  "key_ids": {
    "backup_current": "k1", "backup": ["k1"],
    "LIWAN_SECRET_KEYS": ["k1"], "ADMIN_SECRET_KEYS": ["k1"], "PAYMENT_TOKEN_KEYS": ["k1"],
    "AI_KEY_ENCRYPTION_KEYS": ["k1"]
  },
  "backup_sources": [{"name": "release-config", "current_id": "k1", "key_ids": ["k1"]}],
  "fingerprint_salt": "0f1e2d3c4b5a69788796a5b4c3d2e1f0",
  "fingerprints": {"LIWAN_SECRET_KEYS": "0123456789abcdef", "backup-key:k1": "fedcba9876543210"}
}
```

`artifacts` holds the last verified artifact of each source, keyed `control-plane` or `tenant`; each entry has its own `verified_at`. A run of the same bundle (same `bundle_created_at`, same environment) adds its source to the map and replaces that source's entry. A newer bundle starts a fresh map, so after a re-export both sources are verified again. The top-level `verified_at` is the time of the last run. All times are UTC. Key ids are names, never keys. `environment` is the name the bundle was exported for; a check on a host compares it with its own. `fingerprints` holds one entry per item (every name in `ITEM_NAMES`) and one `backup-key:<id>` per backup key: the first 16 hex characters of HMAC-SHA256 under the fixed label `liwan-recovery-fingerprint-v1` and `fingerprint_salt`, a random value made for each record, so equal values in two environments or two records give different fingerprints. A value cannot be recovered from a fingerprint when it is random and long, which holds for the rings, the backup keys and the generated secrets; the code enforces a minimum length only for the rings (32 bytes) and the backup keys (16 bytes), so a hand-chosen weak password could be guessed. To find out whether the bundle is stale, the host check computes `fingerprints(collect(config, environment), record['fingerprint_salt'])` from `deploy/recovery_bundle.py` over its current files and compares; a difference names the item that changed since the export. The record does not claim the bundle is current by itself, only that this bundle opened this artifact on that date.

A record is not silently replaced. If the existing record's `bundle_created_at` is later than the bundle being verified, its `environment` differs from the bundle's, or it cannot be read, `verify` refuses; `--replace-record` replaces it anyway (and starts the map again). The same applies to a record of the same bundle that has no `artifacts` map.

## Restore the keys on a rebuilt host

`restore-keys` writes the keys of a bundle onto a host that was rebuilt after a loss. It is not yet drilled on a host; until it is, only the offline tests cover it.

```sh
python3 -B -m deploy.recovery_bundle restore-keys --environment production --bundle /root/recovery-bundle.enc \
    [--ring-env-file <the control-plane backup scheduler's env file>]... [--dry-run] [--passphrase-fd N]
```

Run it as root on a host prepared as described next, and before the control database starts for the first time (the bootstrap password is read only when the database volume is first initialised). The passphrase comes from the prompt or `--passphrase-fd`, as for `verify`, and is asked once. `--ring-env-file` names the same extra files as for `export`.

### Preparing a rebuilt host

The bring-up runbook (`environment-bringup.md`) creates fresh keys on a new host. `restore-keys` refuses every key the host already holds that differs from the bundle's (refusal e), so on a rebuilt host those steps are done differently:

1. Create the config the chain needs, as bring-up does: the release config, the shared env file, the control env file and each env file that names a backup ring (`effect.env`, `tenant-backup.env`, `shared-worker.env`, `control-backup.env`, the same set the original host had). Each ring env file names its ring directory and the current key id the original used.
2. Leave `LIWAN_SECRET_KEYS`, `AI_KEY_ENCRYPTION_KEYS`, `AI_TOKEN_KEY`, `ADMIN_SECRET_KEYS` and `PAYMENT_TOKEN_KEYS` as the templates ship them (empty or a `REPLACE_WITH` or `change-me` placeholder). Do not fill them with new values, even though bring-up item `shared-required-values` reports them until the run. The `*_KEY_ID` lines can stay as the templates ship them.
3. Create each backup ring directory empty: mode 0700, owned as the runbook says (step A6.1c: `liwan-effect:liwan-worker` for `/etc/liwan/backup-keys`). Do not run the `openssl rand` of A6.1c, and do not put a key into the release keyring (A4.4). `restore-keys` writes the key files itself, mode 0600, owned by the directory's owner.
4. Run `init-host.sh`. It creates the control private directory and the three control database password files, which `restore-keys` replaces, and it must not be skipped: an absent password file is refused.
5. Do not start `control-db` yet.

A key or ring generated before this run must be removed first: a key file in a ring directory (refused when it differs from the bundle's, or when the bundle does not hold its id), and a real ring or `AI_TOKEN_KEY` in an env file (put the placeholder back). The generated password files, the naming key and the proof key need no clean-up: they are replaced.

The bundle (format version 2) records no path, mode or owner, so the targets come from the host's own chain, the one `export` follows: the release config `/etc/liwan-release/<environment>.env`, then the shared env file, the control env file and the ring env files. Modes and owners are those bring-up made.

| Item | What `restore-keys` does |
| --- | --- |
| `LIWAN_SECRET_KEYS`, `AI_KEY_ENCRYPTION_KEYS`, `ADMIN_SECRET_KEYS`, `PAYMENT_TOKEN_KEYS` with their `*_KEY_ID`, and `AI_TOKEN_KEY` | Edits those lines in the shared env file or the control env file in place. A ring that is absent, empty or a placeholder is written together with its id. A line that holds a real value must already equal the bundle's (id included), or the run refuses. Every other line is kept byte for byte, and the file keeps its owner and mode. A variable absent from the file is appended. The new file is staged beside the old one and renamed over it. Values are written unquoted, so a value with a character outside `A-Za-z0-9_:,.=+/~-` is refused by name |
| `control-db-password`, `control-db-owner-password`, `control-db-app-password` | Replaces the file `init-host.sh` generated when its content differs. The file keeps its owner and mode. An absent file is refused: run `init-host.sh` first |
| `oci_naming_key` | Replaces the generated file when it differs, keeping its owner and mode. An absent file is written mode 0400, uid 10001 |
| Release proof signing key | Replaces the generated key when it differs, keeping its owner and mode, and removes the `.pub` beside it first (`bringup.py --apply` derives it again from the restored key). An absent key is written mode 0600, owner root |
| Backup keys | Each key id goes into the ring directory of the source that named it (the release config, `tenant-backup.env`, and so on), mode 0600, owner of that directory. The ring env files and the release config are never edited |

Refusals. Each is one line on stderr, exit 2, naming items and paths and never a value, and each comes before anything is written.

- a. The bundle does not open (wrong passphrase, changed bytes, wrong format), or it was exported for another environment than `--environment`.
- b. The host has served a release (`served.json` exists in the owner pool's state directory, or in the pre-pool state directory), or its release state cannot be judged. There is no repair mode for a host that has served.
- c. A file of the chain or one of its settings is missing, or a target or its directory is a link, or is not a regular file or directory.
- d. A needed directory is missing (the control private directory, the tenant storage directory, the proof key's directory, a ring directory) or a ring directory is not mode 0700, or a control database password file is absent. `restore-keys` never creates a directory.
- e. A key the host already holds differs from the bundle's: a real ring or `AI_TOKEN_KEY`, a ring whose id differs, an existing backup key file, or a ring directory that holds a key id the bundle does not. A variable assigned on two lines is refused too.
- f. The host's backup key sources do not match the bundle's by name (a source the host lacks, or one the bundle lacks; name a missing scheduler file with `--ring-env-file`), or a source's `LIWAN_BACKUP_KEY_ID` differs from the bundle's current key id for it.
- It also refuses when not run as root (a dry run needs no root).

All or nothing. Every refusal runs first, then every file is staged next to its target with its final owner and mode and flushed, then the files are renamed one by one with the signals held. If a rename fails, nothing is rolled back (a copy of the old secrets would be one more secret on the host): each file is then wholly old or wholly new, the staged files are removed, and running the command again finishes the rest. A second run that finds everything in place rewrites nothing and exits 0. SIGINT, SIGTERM and SIGHUP are held from the first staged file to the end of the cleanup, so a signal cannot leave a staged file behind. SIGKILL, a power loss or a failure of the removal itself can leave a `.restore-keys-*` file next to a target; delete it by hand (it can hold a key).

Output is one line per item, `written`, `replaced` or `unchanged`, then the item name and its path, then a summary line. `--dry-run` prints the same plan and writes nothing. After the renames the command collects the host as `export` does and compares it with the bundle (items, backup keys, each source's current id and key ids); a difference exits 2 and names the items.

A signal that arrives while the files are being written is held to the end of the command. The command then finishes the renames, the read-back and the report, and exits 2 with `interrupted by <signal>` after the full report. The restore is complete in that case: a second run shows every item `unchanged`.

### After it runs

`restore-keys` restores the items of the bundle and nothing that merely repeats one. Four places repeat a restored key or password and are not rewritten, and nothing checks them: neither the read-back, `verify` nor `bringup.py --post-run` reads them. Fix each by hand.

- `PAYMENT_TOKEN_KEYS` and `PAYMENT_TOKEN_KEY_ID` in `/etc/liwan/shared-worker.env` must equal the control env file's restored values (`deploy/control-plane/shared-worker.env.example` says so). The tool restores the control env file only, and `collect()` reads only that one. If this is skipped, the shared worker holds another payment ring than the control API, and it cannot open payment tokens the API stored.
- `CONTROL_MIGRATION_DATABASE_URL` in the file named by `LIWAN_CONTROL_MIGRATE_ENV_FILE` carries the content of `control-db-owner-password` (A4.6 of the runbook). If this is skipped, the migration cannot log in as the owner role.
- `CONTROL_DATABASE_URL` in the control env file and in `shared-worker.env` (host `127.0.0.1`, port `15432` there) carries the content of `control-db-app-password`. If this is skipped, the control API and the worker cannot connect to the control database as the runtime role.
- `/etc/liwan-release/pgpass` (the release config's `PGPASSFILE`) has a line for role `liwan_control` on port `15432` that repeats the content of `control-db-password` (`deploy/release/README.md`, "Config"). The release connects with it when it takes the control-plane backup and in the restore rehearsal of its migration pre-run. If this is skipped, the release fails with `backup_failed`. The line for the `postgres` role on port `15433` is the tenant database's own password, not in the bundle, and is not touched. A `restore_control_plane.py restore` run as `liwan_control` reads a pgpass too, so fix the line before that step.

Then run `bringup.py --apply`, run `verify` with the same bundle once per artifact, and run `bringup.py --post-run` (item `post-run-recovery-record`) to compare the host with the bundle. `verify` and the verification record are unchanged by `restore-keys`.

## When to re-export

Export again, verify again, and replace every stored copy after any change to an item in the table:

- a new backup key file in any of the three rings, or a change of the current backup key id in any of them (a rotation in `deploy/OPERATIONS.md`);
- a change to `LIWAN_SECRET_KEYS`, `ADMIN_SECRET_KEYS`, `PAYMENT_TOKEN_KEYS` or `AI_KEY_ENCRYPTION_KEYS`, or to the id that names the current key of any of them (every rotation, and the reseal that follows it);
- a new `AI_TOKEN_KEY` or a new `oci_naming_key`;
- a new control database password;
- a new release proof signing key.

Verify against an artifact sealed with the new current backup key, so the check covers the key new backups use. Destroy the previous bundle only after the new one is stored and verified. An old bundle that still holds a retired key stays useful while artifacts sealed with that key remain in the bucket, so keep it until `python3 -B -m deploy.backup keys` shows no artifact names that key.

## Storage rule

Owner decision D2 (2026-12-11), option a. This paragraph is the only place that states the rule.

Keep exactly two copies of the encrypted bundle, both off the host and both off the backup bucket: one in the owner's password manager, and one offline copy (an encrypted USB drive or printed archive kept in a separate physical place). Keep the passphrase in a different place from both copies. Never keep the bundle or its passphrase on the host it protects, in the repository, or in the bucket the backups go to.

## Cryptography

- Format version 2 (version 1 files, written before the keys were carried as base64, are refused with a one-line "version 1 is not supported"): the bytes `LIWANREC`, one version byte, a 32-byte random salt, the ciphertext and a 32-byte tag. A tool that meets another version refuses it.
- Key derivation: PBKDF2-HMAC-SHA256 with 2,000,000 iterations and the per-bundle salt gives one master value. Two independent keys come from it by HMAC-SHA256 with separate labels: a cipher secret and a MAC key. The standard library has no scrypt on every Python build the owner uses (LibreSSL builds lack it), so the version-2 KDF is the portable iterated one.
- Encryption: the same `aes-256-cbc` through `openssl` as the backup artifacts (`deploy.backup.artifact.encrypt_file`), keyed by the cipher secret through a key file. No new dependency.
- Authentication: HMAC-SHA256 over the magic, version, salt and ciphertext, checked in constant time before anything is decrypted. A wrong passphrase and a changed byte give the same refusal.
- The decrypted set is JSON. It lives only in a 0700 scratch directory (memory-backed where available) for the length of the command. The unpacked artifact never goes there.
