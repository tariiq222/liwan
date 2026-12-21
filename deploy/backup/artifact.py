# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""How an artifact is named, laid out, archived and encrypted.

One artifact is one restorable unit: ``database.dump`` and the bucket half
(``objects.index`` beside ``objects/<key>``) inside one reproducible PAX archive, encrypted
with ``aes-256-cbc-pbkdf2`` and written under ``<tenant>/<kind>/<UTC stamp>/``.

The secret reaches ``openssl`` only as ``-pass file:<path>``, never as an argument or an
environment variable, so it cannot be read from a process listing or a shell history.
The key file comes from the keyring (:mod:`deploy.backup.keyring`), which checks its mode and
size, and an existing output file is never overwritten.
"""
from __future__ import annotations

import hashlib
import os
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from deploy.backup import watch
from deploy.backup.dump import run_checked
from deploy.backup.errors import BackupError, require
from deploy.backup.keyring import read_passphrase
from deploy.backup.manifest import (
    BACKUP_KINDS,
    CAPTURE_KINDS,
    STAMP_FORMAT,
    as_utc,
    parse_stamp,
    require_kind,
    require_tenant,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from datetime import datetime

    from deploy.backup.store import ObjectStore

ARTIFACT_NAME = 'artifact.tar'
ARTIFACT_CIPHERTEXT_NAME = 'artifact.tar.enc'
MANIFEST_NAME = 'manifest.json'
CHECKSUMS_NAME = 'checksums.sha256'
_FOOTPRINT_MEMBERS = (ARTIFACT_CIPHERTEXT_NAME, MANIFEST_NAME, CHECKSUMS_NAME)
# What one artifact may hold: the database half, the index of the bucket half, the objects
# themselves under their own keys, and the snapshot manifest that pins them. Nothing else.
DATABASE_MEMBER = 'database.dump'
CONTENTS_MEMBER = 'objects.index'
OBJECTS_DIRECTORY = 'objects'
CHECKSUM_LINE_SEPARATOR = '  '
OPENSSL_BINARY = 'openssl'
HASH_BLOCK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class ArtifactRef:
    """One complete artifact already in the store, addressed by the key layout."""

    tenant: str
    kind: str
    captured_at: datetime
    artifact_key: str
    manifest_key: str

    @property
    def prefix(self) -> str:
        return self.artifact_key.rsplit('/', 1)[0] + '/'


def sha256_file(path: Path) -> str:
    """The digest of a file's bytes, streamed so a large dump is never held in memory."""
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        while block := handle.read(HASH_BLOCK_BYTES):
            digest.update(block)
            watch.moved()
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    """The digest of bytes already in memory, for a manifest or an uploaded listing."""
    return hashlib.sha256(data).hexdigest()


def artifact_prefix(tenant: str, kind: str, captured_at: datetime) -> str:
    """``<tenant>/<kind>/<UTC stamp>/``: the one place the key layout is written."""
    require_tenant(tenant)
    require_kind(kind)
    return f'{tenant}/{kind}/{as_utc(captured_at).strftime(STAMP_FORMAT)}/'


def kind_of(tenant: str, key: str) -> tuple[str, datetime] | None:
    """Split ``<tenant>/<kind>/<stamp>/<name>`` into its kind and capture time.

    Every capture kind is recognised, so an operator's ``candidate`` copy is found when it
    is asked for; which kinds an operation acts on is the caller's ``kinds``, not this split.
    """
    parts = key.split('/')
    if len(parts) != 4 or parts[0] != tenant or parts[1] not in CAPTURE_KINDS:
        return None
    try:
        captured_at = parse_stamp(parts[2])
    except BackupError:
        return None
    return (parts[1], captured_at) if parts[2] == captured_at.strftime(STAMP_FORMAT) else None


def footprints(store: ObjectStore, tenant: str, *, kinds: Sequence[str] = BACKUP_KINDS) -> dict[str, list[ArtifactRef]]:
    """Every complete artifact of the requested kinds, newest first inside each kind.

    The manifest is uploaded last. All three objects must be listed together for
    a copy to count towards structural freshness or be considered for recovery.
    Their presence alone does not authenticate a copy or justify pruning.

    The default is the two retention kinds, so retention and the drill never see an
    operator's ``candidate`` copy; asking for that kind is how a fetch gets it back.
    """
    return inventory_footprints(inventory(store, tenant), tenant, kinds=kinds)


def inventory(store: ObjectStore, tenant: str) -> set[str]:
    """One fully read listing; reject ambiguous listings before deriving any destructive plan."""
    require_tenant(tenant)
    prefix = f'{tenant}/'
    listed = store.list(prefix)
    keys = set(listed)
    require(len(keys) == len(listed) and all(key.startswith(prefix) for key in keys),
            'backup inventory contains duplicate or foreign keys')
    return keys


