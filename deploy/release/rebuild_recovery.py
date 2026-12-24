# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Restore approved copies during the existing release rebuild wait.

A durable "started" target without a durable completion is ambiguous. Do not
retry it, remove it, or use a newer copy: leave it for the host operator.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path

from deploy import s3_client
from deploy.backup import cli
from deploy.backup.dump import valid_database_oid
from deploy.backup.errors import BackupError
from deploy.backup.keyring import KEY_ID_ENVIRONMENT_VARIABLE, KEYRING_ENVIRONMENT_VARIABLE, keyring_from_environment
from deploy.backup.manifest import CONTROL_PLANE_SOURCE
from deploy.backup.recover import PinnedArtifact, require_pinned, strict_json
from deploy.backup.store import build_store
from deploy.backup.tenant_restore import load_runtime_config
from deploy.release import databases
from deploy.release.common import EXIT_HALTED, EXIT_REFUSED, CommandFailed, ReleaseError, read_env_file, sync_mkdir

CONTROL_DB = 'liwan_control'
CONTROL_RECORD = 'control/control-plane-restore.json'
RESTORE_REASON = 'Host rebuild from an approved retention copy'
CONTROL_ENV_KEY = 'LIWAN_RELEASE_RECOVERY_CONTROL_ENV_FILE'
TENANT_ENV_KEY = 'LIWAN_RELEASE_RECOVERY_TENANT_ENV_FILE'
MAX_PLAN_BYTES = 1024 * 1024


def refuse(reason: str, detail: str = ''):
    raise ReleaseError(reason, EXIT_REFUSED, detail)


def private_file(path: Path) -> Path:
    if not path.is_absolute() or path.resolve() != path:
        raise BackupError('expected an absolute unlinked file')
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise BackupError('expected a private file owned by the operator')
    return path


def expires(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError
    return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)


def load_plan(path: Path, environment: str, tag: str) -> dict:
    """Read approvals bound to this deployment and reject extra data before writing the journal."""
    try:
        with private_file(path).open('rb') as stream:
            raw = stream.read(MAX_PLAN_BYTES + 1)
        if len(raw) > MAX_PLAN_BYTES:
            raise BackupError('restore plan is too large')
        data = strict_json(raw)
        if (not isinstance(data, dict) or set(data) != {'version', 'environment', 'tag', 'targets'}
                or type(data['version']) is not int or data['version'] != 1
                or data['environment'] != environment or data['tag'] != tag
                or not isinstance(data['targets'], list)):
            raise BackupError('invalid restore plan for this environment and release tag')
        targets = {}
        databases_seen = {CONTROL_DB}
        for item in data['targets']:
            if not isinstance(item, dict) or set(item) != {'artifact_ref', 'approved_until'}:
                raise BackupError('each restore target must have an exact reference and an approval expiry')
            pin = PinnedArtifact.from_payload(item['artifact_ref'])
            expiry = expires(item['approved_until'])
            if expiry.strftime('%Y-%m-%dT%H:%M:%SZ') != item['approved_until'] or pin.source in targets:
                raise BackupError('non-canonical expiry or duplicate restore source')
            if pin.source == CONTROL_PLANE_SOURCE:
                pin.require_binding(CONTROL_PLANE_SOURCE, CONTROL_DB)
            elif pin.scope in databases_seen:
                raise BackupError('duplicate restore database')
            databases_seen.add(pin.scope)
            targets[pin.source] = {'artifact_ref': pin.payload(), 'approved_until': item['approved_until']}
        if CONTROL_PLANE_SOURCE not in targets:
            raise BackupError('the control database has no approved reference')
        return targets
    except (OSError, ValueError, BackupError):
        refuse('rebuild_plan_invalid',
               'use a private restore plan for this environment and release tag, with one approval per target')


def require_empty_registry(path: Path) -> None:
    """A fresh init-host may seed revision zero; no published state may be replaced."""
    if not os.path.lexists(path):
        return
    try:
        if path.resolve() != path or not stat.S_ISREG(path.lstat().st_mode):
            raise OSError
        raw = path.read_bytes()
        data = strict_json(raw) if len(raw) < 1024 else None
    except (OSError, BackupError):
        data = None
    if (not isinstance(data, dict) or data != {'schemaVersion': 1, 'snapshotRevision': 0, 'targets': []}
            or type(data['schemaVersion']) is not int or type(data['snapshotRevision']) is not int):
        refuse('rebuild_registry_occupied', 'the registry already holds data or is not a fresh revision-zero registry')


