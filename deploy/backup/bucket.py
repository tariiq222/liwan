# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The bucket half of one backup: every referenced object, indexed, copied out and written back.

A capture copies a store Odoo is still writing to, so the half it copies is never a
listing: it is exactly the objects the database dump references, each one checked against
the size and the SHA-1 the dump itself holds for it. An object nothing references is not
part of the backup, and a file written after the dump's snapshot is never read.
:class:`BucketSource` is that boundary and nothing more: the operations a capture and a
restore need, injected, so the rule about what a complete copy is can be proven without a
network or a credential.

The index is the digest of the copy: one ``<sha256>  <key>`` line per object, sorted by
key, which is the ``snapshot`` tree-digest convention applied to object keys. In the sorted
archive it travels after ``database.dump``, ``manifest.json`` and the ``objects`` directory
entry, and before every object under ``objects/``, so a streaming reader knows every object
it must find before it reads one byte of them.

A shortfall is a refusal, never a warning: a referenced object the source no longer holds,
or one whose size or SHA-1 differs from the dump, raises :class:`ReferencedObjectsError`,
which carries counts and never a key; a key that could leave the root raises
:class:`deploy.backup.errors.BackupError`. :func:`populate` reads every object back after
writing it, because a write that returned is not proof the object arrived.

No credential lives in this module or in anything it returns: a source holds the key and
the bucket name, while only object keys, counts and digests come out of it.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, Protocol

from deploy import s3_client
from deploy.backup import watch
from deploy.backup.artifact import (
    CONTENTS_MEMBER,
    HASH_BLOCK_BYTES,
    OBJECTS_DIRECTORY,
    sha256_bytes,
    sha256_file,
)
from deploy.backup.errors import BackupError, ObjectStorageUnsupportedError, require
from deploy.backup.manifest import SHA256_RE, is_non_negative_int, require_half_digest

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

INDEX_LINE_SEPARATOR = '  '
# A write opens its parent and its target without following a link: an object is a plain
# file at a key, and a link at either place would write outside the root.
NO_FOLLOW = getattr(os, 'O_NOFOLLOW', 0)
DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | NO_FOLLOW
# How an attachment row names its object. In a filestore `store_fname` is the key itself;
# in a bucket it is `<storage code>://<key>`. A bound tenant may use both.
BUCKET_REFERENCE_SEPARATOR = '://'
TENANT_EXTERNAL_PREFIX = '@bucket'
SHA1_RE = re.compile(r'^[0-9a-f]{40}$')


@dataclass(frozen=True)
class ObjectMeta:
    """One object of a tree: its key and its size."""

    key: str
    size: int


@dataclass(frozen=True)
class ObjectReference:
    """What the dump says one referenced object is: the attachment's SHA-1 and its size."""

    sha1: str
    size: int

    def __post_init__(self) -> None:
        require(isinstance(self.sha1, str) and bool(SHA1_RE.fullmatch(self.sha1)),
                'an object reference needs the lowercase SHA-1 the attachment row holds')
        require(is_non_negative_int(self.size), 'an object reference needs a non-negative size')


class ReferencedObjectsError(BackupError):
    """The source did not hold every object the dump references, byte for byte.

    The message carries counts only: an attachment key is tenant data and never reaches a
    log line or an alert.
    """

    def __init__(self, missing: int, altered: int) -> None:
        super().__init__(
            f'{missing} referenced object(s) missing and {altered} altered: '
            'the source does not hold what the dump references',
        )
        self.missing = missing
        self.altered = altered


class BucketSource(Protocol):
    """The object operations a capture and a restore need, and nothing else.

    A capture uses :meth:`reference_key` and :meth:`get_files`; a restore uses
    :meth:`put_file` and :meth:`readback_sha256`.
    """

    def reference_key(self, store_fname: str) -> str:
        """The object key an attachment's ``store_fname`` names here, or a refusal."""

    def get_files(self, sizes: Mapping[str, int], root: Path) -> set[str]:
        """Copy referenced objects to ``root/<key>``; return the keys refused for a size mismatch."""

    def readback_sha256(self, key: str, expected_size: int) -> str:
        """Hash the stored bytes, with the private artifact's file size as the read limit."""

    def put_file(self, key: str, source: Path) -> None: ...


