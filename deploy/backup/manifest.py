# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The artifact contract: its identity, its two halves, and the one stamp format.

:class:`BackupManifest` is the outer, HMAC-authenticated manifest a store holds beside
the ciphertext. It authenticates the tenant, the capture kind, the capture time, both
halves' digests, both lengths and the id of the key that sealed it, with a key derived from
that key's passphrase, so a ciphertext moved to another tenant's prefix, another kind,
another timestamp or another capture is refused before it is decrypted.

One backup is both halves: the database dump and the tenant's bucket. A manifest that names
one and not the other, or names a half with a zeroed digest, is refused — there is no second
shape to fall back to. An empty bucket is not a missing half: it is captured as the empty
index under the same ``FORMAT`` (the control plane's database-only source is the documented
case), so absence of objects never has its own format.

``consistency`` is ``SNAPSHOT`` by contract, the one value there is: the dump is one
database snapshot and every object that snapshot references was fetched and checked
against the checksum inside the dump. It claims no quiescence, no object written after the
snapshot and no restore proof, so a manifest can never be read back with a stronger word
than the capture wrote.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from deploy.backup.errors import BackupError, BackupFormatError, require
from deploy.backup.keyring import is_key_id, read_passphrase, require_key_id

if TYPE_CHECKING:
    from pathlib import Path

    from collections.abc import Mapping

    from deploy.backup.keyring import Keyring

CONTROL_PLANE_SOURCE = 'control-plane'
KIND_HOURLY = 'hourly'
KIND_DAILY = 'daily'
# The operator's one-off copy. It is a complete encrypted artifact like the other two,
# but it is outside the retention windows and is never what a drill restores.
KIND_CANDIDATE = 'candidate'
BACKUP_KINDS = (KIND_HOURLY, KIND_DAILY)
CAPTURE_KINDS = (*BACKUP_KINDS, KIND_CANDIDATE)

CIPHER = 'aes-256-cbc-pbkdf2'
# The one format of one backup: a database dump beside the objects that dump references,
# sealed under a named key. Any other value in a manifest is not a backup this package wrote,
# and is refused rather than upgraded.
FORMAT = 'odoo-pg-bucket-v4'
# The formats earlier releases wrote: v2 named no key, v3 stated neither the attachment count
# nor the database size. Such an artifact is
# refused, not read; it stays restorable with the release that wrote it.
RETIRED_FORMATS = ('odoo-pg-bucket-v2', 'odoo-pg-bucket-v3')
CONSISTENCY_SNAPSHOT = 'SNAPSHOT'
ZEROED_DIGEST = '0' * 64
STAMP_FORMAT = '%Y-%m-%dT%H%M%SZ'
TENANT_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,62}$')
SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
MANIFEST_KEY_DOMAIN = b'liwan-offsite-backup-manifest-v1\x00'
MANIFEST_KEY_ITERATIONS = 600_000
MANIFEST_TAG_FIELD = 'authentication_tag'
# The four fields that name both halves: a manifest without one of them is not one backup.
HALF_FIELDS = ('database_sha256', 'contents_sha256', 'contents_object_count', 'contents_object_bytes')
# A field the format has a default for may be absent from the JSON; the tag is computed
# over the payload with the defaults, so an absent field and its default are one manifest.
MANIFEST_DEFAULTS = {'cipher': CIPHER, 'consistency': CONSISTENCY_SNAPSHOT}


def require_tenant(tenant: str) -> str:
    require(bool(TENANT_RE.fullmatch(tenant)), f'tenant must match {TENANT_RE.pattern}: {tenant!r}')
    return tenant


def require_kind(kind: str) -> str:
    require(kind in CAPTURE_KINDS, f'kind must be one of {", ".join(CAPTURE_KINDS)}: {kind!r}')
    return kind


def require_backup_kind(kind: str) -> str:
    """The two kinds retention and the drill work on; a candidate is never one of them."""
    require(kind in BACKUP_KINDS, f'kind must be one of {", ".join(BACKUP_KINDS)}: {kind!r}')
    return kind