def environment(releaser, *, control: bool, root: Path) -> dict:
    """Load only relevant recovery environment fields from trusted host files."""
    key = CONTROL_ENV_KEY if control else TENANT_ENV_KEY
    default = '/etc/liwan/control-backup.env' if control else '/etc/liwan/tenant-backup.env'
    try:
        backup = read_env_file(private_file(Path(releaser.config.get(key, default))))
    except (OSError, BackupError):
        refuse('rebuild_backup_environment_missing', f'configure the private backup environment file with {key}')
    names = {name for name, _field in s3_client.ENVIRONMENT_FIELDS}
    names.update((KEYRING_ENVIRONMENT_VARIABLE, KEY_ID_ENVIRONMENT_VARIABLE))
    if not control:
        names.add(cli.TENANT_STORAGE_CONFIG_ENV)
    env = {name: value for name, value in backup.items() if name in names}
    if not control and cli.TENANT_STORAGE_CONFIG_ENV in releaser.child_env:
        env[cli.TENANT_STORAGE_CONFIG_ENV] = releaser.child_env[cli.TENANT_STORAGE_CONFIG_ENV]
    env.update({key: releaser.child_env[key] for key in
                ('PATH', 'DOCKER_CONFIG', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'LIWAN_BACKUP_LOCK_DIR')
                if key in releaser.child_env})
    env['PYTHONPATH'] = str(root)
    if control:
        try:
            env['PGPASSFILE'] = str(private_file(Path(releaser.config.get('PGPASSFILE', ''))))
        except (OSError, BackupError):
            refuse('rebuild_pgpass_missing', 'configure the private libpq password file used by release')
    else:
        env[cli.REGISTRY_ENVIRONMENT_VARIABLE] = str(releaser.registry_file())
    return env