@dataclass(frozen=True)
class BucketManifest:
    """What one copied bucket half is: its index, the index digest, the objects and their bytes.

    ``index`` is the exact ``objects.index`` content, built from the bytes on disk after the
    copy, so the digest describes what was copied rather than what the dump promised. It
    carries every object key, because a restore needs them; it carries no bucket name,
    credential or access key, and :meth:`payload` never grows one.
    """

    index: bytes
    index_sha256: str
    object_count: int
    object_bytes: int

    def payload(self) -> dict[str, object]:
        return {
            'contents_sha256': self.index_sha256,
            'contents_object_count': self.object_count,
            'contents_object_bytes': self.object_bytes,
        }


class DirectoryBucket:
    """A directory as a bucket: the same object keys, on the host.

    A tenant whose files live in ``<data_dir>/filestore/<db>`` already has the bucket's
    key layout on disk, so a capture reads the same operations without a network. A read
    never follows a link, at the object or at any parent: a link is an object this source
    does not hold, for the same reason the archive refuses one.
    """

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root)

    def reference_key(self, store_fname: str) -> str:
        return filestore_reference_key(store_fname)

    def get_files(self, sizes: Mapping[str, int], root: Path) -> set[str]:
        for key, size in sizes.items():
            parts = object_key_parts(key)
            descriptor = _open_object(self._root, parts)
            if descriptor is None:
                continue
            target = root.joinpath(*parts)
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with os.fdopen(descriptor, 'rb') as incoming, target.open('xb') as outgoing:
                # One byte past the stated size is enough for the comparison that follows to find it altered.
                _copy_at_most(incoming, outgoing, size + 1)
        return set()

    def readback_sha256(self, key: str, expected_size: int) -> str:
        descriptor = _open_object(self._root, object_key_parts(key))
        if descriptor is None:
            raise s3_client.ObjectNotFound('the stored file is absent')
        digest = _ReadbackDigest(expected_size)
        with os.fdopen(descriptor, 'rb') as incoming:
            _copy_at_most(incoming, digest, expected_size + 1)
        return digest.hexdigest()

    def put_file(self, key: str, source: Path) -> None:
        """Write a new object without following a symlink at the target or at any parent."""
        parts = object_key_parts(key)
        parent = _open_parent(self._root, parts)
        try:
            _write_new_object(parts[-1], parent, source, key)
        finally:
            os.close(parent)


class S3BucketSource:
    """An S3-compatible (OCI Object Storage) tenant bucket behind :class:`BucketSource`.

    Credentials stay inside :class:`deploy.s3_client.S3Store`; only object keys, sizes and
    bytes cross this boundary. Empty (0-byte) objects use single-shot ``PUT`` with
    ``If-None-Match: *`` because multipart upload refuses empty streams, while non-empty
    objects stream through bounded multipart upload with the same non-overwrite precondition.
    """

    def __init__(self, store: s3_client.S3Store) -> None:
        self._store = store

    @classmethod
    def from_credentials(
        cls,
        credentials: s3_client.Credentials,
        *,
        transport: object | None = None,
    ) -> S3BucketSource:
        return cls(s3_client.S3Store(credentials, transport=transport))

    def reference_key(self, store_fname: str) -> str:
        return bucket_reference_key(store_fname)

    def get_files(self, sizes: Mapping[str, int], root: Path) -> set[str]:
        altered = set()
        for key, size in sizes.items():
            target = root.joinpath(*object_key_parts(key))
            try:
                # The dump bounds the GET even if the provider's HEAD changes before it.
                if self._store.head(key) != size:
                    altered.add(key)
                    continue
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                self._store.get_file(key, target, expected_size=size)
                watch.moved()
            except s3_client.ObjectNotFound:
                # Left absent so the capture counts it and retries with a new dump.
                continue
        return altered

    def readback_sha256(self, key: str, expected_size: int) -> str:
        object_key_parts(key)
        if self._store.head(key) != expected_size:
            raise s3_client.StorageError('stored object size does not match the artifact')
        digest = _ReadbackDigest(expected_size)
        self._store.stream_file(key, digest, expected_size=expected_size)
        return digest.hexdigest()

    def require_empty(self) -> None:
        try:
            keys = self._store.list('')
        except s3_client.StorageError:
            raise BackupError('the destination attachment bucket could not be inspected') from None
        require(not keys, 'the destination attachment bucket is not empty')

    def put_file(self, key: str, source: Path) -> None:
        object_key_parts(key)
        require(source.is_file() and not source.is_symlink(), f'source object must be a regular file: {key}')
        if source.stat().st_size == 0:
            self._store.put(key, b'')
            return
        self._store.put_file(key, source)


