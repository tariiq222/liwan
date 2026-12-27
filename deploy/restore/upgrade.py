# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Bring the finished copy of one tenant's workspace to the release this host serves, with that release's own upgrade steps.

What the copy needs is decided in ``release_difference.py`` and nowhere else. The steps are the AI service's own
``--initialize-tenant``, on a host that serves AI, and then those of ``deploy/release/tenant_upgrade.py``, run on the copy's
database by one-off containers. No service is stopped, restarted or recreated, and the live database is never named. Nothing the
upgrade does can leave the host: its containers join the ``database`` network alone, without a proxy, a mail server or an AI
provider, which ``compose config`` proves before anything is written. The copy's object storage is out of reach too, so new files go
to the copy's own filestore meanwhile.

The AI step comes first, because it can be taken back: when it fails and the AI state is proven to be what it was, the copy is
``ready`` again and the upgrade is refused.

Odoo commits module by module and no migration is proven to run twice, so an upgrade that did not end well is never taken up
again. The state file says ``upgrading`` before the first change; only a run whose every proof has passed takes that back.
What stays ``upgrading``, after a failure, a signal or a kill, is removed by ``discard --copy`` or by the next ``prepare``.
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING

from deploy.backup.errors import BackupError, NamedRefusalError
from deploy.backup.lock import lock_directory
from deploy.backup.manifest import as_utc, require_tenant
from deploy.backup.tenant_restore import bound_database, require_disk_room
from deploy.release import tenant_upgrade
from deploy.release.common import CommandFailed, ReleaseError
from deploy.release.tenant_postgres import ODOO_RUNTIME_ROLE, POSTGRES_ADMIN_ROLE
from deploy.restore.record import (
    WORK_DIRECTORY_MODE,
    audit_facts,
    complete_record,
    failure_of,
    remove_work_directories,
    require_new_record,
    require_operator,
    require_reason,
    require_record_apart,
    reserve_record,
    write_new_file,
)
from deploy.restore.release_difference import (
    ACCEPT,
    AI_STEPS,
    COPY,
    Decision,
    copy_ai_state,
    copy_facts,
    decide,
)
from deploy.restore.release_state import (
    release_facts,
    require_no_unfinished_release,
    require_served_image,
    served_release,
    served_stack,
)
from deploy.restore.sealed_keys import copy_key_ids, require_keys
from deploy.restore.stack import (
    AI_SERVICE,
    ODOO_SERVICE,
    CodedRefusalError,
    RestoreStageError,
    RestoreTerminated,
    Stack,
    ignore_termination,
    terminating_on_signal,
)
from deploy.restore.workspace_copy import (
    READY,
    UPGRADING,
    CopyNames,
    CopyState,
    Upgraded,
    UpgradeRun,
    WorkspaceCopy,
    require_still_bound,
    require_unbound,
    writing_run,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from datetime import datetime
    from pathlib import Path

    from deploy.restore.release_difference import (
        AiState,
        AiVersions,
        CopyFacts,
        ReleaseFacts,
    )
    from deploy.restore.release_state import ServedRelease
    from deploy.restore.stack import RuntimeConfig

STARTED, UPGRADED, CURRENT, REFUSED, FAILED, DRY_RUN = 'started', 'upgraded', 'current', 'refused', 'failed', 'dry_run'
# What the record says of a copy whose state file cannot be read at the end.
UNKNOWN = 'unknown'
# Stages, as a failure and the containers name them.
ISOLATION, STORAGE, DISK, ATTACHMENTS = 'isolation', 'object-storage', 'copy-size', 'attachments'
SUSPEND, RESUME, ODOO_UPGRADE, SMOKE, LOG_GUARD = 'suspend-storage', 'resume-storage', 'upgrade-odoo', 'upgrade-smoke', 'upgrade-log'
AI_STAGE, UPGRADE, PROOF = 'upgrade-ai', 'upgrade', 'proof'
# The words of the refusals.
NO_COPY, COPY_HALF_UPGRADED, COPY_UNFINISHED, COPY_IN_USE = 'no_copy', 'copy_half_upgraded', 'copy_unfinished', 'copy_in_use'
ISOLATION_UNPROVEN, STORAGE_UNKNOWN, STORAGE_ROUTED = 'isolation_unproven', 'storage_unknown', 'storage_routed'
# The AI service did not bring the AI state of the copy to its own versions.
AI_UPGRADE_FAILED = 'ai_upgrade_failed'

DATABASE_NETWORK = 'database'
OVERRIDE_FILE = 'isolation.yml'
NO_PROXY = {'HTTP_PROXY': '', 'HTTPS_PROXY': '', 'http_proxy': '', 'https_proxy': '', 'NO_PROXY': '*', 'no_proxy': '*'}
# Every way out each service knows of, closed a second time behind the network: `NO_PROXY=*` also beats a proxy the Docker client adds.
ISOLATED_ENVIRONMENT = {
    ODOO_SERVICE: {**NO_PROXY, 'ODOO_SMTP_SERVER': 'smtp.invalid',
                   'LIWAN_SENTRY_DSN': '', 'LIWAN_TIKTOK_RELAY_URL': '', 'LIWAN_AUTHENTICA_API_KEY': '',
                   'LIWAN_TWILIO_VERIFY_SERVICE_SID': '', 'LIWAN_TWILIO_VERIFY_API_KEY_SID': '', 'LIWAN_TWILIO_VERIFY_API_KEY_SECRET': ''},
    AI_SERVICE: {**NO_PROXY, 'AI_PLATFORM_PROVIDER_FILE': '', 'AI_EMBEDDING_PROVIDER': '', 'AI_SENTRY_DSN': '', 'AI_SENTRY_ENVIRONMENT': ''},
}
# What an operator has to know before a copy whose migrations ran takes the place of a workspace.
CHAIN_NOTICE = ('CI proves the upgrade from the last release tag only, and a backup does not record which release it came from: an older copy may have '
                'gone through migrations nobody has proven together. Inspect the copy before any switch')


def isolation_override(services: Iterable[str]) -> str:
    """Laid over the stack's own compose file. `!override` replaces the list of networks; without it compose would add to them."""
    lines = ['services:']
    for service in services:
        lines += [f'  {service}:', f'    networks: !override [{DATABASE_NETWORK}]', '    environment:',
                  *(f'      {name}: {json.dumps(value)}' for name, value in ISOLATED_ENVIRONMENT[service].items())]
    return '\n'.join((*lines, ''))


STORAGE_TABLE_SQL = "SELECT to_regclass('public.fs_storage') IS NOT NULL"
# The storages with whether each takes the new attachments, and what else sends an attachment to one: a model, a field, or
# Odoo's own location parameter.
STORAGES_SQL = """SELECT json_build_object(
'storages', (SELECT coalesce(json_agg(json_build_array(code, coalesce(use_as_default_for_attachments, false)) ORDER BY code), '[]') FROM fs_storage),
'routes', (SELECT count(*) FROM ir_model WHERE storage_id IS NOT NULL) + (SELECT count(*) FROM ir_model_fields WHERE storage_id IS NOT NULL)
+ (SELECT count(*) FROM ir_config_parameter WHERE key = 'ir_attachment.location' AND value IN (SELECT code FROM fs_storage)))"""
STORAGE_CODE_RE = re.compile(r'[A-Za-z0-9_.-]+')
# Every attachment: its id, a digest of its key when its bytes are in object storage, and a digest of its checksum. No name, key or
# checksum leaves the database.
ATTACHMENTS_SQL = """SELECT coalesce(json_agg(json_build_array(id, CASE WHEN store_fname LIKE '%://%' THEN md5(store_fname) END, md5(checksum))), '[]')
FROM ir_attachment"""


class AiStepRefusedError(NamedRefusalError):
    """The AI step failed and the copy is proven to be what it was before the run."""

    CODE = AI_UPGRADE_FAILED


@dataclass(frozen=True)
class UpgradeRequest:
    """What the operator asked for: the tenant whose copy is upgraded, and where the record of it goes."""

    tenant: str
    runtime: RuntimeConfig
    record_path: Path
    operator: str
    reason: str
    dry_run: bool = False

    def __post_init__(self) -> None:
        require_tenant(self.tenant)
        require_operator(self.operator)
        require_reason(self.reason)
        require_new_record(self.record_path)


@dataclass(frozen=True)
class _Growth:
    """What an upgrade may add to the Docker disk, as the disk check of a restore asks for it: every table written once more."""

    database_bytes: int
    contents_object_bytes: int = 0
    contents_object_count: int = 0
    plaintext_bytes: int = 0


@dataclass(frozen=True)
class _Attachment:
    """What stands for one attachment: the digest of its key in object storage, None for one kept elsewhere, and of its checksum."""

    key: str | None
    checksum: str | None

    def keeps(self, before: _Attachment) -> bool:
        """Whether this is still the file that was in object storage as ``before``: under the same key, or elsewhere with the same bytes."""
        if self.key is None:
            return self.checksum is not None and self.checksum == before.checksum
        return self == before


@dataclass(frozen=True)
class _Accepted:
    """What the run found before it changed anything: every refusal has been ruled out."""

    state: CopyState
    decision: Decision
    required: list[str]
    ai: AiState | None
    storages: dict[str, bool]
    external: dict[int, _Attachment]

    @property
    def default_storages(self) -> list[str]:
        return [code for code, is_default in self.storages.items() if is_default]


def upgrade_copy(
    request: UpgradeRequest,
    *,
    read_binding: Callable[[], Mapping[str, object]],
    bound_databases: Callable[[], Iterable[str]],
    runner: Callable[..., object] = subprocess.run,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
    hostname: str | None = None,
) -> dict[str, object]:
    """Upgrade the copy and answer the audit record, whose ``status`` is ``upgraded``, ``refused`` or ``failed``.

    ``current`` (this release upgraded the copy already) and ``dry_run`` change nothing and write no record. ``refused`` is an AI step
    that failed and left the copy as it was. In a failed record ``copy_status`` says how the copy is: ``ready`` was not touched,
    ``upgrading`` can only be discarded.

    ``read_binding`` and ``bound_databases`` read the published registry, once more right before the first write: a tenant whose
    deletion has begun is refused. One that begins later does not stop the run; the copy is then an orphan, for ``discard`` to remove.

    Raises :class:`BackupError` for a refusal, with nothing changed: among them :class:`BackupHeldError` while a release or
    ``restore-original`` holds the live database, :class:`ReleaseUnfinishedError`, :class:`RestoreBusyError` while another run makes,
    upgrades or removes this copy or makes or upgrades any other on this host, and :class:`NamedRefusalError` with a code of its own.
    """
    require_record_apart(request.record_path, request.runtime.state_dir, lock_directory())
    live = bound_database(request.tenant, read_binding())
    names = CopyNames(live)
    require_unbound(names, bound_databases())
    copy = WorkspaceCopy(names, Stack(request.runtime, runner, container_mark=names.container_mark), tenant=request.tenant)
    with terminating_on_signal(), writing_run(copy):
        require_no_unfinished_release()  # under the lock: a release that starts from here on waits before it stops anything
        copy.require_no_other_writer()
        served = served_release(request.runtime.project_name)
        run = _Upgrade(request, copy, served, read_binding, bound_databases, as_utc(now), clock, hostname or socket.gethostname())
        return run.run()


class _Upgrade:
    """One run, after the tenant and the served release were accepted and the live database is held."""

    def __init__(self, request: UpgradeRequest, copy: WorkspaceCopy, served: ServedRelease, read_binding: Callable[[], Mapping[str, object]],
                 bound_databases: Callable[[], Iterable[str]], started_at: datetime, clock: Callable[[], float], hostname: str) -> None:
        self.request, self.copy, self.served = request, copy, served
        self.read_binding, self.bound_databases = read_binding, bound_databases
        self.started_at, self.clock, self.hostname = started_at, clock, hostname
        self.stack, self.name = copy.stack, copy.names.database
        self.began = clock()
        self.id = uuid.uuid4().hex
        self.work = copy.state_dir / f'{copy.names.work_prefix}{self.id[:8]}'
        self.ai: AiVersions | None = None  # the versions the AI service works with, None on a host that serves none
        self.facts: dict[str, object] = {}
        # The proofs, each true once it has passed.
        self.checks = dict.fromkeys(('isolation', 'log_guard', 'smoke', 'containers_gone', 'object_storage', 'external_attachments', 'versions'), False)

    def run(self) -> dict[str, object]:
        state = self.require_finished_copy()
        serving = served_stack(self.stack, self.served)
        self.ai = serving.ai
        self.prove_isolation()
        copy, release, decision = self.compare(state.loaded_by)
        self.facts = {'restore_id': state.restore_id, 'plan': asdict(decision), 'notice': CHAIN_NOTICE if decision.crosses_versions else None}
        if decision.action == ACCEPT:
            return self.unchanged(CURRENT)
        require_keys(copy_key_ids(self.stack, self.name), serving.key_ids, COPY)
        storages = self.read_storages()
        external = {number: attachment for number, attachment in self.read_attachments().items() if attachment.key is not None}
        self.facts['external_attachments'] = {'before': len(external), 'removed': None}
        accepted = _Accepted(state, decision, release.required, copy.ai, storages, external)
        self.require_disk()
        require_still_bound(self.copy.names, self.request.tenant, self.read_binding(), self.bound_databases())
        if self.request.dry_run:
            return self.unchanged(DRY_RUN)
        reserve_record(self.request.record_path, self._record(STARTED, None))
        return self.finish(*self.upgrade(accepted))

    def compare(self, loaded_by: tuple[str, str] | None) -> tuple[CopyFacts, ReleaseFacts, Decision]:
        """The copy as it is now beside the served release, and what follows; ``loaded_by`` is the release that upgraded it."""
        copy = copy_facts(self.stack, self.name, loaded_by, ai_served=self.ai is not None)
        release = release_facts(self.stack, self.served, copy, self.ai)
        return copy, release, decide(copy, release, COPY)

    # -- refusals: nothing is changed before they have all passed ------------------------------------------------------------

    def require_finished_copy(self) -> CopyState:
        state = self.copy.read_state()
        self.copy.require_own(state)
        if state is None:
            raise CodedRefusalError(NO_COPY, f'tenant {self.request.tenant} has no copy on this host: prepare one first')
        if state.status == UPGRADING:
            raise CodedRefusalError(COPY_HALF_UPGRADED, f'an upgrade of {self.name} began at {state.upgrade.started_at} and did not end well: '
                                                        'discard the copy and prepare it again')
        if not self.copy.is_finished(state):
            raise CodedRefusalError(COPY_UNFINISHED, f'{self.name} is not a finished copy ({state.status}): discard it and prepare it again')
        if self.copy.containers():
            raise CodedRefusalError(COPY_IN_USE, f'a container of an earlier run is still there for {self.name}: try again when it has ended, or discard the copy')
        return state

    @property
    def services(self) -> tuple[str, ...]:
        """The services whose code the upgrade runs on the copy."""
        return (ODOO_SERVICE,) if self.ai is None else (ODOO_SERVICE, AI_SERVICE)

    def prove_isolation(self) -> None:
        """Compose itself says what the override makes of each service the upgrade runs, and that each is the served release's.

        The answer holds the secrets of the stack: nothing of it is kept or shown.
        """
        argv = [*self.request.runtime.compose(), '--file', '-', 'config', '--format', 'json', *self.services]
        try:
            rendered = json.loads(self.stack.run(argv, ISOLATION, input=isolation_override(self.services)))
            network = rendered['networks'][DATABASE_NETWORK]
            images = {name: rendered['services'][name]['image'] for name in self.services}
            isolated = network['internal'] is True and not network.get('external') and all(
                self.is_isolated(name, rendered['services'][name]) for name in self.services)
        except (RestoreStageError, ValueError, TypeError, KeyError, AttributeError):
            isolated = False
        if not isolated:
            raise CodedRefusalError(ISOLATION_UNPROVEN, 'compose does not show that the upgrade would reach the database alone')
        for name, image in images.items():
            require_served_image(name, image, self.served)
        self.checks['isolation'] = True

    @staticmethod
    def is_isolated(name: str, service: Mapping[str, object]) -> bool:
        return (service['networks'] == {DATABASE_NETWORK: None} and 'network_mode' not in service
                and all(service['environment'].get(variable) == value for variable, value in ISOLATED_ENVIRONMENT[name].items()))

    def read_storages(self) -> dict[str, bool]:
        """Every object storage of the copy and whether it takes the new attachments; refused when that cannot be told."""
        try:
            present = self.query(STORAGE, STORAGE_TABLE_SQL).strip()
            if present == 'f':
                return {}
            answer = json.loads(self.query(STORAGE, STORAGES_SQL)) if present == 't' else None
            storages, routes = dict(answer['storages']), answer['routes']
            readable = (len(storages) == len(answer['storages']) and type(routes) is int
                        and all(STORAGE_CODE_RE.fullmatch(code) and type(is_default) is bool for code, is_default in storages.items()))
        except (RestoreStageError, ValueError, TypeError, KeyError):
            readable = False
        if not readable:
            raise CodedRefusalError(STORAGE_UNKNOWN, f'the object storage of {self.name} cannot be read')
        if routes:
            raise CodedRefusalError(STORAGE_ROUTED, f'{self.name} sends the attachments of {routes} model(s), field(s) or settings to an object storage by name')
        return storages

    def read_attachments(self) -> dict[int, _Attachment]:
        try:
            rows = json.loads(self.query(ATTACHMENTS, ATTACHMENTS_SQL))
            attachments = {number: _Attachment(key, checksum) for number, key, checksum in rows}
            readable = len(attachments) == len(rows) and all(
                type(number) is int and isinstance(attachment.key, str | None) and isinstance(attachment.checksum, str | None)
                for number, attachment in attachments.items())
        except (ValueError, TypeError):
            readable = False
        if not readable:
            raise RestoreStageError(ATTACHMENTS, 'unreadable_answer')
        return attachments

    def require_disk(self) -> None:
        try:
            size = json.loads(self.stack.psql(DISK, POSTGRES_ADMIN_ROLE, 'postgres', f"SELECT json_build_array(pg_database_size('{self.name}'))"))[0]
            readable = type(size) is int
        except (ValueError, TypeError, IndexError, KeyError):
            readable = False
        if not readable:
            raise RestoreStageError(DISK, 'unreadable_answer')
        require_disk_room(self.stack, _Growth(size), fetched=False, kept=True)

    def query(self, stage: str, sql: str) -> str:
        return self.stack.psql(stage, ODOO_RUNTIME_ROLE, self.name, sql)

    # -- the upgrade ---------------------------------------------------------------------------------------------------------

    def upgrade(self, accepted: _Accepted) -> tuple[str, dict[str, str] | None]:
        """Upgrade the copy and mark it ready again, or answer the failure and leave it as the state file says; the status comes first."""
        try:
            upgrading = replace(accepted.state, status=UPGRADING, upgrade=UpgradeRun(
                self.id, self.served.commit, self.served.odoo_commit, self.started_at.isoformat(), accepted.default_storages, self.work.name))
            self.copy.write_state(upgrading)
            self.work.mkdir(mode=WORK_DIRECTORY_MODE)
            write_new_file(self.work / OVERRIDE_FILE, isolation_override(self.services).encode(), 0o600)
            if accepted.decision.ai in AI_STEPS:
                self.upgrade_ai(accepted)
            self.suspend_storage(accepted)
            tenant_upgrade.upgrade(self.odoo, self.check, self.served.checkout, self.name, ','.join(accepted.required), self.log_path(ODOO_UPGRADE))
            self.checks.update(log_guard=True, smoke=True)
            self.require_containers_gone()
            self.resume_storage(accepted)
            self.prove(accepted, upgrading)
            ignore_termination()  # the outcome is decided: a signal can no longer come between the mark and the record
            remove_work_directories(self.copy.state_dir, self.copy.names.work_prefix)
            self.copy.write_state(replace(upgrading, status=READY, upgrade=None, upgrade_required=None, upgraded=Upgraded(
                self.served.commit, self.served.odoo_commit, self._finished_at().isoformat())))
        except AiStepRefusedError as refusal:
            return REFUSED, {'stage': AI_STAGE, 'reason': refusal.CODE}
        except ReleaseError as error:
            failure = {'stage': UPGRADE, 'reason': error.reason}
        except NamedRefusalError as error:
            failure = {'stage': PROOF, 'reason': error.CODE}
        except (BackupError, OSError) as error:
            failure = failure_of(error)
        except RestoreTerminated as stop:
            failure = {'stage': 'terminated', 'reason': stop.signal_name}
        except BaseException as error:
            ignore_termination()
            self.finish(FAILED, {'stage': UPGRADE, 'reason': type(error).__name__})
            raise
        else:
            return UPGRADED, None
        ignore_termination()
        return FAILED, failure

    def upgrade_ai(self, accepted: _Accepted) -> None:
        """Let the AI service of the release bring the AI state of the copy to its versions, before Odoo changes anything.

        A step that failed is taken back: the copy is ``ready`` again, as :class:`AiStepRefusedError` or with the signal that ended
        the step, but only when nothing writes into it any more and its AI state reads as it did. Otherwise it stays ``upgrading``.
        """
        try:
            self.initialize_ai()
            if self.copy.may_be_written() or copy_ai_state(self.stack, self.name).found != self.ai:
                raise RestoreStageError(AI_STAGE, AI_UPGRADE_FAILED)
        except (BackupError, OSError, RestoreTerminated) as error:
            ignore_termination()
            taken_back = self.ai_state_is(accepted.ai)
            if taken_back:
                remove_work_directories(self.copy.state_dir, self.copy.names.work_prefix)
                self.copy.write_state(accepted.state)
            if isinstance(error, RestoreTerminated):
                raise
            raise (AiStepRefusedError() if taken_back else RestoreStageError(AI_STAGE, AI_UPGRADE_FAILED)) from None

    def initialize_ai(self) -> None:
        name = self.stack.container_name(AI_STAGE)
        argv = [*self.request.runtime.compose(), '--file', str(self.work / OVERRIDE_FILE), 'run', '--rm', '--no-deps', '--pull', 'never', '-T',
                '--name', name, AI_SERVICE, 'python', '-m', 'liwan_ai_service.store', '--initialize-tenant', self.name]
        code, output = self.stack.run_logged(argv, AI_STAGE, name=name)
        self.log_path(AI_STAGE).write_text(output, encoding='utf-8')
        if code != 0:
            raise RestoreStageError(AI_STAGE, AI_UPGRADE_FAILED)

    def ai_state_is(self, before: AiState) -> bool:
        """Whether the AI state is proven to be ``before``, to the last relation, with nothing left that could still change it."""
        try:
            return not self.copy.may_be_written() and copy_ai_state(self.stack, self.name) == before
        except BackupError:
            return False

    def suspend_storage(self, accepted: _Accepted) -> None:
        """New attachments go to the copy's own filestore: the live workspace uses the bucket, under names the copy would give again."""
        if accepted.default_storages:
            self.set_default(SUSPEND, accepted.default_storages, 'false')
        if self.read_storages() != dict.fromkeys(accepted.storages, False):
            raise RestoreStageError(SUSPEND, 'storage_not_suspended')

    def resume_storage(self, accepted: _Accepted) -> None:
        if accepted.default_storages:
            self.set_default(RESUME, accepted.default_storages, 'true')
        if self.read_storages() != accepted.storages:
            raise RestoreStageError(RESUME, 'storage_changed')
        self.checks['object_storage'] = True

    def set_default(self, stage: str, codes: list[str], value: str) -> None:
        listed = ', '.join(f"'{code}'" for code in codes)  # each matched STORAGE_CODE_RE
        self.query(stage, f'UPDATE fs_storage SET use_as_default_for_attachments = {value} WHERE code IN ({listed})')

    def log_path(self, stage: str) -> Path:
        return self.work / f'{stage}.log'

    def odoo(self, args: list[str], stdin: str | None = None) -> str:
        """One Odoo container on the copy under the proven override. Its output holds customer values: it stays in the work directory."""
        stage = ODOO_UPGRADE if stdin is None else SMOKE
        name = self.stack.container_name(stage)
        argv = [*self.request.runtime.compose(), '--file', str(self.work / OVERRIDE_FILE),
                *tenant_upgrade.odoo_run_argv(self.name, args, options=('--name', name))]
        code, output = self.stack.run_logged(argv, stage, input=stdin, name=name)
        self.log_path(stage).write_text(output, encoding='utf-8')
        if code != 0:
            raise CommandFailed(argv, code)
        return output

    def check(self, argv: list[str]) -> int:
        return self.stack.run_logged(argv, LOG_GUARD)[0]

    # -- the proofs ----------------------------------------------------------------------------------------------------------

    def require_containers_gone(self) -> None:
        """The copy is only read once nothing writes to it any more."""
        if self.copy.may_be_written():
            raise RestoreStageError(PROOF, 'container_still_there')
        self.checks['containers_gone'] = True

    def prove(self, accepted: _Accepted, upgrading: CopyState) -> None:
        """The copy itself says that it is the same one, at the running versions, and that no file in object storage was lost or added."""
        self.prove_external_attachments(accepted.external)
        self.copy.require_own(upgrading)
        if self.compare(self.served.identity)[2].action != ACCEPT:
            raise RestoreStageError(PROOF, 'versions_not_current')
        self.checks['versions'] = True

    def prove_external_attachments(self, before: dict[int, _Attachment]) -> None:
        """Every attachment that was in object storage and still exists has the bytes it had, and no other one is there now.

        The object storage is out of reach meanwhile. The pinned ``s3fs`` raises botocore's ``EndpointConnectionError`` for that, which is
        no ``OSError``, so a read fails loudly; ``fs_attachment`` answers an ``OSError`` with empty bytes, and what is written back after
        one is what this proof catches. An upgrade may remove attachments: the record says how many of these are gone.
        """
        after = self.read_attachments()
        self.facts['external_attachments'] = {'before': len(before), 'removed': len(before.keys() - after.keys())}
        kept = all(attachment.keeps(before[number]) if number in before else attachment.key is None for number, attachment in after.items())
        if not kept:
            raise RestoreStageError(PROOF, 'external_attachments_changed')
        self.checks['external_attachments'] = True

    # -- the record ----------------------------------------------------------------------------------------------------------

    def finish(self, status: str, failure: dict[str, str] | None) -> dict[str, object]:
        """The final record in place of the reserved one. An upgraded copy stays even when the record cannot be written."""
        return complete_record(self.request.record_path, self._record(status, failure))

    def unchanged(self, status: str) -> dict[str, object]:
        return {**self._record(status, None), 'record_written': False}

    def _finished_at(self) -> datetime:
        return self.started_at + timedelta(seconds=self.clock() - self.began)

    def _copy_facts(self) -> dict[str, object]:
        """What the state file says now, whatever this run believes it wrote."""
        try:
            state = self.copy.read_state()
        except BackupError:
            return {'copy_status': UNKNOWN, 'upgraded': None}
        return {'copy_status': state and state.status, 'upgraded': state and state.upgraded and asdict(state.upgraded)}

    def _record(self, status: str, failure: dict[str, str] | None) -> dict[str, object]:
        """The audit record. It holds no secret, key or command output."""
        return {
            **audit_facts(operator=self.request.operator, reason=self.request.reason, hostname=self.hostname,
                          started_at=self.started_at, elapsed=self.clock() - self.began),
            'status': status,
            'tenant': self.request.tenant,
            'database': self.copy.names.live,
            'copy': self.name,
            'upgrade_id': self.id,
            'target_commit': self.served.commit,
            'odoo_commit': self.served.odoo_commit,
            **self.facts,
            **self._copy_facts(),
            'checks': dict(self.checks),
            'failure': failure,
            'record_written': True,
        }