class Recovery:
    """One rebuild journal driven only while the host and pool release locks are held."""

    def __init__(self, releaser, run: dict, root: Path):
        self.releaser = releaser
        self.run = run
        self.root = root
        self.checkout = releaser.checkout(run['commit'])
        self.journal = run['recovery']
        self.targets = self.journal['targets']
        self.completed = self.journal.setdefault('completed', {})
        self.directory = releaser.file(f'runs/{run["commit"]}/restore')
        self.store_root = releaser.config.get('LIWAN_RELEASE_BACKUP_STORE_ROOT')
        self.backup_args = ['--store-root', self.store_root] if self.store_root else []

    def waiting(self, checkpoint: str) -> int:
        return self.releaser.finish(EXIT_HALTED, f'waiting {self.run["commit"]} {checkpoint}')

    def require_idle(self, *, require_databases: bool = True) -> None:
        r = self.releaser
        if os.path.lexists(r.worker_permit):
            refuse('rebuild_worker_permitted', 'remove the unexpected worker permit by the host recovery procedure')
        try:
            if r.run_command(['systemctl', 'show', '--property=ActiveState', '--value',
                              'liwan-shared-worker.service'])[1].strip() != 'inactive':
                refuse('rebuild_services_active', 'stop the shared worker before restoring')
            _, effects = r.run_command(['systemctl', 'list-units', '--no-legend', '--no-pager', '--plain',
                                       '--state=active,activating,deactivating,reloading,maintenance',
                                       'liwan-effect@*.service', 'liwan-effect-network@*.service',
                                       'liwan-*backup*.service', 'liwan-*backup*.timer'])
            if effects.strip():
                refuse('rebuild_services_active', 'stop provisioning effects and backup timers before restoring')
            for project, service in ((r.config['LIWAN_RELEASE_PROJECT'], 'db'), ('liwan-control', 'control-db')):
                output = r.run_command(['docker', 'ps', '--filter', f'label=com.docker.compose.project={project}',
                                        '--format', '{{.Label "com.docker.compose.service"}}'])[1]
                if output.split() != [service] and (require_databases or output.strip()):
                    refuse('rebuild_services_active', 'only the two database containers may run during restore')
        except CommandFailed:
            refuse('rebuild_services_unknown', 'could not verify the host restore fence')

    def pinned(self, source: str, scope: str) -> tuple[PinnedArtifact, dict]:
        approval = self.targets[source]
        pin = PinnedArtifact.from_payload(approval['artifact_ref'])
        pin.require_binding(source, scope)
        env = environment(self.releaser, control=source == CONTROL_PLANE_SOURCE, root=self.root)
        store = build_store(Path(self.store_root) if self.store_root else None, env)
        require_pinned(store, keyring_from_environment(env), pin)
        return pin, env

    def require_fresh(self, source: str) -> None:
        if expires(self.targets[source]['approved_until']) <= datetime.now(timezone.utc):
            refuse('rebuild_restore_approval_expired', f'the unused restore approval has expired for {source}')

    def begin(self, target: str) -> None:
        self.journal['in_progress'] = target
        self.releaser.save_run(self.run)

    def complete(self, target: str, evidence: dict) -> None:
        self.completed[target] = evidence
        self.journal.pop('in_progress')
        self.releaser.save_run(self.run)

    def record(self, path: str, pin: PinnedArtifact, target_db: str, *, control=False) -> dict:
        record = self.releaser.restore_record(self.run, path)
        field = 'target_db' if control else 'database'
        source_field = 'source' if control else 'tenant'
        if (record is None or record.get('restore_verified') is not True
                or record.get(source_field) != pin.source or record.get(field) != target_db
                or record.get('artifact_key') != pin.ref.artifact_key
                or record.get('artifact_kind') != pin.kind
                or record.get('source_manifest_sha256') != pin.manifest_sha256
                or record.get('artifact_captured_at') != pin.ref.captured_at.isoformat()
                or (control and (record.get('control_role_connect_granted') is not True
                                 or not valid_database_oid(record.get('target_db_oid'))))
                or (not control and (record.get('record_written') is not True or record.get('rollback_incomplete') != []))):
            refuse('rebuild_restore_evidence_mismatch', f'restore evidence is absent or inconsistent for {pin.source}')
        return record

    def control(self) -> None:
        r = self.releaser
        pin, env = self.pinned(CONTROL_PLANE_SOURCE, CONTROL_DB)
        oid = r.database_oid(self.checkout, CONTROL_DB, True)
        if CONTROL_PLANE_SOURCE in self.completed:
            record = self.record(CONTROL_RECORD, pin, CONTROL_DB, control=True)
            if oid != record['target_db_oid'] or oid != self.completed[CONTROL_PLANE_SOURCE]['oid']:
                refuse('rebuild_restore_target_changed', 'the restored control database identity changed')
            return
        scratch = self.directory / 'control'
        bootstrap_oid = self.journal.get('control_bootstrap_oid')
        require_empty_registry(r.registry_file())
        if type(bootstrap_oid) is not int or oid != bootstrap_oid or os.path.lexists(scratch):
            refuse('rebuild_target_occupied', 'the expected empty control database or registry state changed')
        self.require_fresh(CONTROL_PLANE_SOURCE)
        self.begin(CONTROL_PLANE_SOURCE)
        self.run_child(r.control_restore_command(CONTROL_DB, scratch, pin) + [
            '--replace-empty', '--expect-existing-oid', str(bootstrap_oid), *self.backup_args], env)
        record = self.record(CONTROL_RECORD, pin, CONTROL_DB, control=True)
        after = r.database_oid(self.checkout, CONTROL_DB, True)
        if after != record['target_db_oid'] or after == oid:
            refuse('rebuild_restore_target_changed', 'could not identify the restored control database')
        self.complete(CONTROL_PLANE_SOURCE, {'oid': after})

    def run_child(self, argv: list[str], env: dict | None = None) -> None:
        # Do not echo provider output or credential-bearing subprocess errors.
        code, _output = self.releaser.run_command(argv, env=env, check=False)
        if code:
            refuse('rebuild_restore_interrupted', 'inspect the target and restore record before taking further action')

    def registry(self) -> list[dict]:
        r = self.releaser
        if 'registry_sha256' not in self.journal:
            require_empty_registry(r.registry_file())
            self.begin('registry')
            self.run_child(r.control_compose(self.checkout) + [
                '--profile', 'admin', 'run', '--rm', '--pull', 'never', '-T', 'control-admin',
                'registry-recover', RESTORE_REASON])
            self.journal['registry_sha256'] = self.registry_digest()
            self.journal.pop('in_progress')
            r.save_run(self.run)
        if self.registry_digest() != self.journal['registry_sha256']:
            refuse('rebuild_registry_changed', 'the recovered registry changed since publication')
        try:
            tenants = r.tenants(self.checkout)
        except ReleaseError as error:  # nothing was changed by the read: the same call can be repeated
            refuse(error.reason, error.detail)
        actual = {item['tenantId']: item for item in tenants}
        if set(actual) != set(self.targets) - {CONTROL_PLANE_SOURCE} or len(actual) != len(tenants):
            refuse('rebuild_tenant_approvals_mismatch', 'the registry tenant set does not equal the approved restore set')
        return tenants

    def registry_digest(self) -> str:
        path = self.releaser.registry_file()
        try:
            if path.resolve() != path or not stat.S_ISREG(path.lstat().st_mode):
                raise OSError
            return hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            refuse('rebuild_registry_unavailable', 'could not identify the recovered registry')

    def runtime_config(self) -> Path:
        r = self.releaser
        shared = r.shared_env()
        directory = shared.get('LIWAN_CONTROL_CONFIG_DIR', '')
        path = Path(directory) / 'shared-runtime.json'
        runtime = load_runtime_config(path)
        info = path.lstat()
        if (runtime.project_name != r.config['LIWAN_RELEASE_PROJECT']
                or runtime.compose_file != r.shared_compose_target()
                or runtime.env_file != Path(r.config['LIWAN_SHARED_ENV_FILE'])
                or runtime.state_dir != Path(shared.get('LIWAN_CONTROL_STATE_DIR', ''))
                or info.st_uid != os.geteuid() or info.st_mode & 0o022):
            refuse('rebuild_runtime_binding_mismatch', 'restore runtime does not match this release project and registry')
        return path

    def tenant(self, tenant: dict, pin: PinnedArtifact, env: dict, runtime: Path) -> None:
        r = self.releaser
        source, database = tenant['tenantId'], tenant['database']
        name = source + '.json'
        path = self.directory / name
        filestore = Path(tenant['filestore'])

        def identity():
            return {'oid': r.database_oid(self.checkout, database, False), 'filestore_inode': databases.filestore_inode(filestore)}

        if source in self.completed:
            self.record(name, pin, database)
            if self.completed[source] != identity():
                refuse('rebuild_restore_target_changed', f'the restored target changed for {source}')
            return
        if identity()['oid'] is not None or os.path.lexists(filestore) or os.path.lexists(path):
            refuse('rebuild_target_occupied', f'the target is not empty for {source}')
        self.require_fresh(source)
        self.begin(source)
        self.run_child(['python3', '-B', '-m', 'deploy.backup', 'restore-original', '--tenant', source,
                        '--runtime-config', str(runtime), '--record', str(path), '--reason', RESTORE_REASON,
                        '--artifact-ref', json.dumps(pin.payload()), *self.backup_args], env)
        self.record(name, pin, database)
        r.require_tenant_restored(self.run, self.checkout, tenant)
        evidence = identity()
        if not all(type(value) is int and value > 0 for value in evidence.values()):
            refuse('rebuild_restore_target_changed', f'could not identify the restored target for {source}')
        self.complete(source, evidence)

    def restore(self, *, financial_confirmed: bool, serve_confirmed: bool) -> int | None:
        self.require_idle()
        if self.journal.get('in_progress') is not None:
            refuse('rebuild_restore_uncertain', 'an interrupted operation may have written data; inspect it without retrying')
        if financial_confirmed and CONTROL_PLANE_SOURCE not in self.completed:
            refuse('rebuild_financial_confirmation_premature', 'restore and verify the control database before reconciliation')
        if serve_confirmed and len(self.completed) != len(self.targets):
            refuse('rebuild_service_confirmation_premature', 'verify every restore target before starting services')
        sync_mkdir(self.directory)
        self.control()
        control_oid = self.completed[CONTROL_PLANE_SOURCE]['oid']
        if financial_confirmed:
            self.journal['reconciled_control_oid'] = control_oid
            self.releaser.save_run(self.run)
        if self.journal.get('reconciled_control_oid') != control_oid:
            return self.waiting('financial-reconciliation')
        tenants = self.registry()
        runtime = self.runtime_config() if tenants else None
        pinned = [(tenant, *self.pinned(tenant['tenantId'], tenant['database'])) for tenant in tenants]
        for tenant, pin, env in pinned:
            self.require_idle()
            if self.registry_digest() != self.journal['registry_sha256']:
                refuse('rebuild_registry_changed', 'the recovered registry changed during restoration')
            self.tenant(tenant, pin, env, runtime)
        if not serve_confirmed:
            return self.waiting('start-restored-services')
        return None