class TenantBucket:
    """Artifact keys keep the local filestore and the tenant's external keys disjoint."""

    def __init__(self, local: DirectoryBucket | None, remote: S3BucketSource, storage_code: str) -> None:
        self.local = local
        self.remote = remote
        self.storage_code = storage_code

    def reference_key(self, store_fname: str) -> str:
        if BUCKET_REFERENCE_SEPARATOR not in store_fname:
            return filestore_reference_key(store_fname)
        code, _, _ = store_fname.partition(BUCKET_REFERENCE_SEPARATOR)
        require(code == self.storage_code, 'attachment storage code does not match the trusted binding')
        return f'{TENANT_EXTERNAL_PREFIX}/{code}/{bucket_reference_key(store_fname)}'

    def remote_key(self, key: str) -> str:
        parts = object_key_parts(key)
        require(len(parts) >= 3 and parts[:2] == (TENANT_EXTERNAL_PREFIX, self.storage_code),
                'artifact attachment storage code does not match the trusted binding')
        return '/'.join(parts[2:])

    def get_files(self, sizes: Mapping[str, int], root: Path) -> set[str]:
        local = {key: size for key, size in sizes.items() if not is_external_key(key)}
        remote = {self.remote_key(key): size for key, size in sizes.items() if is_external_key(key)}
        altered = set()
        if local:
            require(self.local is not None, 'a local filestore is required for local attachment files')
            altered.update(self.local.get_files(local, root))
        if remote:
            external_root = root / TENANT_EXTERNAL_PREFIX / self.storage_code
            external_root.mkdir(mode=0o700, parents=True)
            altered.update(
                f'{TENANT_EXTERNAL_PREFIX}/{self.storage_code}/{key}'
                for key in self.remote.get_files(remote, external_root)
            )
        return altered

    def readback_sha256(self, key: str, expected_size: int) -> str:
        return self.remote.readback_sha256(self.remote_key(key), expected_size)

    def put_file(self, key: str, source: Path) -> None:
        self.remote.put_file(self.remote_key(key), source)


def is_external_key(key: str) -> bool:
    return key.partition('/')[0] == TENANT_EXTERNAL_PREFIX


class _ReadbackDigest:
    """Hash at most the authenticated file's bytes, refusing a short or oversized read."""

    def __init__(self, expected_size: int) -> None:
        self._digest = hashlib.sha256()
        self._remaining = expected_size

    def write(self, data: bytes) -> int:
        if len(data) > self._remaining:
            raise s3_client.StorageError('stored object size does not match the artifact')
        self._digest.update(data)
        self._remaining -= len(data)
        watch.moved()
        return len(data)

    def hexdigest(self) -> str:
        if self._remaining:
            raise s3_client.StorageError('stored object size does not match the artifact')
        return self._digest.hexdigest()


def _copy_at_most(incoming: BinaryIO, outgoing: s3_client.DownloadSink, limit: int) -> None:
    while limit > 0 and (block := incoming.read(min(HASH_BLOCK_BYTES, limit))):
        outgoing.write(block)
        limit -= len(block)
        watch.moved()


def require_object_key(key: str) -> str:
    """A relative, index-safe object path, sharing :func:`deploy.s3_client.relative_key_parts`.

    A control character is refused without echoing it: the index is one line per object, so
    a key carrying a newline would close that line and forge another, and a tab or a NUL
    would make a key no longer name the bytes it holds.
    """
    object_key_parts(key)
    return key


def object_key_parts(key: str) -> tuple[str, ...]:
    """The path components of a validated object key."""
    require(isinstance(key, str) and bool(key), 'object key must be a relative object path')
    require(
        not _has_control_character(key),
        'object key must not carry a control character (newline, carriage return, tab or other)',
    )
    try:
        parts = s3_client.relative_key_parts(key)
    except s3_client.StorageError:
        raise BackupError('object key must be a relative object path') from None
    require(
        INDEX_LINE_SEPARATOR not in key,
        'object key must not contain the two spaces the index uses as its separator',
    )
    return parts


def _has_control_character(key: str) -> bool:
    return any(character < ' ' or character == '\x7f' for character in key)


def filestore_reference_key(store_fname: str) -> str:
    """The key of an attachment stored in a filestore: its ``store_fname`` as it is."""
    require(isinstance(store_fname, str), 'an attachment reference must be text')
    if BUCKET_REFERENCE_SEPARATOR in store_fname:
        raise ObjectStorageUnsupportedError('the workspace keeps files on object storage without a trusted capture binding')
    key = require_object_key(store_fname)
    require(not is_external_key(key), 'a filestore path uses the reserved external object namespace')
    return key


