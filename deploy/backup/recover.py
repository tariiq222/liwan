# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Getting one artifact back: the newest complete one, and its verified plaintext.

A fetch authenticates the keyed manifest *before* the ciphertext is downloaded, compares
both digests before anything is trusted, and extracts the archive inside the destination
only. The result is the artifact's own tree — ``database.dump``, ``objects.index``,
``objects/`` and the snapshot manifest that pins them — with no ciphertext or extra plaintext
left beside it.
"""
from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from deploy import s3_client
from deploy.backup import artifact, watch
from deploy.backup.disk_space import WORKING_COPIES, require_free_storage, space_for
from deploy.backup.dump import validate_db_name
from deploy.backup.errors import BackupError, require
from deploy.backup.manifest import (
    BACKUP_KINDS, CAPTURE_KINDS, HALF_FIELDS, STAMP_FORMAT, TENANT_RE, BackupManifest, declared_key_id,
    parse_stamp, require_backup_kind, require_half_digest,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from deploy.backup.keyring import Keyring
    from deploy.backup.store import ObjectStore


@dataclass(frozen=True)
class FetchedArtifact:
    """One artifact fetched, authenticated, decrypted and extracted."""

    ref: artifact.ArtifactRef
    manifest: BackupManifest
    manifest_sha256: str
    artifact_dir: Path


def strict_json(text: str | bytes) -> object:
    """Reject repeated fields rather than silently replacing an approved value."""
    def unique(pairs):
        values = dict(pairs)
        require(len(values) == len(pairs), 'restore JSON has repeated fields')
        return values

    try:
        return json.loads(text, object_pairs_hook=unique)
    except (ValueError, RecursionError) as error:
        raise BackupError('restore JSON is invalid') from error


@dataclass(frozen=True)
class PinnedArtifact:
    """Source, recovery scope and exact authenticated manifest bytes."""

    source: str
    scope: str
    kind: str
    captured_at: str
    manifest_sha256: str

    def __post_init__(self) -> None:
        require(TENANT_RE.fullmatch(self.source) is not None, 'pinned backup source is invalid')
        validate_db_name(self.scope)
        require_backup_kind(self.kind)
        require(parse_stamp(self.captured_at).strftime(STAMP_FORMAT) == self.captured_at,
                'pinned capture time is not canonical')
        require_half_digest(self.manifest_sha256, 'manifest_sha256')

    @classmethod
    def from_payload(cls, payload: object) -> PinnedArtifact:
        fields = ('source', 'scope', 'kind', 'captured_at', 'manifest_sha256')
        require(isinstance(payload, dict) and set(payload) == set(fields)
                and all(isinstance(payload[key], str) for key in fields), 'invalid pinned artifact fields')
        return cls(**payload)

    @classmethod
    def from_json(cls, text: str) -> PinnedArtifact:
        return cls.from_payload(strict_json(text))

    @classmethod
    def from_capture(cls, manifest: BackupManifest, keyring: Keyring, scope: str) -> PinnedArtifact:
        return cls(manifest.tenant, scope, manifest.kind, manifest.captured_at.strftime(STAMP_FORMAT),
                   artifact.sha256_bytes(manifest.to_json(keyring).encode('utf-8')))

    def payload(self) -> dict[str, str]:
        return {'source': self.source, 'scope': self.scope, 'kind': self.kind, 'captured_at': self.captured_at,
                'manifest_sha256': self.manifest_sha256}

    @property
    def ref(self) -> artifact.ArtifactRef:
        moment = parse_stamp(self.captured_at)
        prefix = artifact.artifact_prefix(self.source, self.kind, moment)
        return artifact.ArtifactRef(self.source, self.kind, moment, prefix + artifact.ARTIFACT_CIPHERTEXT_NAME,
                                    prefix + artifact.MANIFEST_NAME)

    def require_binding(self, source: str, scope: str) -> None:
        require((self.source, self.scope) == (source, scope), 'pinned artifact disagrees with the restore binding')


def _authenticate(store: ObjectStore, keyring: Keyring, ref: artifact.ArtifactRef,
                  expected_sha256: str | None = None) -> tuple[BackupManifest, str]:
    manifest_bytes = store.get(ref.manifest_key)
    digest = artifact.sha256_bytes(manifest_bytes)
    require(expected_sha256 is None or expected_sha256 == digest, 'pinned manifest digest differs')
    manifest = BackupManifest.from_json(manifest_bytes, keyring)
    require(manifest.tenant == ref.tenant,
            f'manifest identity does not match the artifact key: it does not name the tenant asked for ({ref.tenant})')
    require((manifest.kind, manifest.captured_at) == (ref.kind, ref.captured_at),
            f'manifest identity does not match the artifact key: {ref.artifact_key}')
    return manifest, digest


def _require_copy(store: ObjectStore, ref: artifact.ArtifactRef, manifest: BackupManifest) -> None:
    require(store.head(ref.artifact_key) == manifest.ciphertext_bytes, 'pinned ciphertext size differs')
    require(store.head(ref.prefix + artifact.CHECKSUMS_NAME) > 0, 'pinned checksum marker is missing')


def _download_ciphertext(store: ObjectStore, ref: artifact.ArtifactRef,
                         manifest: BackupManifest, destination: Path) -> None:
    store.get_file(ref.artifact_key, destination, expected_size=manifest.ciphertext_bytes)
    require(artifact.sha256_file(destination) == manifest.ciphertext_sha256,
            f'artifact {ref.artifact_key} does not match its manifest: ciphertext digest differs')


def require_retention_survivor(store: ObjectStore, keyring: Keyring, ref: artifact.ArtifactRef, work_root: Path) -> None:
    """Prove the surviving stored bytes before removing any older copy; the download is staged under ``work_root``."""
    require(work_root.is_absolute(), 'the work root must be an absolute path')
    manifest, digest = _authenticate(store, keyring, ref)
    require(store.head(ref.artifact_key) == manifest.ciphertext_bytes, 'retention survivor ciphertext size differs')
    checksum_key = ref.prefix + artifact.CHECKSUMS_NAME
    expected = artifact.copy_checksums(manifest.ciphertext_sha256, digest)
    require(store.head(checksum_key) == len(expected) and store.get(checksum_key) == expected,
            'retention survivor checksum listing differs from its manifest')
    work_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='retention-', dir=work_root) as private:
        directory = Path(private)
        require_free_storage(directory, space_for(manifest.ciphertext_bytes, 1))
        watch.cover(manifest.ciphertext_bytes)
        _download_ciphertext(store, ref, manifest, directory / artifact.ARTIFACT_CIPHERTEXT_NAME)


def require_pinned(store: ObjectStore, keyring: Keyring, pin: PinnedArtifact) -> BackupManifest:
    """Check the authenticated bytes and that the pinned ciphertext still exists."""
    ref = pin.ref
    try:
        manifest, _digest = _authenticate(store, keyring, ref, pin.manifest_sha256)
        _require_copy(store, ref, manifest)
    except s3_client.StorageError as error:
        raise BackupError('pinned artifact is unavailable') from error
    return manifest


def pin_artifact(store: ObjectStore, keyring: Keyring, ref: artifact.ArtifactRef, scope: str) -> PinnedArtifact:
    manifest, digest = _authenticate(store, keyring, ref)
    _require_copy(store, ref, manifest)
    return PinnedArtifact(ref.tenant, scope, ref.kind, ref.captured_at.strftime(STAMP_FORMAT), digest)


def select_pinned(store: ObjectStore, keyring: Keyring, *, source: str, scope: str,
                  kind: str | None = None, captured_at: str | None = None) -> PinnedArtifact:
    """Choose once from complete retention copies; a tie requires an explicit kind."""
    kinds = (require_backup_kind(kind),) if kind is not None else BACKUP_KINDS
    refs = [ref for group in artifact.footprints(store, source, kinds=kinds).values() for ref in group]
    moment = parse_stamp(captured_at) if captured_at is not None else max(
        (ref.captured_at for ref in refs), default=None)
    matches = [ref for ref in refs if ref.captured_at == moment]
    require(bool(matches), f'source {source!r} has no complete retention artifact at the requested time')
    require(len(matches) == 1, 'more than one artifact at the requested time; specify --kind')
    return pin_artifact(store, keyring, matches[0], scope)


def latest_artifact(store: ObjectStore, tenant: str) -> artifact.ArtifactRef | None:
    """The newest complete artifact of either retention kind, or ``None``.

    The drill restores what a real incident would restore: the most recent complete capture,
    hourly or daily, whichever is younger. A ``candidate`` copy belongs to the operator who
    took it, not to the scheduled recovery stream, so it is never this artifact.
    """
    candidates = [
        ref
        for artifacts in artifact.footprints(store, tenant).values()
        for ref in artifacts
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda ref: ref.captured_at)


def newest_of_kind(store: ObjectStore, tenant: str, kind: str) -> artifact.ArtifactRef | None:
    """The newest complete artifact of one capture kind, for an operator fetching a candidate."""
    refs = artifact.footprints(store, tenant, kinds=(kind,)).get(kind, [])
    return refs[0] if refs else None


def key_census(store: ObjectStore) -> dict[str | None, int]:
    """How many complete artifacts of every source and kind name each key id; ``None`` is unlabelled.

    This is the operator's answer to "can this key file be retired": a key whose count is zero
    opens nothing in the store. The label is read from the manifest's plain JSON and is not
    authenticated here (that needs the key, and a restore does it), so the count is a guide to
    retirement and never evidence about an artifact. Retention and age never call this.
    """
    sources = sorted({key.split('/', 1)[0] for key in store.list('')})
    census: dict[str | None, int] = {}
    for source in filter(TENANT_RE.fullmatch, sources):
        for refs in artifact.footprints(store, source, kinds=CAPTURE_KINDS).values():
            for ref in refs:
                label = _declared_label(store.get(ref.manifest_key))
                census[label] = census.get(label, 0) + 1
    return census


def _declared_label(manifest_bytes: bytes) -> str | None:
    try:
        payload = json.loads(manifest_bytes)
    except ValueError:
        return None
    return declared_key_id(payload) if isinstance(payload, dict) else None


def require_fetch_storage(directory: Path, manifest: BackupManifest) -> None:
    """Refuse a disk that cannot hold the artifact of ``manifest`` while :func:`fetch_artifact` opens it there."""
    require_free_storage(directory, WORKING_COPIES * space_for(manifest.plaintext_bytes, manifest.contents_object_count))


def fetch_artifact(
    store: ObjectStore,
    ref: artifact.ArtifactRef,
    destination: Path,
    *,
    keyring: Keyring,
    expected_manifest_sha256: str | None = None,
    runner: Callable[..., object] = watch.run,
) -> FetchedArtifact:
    """Fetch, verify, decrypt and extract one artifact into the new ``destination``.

    The manifest is authenticated first, its identity must match the key it was read from,
    and the ciphertext and plaintext digests must equal the ones it pinned. ``destination``
    must not exist: the call creates it and puts the artifact's tree in it.
    """
    require(destination.is_absolute(), 'the fetch destination must be an absolute path')
    require(not destination.exists(), f'the fetch destination already exists: {destination}')
    manifest, digest = _authenticate(store, keyring, ref, expected_manifest_sha256)
    if expected_manifest_sha256 is not None:
        _require_copy(store, ref, manifest)
    require_fetch_storage(destination.parent, manifest)
    watch.cover(manifest.plaintext_bytes)
    destination.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix='fetch-', dir=destination) as private:
        ciphertext = Path(private) / artifact.ARTIFACT_CIPHERTEXT_NAME
        _download_ciphertext(store, ref, manifest, ciphertext)
        archive = Path(private) / artifact.ARTIFACT_NAME
        plaintext_sha256 = artifact.decrypt_file(
            ciphertext, archive, key_file=keyring.key_file(manifest.key_id), runner=runner,
        )
        require(
            plaintext_sha256 == manifest.plaintext_sha256 and archive.stat().st_size == manifest.plaintext_bytes,
            f'artifact {ref.artifact_key} decrypted to bytes its manifest did not pin',
        )
        ciphertext.unlink()  # two copies of a large workspace fit where three would not
        extracted = Path(private) / 'artifact'
        artifact.extract_archive(archive, extracted)
        _require_inner_manifest(extracted, manifest, ref.artifact_key)
        # The tree is moved out of the private directory in one step, so nothing plaintext
        # but the artifact itself survives the call.
        for member in sorted(extracted.iterdir()):
            member.rename(destination / member.name)
    return FetchedArtifact(
        ref=ref,
        manifest=manifest,
        manifest_sha256=digest,
        artifact_dir=destination,
    )


def _require_inner_manifest(extracted: Path, outer: BackupManifest, artifact_key: str) -> None:
    """The snapshot manifest inside the archive must pin the same halves and source figures as the outer one."""
    inner_path = extracted / artifact.MANIFEST_NAME
    require(inner_path.is_file(), f'artifact {artifact_key} holds no snapshot manifest')
    try:
        inner = json.loads(inner_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise BackupError(f'artifact {artifact_key} holds an unreadable snapshot manifest') from error
    require(isinstance(inner, dict), f'artifact {artifact_key} holds a malformed snapshot manifest')
    mismatched = [
        field_name for field_name in (*HALF_FIELDS, 'attachment_count', 'database_bytes')
        if type(inner.get(field_name)) is not type(getattr(outer, field_name))
        or inner.get(field_name) != getattr(outer, field_name)
    ]
    require(
        not mismatched,
        f'artifact {artifact_key} inner manifest disagrees with the outer manifest on: '
        f'{", ".join(mismatched)}',
    )
