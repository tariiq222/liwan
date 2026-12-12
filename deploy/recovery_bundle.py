"""The recovery key bundle: every secret a restore needs, in one encrypted file kept off the host.

A backup artifact is useless without its key, and a restored control database is useless without
the rings that seal its stored values. This command collects that set by name from the host's own
files into one passphrase-encrypted bundle, and later proves the bundle alone can open a fetched
backup artifact.

  python3 -B -m deploy.recovery_bundle export --environment <name> --output <file> [--ring-env-file <file> ...]
  python3 -B -m deploy.recovery_bundle verify --bundle <file> --artifact <dir> --work-dir <dir>
        [--no-record | --replace-record]
  python3 -B -m deploy.recovery_bundle restore-keys --environment <name> --bundle <file> [--ring-env-file <file> ...]
        [--dry-run]

``export`` follows the same chain the release command follows: the release config
(``/etc/liwan-release/<name>.env``) names a backup keyring, the shared env file and the proof signing
key; the shared env file names the control env file, the control private directory and the tenant
storage directory. Tenant backups and console backups may use other keyrings, named in
``/etc/liwan/tenant-backup.env`` and ``/etc/liwan/effect.env`` when those files name one: the bundle holds
the union of the rings and refuses two rings that give one key id different content. Export refuses when
any item is missing or still a ``REPLACE_WITH`` placeholder, and it never prints a value. The environment file of the
control-plane backup scheduler has no fixed path: when it is not one of the listed files, it is named with
``--ring-env-file`` (repeatable; a named file must exist and name a ring).

``verify`` takes no host file. It opens the bundle, rebuilds the backup keyring from it in a private
scratch directory (memory-backed where the host has it, for the bundle's small key material only),
authenticates, decrypts and extracts the artifact with the one fetch of :mod:`deploy.backup.recover` in
the owner-only, empty directory ``--work-dir`` (the artifact is never put in memory), removes it again,
and writes a record (no secret) at ``VERIFICATION_RECORD_PATH`` for the bring-up checks to read. The record
holds one entry per verified source (a tenant, the control plane); a run of the same bundle adds to it, a newer
bundle starts it again. A drill on another machine passes ``--no-record``: nothing is written there.

``restore-keys`` writes the bundle's keys back onto a rebuilt host that has not served a release. Targets come from
the host's own config chain, the one ``export`` follows, so the bundle (format version 2) records no path, mode or
owner. The two env files get their ring and secret lines rewritten in place; the three control database passwords, the
tenant storage naming key and the proof signing key replace the fresh ones bring-up made; each backup key id goes into
the ring directory of the source that named it. It refuses before writing anything when a key the host already holds
differs from the bundle's, and it never prints a value.

The passphrase is typed at a prompt, or read from an inherited file descriptor with ``--passphrase-fd``;
it is never an argument and never an environment variable.

Bundle format, version 2 (``FORMAT_VERSION``)::

    "LIWANREC" | version (1 byte) | salt (32) | ciphertext | tag (32)

``master = PBKDF2-HMAC-SHA256(passphrase, salt, KDF_ITERATIONS)``. Two independent keys come from it by
HMAC-SHA256 with a distinct label each: a cipher secret and a MAC key. The ciphertext is what
:func:`deploy.backup.artifact.encrypt_file` writes (the repository's one cipher, ``aes-256-cbc`` through
``openssl``, keyed by the cipher secret as a key file). The tag is HMAC-SHA256 over everything before it
(magic, version, salt, ciphertext), checked in constant time before anything is decrypted, so a wrong
passphrase and a changed byte both stop at the same refusal.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import errno
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from deploy.backup import artifact
from deploy.backup.cli import EXIT_OK, EXIT_REFUSED
from deploy.backup.capture import CONTROL_PLANE_SOURCE
from deploy.backup.errors import BackupError, require
from deploy.backup.keyring import (
    ALLOWED_KEY_FILE_MODES,
    KEY_ID_ENVIRONMENT_VARIABLE,
    KEYRING_DIRECTORY_MODE,
    KEYRING_ENVIRONMENT_VARIABLE,
    MINIMUM_PASSPHRASE_BYTES,
    Keyring,
    is_key_id,
    keyring_from_environment,
    read_passphrase,
)
from deploy.backup.manifest import STAMP_FORMAT, parse_stamp, require_kind, require_tenant
from deploy.backup.recover import fetch_artifact
from deploy.release import common
from deploy.release.bringup import (
    NAMING_KEY_FILE,
    PLACEHOLDER_PREFIX,
    PROOF_KEY_MODE,
    ROOT_UID,
    TENANT_STORAGE_DIR_KEY,
    TENANT_STORAGE_FILE_MODE,
    TENANT_STORAGE_FILE_UID,
    Context,
    Host,
    owner_release_state,
    proof_public_key_beside,
)
from deploy.release.common import ReleaseError
from deploy.release.release import (
    APP_PASSWORD_FILE,
    CONTROL_PRIVATE_DIR_KEY,
    OWNER_PASSWORD_FILE,
    PROOF_KEY_FILE_KEY,
    Paths,
    load_config,
)
from deploy.s3_client import FilesystemStore, StorageError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence
    from types import FrameType

MAGIC = b'LIWANREC'
FORMAT_VERSION = 2
SALT_BYTES = 32
TAG_BYTES = 32
HEADER_BYTES = len(MAGIC) + 1 + SALT_BYTES
# Version 2 pins these. The system Python of a laptop may be built on LibreSSL, which has no
# ``hashlib.scrypt``, and a recovery tool must open on whatever machine the incident leaves; so the KDF
# is PBKDF2 with a count far above the 600 000 the OWASP cheat sheet gives for SHA-256. A later version
# may change the KDF, which is what the version byte is for.
KDF_ITERATIONS = 2_000_000
CIPHER_SECRET_LABEL = b'liwan-recovery-bundle-v2 cipher'
MAC_KEY_LABEL = b'liwan-recovery-bundle-v2 mac'
MAX_BUNDLE_BYTES = 1024 * 1024
MAX_SECRET_FILE_BYTES = 64 * 1024
MAX_PASSPHRASE_INPUT_BYTES = 1024
PLACEHOLDER_MARKERS = (PLACEHOLDER_PREFIX, 'change-me')
MINIMUM_RING_SECRET_BYTES = 32
# Where the bundle's own small key material lives while it is sealed or opened: memory when the host has it.
# The artifact itself is never put here.
MEMORY_BACKED_DIRECTORY = Path('/dev/shm')

# The one place `verify` writes a record, and only after a fetched artifact was authenticated, decrypted and extracted
# from the bundle alone. It holds no secret. The bring-up item `post-run-recovery-record` reads it.
VERIFICATION_RECORD_PATH = Path('/var/lib/liwan-release/recovery-key-verification.json')
RECORD_CONTRACT = 2
RECORD_TIME_FORMAT = '%Y-%m-%dT%H:%M:%SZ'
# A fingerprint names a value in the record without revealing it: the first 16 hex characters of an HMAC-SHA256 under
# the fixed label and a random salt that the record carries, so equal values in two environments or two records give
# different fingerprints. The code enforces a minimum length only for the rings (32 bytes) and the backup keys
# (16 bytes); the control database passwords, `AI_TOKEN_KEY` and `oci_naming_key` must only be non-empty and not
# placeholders, and the proof key must be a PEM private key. The generators make the first three 256-bit random, but
# a hand-chosen weak one could be guessed from its fingerprint, because the salt is public. A check on the host
# recomputes with :func:`fingerprints` over a fresh :func:`collect` and the record's salt, so both sides normalise
# a value the same way.
FINGERPRINT_LABEL = b'liwan-recovery-fingerprint-v1'
FINGERPRINT_SALT_BYTES = 16
FINGERPRINT_HEX_CHARS = 16
# The other files that may name a backup keyring (deploy/OPERATIONS.md, key rotation): tenant backups, console backups,
# the shared worker, and the control-plane database backup. An absent file, or one that names none, is skipped. The
# scheduler of the control-plane backup has no fixed environment file, so ``--ring-env-file`` names it when it is not here.
BACKUP_RING_ENV_FILES = (
    Path('/etc/liwan/tenant-backup.env'),
    Path('/etc/liwan/effect.env'),
    Path('/etc/liwan/shared-worker.env'),
    Path('/etc/liwan/control-backup.env'),
)
RELEASE_CONFIG_SOURCE = 'release-config'
INTERRUPTING_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
TENANT_SOURCE = 'tenant'
# What ``restore-keys`` writes into an env file without quoting: the characters a key ring, a key id and a token carry.
ENV_VALUE_CHARACTERS = re.compile(r'[A-Za-z0-9_:,.=+/~-]+')
EXPORT_ASSIGNMENT = re.compile(r'\s*export\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=')
STAGED_FILE_PREFIX = '.restore-keys-'
BACKUP_KEY_FILE_MODE = 0o600
WRITTEN, REPLACED, UNCHANGED = 'written', 'replaced', 'unchanged'

SHARED_ENV_FILE_KEY = 'LIWAN_SHARED_ENV_FILE'
CONTROL_ENV_FILE_KEY = 'LIWAN_CONTROL_ENV_FILE'
BOOTSTRAP_PASSWORD_FILE = 'control-db-password'
# Generated once and never replaced: a new value renames every tenant's bucket, IAM user and policy.
NAMING_KEY_ITEM = NAMING_KEY_FILE
PROOF_KEY_ITEM = 'release-proof-signing-key'
PRIVATE_KEY_MARKER = 'PRIVATE KEY-----'

# The three rings, each with the variable that names its current id, and the env file that holds it.
SHARED_ENV, CONTROL_ENV = 'shared', 'control'
RINGS = (
    ('LIWAN_SECRET_KEYS', 'LIWAN_SECRET_KEY_ID', SHARED_ENV),
    ('ADMIN_SECRET_KEYS', 'ADMIN_SECRET_KEY_ID', CONTROL_ENV),
    ('PAYMENT_TOKEN_KEYS', 'PAYMENT_TOKEN_KEY_ID', CONTROL_ENV),
    # A tenant restore needs every key id its stored ciphertext names (deploy/OPERATIONS.md, tenant provider keys).
    ('AI_KEY_ENCRYPTION_KEYS', 'AI_KEY_ENCRYPTION_KEY_ID', SHARED_ENV),
)
# One value of the shared env file that cannot be re-issued without losing data: the key `web` alone holds to open
# the AI tokens already stored in conversations.
SHARED_PLAIN_SECRETS = ('AI_TOKEN_KEY',)
PASSWORD_FILES = (BOOTSTRAP_PASSWORD_FILE, OWNER_PASSWORD_FILE, APP_PASSWORD_FILE)
ITEM_NAMES = (
    *(name for ring, current, _ in RINGS for name in (ring, current)),
    *SHARED_PLAIN_SECRETS,
    *PASSWORD_FILES,
    NAMING_KEY_ITEM,
    PROOF_KEY_ITEM,
)


class InterruptedBySignal(BackupError):
    """A termination signal arrived; raised from the handler so every cleanup on the way out runs."""


# --- the encrypted bundle -------------------------------------------------------------------------------


def _derive(passphrase: bytes, salt: bytes) -> tuple[str, bytes]:
    """The cipher secret (a key file line for ``openssl``) and the MAC key for one bundle."""
    master = hashlib.pbkdf2_hmac('sha256', passphrase, salt, KDF_ITERATIONS, dklen=32)
    cipher_secret = hmac.new(master, CIPHER_SECRET_LABEL, hashlib.sha256).hexdigest()
    return cipher_secret, hmac.new(master, MAC_KEY_LABEL, hashlib.sha256).digest()


# Signals that reached a removal in progress, in arrival order; the first of them is raised once the removal is done.
_deferred: list[int] = []


def _interruption(number: int) -> InterruptedBySignal:
    return InterruptedBySignal(f'interrupted by {signal.Signals(number).name}')


def _raise_first_deferred() -> None:
    """Raise the first held signal; the caller's ``finally`` empties the list, so no gap can leave one behind."""
    if _deferred:
        raise _interruption(_deferred[0])