def bucket_reference_key(store_fname: str) -> str:
    """The key of an attachment stored in a bucket: the part after ``<storage code>://``."""
    require(isinstance(store_fname, str), 'an attachment reference must be text')
    code, separator, key = store_fname.partition(BUCKET_REFERENCE_SEPARATOR)
    require(bool(code) and bool(separator),
            'an attachment of this bucket names a filestore path: one source holds one shape')
    return require_object_key(key)


def _open_object(root: Path, parts: Sequence[str]) -> int | None:
    """Open one object for reading without following a link, or ``None`` when it is not there.

    Not there covers an absent name, a link at the object or at a parent, and anything
    that is not a regular file: none of them is an object this source holds.
    """
    try:
        descriptor = os.open(root, DIRECTORY_FLAGS)
    except OSError:
        raise BackupError('the object root is not a directory this run may read') from None
    try:
        for part in parts[:-1]:
            child = os.open(part, DIRECTORY_FLAGS, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        # Non-blocking, so a FIFO planted at the key is seen as not-a-file instead of waiting for a writer.
        opened = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | NO_FOLLOW, dir_fd=descriptor)
    except OSError:
        return None
    finally:
        os.close(descriptor)
    if not stat.S_ISREG(os.fstat(opened).st_mode):
        os.close(opened)
        return None
    return opened


def _open_parent(root: Path, parts: Sequence[str]) -> int:
    """Open the object's parent directory, refusing a symlink anywhere on the way."""
    try:
        descriptor = os.open(root, DIRECTORY_FLAGS)
    except OSError:
        raise BackupError('the object root is not a directory this run may write') from None
    try:
        for part in parts[:-1]:
            try:
                os.mkdir(part, mode=0o700, dir_fd=descriptor)
            except FileExistsError:
                pass
            except OSError:
                raise BackupError('a parent directory of the object key cannot be created') from None
            try:
                child = os.open(part, DIRECTORY_FLAGS, dir_fd=descriptor)
            except OSError:
                raise BackupError(
                    'a parent of the object key is a symlink or not a directory',
                ) from None
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _write_new_object(name: str, parent: int, source: Path, key: str) -> None:
    """Create one new object, refusing an existing name and a link at that name."""
    try:
        descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NO_FOLLOW, 0o600,
                             dir_fd=parent)
    except OSError:
        raise BackupError(
            f'object already written or not a plain new file (symlink or directory): {key}',
        ) from None
    try:
        with os.fdopen(descriptor, 'wb') as target, source.open('rb') as incoming:
            shutil.copyfileobj(incoming, target)
    except BaseException:
        try:
            os.unlink(name, dir_fd=parent)
        except OSError:
            pass
        raise


def require_objects(objects: Sequence[ObjectMeta]) -> list[ObjectMeta]:
    """The objects as a key-sorted list, or a refusal for a duplicate, colliding or malformed entry."""
    seen: set[str] = set()
    ordered: list[ObjectMeta] = []
    for meta in objects:
        require(isinstance(meta, ObjectMeta), 'an object list holds ObjectMeta only')
        require_object_key(meta.key)
        require(
            is_non_negative_int(meta.size),
            f'object size must be a non-negative integer: {meta.key}',
        )
        require(meta.key not in seen, f'the object list names the same object twice: {meta.key}')
        seen.add(meta.key)
        ordered.append(meta)
    ordered.sort(key=lambda meta: meta.key)
    for meta in ordered:
        parts = meta.key.split('/')
        for depth in range(1, len(parts)):
            ancestor = '/'.join(parts[:depth])
            require(
                ancestor not in seen,
                f'the object list has both an object and a path under it: {ancestor} and {meta.key}',
            )
    return ordered


def index_bytes(objects: Sequence[ObjectMeta], digests: Mapping[str, str]) -> bytes:
    """``<object sha256>  <key>`` per object, sorted by key: the tree-digest convention."""
    lines: list[bytes] = []
    for meta in require_objects(objects):
        digest = digests.get(meta.key)
        require(
            isinstance(digest, str) and bool(SHA256_RE.fullmatch(digest)),
            f'the index needs a lowercase SHA-256 digest for every object: {meta.key}',
        )
        lines.append(digest.encode('ascii') + INDEX_LINE_SEPARATOR.encode('ascii')
                     + os.fsencode(meta.key) + b'\n')
    return b''.join(lines)