def is_non_negative_int(value: object) -> bool:
    """Whether ``value`` is a non-negative integer, rejecting booleans."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def require_non_negative_int(value: object, field_name: str) -> None:
    """Require a non-negative integer (not a bool) for ``field_name``."""
    require(is_non_negative_int(value), f'{field_name} must be a non-negative integer')


def is_valid_contents_totals(count: object, size: object) -> bool:
    """Non-negative integer counts where zero objects implies zero bytes; empty objects are allowed."""
    return is_non_negative_int(count) and is_non_negative_int(size) and (count > 0 or size == 0)


def is_real_sha256(value: object) -> bool:
    """Whether ``value`` is a lowercase SHA-256 hex digest that is not all zeroes."""
    return isinstance(value, str) and bool(SHA256_RE.fullmatch(value)) and value != ZEROED_DIGEST


def require_sha256(value: object, field_name: str) -> None:
    require(isinstance(value, str) and bool(SHA256_RE.fullmatch(value)),
            f'{field_name} must be a lowercase SHA-256 hex digest')


def require_half_digest(value: object, field_name: str) -> None:
    """A half's digest must be a real SHA-256: a zeroed one names a half nobody copied."""
    require_sha256(value, field_name)
    require(is_real_sha256(value), f'{field_name} is a zeroed digest: one backup is both halves')


def as_utc(moment: datetime | None) -> datetime:
    """The caller's clock, or the real one, always timezone aware and in UTC."""
    current = moment if moment is not None else datetime.now(timezone.utc)
    require(current.utcoffset() is not None, 'the clock must be timezone aware')
    return current.astimezone(timezone.utc)