def _interrupt(number: int, frame: FrameType | None) -> None:
    """Refuse where the program is, unless it is inside a removal or the handlers' own set-up and restore.

    Python runs a pending handler at the first instruction of a function, so a signal can land in the entry of
    ``__exit__`` before any code of ours has run there. The only reliable test is therefore the interrupted frame
    chain: it holds one of ``_DEFERRING_CODES`` whatever thread the kernel handed the signal to, and whichever
    stdlib function (``cleanup``, ``rmtree``, the finalizer's ``_rmtree``) is the one running.
    """
    while frame is not None:
        if frame.f_code in _DEFERRING_CODES:
            _deferred.append(number)
            return
        frame = frame.f_back
    raise _interruption(number)


def _put_back(previous: dict[int, Any]) -> None:
    """Restore every swapped handler, SIGINT last, even when a Ctrl-C lands meanwhile; then raise that Ctrl-C.

    SIGINT goes last because its own handler raises ``KeyboardInterrupt`` at once: put back first, a Ctrl-C would
    cut the loop and leave the other two on ``_interrupt``. Until it is back, a SIGINT is held like the rest.
    """
    pending = [number for number in reversed(INTERRUPTING_SIGNALS) if number in previous]
    interrupted: KeyboardInterrupt | None = None
    while pending:
        try:
            signal.signal(pending[0], previous[pending[0]])
            pending.pop(0)
        except KeyboardInterrupt as error:  # restoring again is harmless
            interrupted = interrupted or error
    if interrupted is not None:
        raise interrupted


@contextlib.contextmanager
def _signals_raise() -> Iterator[None]:
    """Turn SIGINT, SIGTERM and SIGHUP into a refusal raised where the program is, so every cleanup runs.

    Without this a terminated run leaves the unpacked artifact in ``--work-dir``. A signal that was ignored when
    the command started (``nohup`` ignores SIGHUP) stays ignored. What a signal does, by window:

    - Before its handler is installed, or once it is put back: the original disposition. SIGINT raises
      ``KeyboardInterrupt``, which ``main`` reports like the others; SIGTERM and SIGHUP end the process, as there
      is nothing to clean yet or any more.
    - While the handlers are being installed: held, and refused before the command starts.
    - While the command runs: refused where the program is, except inside a removal, where it is held until the
      removal is done (``_UninterruptedTemporaryDirectory``).
    - While the handlers are being put back: a signal whose handler is still ours is held and dropped, the
      command being done; one whose original handler is already back meets that handler.

    Every swapped handler is restored whichever way the block ends, and no held signal outlives it. A signal held
    when the command body ends is raised then, before the handlers are put back. A non-zero exit after the success
    line therefore means the stop arrived after completion, and the written record stays valid (as with a SIGINT that
    arrives once its own handler is back).
    """
    previous: dict[int, Any] = {}
    try:
        for number in INTERRUPTING_SIGNALS:
            original = signal.getsignal(number)
            if original != signal.SIG_IGN:
                previous[number] = original
                signal.signal(number, _interrupt)
        _raise_first_deferred()
        yield
        _raise_first_deferred()  # held after the last removal's own clear, while its frame was still on the chain
    finally:
        try:
            _put_back(previous)
        finally:
            _deferred.clear()


class _UninterruptedTemporaryDirectory(tempfile.TemporaryDirectory):
    """A temporary directory whose removal no signal can stop halfway, so no decrypted file stays behind.

    ``_interrupt`` holds every signal that lands inside ``__exit__`` or the finalizer's ``_cleanup``. The first one
    is raised when the removal is done, unless an exception is already on its way out: that one reports it.
    """

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        try:
            super().__exit__(exc_type, exc, traceback)
            if exc_type is None:
                _raise_first_deferred()
        finally:
            _deferred.clear()  # an exception on its way out reports the interruption; a failed removal keeps none

    @classmethod
    def _cleanup(cls, *args: Any, **kwargs: Any) -> None:
        """The removal ``weakref.finalize`` runs for a directory nobody closed (its frame is in the held set)."""
        super()._cleanup(*args, **kwargs)