def totals(objects: Sequence[ObjectMeta]) -> tuple[int, int]:
    """The object count and the sum of their sizes."""
    ordered = require_objects(objects)
    return len(ordered), sum(meta.size for meta in ordered)


def list_tree(root: Path) -> list[ObjectMeta]:
    """Every object under a directory that holds them by key, key-sorted.

    A symlink is refused: an object a restore cannot reproduce is not one this package
    copies, and a link can point at bytes outside the tree.
    """
    require(root.is_dir(), f'the object tree must be an existing directory: {root}')
    objects: list[ObjectMeta] = []
    for directory, subdirectories, names in os.walk(root, onerror=_unreadable_directory):
        for name in (*subdirectories, *names):
            path = Path(directory, name)
            relative = path.relative_to(root).as_posix()
            require(not path.is_symlink(), f'the object tree holds a symlink: {relative}')
            require(
                path.is_dir() or path.is_file(),
                f'the object tree holds a special file: {relative}',
            )
        for name in names:
            path = Path(directory, name)
            objects.append(ObjectMeta(key=path.relative_to(root).as_posix(), size=path.stat().st_size))
    return require_objects(objects)


def tree_manifest(root: Path) -> BucketManifest:
    """The manifest of a directory holding objects by key, computed from its bytes."""
    objects = list_tree(root)
    digests = {meta.key: sha256_file(root.joinpath(*meta.key.split('/'))) for meta in objects}
    index = index_bytes(objects, digests)
    count, total = totals(objects)
    return BucketManifest(
        index=index,
        index_sha256=sha256_bytes(index),
        object_count=count,
        object_bytes=total,
    )


def copy_out(
    source: BucketSource | None,
    references: Mapping[str, ObjectReference],
    destination: Path,
) -> BucketManifest:
    """Read exactly the referenced objects into ``destination`` and write their index.

    ``references`` is what the dump holds: every object key an attachment names, with that
    attachment's SHA-1 and size. ``source=None`` is the control plane's database-only
    source: it has no bucket and references nothing, so its contents half is the empty
    index, written the same way so every artifact has one shape.

    ``destination`` must be an existing directory this run owns. An object the source does
    not hold, or holds with another size or SHA-1, raises :class:`ReferencedObjectsError`
    and no index is written. An object the source returned that nothing references is a
    refusal too: the copy is the referenced set, exactly.
    """
    require(destination.is_absolute(), 'the object directory must be an absolute path')
    require(destination.is_dir(), 'the object directory must be an existing directory')
    require(
        not (destination / CONTENTS_MEMBER).exists()
        and not (destination / OBJECTS_DIRECTORY).exists(),
        'the object directory already holds a copy; refusing to overwrite',
    )
    require(source is not None or not references, 'a database-only source references no object')
    expected = require_objects([ObjectMeta(key=key, size=reference.size) for key, reference in references.items()])
    objects_root = destination / OBJECTS_DIRECTORY
    objects_root.mkdir(mode=0o700)
    refused_sizes = _get_files(source, {meta.key: meta.size for meta in expected}, objects_root) if expected else set()
    missing = altered = 0
    for meta in expected:
        target = objects_root.joinpath(*meta.key.split('/'))
        if meta.key in refused_sizes:
            altered += 1
        elif target.is_symlink() or not target.is_file():
            missing += 1
        elif target.stat().st_size != meta.size or sha1_file(target) != references[meta.key].sha1:
            altered += 1
    if missing or altered:
        raise ReferencedObjectsError(missing, altered)
    copied = tree_manifest(objects_root)
    require(
        (copied.object_count, copied.object_bytes) == totals(expected),
        'the copied objects are not the ones the dump references',
    )
    (destination / CONTENTS_MEMBER).write_bytes(copied.index)
    return copied


def sha1_file(path: Path) -> str:
    """The SHA-1 Odoo stores as an attachment's ``checksum``, streamed."""
    # Odoo's own attachment checksum, compared with the dump's value: an identity, not a security digest.
    digest = hashlib.sha1()
    with path.open('rb') as handle:
        while block := handle.read(HASH_BLOCK_BYTES):
            digest.update(block)
            watch.moved()
    return digest.hexdigest()


def compare(index: bytes, root: Path) -> list[str]:
    """Every object the index pins that ``root`` lacks or holds different, and every extra one.

    ``root`` is the objects directory a fetch or a restore wrote. An object the index does
    not name is listed too: the count and the digest of the tree are then no longer what the
    manifest pinned, so a restore of it is not the copy the operator was promised.
    """
    short, extra = _differences(index, root)
    return sorted(short + extra)