def inventory_footprints(
    keys: Collection[str], tenant: str, *, kinds: Sequence[str] = BACKUP_KINDS,
) -> dict[str, list[ArtifactRef]]:
    """Find complete artifacts using an existing inventory."""
    require_tenant(tenant)
    for kind in kinds:
        require_kind(kind)
    found: dict[str, dict[str, ArtifactRef]] = {kind: {} for kind in kinds}
    for key in keys:
        parts = key.split('/')
        if len(parts) != 4 or parts[0] != tenant or parts[1] not in found or parts[3] not in _FOOTPRINT_MEMBERS:
            continue
        split = kind_of(tenant, key)
        require(split is not None, 'backup inventory contains a noncanonical artifact stamp')
        if parts[3] != ARTIFACT_CIPHERTEXT_NAME:
            continue
        kind, captured_at = split
        prefix = key.rsplit('/', 1)[0] + '/'
        if not all(prefix + member in keys for member in _FOOTPRINT_MEMBERS):
            continue
        found[kind][prefix] = ArtifactRef(
            tenant=tenant,
            kind=kind,
            captured_at=captured_at,
            artifact_key=key,
            manifest_key=prefix + MANIFEST_NAME,
        )
    return {
        kind: sorted(refs.values(), key=lambda ref: ref.captured_at, reverse=True)
        for kind, refs in found.items()
    }


def checksums(digests: Sequence[str], object_names: Sequence[str]) -> str:
    """``sha256sum -c`` compatible: two spaces between digests and object names."""
    return ''.join(
        f'{digest}{CHECKSUM_LINE_SEPARATOR}{name}\n'
        for digest, name in zip(digests, object_names)
    )


def copy_checksums(ciphertext_digest: str, manifest_digest: str) -> bytes:
    return checksums((ciphertext_digest, manifest_digest), (ARTIFACT_CIPHERTEXT_NAME, MANIFEST_NAME)).encode('utf-8')


def archive_snapshot(source_dir: Path, target_tar: Path) -> str:
    """Write one reproducible archive of a snapshot tree and return its digest.

    The tree holds ``database.dump`` and the bucket half — ``objects.index`` beside
    ``objects/<key>`` — so one artifact is one restorable unit: a restore needs both or
    neither, and an archive that carries one without the other is refused before it is
    written. Every name is sorted and every header field is fixed (mode, uid, gid, uname,
    gname, mtime), so the same input produces the same bytes and the manifest digest is a
    fact about the data. Sorted order also puts ``objects.index`` before every object, so a
    streaming reader learns what it must find before it reads one byte of it.

    The standard library writes the archive on purpose: the ``tar`` on an operator's
    machine is bsdtar, which rejects ``--sort=name`` and ``--mtime``, so a shell-out could
    not promise the fixed metadata this function promises.

    The format is PAX, not USTAR: USTAR's octal size field overflows at 8 GiB and its name
    fields at 256 bytes, and a tenant's dump or an object key can pass either. PAX writes a
    header record only for a member that needs one, so an ordinary tree is still
    byte-for-byte reproducible, and ``tarfile`` reads every format.
    """
    require(source_dir.is_absolute(), 'the archive source must be an absolute path')
    require(source_dir.is_dir(), 'the archive source must be an existing directory')
    for member in (DATABASE_MEMBER, CONTENTS_MEMBER):
        require((source_dir / member).is_file(),
                f'the archive source holds no {member}: one backup is both halves')
    _fresh_path(target_tar, 'archive')
    members = _archive_members(source_dir)
    require(bool(members), 'the archive source holds nothing to capture')
    with tarfile.open(target_tar, 'w', format=tarfile.PAX_FORMAT) as archive:
        for relative, path, is_directory in members:
            _add_member(archive, relative, path, is_directory)
            archive.members.clear()  # the headers of written members, kept by tarfile for a reader
    return sha256_file(target_tar)


def tar_members(bundle):
    """Every member of an open tar in order. ``tarfile`` keeps each header it read, and the list grows with the files."""
    while (member := bundle.next()) is not None:
        bundle.members.clear()
        yield member


def extract_archive(archive: Path, destination: Path) -> None:
    """Extract an artifact inside ``destination`` and nowhere else: every member is checked before the first is written."""
    destination.mkdir(mode=0o700)
    root = destination.resolve()
    with tarfile.open(archive, 'r') as bundle:
        for member in tar_members(bundle):
            target = (root / member.name).resolve()
            require(
                target == root or root in target.parents,
                f'the artifact holds a member outside the restore directory: {member.name}',
            )
            # `data` is the only filter that matches this check and also refuses links,
            # devices and absolute names on its own, so a member cannot be written outside
            # the root even if the check above changed. Naming it explicitly also silences
            # Python 3.12's pending-default warning, which would otherwise reach the
            # command line's stderr.
            require(not (member.issym() or member.islnk() or member.isdev()),
                    f'the artifact holds a link or device member: {member.name}')
            # A sparse member writes more bytes than the archive holds; a capture never makes one.
            require(not member.issparse(), f'the artifact holds a sparse member: {member.name}')
    with tarfile.open(archive, 'r') as bundle:
        _extract_all(bundle, destination)