def _sync_directory(path: Path) -> None:
    """Flush a directory's entries to disk; opened as a directory and never through a link."""
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _stage(change: _Change, ownership: HostOwnership) -> Path:
    """The new content in a file beside its target, with its final owner and mode, flushed to disk; the target is untouched.

    The file is created owner-only; its mode becomes the final one only after the owner is set. It is written and
    flushed through the one descriptor, so nothing opens it again by path.
    """
    descriptor, name = tempfile.mkstemp(dir=change.path.parent, prefix=STAGED_FILE_PREFIX)
    temporary = Path(name)
    try:
        remaining = memoryview(change.data)
        while remaining:
            remaining = remaining[os.write(descriptor, remaining):]
        ownership.fchown(descriptor, change.uid, change.gid)
        os.fchmod(descriptor, change.mode)
        os.fsync(descriptor)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    finally:
        os.close(descriptor)
    return temporary


def _apply(changes: Sequence[_Change], ownership: HostOwnership) -> None:
    """Stage every change, then commit with one rename each. A failure removes what was staged and rolls nothing back.

    Termination signals are held for all of it (``_DEFERRING_CODES``), staging and cleanup included, so no staged file
    is left behind by a signal and each target is wholly old or wholly new when the command stops. A second run finishes
    what a failure left.
    """
    staged: list[tuple[Path, _Change]] = []
    try:
        for change in changes:
            staged.append((_stage(change, ownership), change))
        for temporary, change in staged:
            if change.unlink_first is not None:
                change.unlink_first.unlink(missing_ok=True)
                _sync_directory(change.path.parent)
            os.replace(temporary, change.path)
            _sync_directory(change.path.parent)
    finally:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)


_DEFERRING_CODES = frozenset({
    _signals_raise.__wrapped__.__code__,
    _UninterruptedTemporaryDirectory.__exit__.__code__,
    _UninterruptedTemporaryDirectory._cleanup.__func__.__code__,
    _apply.__code__,
})


def _scratch_directory() -> tempfile.TemporaryDirectory:
    """A private (0700) directory, in memory where the host has it, removed on exit."""
    memory = MEMORY_BACKED_DIRECTORY if os.access(MEMORY_BACKED_DIRECTORY, os.W_OK) else None
    return _UninterruptedTemporaryDirectory(prefix='liwan-recovery-', dir=memory)


def _write_private(path: Path, data: bytes) -> Path:
    """Create a new file readable by its owner only."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'wb') as handle:
        handle.write(data)
    path.chmod(0o600)
    return path


def seal(plaintext: bytes, passphrase: bytes, *, runner: Callable[..., object] = subprocess.run) -> bytes:
    """The bundle bytes for ``plaintext`` under ``passphrase``."""
    salt = secrets.token_bytes(SALT_BYTES)
    cipher_secret, mac_key = _derive(passphrase, salt)
    with _scratch_directory() as scratch:
        key_file = _write_private(Path(scratch) / 'cipher-key', (cipher_secret + '\n').encode('ascii'))
        source = _write_private(Path(scratch) / 'plaintext', plaintext)
        target = Path(scratch) / 'ciphertext'
        artifact.encrypt_file(source, target, key_file=key_file, runner=runner)
        ciphertext = target.read_bytes()
    authenticated = MAGIC + bytes([FORMAT_VERSION]) + salt + ciphertext
    return authenticated + hmac.new(mac_key, authenticated, hashlib.sha256).digest()


def unseal(bundle: bytes, passphrase: bytes, *, runner: Callable[..., object] = subprocess.run) -> bytes:
    """The plaintext of a bundle, or a refusal; the tag is checked before anything is decrypted."""
    require(
        len(bundle) > HEADER_BYTES + TAG_BYTES and bundle.startswith(MAGIC),
        'the file is not a recovery bundle',
    )
    version = bundle[len(MAGIC)]
    require(version == FORMAT_VERSION, f'recovery bundle version {version} is not supported by this tool')
    authenticated, tag = bundle[:-TAG_BYTES], bundle[-TAG_BYTES:]
    salt = bundle[len(MAGIC) + 1:HEADER_BYTES]
    cipher_secret, mac_key = _derive(passphrase, salt)
    require(
        hmac.compare_digest(hmac.new(mac_key, authenticated, hashlib.sha256).digest(), tag),
        'bundle authentication failed: the passphrase is wrong or the bundle was changed',
    )
    with _scratch_directory() as scratch:
        key_file = _write_private(Path(scratch) / 'cipher-key', (cipher_secret + '\n').encode('ascii'))
        source = _write_private(Path(scratch) / 'ciphertext', authenticated[HEADER_BYTES:])
        target = Path(scratch) / 'plaintext'
        artifact.decrypt_file(source, target, key_file=key_file, runner=runner)
        return target.read_bytes()


# --- collecting the recovery set ------------------------------------------------------------------------


def _read_file_and_info(path: Path, what: str, limit: int) -> tuple[bytes, os.stat_result]:
    """The bytes of a regular file that is not a link, never larger than ``limit``, and its ``stat``, from one descriptor.

    The file is opened without following a link and without blocking, and judged by ``fstat`` on that descriptor: a
    link or a FIFO swapped into a directory that a less privileged account owns is refused, and cannot hold the command.
    """
    not_regular = f'{what} must be a regular file that is not a link: {path}'
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        require(error.errno != errno.ELOOP, not_regular)
        raise BackupError(f'{what} cannot be read: {path} ({error.strerror})') from error
    try:
        with os.fdopen(descriptor, 'rb') as handle:
            info = os.fstat(handle.fileno())
            require(stat.S_ISREG(info.st_mode), not_regular)
            require(info.st_size <= limit, f'{what} is larger than {limit} bytes: {path}')
            data = handle.read(limit + 1)
    except OSError as error:
        raise BackupError(f'{what} cannot be read: {path} ({error.strerror})') from error
    require(len(data) <= limit, f'{what} is larger than {limit} bytes: {path}')
    return data, info


def _read_regular_file(path: Path, what: str, limit: int) -> bytes:
    return _read_file_and_info(path, what, limit)[0]


def _read_text_and_info(path: Path, what: str) -> tuple[str, os.stat_result]:
    data, info = _read_file_and_info(path, what, MAX_SECRET_FILE_BYTES)
    try:
        return data.decode('utf-8'), info
    except UnicodeDecodeError as error:
        raise BackupError(f'{what} is not UTF-8 text: {path}') from error


def _read_text_file(path: Path, what: str) -> str:
    return _read_text_and_info(path, what)[0]


def _read_env(path: Path, what: str) -> dict[str, str]:
    return common.parse_env_text(_read_text_file(path, what))


def _is_real(value: str | None) -> bool:
    """Whether a value is set, not blank and not a template placeholder."""
    return value is not None and bool(value.strip()) and not any(marker in value for marker in PLACEHOLDER_MARKERS)


def _require_real(name: str, value: str | None) -> str:
    """The value, unless it is absent, blank or a template placeholder. Only the name is ever reported."""
    require(
        _is_real(value),
        f'{name} is missing or empty' if value is None or not value.strip() else f'{name} is still a placeholder',
    )
    assert value is not None
    return value


def ring_ids(name: str, ring: str, current_id_name: str, current_id: str) -> list[str]:
    """The key ids of an ``id:secret,id:secret`` ring, refusing a malformed one; never reports a secret."""
    ids = []
    for entry in ring.split(','):
        key_id, separator, secret = entry.partition(':')
        require(
            bool(separator) and is_key_id(key_id) and len(secret.encode('utf-8')) >= MINIMUM_RING_SECRET_BYTES,
            f'{name} must list id:secret pairs with ids of [a-z0-9_-]{{1,32}} and secrets of at least '
            f'{MINIMUM_RING_SECRET_BYTES} bytes',
        )
        ids.append(key_id)
    require(len(set(ids)) == len(ids), f'{name} lists a key id twice')
    require(current_id in ids, f'{current_id_name} must name one of the ids in {name}')
    return ids


def _collect_rings(sources: Mapping[str, Mapping[str, str]]) -> dict[str, str]:
    items: dict[str, str] = {}
    for ring_name, current_name, source in RINGS:
        env = sources[source]
        ring = _require_real(ring_name, env.get(ring_name)).strip()
        current = _require_real(current_name, env.get(current_name)).strip()
        ring_ids(ring_name, ring, current_name, current)
        items[ring_name], items[current_name] = ring, current
    return items


def _collect_secret_files(directory: Path, names: Sequence[str], what: str) -> dict[str, str]:
    """One secret per named file of ``directory``: its single line, refused when missing or a placeholder."""
    return {
        name: _require_real(name, _read_text_file(directory / name, f'{what} {name}')).strip()
        for name in names
    }


def _collect_proof_key(path: Path) -> str:
    text = _require_real(PROOF_KEY_ITEM, _read_text_file(path, 'the release proof signing key'))
    require(PRIVATE_KEY_MARKER in text, 'the release proof signing key is not a PEM private key')
    return text


def _backup_ring_sources(
    release_config: Mapping[str, str], ring_env_files: Sequence[Path], named_ring_env_files: Sequence[Path] = (),
) -> list[tuple[str, Mapping[str, str]]]:
    """The environments that name a backup keyring: the release config, then each listed file that is present and
    names one, then each file the operator named, which must exist and name one."""
    sources: list[tuple[str, Mapping[str, str]]] = [(RELEASE_CONFIG_SOURCE, release_config)]
    taken_paths: set[Path] = set()

    def add(path: Path, env: Mapping[str, str]) -> None:
        names = {name for name, _ in sources}
        sources.append((path.name if path.name not in names else str(path), env))
        taken_paths.add(path)

    for path in ring_env_files:
        try:
            os.lstat(path)
        except FileNotFoundError:
            continue
        except OSError as error:
            raise BackupError(f'the backup key environment {path.name} cannot be inspected: {path} ({error.strerror})') from error
        env = _read_env(path, f'the backup key environment {path.name}')
        if _names_a_ring(env):
            add(path, env)
    for path in named_ring_env_files:
        require(path.is_absolute(), f'--ring-env-file must be an absolute path: {path}')
        if path in taken_paths:
            continue
        env = _read_env(path, f'the named backup key environment {path.name}')
        require(_names_a_ring(env), f'the named backup key environment names no backup keyring: {path}')
        add(path, env)
    return sources


def _names_a_ring(env: Mapping[str, str]) -> bool:
    return any(env.get(name, '').strip() for name in (KEYRING_ENVIRONMENT_VARIABLE, KEY_ID_ENVIRONMENT_VARIABLE))


def _collect_backup_keyring(sources: Sequence[tuple[str, Mapping[str, str]]]) -> dict[str, object]:
    """The union of the rings the sources name, and which source named which ids; never a key in a message.

    Tenant and console backups may seal with a ring other than the release config's. Two rings that give one key
    id different content cannot both be restored from, so that is refused.
    """
    keys: dict[str, str] = {}
    first_source: dict[str, str] = {}
    described = []
    for name, environment in sources:
        ring = keyring_from_environment(environment)
        key_ids = ring.key_ids()
        for key_id in key_ids:
            line = base64.b64encode(read_passphrase(ring.key_file(key_id))).decode('ascii')
            if key_id not in keys:
                keys[key_id], first_source[key_id] = line, name
            require(
                keys[key_id] == line,
                f'backup key {key_id!r} has different content in {first_source[key_id]} and in {name}',
            )
        described.append({'name': name, 'current_id': ring.current_id, 'key_ids': key_ids})
    return {'current_id': described[0]['current_id'], 'keys': keys, 'sources': described}


def _require_absolute_setting(config: Mapping[str, str], key: str, where: str) -> Path:
    value = _require_real(key, config.get(key)).strip()
    require(Path(value).is_absolute(), f'{key} in {where} must be an absolute path')
    return Path(value)


def collect(
    release_config: Mapping[str, str],
    environment: str,
    *,
    ring_env_files: Sequence[Path] | None = None,
    named_ring_env_files: Sequence[Path] = (),
    now: datetime | None = None,
) -> dict[str, object]:
    """The whole recovery set, from the files the release config leads to and the ring files the operator named."""
    shared = _read_env(
        _require_absolute_setting(release_config, SHARED_ENV_FILE_KEY, 'the release config'), 'the shared env file',
    )
    control = _read_env(
        _require_absolute_setting(shared, CONTROL_ENV_FILE_KEY, 'the shared env file'), 'the control env file',
    )
    items = _collect_rings({SHARED_ENV: shared, CONTROL_ENV: control})
    items.update({name: _require_real(name, shared.get(name)).strip() for name in SHARED_PLAIN_SECRETS})
    items.update(_collect_secret_files(
        _require_absolute_setting(shared, CONTROL_PRIVATE_DIR_KEY, 'the shared env file'),
        PASSWORD_FILES, 'the control database password',
    ))
    items.update(_collect_secret_files(
        _require_absolute_setting(shared, TENANT_STORAGE_DIR_KEY, 'the shared env file'),
        (NAMING_KEY_ITEM,), 'the tenant storage naming key',
    ))
    items[PROOF_KEY_ITEM] = _collect_proof_key(
        _require_absolute_setting(release_config, PROOF_KEY_FILE_KEY, 'the release config'),
    )
    ring_files = BACKUP_RING_ENV_FILES if ring_env_files is None else ring_env_files
    return {
        'created_at': (now or datetime.now(timezone.utc)).strftime(RECORD_TIME_FORMAT),
        'environment': environment,
        'backup_keyring': _collect_backup_keyring(_backup_ring_sources(release_config, ring_files, named_ring_env_files)),
        'items': items,
    }


def fingerprint(value: str, salt: str) -> str:
    """A short name for one value under one record's salt (see ``FINGERPRINT_LABEL``); the value cannot be recovered."""
    key = FINGERPRINT_LABEL + b'\0' + salt.encode('ascii')
    return hmac.new(key, value.encode('utf-8'), hashlib.sha256).hexdigest()[:FINGERPRINT_HEX_CHARS]


