# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""How much free disk a capture or a restore needs, checked before its first byte is written.

The figures come from the workspace itself: what the source database reports before a capture, what the
authenticated manifest states before a restore. A disk that cannot hold them is refused with one stable word.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from typing import TYPE_CHECKING

from deploy.alerts import DEFAULT_DISK_USAGE_PERCENT
from deploy.backup.errors import StorageInsufficientError, require

if TYPE_CHECKING:
    from pathlib import Path

    from deploy.backup.manifest import BackupManifest

# What a capture or a restore leaves free on a disk for everything else that writes there.
STORAGE_RESERVE_BYTES = 512 * 1024 * 1024
# The most copies of the workspace either one keeps in its work directory at a time.
WORKING_COPIES = 2
# What a file takes on a disk beyond its bytes: its last block and its directory entry.
FILE_OVERHEAD_BYTES = 8 * 1024
# What PostgreSQL keeps of its write-ahead log while it loads a database: `max_wal_size`, left at its default of 1 GiB.
WAL_BYTES = 1024 * 1024 * 1024


def space_for(size: int, files: int) -> int:
    """What ``files`` files of ``size`` bytes together take on a disk."""
    return size + files * FILE_OVERHEAD_BYTES


def require_free_storage(directory: Path, needed: int) -> None:
    """Refuse a disk without ``needed`` bytes and the reserve."""
    if shutil.disk_usage(directory).free < needed + STORAGE_RESERVE_BYTES:
        raise StorageInsufficientError


@dataclass(frozen=True)
class Disk:
    """A directory's disk as the kernel reports it; the three numbers a container can print about its own."""

    device: int
    total: int
    free: int

    @classmethod
    def of(cls, directory: Path) -> Disk:
        usage = shutil.disk_usage(directory)
        return cls(os.stat(directory).st_dev, usage.total, usage.free)

    @classmethod
    def from_figures(cls, figures: object) -> Disk:
        require(isinstance(figures, list) and len(figures) == 3 and all(type(value) is int and value >= 0 for value in figures),
                'the Docker disk did not report its size')
        return cls(*figures)

    def shared_with(self, other: Disk) -> bool:
        """Whether two directories share one disk. Either sign is enough: a volume of one file system has a device of its own."""
        return self.device == other.device or self.total == other.total


def require_restore_storage(work: Disk, docker: Disk, manifest: BackupManifest, *, fetched: bool = False, kept: bool = False) -> None:
    """Refuse a restore whose work directory and target cannot both be held, at the moment each of them is largest.

    The work disk holds two copies of the artifact while it is opened, then the opened artifact with the tar of its files.
    The Docker disk holds the new database, its write-ahead log and the files that tar is unpacked to. On one disk the
    second moment adds up. ``fetched`` says the opened artifact is already there, so it is no longer part of what is free.

    ``kept`` says the target stays for days beside live databases that go on writing: with it, and without the artifact, the
    Docker disk must stay below the default threshold of the ``disk_high`` alert. No timer measures the disk: that alert is sent
    only when somebody runs ``deploy/alerts.py`` with a percentage.
    """
    files = space_for(manifest.contents_object_bytes, manifest.contents_object_count)
    artifact = space_for(manifest.plaintext_bytes, manifest.contents_object_count)
    opened = 0 if fetched else artifact
    opening = 0 if fetched else WORKING_COPIES * artifact
    target = manifest.database_bytes + WAL_BYTES + files
    shared = work.shared_with(docker)
    if shared:
        needs = ((min(work.free, docker.free), max(opening, opened + files + target)),)
    else:
        needs = ((work.free, max(opening, opened + files)), (docker.free, target))
    if any(free < needed + STORAGE_RESERVE_BYTES for free, needed in needs):
        raise StorageInsufficientError
    removed = artifact if shared and fetched else 0
    used = docker.total - docker.free - removed + target
    if kept and used * 100 >= DEFAULT_DISK_USAGE_PERCENT * docker.total:
        raise StorageInsufficientError
