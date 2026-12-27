# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The refusal types of the backup package, and the one assertion helper.

A failed check raises :class:`BackupError`; nothing that claims success is uploaded,
written or recorded after it. A retired tenant is not a failure but an outcome, so it
has its own type and raises no alert.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from deploy.backup.capture import PurgeReport


class BackupError(Exception):
    """A check refused the run or a step failed; no success evidence was written."""


class NamedRefusalError(BackupError):
    """A refusal with a stable word of its own, ``CODE``, which a caller may report and an alert may carry."""

    CODE: str

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.CODE)


class BackupFormatError(NamedRefusalError):
    """The manifest is of a format this release does not read: the artifact needs the release that wrote it."""

    CODE = 'backup_format_retired'


class StorageInsufficientError(NamedRefusalError):
    """The disk has no room for the workspace."""

    CODE = 'storage_insufficient'


class StageStalledError(NamedRefusalError):
    """A stage moved nothing for too long: it is stuck, whatever the size of the workspace."""

    CODE = 'artifact_stalled'


class StageCeilingError(NamedRefusalError):
    """The job ran past the total time its size allows (``watch.ceiling_seconds``): it moves, but too slowly to finish."""

    CODE = 'stage_ceiling'


class CaptureLimitError(NamedRefusalError):
    """A stage wrote more than the workspace holds."""

    CODE = 'artifact_limit'


class ObjectStorageUnsupportedError(NamedRefusalError):
    """The workspace keeps files in its own bucket, which no capture copies: nothing on the host is at fault."""

    CODE = 'object_storage_unsupported'


class BackupHeldError(BackupError):
    """A release holds this database: the capture yields, writes nothing, and the next run captures it.

    The command line reports it as :data:`deploy.backup.cli.EXIT_HELD`, not as a failure.
    """

    def __init__(self, database: str) -> None:
        super().__init__(f'held by a release: {database}')
        self.database = database


class BackupBusyError(NamedRefusalError):
    """Another capture of this database runs now: this one yields, writes nothing, and a later run captures it.

    The command line reports it with the exit code of a held database, :data:`deploy.backup.cli.EXIT_HELD`, and this word.
    """

    CODE = 'backup_in_progress'


class RestoreBusyError(NamedRefusalError):
    """Another run prepares, upgrades or discards the restored copy of this database, or prepares or upgrades another one on this
    host, or a process one left behind is still running: this one changes nothing."""

    CODE = 'restore_in_progress'


class ReleaseUnfinishedError(NamedRefusalError):
    """A release of this host was started and is not over, or it halted: nothing may keep its next step waiting."""

    CODE = 'release_in_progress'


class TenantRetiredError(Exception):
    """The registry marks the tenant retired: its workspace is being or has been deleted.

    This is an outcome, not a failure. A retired tenant has nothing left worth backing up
    and its artifacts are purged, so neither a capture nor the freshness check may raise
    an alert.
    """


class TenantUnboundError(BackupError):
    """The registry was read, and it does not bind the tenant: it was never here, or its deletion is over."""


class PurgeIncompleteError(BackupError):
    """The prefix still held objects after the second pass; the tenant's backups are not gone."""

    def __init__(self, report: PurgeReport) -> None:
        super().__init__(f'purge incomplete: {report.remaining} object(s) remain under the tenant prefix')
        self.report = report


def require(condition: bool, message: str) -> None:
    """Refuse the run with ``message`` unless ``condition`` holds."""
    if not condition:
        raise BackupError(message)