def fingerprints(payload: Mapping[str, object], salt: str) -> dict[str, str]:
    """The fingerprint of every item and every backup key of a collected set, by name, under ``salt``.

    The verification record carries these and the salt; a check on the host compares them with
    ``fingerprints(collect(...), record['fingerprint_salt'])``.
    """
    items, keyring_part = payload['items'], payload['backup_keyring']
    assert isinstance(items, dict) and isinstance(keyring_part, dict)
    return {
        **{name: fingerprint(items[name], salt) for name in ITEM_NAMES},
        **{f'backup-key:{key_id}': fingerprint(line, salt) for key_id, line in sorted(keyring_part['keys'].items())},
    }


# --- the two commands -----------------------------------------------------------------------------------


def _require_payload_shape(payload: object) -> dict[str, object]:
    """A decrypted bundle must hold exactly the named set; anything else is not a bundle this tool wrote."""
    try:
        require(isinstance(payload, dict), 'the bundle does not hold a recovery set')
        assert isinstance(payload, dict)
        keyring_part = payload['backup_keyring']
        items = payload['items']
        require(
            isinstance(items, dict) and set(items) == set(ITEM_NAMES)
            and all(isinstance(value, str) for value in items.values()),
            'the bundle does not hold the named recovery items',
        )
        require(
            isinstance(keyring_part, dict) and is_key_id(keyring_part['current_id'])
            and isinstance(keyring_part['keys'], dict) and keyring_part['current_id'] in keyring_part['keys']
            and all(is_key_id(key_id) and isinstance(line, str) for key_id, line in keyring_part['keys'].items())
            and all(_decode_key(key_id, line) for key_id, line in keyring_part['keys'].items())
            and isinstance(keyring_part['sources'], list)
            and all(
                isinstance(source, dict) and isinstance(source['name'], str) and is_key_id(source['current_id'])
                and isinstance(source['key_ids'], list) for source in keyring_part['sources']
            ),
            'the bundle does not hold a usable backup keyring',
        )
        require(isinstance(payload['created_at'], str), 'the bundle has no creation time')
        require(isinstance(payload['environment'], str) and bool(payload['environment']),
                'the bundle names no environment')
    except KeyError as error:
        raise BackupError('the bundle does not hold a recovery set') from error
    return payload


def open_bundle(path: Path, passphrase: bytes, *, runner: Callable[..., object] = subprocess.run) -> dict[str, object]:
    data = _read_regular_file(path, 'the bundle', MAX_BUNDLE_BYTES)
    try:
        payload = json.loads(unseal(data, passphrase, runner=runner))
    except ValueError as error:
        raise BackupError('the bundle does not hold a recovery set') from error
    return _require_payload_shape(payload)


