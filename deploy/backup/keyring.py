# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The backup keyring: one key file per key id, and which of them captures use now.

A ring is a directory (mode 0700) that holds one file per key id, each named exactly by its
id. A capture encrypts and signs with the current key and writes that id into the manifest
(inside the authenticated payload), so a restore opens the artifact with the key it names.
Rotating is adding a new file, pointing the current id at it and restarting; an older
artifact stays restorable for as long as its key file stays in the directory.

The secret reaches ``openssl`` only as ``-pass file:<path>`` (see :mod:`deploy.backup.artifact`).
A key file must be an absolute path inside the ring with mode 0600 or 0400, must hold one
line within the OpenSSL size limit, and no message here ever carries a key's content.
"""
from __future__ import annotations

import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from deploy.backup.errors import require

if TYPE_CHECKING:
    from collections.abc import Mapping

KEYRING_ENVIRONMENT_VARIABLE = 'LIWAN_BACKUP_KEYRING_DIR'
KEY_ID_ENVIRONMENT_VARIABLE = 'LIWAN_BACKUP_KEY_ID'
KEY_ID_RE = re.compile(r'^[a-z0-9_-]{1,32}$')
KEYRING_DIRECTORY_MODE = 0o700
ALLOWED_KEY_FILE_MODES = (0o600, 0o400)
# The shortest passphrase this package accepts. openssl itself would accept an empty
# passphrase; refusing it here is what keeps "encrypted" from meaning nothing.
MINIMUM_PASSPHRASE_BYTES = 16
MAXIMUM_PASSPHRASE_BYTES = 1022


def is_key_id(value: object) -> bool:
    """Whether ``value`` is a key id this package can name a file after."""
    return isinstance(value, str) and bool(KEY_ID_RE.fullmatch(value))


def require_key_id(value: object) -> str:
    """The key id, or a refusal that states the grammar."""
    require(is_key_id(value), f'a backup key id must match {KEY_ID_RE.pattern}: {value!r}')
    assert isinstance(value, str)
    return value


@dataclass(frozen=True)
class Keyring:
    """The ring directory and the id captures encrypt with; both are checked on construction."""

    directory: Path
    current_id: str

    def __post_init__(self) -> None:
        require_key_id(self.current_id)
        require(self.directory.is_absolute(), 'the backup keyring must be an absolute path')
        require(self.directory.is_dir(), 'the backup keyring must be an existing directory')
        mode = stat.S_IMODE(self.directory.stat().st_mode)
        require(mode == KEYRING_DIRECTORY_MODE,
                f'the backup keyring must have mode {KEYRING_DIRECTORY_MODE:04o}, not {mode:04o}')
        self.key_file(self.current_id)

    def key_file(self, key_id: str) -> Path:
        """The usable key file of ``key_id``, or a refusal that names the id (never the key)."""
        require_key_id(key_id)
        path = self.directory / key_id
        require(path.is_file(), f'backup key {key_id!r} is not in the keyring: its artifacts cannot be opened')
        read_passphrase(path)
        return path

    def current_file(self) -> Path:
        return self.key_file(self.current_id)

    def key_ids(self) -> list[str]:
        """The ids of the key files in the ring, sorted; a file that is no key id is not listed."""
        return sorted(path.name for path in self.directory.iterdir() if is_key_id(path.name) and path.is_file())


def keyring_from_environment(environ: Mapping[str, str]) -> Keyring:
    """The ring and current id the environment names, refused unless both are usable."""
    directory = environ.get(KEYRING_ENVIRONMENT_VARIABLE, '').strip()
    require(bool(directory), f'{KEYRING_ENVIRONMENT_VARIABLE} must name the backup keyring directory')
    key_id = environ.get(KEY_ID_ENVIRONMENT_VARIABLE, '').strip()
    require(bool(key_id), f'{KEY_ID_ENVIRONMENT_VARIABLE} must name the current backup key id')
    return Keyring(Path(directory), key_id)


def read_passphrase(key_file: Path) -> bytes:
    """Read the exact line OpenSSL receives, excluding its trailing newline.

    The length is measured on the passphrase itself with the trailing newline removed,
    because that is what ``openssl -pass file:`` uses: measuring the file size would let a
    short passphrase pass on the strength of its newline. A key file is named by its key id,
    so that name is what every refusal calls it.
    """
    key_id = key_file.name
    mode = stat.S_IMODE(key_file.stat().st_mode)
    require(
        mode in ALLOWED_KEY_FILE_MODES,
        f'the key file of backup key {key_id!r} must have mode 0600 or 0400, not {mode:04o}',
    )
    with key_file.open('rb') as handle:
        raw = handle.read(MAXIMUM_PASSPHRASE_BYTES + 2)
    passphrase = raw[:-1] if raw.endswith(b'\n') else raw
    require(
        len(passphrase) <= MAXIMUM_PASSPHRASE_BYTES
        and not any(marker in passphrase for marker in (b'\n', b'\r', b'\x00')),
        f'the key file of backup key {key_id!r} must contain exactly one line within the OpenSSL size limit',
    )
    require(
        len(passphrase.strip()) >= MINIMUM_PASSPHRASE_BYTES,
        f'the key file of backup key {key_id!r} must hold at least {MINIMUM_PASSPHRASE_BYTES} bytes',
    )
    return passphrase