def parse_stamp(stamp: str) -> datetime:
    """Read the one timestamp format this package writes, or refuse it."""
    try:
        return datetime.strptime(stamp, STAMP_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError as error:
        message = f'timestamp must look like {STAMP_FORMAT}: {stamp!r}'
        raise BackupError(message) from error


@dataclass(frozen=True)
class BackupManifest:
    """What one uploaded artifact is, provable from the bytes beside it.

    ``captured_at`` is set once, when the capture starts, and never rewritten: a retried
    capture is a new artifact with a new stamp, not an edit of this one. ``plaintext_*``
    describes the archive; ``database_sha256`` is the dump inside it and ``contents_*`` is
    the bucket half, so each half can be judged without decrypting anything else.
    ``attachment_count`` is every attachment row the dump holds, stored as an object or not: a restore
    bounds what it reads back from the restored database by it. ``database_bytes`` is the size of the source
    database when the capture began: a restore needs that much free disk for the database, whatever the dump weighs.
    """

    tenant: str
    kind: str
    captured_at: datetime
    plaintext_sha256: str
    ciphertext_sha256: str
    plaintext_bytes: int
    ciphertext_bytes: int
    database_sha256: str
    contents_sha256: str
    contents_object_count: int
    contents_object_bytes: int
    attachment_count: int
    database_bytes: int
    key_id: str
    cipher: str = CIPHER
    consistency: str = CONSISTENCY_SNAPSHOT

    def __post_init__(self) -> None:
        require_tenant(self.tenant)
        require_kind(self.kind)
        require_key_id(self.key_id)
        require(self.captured_at.utcoffset() is not None, 'captured_at must be timezone aware')
        require(self.captured_at.utcoffset() == timedelta(0), 'captured_at must be UTC')
        # The stamp format has whole seconds, so the object is normalized to it: a
        # manifest must equal the one read back from its own JSON.
        object.__setattr__(self, 'captured_at', self.captured_at.replace(microsecond=0))
        for field_name in ('plaintext_sha256', 'ciphertext_sha256'):
            require_sha256(getattr(self, field_name), field_name)
        for field_name in ('plaintext_bytes', 'ciphertext_bytes'):
            require(getattr(self, field_name) > 0, f'{field_name} must be positive')
        require_half_digest(self.database_sha256, 'database_sha256')
        require_half_digest(self.contents_sha256, 'contents_sha256')
        for field_name in ('contents_object_count', 'contents_object_bytes', 'attachment_count', 'database_bytes'):
            require_non_negative_int(getattr(self, field_name), field_name)
        require(
            is_valid_contents_totals(self.contents_object_count, self.contents_object_bytes),
            'an empty contents half must report zero object bytes',
        )
        require(self.cipher == CIPHER, f'cipher must be {CIPHER}')
        require(
            self.consistency == CONSISTENCY_SNAPSHOT,
            f'consistency is {CONSISTENCY_SNAPSHOT} by contract: one database snapshot and '
            'the objects it references, and no stronger claim',
        )

    def payload(self) -> dict[str, object]:
        return {
            'format': FORMAT,
            'tenant': self.tenant,
            'kind': self.kind,
            'captured_at': self.captured_at.strftime(STAMP_FORMAT),
            'plaintext_sha256': self.plaintext_sha256,
            'ciphertext_sha256': self.ciphertext_sha256,
            'plaintext_bytes': self.plaintext_bytes,
            'ciphertext_bytes': self.ciphertext_bytes,
            'database_sha256': self.database_sha256,
            'contents_sha256': self.contents_sha256,
            'contents_object_count': self.contents_object_count,
            'contents_object_bytes': self.contents_object_bytes,
            'attachment_count': self.attachment_count,
            'database_bytes': self.database_bytes,
            'key_id': self.key_id,
            'cipher': self.cipher,
            'consistency': self.consistency,
        }

    def to_json(self, keyring: Keyring) -> str:
        payload = self.payload()
        payload[MANIFEST_TAG_FIELD] = self.authentication_tag(keyring.key_file(self.key_id))
        return json.dumps(payload, indent=2, sort_keys=True) + '\n'

    @classmethod
    def from_json(cls, text: str | bytes, keyring: Keyring) -> BackupManifest:
        """The manifest the text holds, authenticated under the key it names in the ring.

        The label is read before the tag can be checked, because the tag needs that key; it is
        inside the authenticated payload, so a changed label fails the check instead of
        selecting another key.
        """
        try:
            if isinstance(text, bytes):
                text = text.decode('utf-8')
            payload = json.loads(text, object_pairs_hook=_unique_manifest_object)
            require(isinstance(payload, dict), 'a backup manifest must be a JSON object')
            tag = payload.pop(MANIFEST_TAG_FIELD, None)
            require(
                isinstance(tag, str) and bool(SHA256_RE.fullmatch(tag)),
                'manifest authentication tag is missing or malformed',
            )
            if payload.get('format') in RETIRED_FORMATS:
                raise BackupFormatError(f'a {payload["format"]} manifest is refused, this release reads {FORMAT} only: '
                                        'restore it with the release that wrote it')
            require(payload.get('format') == FORMAT, f'a backup manifest must be {FORMAT}')
            require(declared_key_id(payload) is not None,
                    'the manifest names no valid key_id: an unlabelled backup is refused')
            for field_name, default in MANIFEST_DEFAULTS.items():
                payload.setdefault(field_name, default)
            for field_name in HALF_FIELDS:
                require(field_name in payload, f'the manifest names no {field_name}: one backup is both halves')
            manifest = cls(
                tenant=payload['tenant'],
                kind=payload['kind'],
                captured_at=parse_stamp(payload['captured_at']),
                plaintext_sha256=payload['plaintext_sha256'],
                ciphertext_sha256=payload['ciphertext_sha256'],
                plaintext_bytes=payload['plaintext_bytes'],
                ciphertext_bytes=payload['ciphertext_bytes'],
                database_sha256=payload['database_sha256'],
                contents_sha256=payload['contents_sha256'],
                contents_object_count=payload['contents_object_count'],
                contents_object_bytes=payload['contents_object_bytes'],
                attachment_count=payload['attachment_count'],
                database_bytes=payload['database_bytes'],
                key_id=payload['key_id'],
                cipher=payload['cipher'],
                consistency=payload['consistency'],
            )
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            message = 'not a backup manifest: the JSON is unreadable or incomplete'
            raise BackupError(message) from error
        require(_manifest_canonical(payload) == _manifest_canonical(manifest.payload()),
                'backup manifest fields are not canonical')
        require(hmac.compare_digest(manifest.authentication_tag(keyring.key_file(manifest.key_id)), tag),
                'manifest authentication failed')
        return manifest

    def authentication_tag(self, key_file: Path) -> str:
        # Ciphertext already incorporates OpenSSL's random salt. Its digest gives
        # each manifest a distinct KDF salt, separate from the encryption key.
        salt = MANIFEST_KEY_DOMAIN + bytes.fromhex(self.ciphertext_sha256)
        key = hashlib.pbkdf2_hmac('sha256', read_passphrase(key_file), salt, MANIFEST_KEY_ITERATIONS)
        return hmac.new(key, _manifest_canonical(self.payload()), hashlib.sha256).hexdigest()


def declared_key_id(payload: Mapping[str, object]) -> str | None:
    """The key id a manifest payload names, or ``None`` when it names none a file can carry."""
    key_id = payload.get('key_id')
    return key_id if is_key_id(key_id) else None


def _manifest_canonical(payload: Mapping[str, object]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')


def _unique_manifest_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    payload = dict(pairs)
    require(len(payload) == len(pairs), 'backup manifest has duplicate fields')
    return payload