def _write_new_private_file(path: Path, data: bytes) -> None:
    """Write ``data`` to a file that did not exist, mode 0600; a partial file is never left at ``path``.

    The file is written beside the target and linked into place. A volume that cannot link (FAT and exFAT, where
    an owner often keeps the offline copy) gets an exclusive create and copy instead.
    """
    try:
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix='.recovery-bundle-')
        try:
            with os.fdopen(descriptor, 'wb') as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                raise
            except OSError:
                _create_exclusive(path, data)
        finally:
            os.unlink(temporary)
    except FileExistsError as error:
        raise BackupError(f'the output already exists; refusing to overwrite: {path}') from error
    except OSError as error:
        raise BackupError(f'the output cannot be written: {path} ({error.strerror})') from error


def _create_exclusive(path: Path, data: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        os.unlink(path)
        raise


def _require_new_output(path: Path) -> Path:
    require(path.is_absolute(), 'the output must be an absolute path')
    require(path.parent.is_dir(), f'the output directory does not exist: {path.parent}')
    require(not os.path.lexists(path), f'the output already exists; refusing to overwrite: {path}')
    return path


def export_bundle(
    release_config: Mapping[str, str],
    environment: str,
    output: Path,
    passphrase: bytes,
    *,
    ring_env_files: Sequence[Path] | None = None,
    named_ring_env_files: Sequence[Path] = (),
    now: datetime | None = None,
    runner: Callable[..., object] = subprocess.run,
) -> list[str]:
    """Write the encrypted bundle and return the names of the items it holds (never a value)."""
    _require_new_output(output)
    payload = collect(
        release_config, environment, ring_env_files=ring_env_files, named_ring_env_files=named_ring_env_files, now=now,
    )
    plaintext = json.dumps(payload, sort_keys=True).encode('utf-8')
    _write_new_private_file(output, seal(plaintext, passphrase, runner=runner))
    return ['backup-keyring', *ITEM_NAMES]


def _decode_key(key_id: str, line: str) -> bytes:
    """The bytes of one backup key as the bundle carries it (base64); a refusal names the id only."""
    try:
        return base64.b64decode(line, validate=True)
    except (binascii.Error, ValueError) as error:
        raise BackupError(f'backup key {key_id!r} in the bundle is not valid') from error


def _materialize_keyring(keyring_part: Mapping[str, object], directory: Path) -> Keyring:
    """The backup keyring of a bundle as the 0700 directory of 0600 key files the backup package reads."""
    directory.mkdir(mode=0o700)
    directory.chmod(0o700)
    keys = keyring_part['keys']
    assert isinstance(keys, dict)
    for key_id, line in keys.items():
        _write_private(directory / key_id, _decode_key(key_id, line) + b'\n')
    return Keyring(directory, str(keyring_part['current_id']))


def _artifact_ref(store: FilesystemStore) -> artifact.ArtifactRef:
    """The artifact the directory holds, named by its own manifest.

    The identity is read before the manifest can be authenticated; the fetch authenticates it and then
    refuses an artifact whose identity differs, so a changed name fails the check and selects nothing.
    """
    try:
        declared = json.loads(store.get(artifact.MANIFEST_NAME))
        require(isinstance(declared, dict), 'the artifact manifest is not a JSON object')
        tenant, kind = require_tenant(declared['tenant']), require_kind(declared['kind'])
        captured_at = parse_stamp(declared['captured_at'])
    except (ValueError, KeyError, TypeError) as error:
        raise BackupError('the artifact directory holds no readable manifest.json') from error
    return artifact.ArtifactRef(
        tenant=tenant,
        kind=kind,
        captured_at=captured_at,
        artifact_key=artifact.ARTIFACT_CIPHERTEXT_NAME,
        manifest_key=artifact.MANIFEST_NAME,
    )


def _require_work_dir(path: Path) -> Path:
    """An existing, empty directory only this user can enter: the artifact is unpacked here and removed again."""
    require(path.is_dir(), f'--work-dir must be an existing directory: {path}')
    info = path.stat()
    require(
        info.st_uid == os.geteuid() and not info.st_mode & 0o077,
        f'--work-dir must be owned by you and have mode 0700: {path}',
    )
    require(not any(path.iterdir()), f'--work-dir must be empty: {path}')
    return path


def _prior_artifacts(record_path: Path, bundle_created_at: str, environment: str) -> dict[str, object]:
    """The verified artifacts an existing record holds for this very bundle, to be added to; none for an older one.

    A record is never silently replaced by an older bundle or by a bundle of another environment.
    """
    if not os.path.lexists(record_path):
        return {}
    unreadable = BackupError(
        f'the existing verification record is unreadable; use --replace-record to replace it: {record_path}',
    )
    try:
        existing = json.loads(_read_regular_file(record_path, 'the existing verification record', MAX_BUNDLE_BYTES))
        existing_created_at, existing_environment = existing['bundle_created_at'], existing['environment']
        require(isinstance(existing_created_at, str) and isinstance(existing_environment, str),
                'the existing record has no bundle creation time or environment')
    except (ValueError, KeyError, TypeError) as error:
        raise unreadable from error
    require(
        existing_environment == environment,
        f'the existing record is for environment {existing_environment!r} and this bundle for {environment!r}; '
        'use --replace-record to replace it anyway',
    )
    require(
        existing_created_at <= bundle_created_at,
        f'the existing record comes from a newer bundle (created {existing_created_at}) than this one '
        f'(created {bundle_created_at}); use --replace-record to replace it anyway',
    )
    if existing_created_at < bundle_created_at:
        return {}
    artifacts = existing.get('artifacts')
    if not isinstance(artifacts, dict):
        raise unreadable
    return artifacts


def _write_record(record_path: Path, record: Mapping[str, object]) -> None:
    try:
        common.write_json(record_path, dict(record))
    except OSError as error:
        raise BackupError(f'the verification record cannot be written: {record_path} ({error.strerror})') from error


def verify_artifact(
    bundle: Path,
    artifact_dir: Path,
    passphrase: bytes,
    *,
    work_dir: Path,
    write_record: bool = True,
    replace_record: bool = False,
    record_path: Path | None = None,
    now: datetime | None = None,
    runner: Callable[..., object] = subprocess.run,
) -> tuple[dict[str, object], str]:
    """Prove the bundle alone opens the fetched artifact, then write (unless told not to) the record.

    Returns the record and the key of its ``artifacts`` entry that this run verified.
    """
    record_path = record_path or VERIFICATION_RECORD_PATH
    if write_record:
        require(record_path.parent.is_dir(),
                f'the verification record directory does not exist: {record_path.parent}')
    require(artifact_dir.is_dir(), f'the artifact must be a directory: {artifact_dir}')
    _require_work_dir(work_dir)
    payload = open_bundle(bundle, passphrase, runner=runner)
    created_at, environment = payload['created_at'], payload['environment']
    assert isinstance(created_at, str) and isinstance(environment, str)
    prior_artifacts = _prior_artifacts(record_path, created_at, environment) if write_record and not replace_record else {}
    keyring_part = payload['backup_keyring']
    assert isinstance(keyring_part, dict)
    with _scratch_directory() as scratch, _UninterruptedTemporaryDirectory(prefix='unpack-', dir=work_dir) as unpack:
        keyring = _materialize_keyring(keyring_part, Path(scratch) / 'keyring')
        store = FilesystemStore(artifact_dir)
        fetched = fetch_artifact(
            store, _artifact_ref(store), Path(unpack) / 'artifact', keyring=keyring, runner=runner,
        )
        backup_key_ids = keyring.key_ids()
    manifest = fetched.manifest
    items = payload['items']
    assert isinstance(items, dict)
    salt = secrets.token_hex(FINGERPRINT_SALT_BYTES)
    verified_at = (now or datetime.now(timezone.utc)).strftime(RECORD_TIME_FORMAT)
    source = CONTROL_PLANE_SOURCE if manifest.tenant == CONTROL_PLANE_SOURCE else TENANT_SOURCE
    record = {
        'contract': RECORD_CONTRACT,
        'verified_at': verified_at,
        'environment': payload['environment'],
        'bundle_version': FORMAT_VERSION,
        'bundle_created_at': created_at,
        'artifacts': {
            **prior_artifacts,
            source: {
                'tenant': manifest.tenant,
                'kind': manifest.kind,
                'captured_at': manifest.captured_at.strftime(STAMP_FORMAT),
                'key_id': manifest.key_id,
                'verified_at': verified_at,
            },
        },
        'key_ids': {
            'backup_current': str(keyring_part['current_id']),
            'backup': backup_key_ids,
            **{
                ring: ring_ids(ring, items[ring], current, items[current])
                for ring, current, _ in RINGS
            },
        },
        'backup_sources': keyring_part['sources'],
        'fingerprint_salt': salt,
        'fingerprints': fingerprints(payload, salt),
    }
    if write_record:
        _write_record(record_path, record)
    return record, source


# --- restoring the keys on a rebuilt host ---------------------------------------------------------------


class HostOwnership:
    """What ``restore-keys`` asks of the machine besides its files: who runs it, and giving a staged file its owner.

    The tests replace it, because setting an owner needs root.
    """

    def euid(self) -> int:
        return os.geteuid()

    def fchown(self, descriptor: int, uid: int, gid: int) -> None:
        os.fchown(descriptor, uid, gid)


@dataclass(frozen=True)
class _Item:
    """One line of the report: what happens to one named item, and where. Never a value."""

    action: str
    name: str
    path: Path


@dataclass(frozen=True)
class _Change:
    """One file that ends with new content: its bytes, the mode and owner it must end with, and a file to remove first."""

    path: Path
    data: bytes
    mode: int
    uid: int
    gid: int
    unlink_first: Path | None = None


def _plain(path: Path, what: str, is_kind: Callable[[int], bool]) -> os.stat_result | None:
    """The ``lstat`` of ``path``: None when it is absent, a refusal when it is a link or not the kind named."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise BackupError(f'{what} cannot be inspected: {path} ({error.strerror})') from error
    kind = 'directory' if is_kind is stat.S_ISDIR else 'regular file'
    require(not stat.S_ISLNK(info.st_mode) and is_kind(info.st_mode), f'{what} must be a {kind} that is not a link: {path}')
    return info


def _plain_directory(path: Path, what: str) -> os.stat_result:
    info = _plain(path, what, stat.S_ISDIR)
    require(info is not None, f'{what} does not exist; restore-keys never creates a directory: {path}')
    assert info is not None
    return info


def _line_ending(line: str) -> str:
    return line[len(line.splitlines()[0]):]


def _file_line_ending(lines: Sequence[str]) -> str:
    """The line ending a file uses (its first ``\\r\\n`` or ``\\n``), so a line appended to a CRLF file is CRLF too.

    Other separators ``str.splitlines`` knows (U+2028 and the like) are not line ends to compose or systemd.
    """
    return next((ending for ending in map(_line_ending, lines) if ending in ('\r\n', '\n')), '\n')


def _refuse_export_prefix(lines: Sequence[str], names: Sequence[str], where: Path) -> None:
    """Refuse a file that assigns one of ``names`` as ``export NAME=value``: ``parse_env_text`` and the release tools of
    this repository do not read that line, so a rewrite would leave two assignments of one variable."""
    for line in lines:
        match = EXPORT_ASSIGNMENT.match(line)
        if match and match['name'] in names:
            raise BackupError(f'{match["name"]} is assigned with an export prefix in {where}; remove the prefix first')


def _assignment_lines(lines: Sequence[str], name: str) -> list[int]:
    """The indexes of the lines that assign ``name``, read as ``common.parse_env_text`` reads them."""
    found = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped and not stripped.startswith('#') and '=' in stripped and stripped.split('=', 1)[0].strip() == name:
            found.append(index)
    return found


def _rewrite_env_text(text: str, wanted: Mapping[str, str], where: Path) -> str:
    """``text`` with only the lines of ``wanted`` changed (unquoted); an absent variable is appended, every other line is kept."""
    lines = text.splitlines(keepends=True)
    for name, value in wanted.items():
        require(ENV_VALUE_CHARACTERS.fullmatch(value) is not None,
                f'{name} holds a character restore-keys does not write into an env file')
        found = _assignment_lines(lines, name)
        require(len(found) <= 1, f'{name} is assigned on more than one line in {where}')
        if found:
            lines[found[0]] = f'{name}={value}{_line_ending(lines[found[0]])}'
        else:
            ending = _file_line_ending(lines)
            if lines and not lines[-1].endswith('\n'):
                lines[-1] += ending
            lines.append(f'{name}={value}{ending}')
    rewritten = ''.join(lines)
    parsed = common.parse_env_text(rewritten)
    for name, value in wanted.items():
        require(parsed.get(name) == value, f'{name} cannot be written into {where}: the line would not read back')
    return rewritten


def _plan_env_file(
    path: Path, what: str, names: Sequence[tuple[str, str | None]], items: Mapping[str, str],
) -> tuple[list[_Item], _Change | None]:
    """The rewrite of one env file: ``names`` are (ring or secret, its current-id name or None).

    A ring that is absent, empty or a placeholder is written with its id. A real one must equal the bundle's, with its
    id: an operator's ring is never replaced.
    """
    text, info = _read_text_and_info(path, what)
    _refuse_export_prefix(
        text.splitlines(), [each for name, id_name in names for each in (name, id_name) if each is not None], path,
    )
    host = common.parse_env_text(text)
    wanted: dict[str, str] = {}
    report: list[_Item] = []
    for name, id_name in names:
        involved = (name,) if id_name is None else (name, id_name)
        if _is_real(host.get(name)):
            require(
                all(host.get(each, '').strip() == items[each] for each in involved),
                f'{name} in {path} is set and differs from the bundle; restore-keys never replaces a key an operator set',
            )
            report += [_Item(UNCHANGED, each, path) for each in involved]
        else:
            action = REPLACED if name in host else WRITTEN
            wanted.update({each: items[each] for each in involved})
            report += [_Item(action, each, path) for each in involved]
    if not wanted:
        return report, None
    data = _rewrite_env_text(text, wanted, path).encode('utf-8')
    return report, _Change(path, data, stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid)


def _plan_secret_file(
    path: Path, name: str, what: str, value: str, *, exact: bool, created_as: tuple[int, int, int] | None = None,
) -> tuple[_Item, _Change | None]:
    """A file bring-up made itself (a password, the naming key, the proof key): replaced by the bundle's value when it differs.

    ``exact`` compares the whole text (the proof key); otherwise the stripped line, as ``collect`` reads it. An existing
    file keeps its owner and mode; an absent one is created as ``created_as`` (mode, uid, gid), and is refused when that is None.
    """
    data = (value if exact else value + '\n').encode('utf-8')
    _plain_directory(path.parent, f'the directory of {what}')
    info = _plain(path, what, stat.S_ISREG)
    if info is None:
        require(created_as is not None, f'{what} is absent; run init-host.sh first: {path}')
        assert created_as is not None
        mode, uid, gid = created_as
        return _Item(WRITTEN, name, path), _Change(path, data, mode, uid, gid)
    current, info = _read_text_and_info(path, what)
    if (current if exact else current.strip()) == value:
        return _Item(UNCHANGED, name, path), None
    return _Item(REPLACED, name, path), _Change(path, data, stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid)


def _plan_backup_keys(
    sources: Sequence[tuple[str, Mapping[str, str]]], keyring_part: Mapping[str, Any],
) -> tuple[list[_Item], list[_Change]]:
    """Each key id of the bundle goes into the ring directory of the source that named it.

    The sources of this host must be the bundle's, by name, with the same current id: the ring env files and the release
    config are never edited. A key file that exists must hold the bundle's key, and a ring holds no key the bundle lacks.
    """
    bundle_sources = {source['name']: source for source in keyring_part['sources']}
    host_names = {name for name, _ in sources}
    require(
        host_names == set(bundle_sources),
        'the backup key sources of this host are not the bundle\'s: the bundle names '
        f'{", ".join(sorted(bundle_sources))}; this host names {", ".join(sorted(host_names))}. Name a missing '
        'scheduler environment file with --ring-env-file',
    )
    keys = keyring_part['keys']
    wanted_by_directory: dict[Path, set[str]] = {}
    for name, env in sources:
        where = f'the backup key environment {name}'
        directory = _require_absolute_setting(env, KEYRING_ENVIRONMENT_VARIABLE, where)
        current = _require_real(KEY_ID_ENVIRONMENT_VARIABLE, env.get(KEY_ID_ENVIRONMENT_VARIABLE)).strip()
        require(
            current == bundle_sources[name]['current_id'],
            f'{KEY_ID_ENVIRONMENT_VARIABLE} in {where} is {current!r} and the bundle names '
            f'{bundle_sources[name]["current_id"]!r} as its current key',
        )
        wanted_by_directory.setdefault(directory, set()).update(bundle_sources[name]['key_ids'])
    report: list[_Item] = []
    changes: list[_Change] = []
    for directory, key_ids in wanted_by_directory.items():
        info = _plain_directory(directory, 'the backup keyring directory')
        mode = stat.S_IMODE(info.st_mode)
        require(mode == KEYRING_DIRECTORY_MODE,
                f'the backup keyring must have mode {KEYRING_DIRECTORY_MODE:04o}, not {mode:04o}: {directory}')
        present = {entry.name for entry in directory.iterdir() if is_key_id(entry.name)}
        require(present <= key_ids,
                f'the backup keyring {directory} holds key ids the bundle does not: {", ".join(sorted(present - key_ids))}')
        for key_id in sorted(key_ids):
            require(key_id in keys, f'backup key {key_id!r} is named by a source but not held by the bundle')
            key = _decode_key(key_id, keys[key_id])
            path = directory / key_id
            item_name = f'backup-key:{key_id}'
            if _plain(path, f'backup key {key_id!r}', stat.S_ISREG) is None:
                report.append(_Item(WRITTEN, item_name, path))
                changes.append(_Change(path, key + b'\n', BACKUP_KEY_FILE_MODE, info.st_uid, info.st_gid))
                continue
            held, key_info = _read_file_and_info(path, f'backup key {key_id!r}', MAX_SECRET_FILE_BYTES)
            require(held.removesuffix(b'\n') == key,
                    f'backup key {key_id!r} in {directory} differs from the bundle; restore-keys never replaces a key')
            require(stat.S_IMODE(key_info.st_mode) in ALLOWED_KEY_FILE_MODES,
                    f'the key file of backup key {key_id!r} must have mode 0600 or 0400')
            report.append(_Item(UNCHANGED, item_name, path))
    return report, changes


def _require_unreleased(release_config: Mapping[str, str], environment: str, paths: Paths) -> None:
    """Refuse on a host that has served a release, or whose state cannot be judged (as ``first_bring_up`` fails closed)."""
    context = Context(Host(), environment, paths, False, Path(__file__).resolve().parent)
    try:
        state = owner_release_state(context, dict(release_config))
    except ReleaseError as error:
        raise BackupError(f'the release state of this host cannot be judged ({error.reason}): {error.detail}') from error
    require(
        context.host.lstat(state.path / 'served.json') is None,
        f'this host has served a release ({state.path / "served.json"} exists); restore-keys is only for a rebuilt host',
    )


def _plan_restore(
    release_config: Mapping[str, str],
    payload: Mapping[str, object],
    *,
    ring_env_files: Sequence[Path] | None,
    named_ring_env_files: Sequence[Path],
) -> tuple[list[_Item], list[_Change]]:
    """Everything ``restore-keys`` will do, decided and refused before any file is written."""
    items, keyring_part = payload['items'], payload['backup_keyring']
    assert isinstance(items, dict) and isinstance(keyring_part, dict)
    shared_path = _require_absolute_setting(release_config, SHARED_ENV_FILE_KEY, 'the release config')
    shared = common.parse_env_text(_read_text_file(shared_path, 'the shared env file'))
    control_path = _require_absolute_setting(shared, CONTROL_ENV_FILE_KEY, 'the shared env file')
    private_dir = _require_absolute_setting(shared, CONTROL_PRIVATE_DIR_KEY, 'the shared env file')
    storage_dir = _require_absolute_setting(shared, TENANT_STORAGE_DIR_KEY, 'the shared env file')
    proof_path = _require_absolute_setting(release_config, PROOF_KEY_FILE_KEY, 'the release config')

    report: list[_Item] = []
    changes: list[_Change] = []

    def add(planned: tuple[list[_Item], _Change | None] | tuple[_Item, _Change | None]) -> None:
        reported, change = planned
        report.extend(reported if isinstance(reported, list) else [reported])
        if change is not None:
            changes.append(change)

    for path, what, source, plain in (
        (shared_path, 'the shared env file', SHARED_ENV, SHARED_PLAIN_SECRETS),
        (control_path, 'the control env file', CONTROL_ENV, ()),
    ):
        add(_plan_env_file(
            path, what,
            [*((ring, current) for ring, current, owner in RINGS if owner == source), *((name, None) for name in plain)],
            items,
        ))
    for name in PASSWORD_FILES:
        add(_plan_secret_file(private_dir / name, name, f'the control database password {name}', items[name], exact=False))
    add(_plan_secret_file(
        storage_dir / NAMING_KEY_ITEM, NAMING_KEY_ITEM, 'the tenant storage naming key', items[NAMING_KEY_ITEM],
        exact=False, created_as=(TENANT_STORAGE_FILE_MODE, TENANT_STORAGE_FILE_UID, TENANT_STORAGE_FILE_UID),
    ))
    proof_item, proof_change = _plan_secret_file(
        proof_path, PROOF_KEY_ITEM, 'the release proof signing key', items[PROOF_KEY_ITEM], exact=True,
        created_as=(PROOF_KEY_MODE, ROOT_UID, ROOT_UID),
    )
    if proof_change is not None:
        public = proof_public_key_beside(proof_path)
        proof_change = _Change(
            proof_change.path, proof_change.data, proof_change.mode, proof_change.uid, proof_change.gid,
            public if _plain(public, 'the proof public key', stat.S_ISREG) is not None else None,
        )
    add((proof_item, proof_change))
    ring_files = BACKUP_RING_ENV_FILES if ring_env_files is None else ring_env_files
    key_report, key_changes = _plan_backup_keys(
        _backup_ring_sources(release_config, ring_files, named_ring_env_files), keyring_part,
    )
    report.extend(key_report)
    changes.extend(key_changes)
    for path in (item.path for item in report):
        _plain_directory(path.parent, f'the directory of {path.name}')
    require(len({change.path for change in changes}) == len(changes), 'two items of the bundle would be written to one file')
    return report, changes


def _require_read_back(
    release_config: Mapping[str, str],
    environment: str,
    payload: Mapping[str, object],
    *,
    ring_env_files: Sequence[Path] | None,
    named_ring_env_files: Sequence[Path],
) -> None:
    """The host, collected as ``export`` collects it, must now hold what the bundle holds; a refusal names items only."""
    host = collect(release_config, environment, ring_env_files=ring_env_files, named_ring_env_files=named_ring_env_files)
    host_items, bundle_items = host['items'], payload['items']
    host_ring, bundle_ring = host['backup_keyring'], payload['backup_keyring']
    assert isinstance(host_items, dict) and isinstance(bundle_items, dict)
    assert isinstance(host_ring, dict) and isinstance(bundle_ring, dict)
    differing = [name for name in ITEM_NAMES if host_items[name] != bundle_items[name]]
    host_keys, bundle_keys = host_ring['keys'], bundle_ring['keys']
    differing += [f'backup-key:{key_id}' for key_id in sorted({*host_keys, *bundle_keys})
                  if host_keys.get(key_id) != bundle_keys.get(key_id)]
    host_sources = {source['name']: source for source in host_ring['sources']}
    bundle_sources = {source['name']: source for source in bundle_ring['sources']}
    differing += [f'backup-source:{name}' for name in sorted({*host_sources, *bundle_sources})
                  if host_sources.get(name) != bundle_sources.get(name)]
    require(not differing, f'after the restore this host still differs from the bundle in: {", ".join(differing)}')


def restore_keys(
    release_config: Mapping[str, str],
    environment: str,
    bundle: Path,
    passphrase: bytes,
    paths: Paths,
    *,
    ring_env_files: Sequence[Path] | None = None,
    named_ring_env_files: Sequence[Path] = (),
    ownership: HostOwnership | None = None,
    dry_run: bool = False,
    runner: Callable[..., object] = subprocess.run,
) -> list[_Item]:
    """Write the bundle's keys onto a rebuilt host; the report of what was done, or would be done with ``dry_run``.

    Every refusal comes before the first write. Nothing is rolled back after a failure during the renames: each file is
    then wholly old or wholly new, and a second run finishes the rest.
    """
    ownership = ownership or HostOwnership()
    require(dry_run or ownership.euid() == 0, 'restore-keys must run as root, to give each file its owner')
    payload = open_bundle(bundle, passphrase, runner=runner)
    require(
        payload['environment'] == environment,
        f'the bundle was exported for environment {payload["environment"]!r}, not {environment!r}',
    )
    _require_unreleased(release_config, environment, paths)
    report, changes = _plan_restore(
        release_config, payload, ring_env_files=ring_env_files, named_ring_env_files=named_ring_env_files,
    )
    if not dry_run:
        _apply(changes, ownership)
        _require_read_back(
            release_config, environment, payload,
            ring_env_files=ring_env_files, named_ring_env_files=named_ring_env_files,
        )
    return report


# --- command line ---------------------------------------------------------------------------------------


def _read_passphrase_line(descriptor: int) -> bytes:
    try:
        with os.fdopen(descriptor, 'rb', closefd=False) as handle:
            return handle.readline(MAX_PASSPHRASE_INPUT_BYTES + 2).rstrip(b'\r\n')
    except OSError as error:
        raise BackupError(f'the passphrase cannot be read from file descriptor {descriptor} ({error.strerror})') from error


def read_passphrase_input(descriptor: int | None, *, confirm: bool) -> bytes:
    """The passphrase from an inherited file descriptor, or typed at a prompt (twice when ``confirm``)."""
    if descriptor is not None:
        value = _read_passphrase_line(descriptor)
    else:
        try:
            typed = getpass.getpass('Recovery bundle passphrase: ')
            if confirm:
                require(getpass.getpass('Repeat the passphrase: ') == typed, 'the two passphrases differ')
        except EOFError as error:
            raise BackupError('no passphrase was entered') from error
        value = typed.encode('utf-8')
    require(
        MINIMUM_PASSPHRASE_BYTES <= len(value) <= MAX_PASSPHRASE_INPUT_BYTES,
        f'the passphrase must be {MINIMUM_PASSPHRASE_BYTES} to {MAX_PASSPHRASE_INPUT_BYTES} bytes',
    )
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='python3 -B -m deploy.recovery_bundle',
        description='Collect the recovery keys into one passphrase-encrypted file, and prove it opens a backup.',
    )
    commands = parser.add_subparsers(dest='command', required=True)
    export = commands.add_parser('export', help='write the encrypted bundle from the host files (run as root)')
    export.add_argument('--environment', required=True, help='the release config name: /etc/liwan-release/<name>.env')
    export.add_argument('--output', required=True, type=Path, help='a new absolute file path, created mode 0600')
    export.add_argument('--ring-env-file', action='append', default=[], type=Path,
                        help='an absolute path of an env file that names a backup keyring, for a writer not in the '
                             'built-in list (the control-plane backup scheduler); it must exist; repeatable')
    verify = commands.add_parser('verify', help='open a fetched backup artifact with the bundle alone')
    verify.add_argument('--bundle', required=True, type=Path)
    verify.add_argument('--artifact', required=True, type=Path,
                        help='a directory holding the fetched manifest.json and artifact.tar.enc')
    verify.add_argument('--work-dir', required=True, type=Path,
                        help='an existing empty directory (mode 0700, on a disk with about three times the '
                             'artifact size free) where the artifact is unpacked and removed again')
    record = verify.add_mutually_exclusive_group()
    record.add_argument('--no-record', action='store_true',
                        help='write no verification record (a drill on another machine)')
    record.add_argument('--replace-record', action='store_true',
                        help='replace an existing record that comes from a newer bundle')
    restore = commands.add_parser('restore-keys', help='write the keys of the bundle onto a rebuilt host (run as root)')
    restore.add_argument('--environment', required=True, help='the release config name: /etc/liwan-release/<name>.env')
    restore.add_argument('--bundle', required=True, type=Path)
    restore.add_argument('--ring-env-file', action='append', default=[], type=Path,
                         help='an absolute path of an env file that names a backup keyring, as for export; repeatable')
    restore.add_argument('--dry-run', action='store_true', help='print what would be written and write nothing')
    for command in (export, verify, restore):
        command.add_argument('--passphrase-fd', type=int, help='read the passphrase from this file descriptor')
    return parser


def main(
    argv: list[str] | None = None,
    *,
    paths: Paths | None = None,
    record_path: Path | None = None,
    ring_env_files: Sequence[Path] | None = None,
    runner: Callable[..., object] = subprocess.run,
    ownership: HostOwnership | None = None,
) -> int:
    """Run one command; exit 0 done, 2 refused. A refusal is one line on stderr and carries no value."""
    args = build_parser().parse_args(argv)
    try:
        with _signals_raise():
            return _run(args, paths, record_path, ring_env_files, runner, ownership)
    except ReleaseError as error:
        sys.stderr.write(f'recovery_bundle: {error.reason}: {error.detail}\n')
        return EXIT_REFUSED
    except (BackupError, StorageError) as error:
        sys.stderr.write(f'recovery_bundle: {error}\n')
        return EXIT_REFUSED
    except KeyboardInterrupt:  # a Ctrl-C outside the window where ``_interrupt`` is the handler
        sys.stderr.write('recovery_bundle: interrupted by SIGINT\n')
        return EXIT_REFUSED
    except OSError as error:
        sys.stderr.write(f'recovery_bundle: {error.strerror or type(error).__name__}: {error.filename or ""}\n')
        return EXIT_REFUSED


def _run(
    args: argparse.Namespace,
    paths: Paths | None,
    record_path: Path | None,
    ring_env_files: Sequence[Path] | None,
    runner: Callable[..., object],
    ownership: HostOwnership | None,
) -> int:
    passphrase = read_passphrase_input(args.passphrase_fd, confirm=args.command == 'export')
    if args.command == 'restore-keys':
        return _run_restore_keys(args, passphrase, paths or Paths(), ring_env_files, runner, ownership)
    if args.command == 'export':
        config = load_config(paths or Paths(), args.environment)
        names = export_bundle(
            config, args.environment, args.output, passphrase, ring_env_files=ring_env_files,
            named_ring_env_files=args.ring_env_file, runner=runner,
        )
        sys.stdout.write(f'recovery_bundle: wrote {args.output} holding {len(names)} items: {", ".join(names)}\n')
    else:
        record, source = verify_artifact(
            args.bundle, args.artifact.resolve(), passphrase, work_dir=args.work_dir.resolve(),
            write_record=not args.no_record, replace_record=args.replace_record,
            record_path=record_path, runner=runner,
        )
        where = 'no record written (--no-record)' if args.no_record else (
            f'record written to {record_path or VERIFICATION_RECORD_PATH}, '
            f'holding {", ".join(sorted(record["artifacts"]))}')
        verified = record['artifacts'][source]
        sys.stdout.write(
            'recovery_bundle: verified the artifact '
            f'{verified["tenant"]}/{verified["kind"]}/{verified["captured_at"]} with the bundle alone; {where}\n',
        )
    return EXIT_OK


def _run_restore_keys(
    args: argparse.Namespace,
    passphrase: bytes,
    paths: Paths,
    ring_env_files: Sequence[Path] | None,
    runner: Callable[..., object],
    ownership: HostOwnership | None,
) -> int:
    config = load_config(paths, args.environment)
    report = restore_keys(
        config, args.environment, args.bundle, passphrase, paths, ring_env_files=ring_env_files,
        named_ring_env_files=args.ring_env_file, ownership=ownership, dry_run=args.dry_run, runner=runner,
    )
    for item in report:
        sys.stdout.write(f'{item.action} {item.name} {item.path}\n')
    counts = ', '.join(f'{sum(item.action == action for item in report)} {action}' for action in (WRITTEN, REPLACED, UNCHANGED))
    sys.stdout.write(f'recovery_bundle: restore-keys: {counts}{" (dry run, nothing written)" if args.dry_run else ""}\n')
    return EXIT_OK


if __name__ == '__main__':
    raise SystemExit(main())