def _extract_all(bundle: tarfile.TarFile, destination: Path) -> None:
    """Extract with the ``data`` filter where it exists (3.12+), else the checked members.

    Every member was proven to sit inside the destination above, so the 3.9 path is safe;
    the ``data`` filter additionally refuses links, devices and absolute names on its own,
    and naming it silences 3.12's pending-default warning.
    """
    options = {'filter': 'data'} if hasattr(tarfile, 'data_filter') else {}
    for member in tar_members(bundle):
        bundle.extract(member, destination, **options)
        watch.moved()


def openssl_argv(
    source: Path,
    destination: Path,
    key_file: Path,
    *,
    decrypt: bool,
) -> list[str]:
    """The exact openssl invocation: the secret is a file path, never an argument.

    ``-pass file:<path>`` is the only form used. ``-pass pass:``/``env:``/``fd:`` would put
    the secret somewhere it can be read from a process listing or a shell history, so this
    function cannot produce them.
    """
    return [
        OPENSSL_BINARY,
        'enc',
        *(['-d'] if decrypt else []),
        '-aes-256-cbc',
        '-pbkdf2',
        '-salt',
        '-in',
        str(source),
        '-out',
        str(destination),
        '-pass',
        f'file:{key_file}',
    ]


def encrypt_file(
    plaintext: Path,
    ciphertext: Path,
    *,
    key_file: Path,
    runner: Callable[..., object] = watch.run,
) -> str:
    """Encrypt one file and return the ciphertext digest; never overwrite an output."""
    _absolute_file(plaintext, 'plaintext')
    _fresh_path(ciphertext, 'ciphertext')
    read_passphrase(key_file)
    run_checked(runner, openssl_argv(plaintext, ciphertext, key_file, decrypt=False), 'openssl encryption')
    require(ciphertext.is_file(), 'openssl reported success but wrote no ciphertext')
    return sha256_file(ciphertext)


def decrypt_file(
    ciphertext: Path,
    plaintext: Path,
    *,
    key_file: Path,
    runner: Callable[..., object] = watch.run,
) -> str:
    """Decrypt one file and return the plaintext digest; never overwrite an output."""
    _absolute_file(ciphertext, 'ciphertext')
    _fresh_path(plaintext, 'plaintext')
    read_passphrase(key_file)
    run_checked(runner, openssl_argv(ciphertext, plaintext, key_file, decrypt=True), 'openssl decryption')
    require(plaintext.is_file(), 'openssl reported success but wrote no plaintext')
    return sha256_file(plaintext)


def _fresh_path(path: Path, what: str) -> Path:
    """A path this run may create; an existing one is refused, never overwritten."""
    require(path.is_absolute(), f'{what} must be an absolute path')
    require(not path.exists(), f'{what} already exists; refusing to overwrite: {path}')
    return path


def _absolute_file(path: Path, what: str) -> Path:
    require(path.is_absolute(), f'{what} must be an absolute path')
    require(path.is_file(), f'{what} must be an existing file')
    return path


def _add_member(archive: tarfile.TarFile, relative: str, path: Path, is_directory: bool) -> None:
    """Add one member with every variable header field pinned to a constant."""
    info = tarfile.TarInfo(name=relative + '/' if is_directory else relative)
    info.type = tarfile.DIRTYPE if is_directory else tarfile.REGTYPE
    info.mode = 0o755 if is_directory else 0o644
    info.uid = 0
    info.gid = 0
    info.uname = ''
    info.gname = ''
    info.mtime = 0
    if is_directory:
        archive.addfile(info)
        return
    info.size = path.stat().st_size
    with path.open('rb') as handle:
        archive.addfile(info, handle)
    watch.moved()


def _archive_members(source_dir: Path) -> list[tuple[str, Path, bool]]:
    """Every directory and regular file under the source, in sorted path order.

    Only a member of the one artifact format is accepted: a tree that also carries another
    name is refused, so a second copy of the files cannot ride along unnoticed.
    """
    members: list[tuple[str, Path, bool]] = []
    for root, directories, files in os.walk(source_dir):
        directories.sort()
        files.sort()
        for name in directories + files:
            path = Path(root, name)
            relative = path.relative_to(source_dir).as_posix()
            is_directory = path.is_dir() and not path.is_symlink()
            require(
                is_directory or (path.is_file() and not path.is_symlink()),
                f'the archive source holds a symlink or a special file that a restore '
                f'cannot reproduce: {relative}',
            )
            require(
                is_artifact_member(relative),
                f'the archive source holds a member that is not part of one backup: {relative}',
            )
            members.append((relative, path, is_directory))
    members.sort(key=lambda member: member[0])
    return members


def is_artifact_member(relative: str) -> bool:
    """Whether one archive member name belongs to the one backup format."""
    return (
        relative in (DATABASE_MEMBER, CONTENTS_MEMBER, MANIFEST_NAME)
        or relative == OBJECTS_DIRECTORY
        or relative.startswith(OBJECTS_DIRECTORY + '/')
    )
