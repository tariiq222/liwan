# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Build a copy of one tenant's workspace from a backup, beside its live database, while everybody works.

The run stops, restarts and recreates no service: it starts one-off helper containers and nothing else. The copy's database is
a template from its first moment, so neither the web hosts nor the cron of the shared Odoo ever see it
(``odoo-addons/liwan_shared_dbselect``), and no Odoo process runs against it. It ends in one of three ways: a refusal, before
anything was created; a finished copy, whose state file says ``ready``; or a failure that removed all it had made. A run
that is killed is cleaned up by the next one for the same tenant, or by ``discard``, also when the tenant is gone by then: the
state file names the tenant before anything of the artifact is decrypted.

The live database is only read: its name, and once the row counts of the report. Its bucket is read, and written in one case: an
object the artifact names and the bucket no longer has is put back, never over another one, after everything else has passed.
"""
from __future__ import annotations

import http.client
import socket
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import timedelta
from typing import TYPE_CHECKING

from deploy import s3_client
from deploy.backup import bucket
from deploy.backup.artifact import CONTENTS_MEMBER, DATABASE_MEMBER, OBJECTS_DIRECTORY
from deploy.backup.errors import (
    BackupError,
    NamedRefusalError,
    ObjectStorageUnsupportedError,
    StorageInsufficientError,
    require,
)
from deploy.backup.lock import lock_directory
from deploy.backup.manifest import as_utc, require_tenant
from deploy.backup.recover import require_pinned
from deploy.backup.tenant_restore import (
    bound_bucket,
    bound_database,
    check_restored_attachments,
    compare_external_objects,
    create_database_script,
    dump_storage_rows,
    fetch_and_check,
    pack_files,
    readable_answers,
    require_disk_room,
    restore_ai_script,
    restore_database_script,
    restore_pin,
    unpack_files,
)
from deploy.backup.verify import read_back
from deploy.release.tenant_postgres import ODOO_RUNTIME_ROLE
from deploy.restore.record import (
    audit_facts,
    capture_facts,
    complete_record,
    failure_of,
    private_work_directory,
    remove_work_directories,
    require_new_record,
    require_operator,
    require_reason,
    require_record_apart,
    reserve_record,
)
from deploy.restore.release_difference import ARTIFACT, artifact_facts, decide
from deploy.restore.release_state import (
    release_facts,
    require_no_unfinished_release,
    served_release,
    served_stack,
)
from deploy.restore.report import row_report
from deploy.restore.sealed_keys import artifact_key_ids, require_keys
from deploy.restore.stack import (
    CREATE_REFUSED,
    DB_SERVICE,
    RestoreStageError,
    RestoreTerminated,
    Stack,
    ignore_termination,
    terminating_on_signal,
)
from deploy.restore.workspace_copy import (
    DATABASE,
    FETCHING,
    FILESTORE,
    PREPARING,
    READY,
    CopyExistsError,
    CopyNames,
    CopyState,
    CopyUnprovenError,
    WorkspaceCopy,
    require_still_bound,
    require_unbound,
    writing_run,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from datetime import datetime
    from pathlib import Path

    from deploy.backup.keyring import Keyring
    from deploy.backup.recover import FetchedArtifact, PinnedArtifact
    from deploy.backup.store import ObjectStore
    from deploy.backup.tenant_storage import TenantStorage
    from deploy.restore.release_state import ServedRelease
    from deploy.restore.stack import RuntimeConfig

LIWAN_MODULE_PREFIX = 'liwan_'  # what `read_back` lists of a restored database
STARTED, PREPARED, FAILED, DRY_RUN = 'started', 'prepared', 'failed', 'dry_run'
STORAGE_SUFFICIENT = 'sufficient'
# The stages of a run that are more than one container, as a failure names them.
VERIFY, BINDING_CHECK, PUT_BACK = 'verify', 'binding-check', 'put-back'
# Parts of a failed run that stay, as its record names them.
BUCKET_OBJECTS, UNPROVEN_DATABASE, COPY_NOT_REMOVED = 'bucket_objects', 'database_unproven', 'copy_not_removed'


class BucketObjectsAlteredError(NamedRefusalError):
    """The bucket holds an object of the artifact with other bytes, or one that cannot be read; the message carries counts only."""

    CODE = 'bucket_objects_altered'

    def __init__(self, altered: int, unconfirmed: int) -> None:
        super().__init__(f'the bucket does not prove the external objects of the artifact: {altered} altered, '
                         f'{unconfirmed} of another size or unreadable')


@dataclass(frozen=True)
class PrepareRequest:
    """What the operator asked for: one tenant with its published binding, one artifact, and where the record goes."""

    tenant: str
    binding: Mapping[str, object]
    runtime: RuntimeConfig
    record_path: Path
    operator: str
    reason: str
    artifact_ref: PinnedArtifact | None = None
    captured_at: str | None = None
    attachment_storage: TenantStorage | None = field(default=None, repr=False)
    dry_run: bool = False

    def __post_init__(self) -> None:
        require_tenant(self.tenant)
        # The restore point was agreed with the customer, so it is always named: the newest artifact is never assumed.
        require((self.captured_at is None) != (self.artifact_ref is None), 'exactly one of --captured-at and --artifact-ref is required')
        require_operator(self.operator)
        require_reason(self.reason)
        require_new_record(self.record_path)

    @property
    def database(self) -> str:
        return bound_database(self.tenant, self.binding)


@dataclass(frozen=True)
class _Opened:
    """The artifact in the work directory, once every refusal it can cause has been ruled out."""

    fetched: FetchedArtifact
    integrity: dict[str, object]
    index: dict[str, str]
    modules: list[str]  # the LiwanOS modules the artifact holds installed
    target: bucket.TenantBucket | None
    missing_objects: list[str]


def prepare_copy(
    request: PrepareRequest,
    *,
    store: ObjectStore,
    keyring: Keyring,
    read_binding: Callable[[], Mapping[str, object]],
    bound_databases: Callable[[], Iterable[str]],
    runner: Callable[..., object] = subprocess.run,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
    hostname: str | None = None,
) -> dict[str, object]:
    """Build the copy and answer the audit record, whose ``status`` is ``prepared`` or ``failed`` (``dry_run`` for a dry run).

    ``read_binding`` and ``bound_databases`` read the published registry again: the tenant's binding, and every database it
    binds. Raises :class:`BackupError` for a refusal, with nothing created or written: :class:`BackupHeldError` while a release
    or ``restore-original`` holds the live database, :class:`ReleaseUnfinishedError` while a release of the host is unfinished or
    halted, :class:`RestoreBusyError` while another run makes or removes this copy or makes any other on this host, another
    :class:`NamedRefusalError` with its own code, among them those of ``release_difference.decide``: an artifact accepted here is one
    ``upgrade`` accepts from the same release. Also :class:`deploy.s3_client.StorageError` when a store does not answer, and
    :class:`RestoreTerminated` for a signal, both before anything was created. A failed copy is removed; ``rollback_incomplete``
    names what could not be.
    """
    live = request.database
    names = CopyNames(live)
    require_record_apart(request.record_path, request.runtime.state_dir, lock_directory())
    require(request.attachment_storage is None or request.attachment_storage.database == live,
            'original attachment storage disagrees with the registry')
    require_unbound(names, bound_databases())
    pin = restore_pin(store, keyring, tenant=request.tenant, database=live, artifact_ref=request.artifact_ref,
                      captured_at=request.captured_at)
    manifest = require_pinned(store, keyring, pin)
    copy = WorkspaceCopy(names, Stack(request.runtime, runner, container_mark=names.container_mark), tenant=request.tenant)
    with terminating_on_signal(), writing_run(copy):
        require_no_unfinished_release()  # under the lock: a release that starts from here on waits before it stops anything
        copy.require_no_other_writer()
        served = served_release(request.runtime.project_name)
        run = _Prepare(request, pin, manifest, copy, served, store, keyring, read_binding, bound_databases,
                       as_utc(now), clock, hostname or socket.gethostname())
        return run.dry_run() if request.dry_run else run.run()


class _Prepare:
    """One run, after the tenant, its binding and the artifact were accepted and the live database is held."""

    def __init__(self, request, pin, manifest, copy, served: ServedRelease, store, keyring, read_binding, bound_databases, started_at, clock, hostname) -> None:
        self.request, self.pin, self.manifest, self.copy, self.served = request, pin, manifest, copy, served
        self.store, self.keyring, self.read_binding, self.bound_databases = store, keyring, read_binding, bound_databases
        self.started_at, self.clock, self.hostname = started_at, clock, hostname
        self.live, self.name, self.stack = copy.names.live, copy.names.database, copy.stack
        self.began = clock()
        self.state = CopyState(uuid.uuid4().hex, FETCHING, pin, started_at.isoformat())
        self.spared: set[str] = set()  # what carries the copy's name and this run knows it did not make
        self.checks: dict[str, object] = {}
        self.report: dict[str, object] | None = None
        self.counts = {'attachment_objects': 0, 'external_objects': 0, 'external_objects_put_back': 0}
        self.bucket_writes_attempted = False
        self.problems: list[str] = []

    def run(self) -> dict[str, object]:
        self.require_live_database()
        self.clear_earlier_run()
        require_disk_room(self.stack, self.manifest, fetched=False, kept=True)
        try:
            self.claim()
            with private_work_directory(self.copy.state_dir, self.copy.names.work_prefix) as work:
                opened = self.open_artifact(work)
                require_disk_room(self.stack, self.manifest, fetched=True, kept=True)
                self.copy.require_own(None)
                self.require_still_bound()
                reserve_record(self.request.record_path, self._record(STARTED, None))
                failure = self.build(opened, work)
        except BaseException:
            if self.state.status == FETCHING:
                self.copy.forget()
            raise
        return self.finish(failure)

    def dry_run(self) -> dict[str, object]:
        """Every check that needs no fetch, and what a run would find; nothing is created, written or removed.

        The earlier copy is answered first, as a run does: when it refuses the run, the disk is not asked and ``storage`` is None.
        A run asks the disk after it removed what a killed one left, so with such remains a full disk is reported, not refused.
        """
        self.require_live_database()
        earlier = self.copy.survey()
        storage = None
        if earlier['refusal'] is None:
            try:
                require_disk_room(self.stack, self.manifest, fetched=False, kept=True)
                storage = STORAGE_SUFFICIENT
            except StorageInsufficientError as refusal:
                if not any(earlier.values()):
                    raise
                storage = refusal.CODE
        return {**self._record(DRY_RUN, None), 'earlier_copy': earlier, 'storage': storage, 'record_written': False}

    # -- refusals: nothing is created before they have all passed ----------------------------------------------------------

    def require_live_database(self) -> None:
        require(self.stack.database_exists(self.live), f'the live database {self.live} does not exist: use restore-original')

    def clear_earlier_run(self) -> None:
        """Refuse a finished copy, and remove what a killed run of this tenant left."""
        earlier = self.copy.read_state()
        if earlier is not None and self.copy.is_finished(earlier):
            raise CopyExistsError(f'{self.live} has a finished copy, {self.name}: discard it first')
        problems = self.copy.remove(earlier)
        require(not problems, f'an earlier run of this tenant left what cannot be removed: {", ".join(problems)}')

    def claim(self) -> None:
        """Say whose files are about to be decrypted here: a killed run is found by it, also when the tenant is unbound by then."""
        self.require_still_bound()  # writing_run holds the lifecycle exclusion before any copy artifact
        try:
            self.copy.write_state(self.state)
        except OSError as error:
            message = f'cannot write the state of the copy: {error.strerror}'
            raise BackupError(message) from error

    def require_still_bound(self) -> None:
        require_still_bound(self.copy.names, self.request.tenant, self.read_binding(), self.bound_databases())

    def open_artifact(self, work: Path) -> _Opened:
        """Fetch the artifact and rule out what it, the running code or the bucket can refuse."""
        serving = served_stack(self.stack, self.served)
        fetched, integrity = fetch_and_check(self.store, self.keyring, self.pin, work / 'artifact', database=self.live,
                                             runner=self.stack.runner)
        index = bucket.parse_index((fetched.artifact_dir / CONTENTS_MEMBER).read_bytes())
        facts = artifact_facts(self.stack, fetched.artifact_dir, work, ai_served=serving.ai is not None)
        decision = decide(facts, release_facts(self.stack, self.served, facts, serving.ai), ARTIFACT)
        require_keys(artifact_key_ids(self.stack, fetched.artifact_dir, work), serving.key_ids, ARTIFACT)
        self.state = replace(self.state, upgrade_required=decision)
        target, missing = self.compare_bucket(fetched.artifact_dir, work, index)
        installed = sorted(name for name in facts.installed if name.startswith(LIWAN_MODULE_PREFIX))
        return _Opened(fetched, integrity, index, installed, target, missing)

    def compare_bucket(self, artifact_dir: Path, work: Path, index: dict[str, str]) -> tuple[bucket.TenantBucket | None, list[str]]:
        """The tenant's bucket and the external objects it lacks, or None for an artifact whose files are all local.

        The runtime keys in the dump are not compared: they may have been rotated since, and a switch to the copy carries the
        live storage record over.
        """
        external = {key: digest for key, digest in index.items() if bucket.is_external_key(key)}
        rows = dump_storage_rows(self.stack, artifact_dir, work)
        if not rows:
            require(not external, 'the artifact has external objects and no storage record')
            return None, []
        storage = self.request.attachment_storage
        if storage is None or storage.original is None:
            message = 'the workspace keeps files on object storage without a trusted original bucket binding'
            raise ObjectStorageUnsupportedError(message)
        target = bound_bucket(rows, storage, external, require_runtime_keys=False)
        if not external:
            return None, []
        found = compare_external_objects(target, artifact_dir / OBJECTS_DIRECTORY, external)
        if found.altered or found.unconfirmed:
            raise BucketObjectsAlteredError(found.altered, found.unconfirmed)
        return target, found.missing

    # -- the copy ----------------------------------------------------------------------------------------------------------

    def build(self, opened: _Opened, work: Path) -> dict[str, str] | None:
        """Make the copy and mark it ready, or remove all of it and answer the failure."""
        try:
            self.create()
            self.restore(opened, work)
            self.verify(opened)
            self.report = row_report(self.stack, self.copy.names, self.manifest.captured_at)
            self.require_binding_at_end()
            if opened.missing_objects:
                self.put_back(opened)
                self.require_binding_at_end()
            ignore_termination()  # the outcome is decided: a signal can no longer come between the mark and the record
            # Before the mark: a run killed in between leaves an unfinished copy, not a finished one beside decrypted files.
            remove_work_directories(self.copy.state_dir, self.copy.names.work_prefix)
            self.mark(status=READY, ready_at=self._finished_at().isoformat())
        except (BackupError, OSError) as error:
            failure = failure_of(error)
        except RestoreTerminated as stop:
            failure = {'stage': 'terminated', 'reason': stop.signal_name}
        except BaseException as error:
            ignore_termination()
            self.clean_up()
            self.finish({'stage': 'restore', 'reason': type(error).__name__})
            raise
        else:
            return None
        ignore_termination()
        self.clean_up()
        return failure

    def mark(self, **changes: str) -> None:
        """Take the state on, once the disk has it: a clean-up works from what the state file says."""
        state = replace(self.state, **changes)
        self.copy.write_state(state)
        self.state = state

    def create(self) -> None:
        # The state comes first: a run killed between the CREATE and the comment leaves a database only the state proves.
        self.mark(status=PREPARING)
        try:
            self.stack.db_script('create', create_database_script(self.name, DB_SERVICE, template=True), self.name)
        except RestoreStageError as error:
            # Only the server's own refusal says that this run made nothing. Any other failure may hide a CREATE that worked.
            if error.reason == CREATE_REFUSED:
                self.spared |= {DATABASE, FILESTORE}  # a filestore beside somebody else's database is not this run's either
            raise
        self.copy.stamp(self.state)

    def restore(self, opened: _Opened, work: Path) -> None:
        for stage, script in (('restore-db', restore_database_script(self.name, DB_SERVICE)), ('restore-ai', restore_ai_script(DB_SERVICE))):
            with (opened.fetched.artifact_dir / DATABASE_MEMBER).open('rb') as dump:
                self.stack.db_script(stage, script, self.name, stdin=dump)
        packed = pack_files(opened.fetched, work, opened.index)
        try:
            unpack_files(self.stack, self.name, packed)
        except RestoreStageError as error:
            if error.reason == 'target_exists':
                self.spared.add(FILESTORE)
            raise

    def verify(self, opened: _Opened) -> None:
        def query(sql: str) -> str:
            return self.stack.psql('verify-query', ODOO_RUNTIME_ROLE, self.name, sql)

        def attachments() -> tuple[int, list[str]]:
            referenced, missing, self.counts['external_objects'] = check_restored_attachments(
                self.stack, self.name, query, opened.fetched, opened.index, opened.target)
            self.counts['attachment_objects'] = referenced
            return referenced, missing

        with readable_answers():
            answer = read_back(query, attachments, opened.integrity, opened.modules)
        # A reference names a customer's file: the record keeps the number.
        self.checks = {**answer['checks'], 'missing_attachment_files': len(answer['checks']['missing_attachment_files'])}
        if not answer['verified']:
            raise RestoreStageError(VERIFY, 'not_verified')

    def require_binding_at_end(self) -> None:
        """The tenant may have been deleted or rebound during the hours of the run: its copy must not outlive it."""
        try:
            self.require_still_bound()
        except BackupError as error:
            raise RestoreStageError(BINDING_CHECK, str(error)) from error

    def put_back(self, opened: _Opened) -> None:
        """Write each external object the bucket lacks, never over another, and read it back; no message names a key."""
        for key in opened.missing_objects:
            source = opened.fetched.artifact_dir / OBJECTS_DIRECTORY / key
            self.bucket_writes_attempted = True
            try:
                opened.target.put_file(key, source)
                stored = opened.target.readback_sha256(key, source.stat().st_size)
            except (s3_client.StorageError, http.client.HTTPException) as error:
                raise RestoreStageError(PUT_BACK, type(error).__name__) from None
            if stored != opened.index[key]:
                raise RestoreStageError(PUT_BACK, 'object_altered')
            self.counts['external_objects_put_back'] += 1

    def clean_up(self) -> None:
        """Remove what this run made and nothing else; what stays is named in the record."""
        try:
            self.problems += self.copy.remove(self.state, spared=frozenset(self.spared))
            if DATABASE in self.spared and self.stack.database_exists(self.name):
                self.problems.append(UNPROVEN_DATABASE)
        except CopyUnprovenError as error:
            self.problems.append(error.CODE)
        except (BackupError, OSError):
            self.problems.append(COPY_NOT_REMOVED)
        if self.bucket_writes_attempted:
            self.problems.append(BUCKET_OBJECTS)

    # -- the record --------------------------------------------------------------------------------------------------------

    def finish(self, failure: dict[str, str] | None) -> dict[str, object]:
        """The final record in place of the reserved one. A finished copy stays even when the record cannot be written."""
        return complete_record(self.request.record_path, self._record(PREPARED if failure is None else FAILED, failure))

    def _finished_at(self) -> datetime:
        return self.started_at + timedelta(seconds=self.clock() - self.began)

    def _record(self, status: str, failure: dict[str, str] | None) -> dict[str, object]:
        """The audit record. It holds no secret, key or command output."""
        return {
            **audit_facts(operator=self.request.operator, reason=self.request.reason, hostname=self.hostname,
                          started_at=self.started_at, elapsed=self.clock() - self.began),
            **capture_facts(self.started_at, self.manifest.captured_at),
            'status': status,
            'tenant': self.request.tenant,
            'database': self.live,
            'copy': self.name,
            'restore_id': self.state.restore_id,
            'artifact': self.pin.payload(),
            'source_manifest_sha256': self.pin.manifest_sha256,
            'checks': self.checks,
            'counts': dict(self.counts),
            'report': self.report,
            'upgrade_required': self.state.upgrade_required and asdict(self.state.upgrade_required),
            'accepted_codes': [],
            'failure': failure,
            'rollback_incomplete': self.problems,
            'record_written': True,
        }