def _differences(index: bytes, root: Path) -> tuple[list[str], list[str]]:
    """The keys the index names that ``root`` lacks or holds different, and the extra keys."""
    expected = parse_index(index)
    found = {
        meta.key: sha256_file(root.joinpath(*meta.key.split('/')))
        for meta in list_tree(root)
    }
    short = sorted(key for key, digest in expected.items() if found.get(key) != digest)
    extra = sorted(key for key in found if key not in expected)
    return short, extra


def parse_index(index: bytes) -> dict[str, str]:
    """The object digests an index names, or a refusal for a malformed, repeated or forged line.

    Every line is exactly ``<64 lowercase hex>  <key>`` with a control-free key, the shape
    the writer produces. A reader that accepted anything looser would let a key carrying a
    newline pass as two ordinary objects.
    """
    if not index:
        return {}
    malformed = f'{CONTENTS_MEMBER} is malformed: one <sha256>  <key> line per object'
    require(index.endswith(b'\n'), malformed)
    separator = INDEX_LINE_SEPARATOR.encode('ascii')
    digests: dict[str, str] = {}
    for line in index.split(b'\n')[:-1]:
        fields = line.split(separator)
        require(
            len(fields) == 2
            and bool(fields[0])
            and bool(fields[1])
            and bool(SHA256_RE.fullmatch(fields[0].decode('ascii', 'replace'))),
            malformed,
        )
        digest, decoded = fields[0].decode('ascii'), os.fsdecode(fields[1])
        require_object_key(decoded)
        require(decoded not in digests, f'{CONTENTS_MEMBER} names the same object twice: {decoded}')
        digests[decoded] = digest
    return digests


def populate(
    source_root: Path, target: BucketSource, expected_sha256: str, *, external_only: bool = False,
) -> int:
    """Write an extracted artifact's objects into the bucket, then read each one back.

    The local half is checked first: ``objects.index`` must match ``expected_sha256`` from
    the pinned manifest before a single write, an artifact that is short of the objects its
    own index names is refused, and an object the index does not name is refused as its own
    defect. A read-back that differs from the bytes written is a failure, because a
    successful write is not proof the object arrived.
    """
    require(source_root.is_absolute() and source_root.is_dir(),
            'populate needs the absolute path of an extracted artifact')
    require_half_digest(expected_sha256, 'expected_sha256')
    index_path = source_root / CONTENTS_MEMBER
    objects_root = source_root / OBJECTS_DIRECTORY
    require(index_path.is_file() and not index_path.is_symlink(), f'the artifact holds no {CONTENTS_MEMBER}')
    require(objects_root.is_dir(), f'the artifact holds no {OBJECTS_DIRECTORY} directory')
    index = index_path.read_bytes()
    require(
        sha256_bytes(index) == expected_sha256,
        f'{CONTENTS_MEMBER} digest does not match the pinned manifest digest',
    )
    short, extra = _differences(index, objects_root)
    require(
        not short,
        f'the artifact is short of the objects its index names: {", ".join(short)}',
    )
    require(
        not extra,
        f'the artifact holds objects its index does not name: {", ".join(extra)}',
    )
    digests = parse_index(index)
    keys = sorted(key for key in digests if not external_only or is_external_key(key))
    for key in keys:
        source = objects_root.joinpath(*key.split('/'))
        size = source.stat().st_size
        _put(target, key, source)
        require(
            _readback_sha256(target, key, size) == digests[key],
            f'the object read back from the bucket is not the one written: {key}',
        )
    return len(keys)


def _get_files(source: BucketSource, sizes: Mapping[str, int], root: Path) -> set[str]:
    try:
        return source.get_files(sizes, root)
    except s3_client.TransientStorageError:
        raise
    except (s3_client.StorageError, OSError) as error:
        raise BackupError(f'the referenced objects could not be read: {type(error).__name__}') from None


def _readback_sha256(source: BucketSource, key: str, expected_size: int) -> str:
    try:
        return source.readback_sha256(key, expected_size)
    except s3_client.StorageError as error:
        raise BackupError(f'the bucket did not return {key}: {error}') from None


def _put(target: BucketSource, key: str, source: Path) -> None:
    try:
        target.put_file(key, source)
    except s3_client.StorageError as error:
        raise BackupError(f'the bucket refused {key}: {error}') from None


def _unreadable_directory(error: OSError) -> None:
    raise BackupError(f'the object tree cannot be read: {error.filename}: {error.strerror}')
