"""The recovery key bundle: every secret a restore needs, in one encrypted file kept off the host.

A backup artifact is useless without its key, and a restored control database is useless without
the rings that seal its stored values. This command collects that set by name from the host's own
files into one passphrase-encrypted bundle, and later proves the bundle alone can open a fetched
backup artifact.

  python3 -B -m deploy.recovery_bundle export --environment <name> --output <file>
  python3 -B -m deploy.recovery_bundle verify --bundle <file> --artifact <dir>

``export`` follows the same chain the release command follows: the release config
(``/etc/liwan-release/<name>.env``) names the backup keyring, the shared env file and the proof signing
key; the shared env file names the control env file and the control private directory. It refuses when
any item is missing or still a ``REPLACE_WITH`` placeholder, and it never prints a value.

``verify`` takes no host file. It opens the bundle, rebuilds the backup keyring from it in a private
scratch directory, authenticates, decrypts and extracts the artifact with the one fetch of
:mod:`deploy.backup.recover`, discards the plaintext, and writes a record (no secret) at
``VERIFICATION_RECORD_PATH`` for the bring-up checks to read.

The passphrase is typed at a prompt, or read from an inherited file descriptor with ``--passphrase-fd``;
it is never an argument and never an environment variable.

Bundle format, version 1 (``FORMAT_VERSION``)::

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
import getpass
import hashlib
import hmac
import json
import os
import secrets
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from deploy.backup import artifact
from deploy.backup.cli import EXIT_OK, EXIT_REFUSED
from deploy.backup.errors import BackupError, require
from deploy.backup.keyring import (
    MINIMUM_PASSPHRASE_BYTES,
    Keyring,
    is_key_id,
    keyring_from_environment,
    read_passphrase,
)
from deploy.backup.manifest import STAMP_FORMAT, parse_stamp, require_kind, require_tenant
from deploy.backup.recover import fetch_artifact
from deploy.release import common
from deploy.release.bringup import PLACEHOLDER_PREFIX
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
    from collections.abc import Callable, Mapping

MAGIC = b'LIWANREC'
FORMAT_VERSION = 1
SALT_BYTES = 32
TAG_BYTES = 32
HEADER_BYTES = len(MAGIC) + 1 + SALT_BYTES
# Version 1 pins these. The system Python of a laptop may be built on LibreSSL, which has no
# ``hashlib.scrypt``, and a recovery tool must open on whatever machine the incident leaves; so the KDF
# is PBKDF2 with a count far above the 600 000 the OWASP cheat sheet gives for SHA-256. A later version
# may change the KDF, which is what the version byte is for.
KDF_ITERATIONS = 2_000_000
CIPHER_SECRET_LABEL = b'liwan-recovery-bundle-v1 cipher'
MAC_KEY_LABEL = b'liwan-recovery-bundle-v1 mac'
MAX_BUNDLE_BYTES = 1024 * 1024
MAX_SECRET_FILE_BYTES = 16 * 1024
MAX_PASSPHRASE_INPUT_BYTES = 1024
PLACEHOLDER_MARKERS = (PLACEHOLDER_PREFIX, 'change-me')
MINIMUM_RING_SECRET_BYTES = 32
# Where the scratch files live while a bundle is sealed or opened: memory when the host has it.
MEMORY_BACKED_DIRECTORY = Path('/dev/shm')

# The contract with the bring-up checks: `verify` writes this one file, and only after a fetched artifact
# was authenticated, decrypted and extracted from the bundle alone. It holds no secret.
VERIFICATION_RECORD_PATH = Path('/var/lib/liwan-release/recovery-key-verification.json')
RECORD_CONTRACT = 1
RECORD_TIME_FORMAT = '%Y-%m-%dT%H:%M:%SZ'

SHARED_ENV_FILE_KEY = 'LIWAN_SHARED_ENV_FILE'
CONTROL_ENV_FILE_KEY = 'LIWAN_CONTROL_ENV_FILE'
BOOTSTRAP_PASSWORD_FILE = 'control-db-password'
PROOF_KEY_ITEM = 'release-proof-signing-key'
PRIVATE_KEY_MARKER = 'PRIVATE KEY-----'

# The three rings, each with the variable that names its current id, and the env file that holds it.
SHARED_ENV, CONTROL_ENV = 'shared', 'control'
RINGS = (
    ('LIWAN_SECRET_KEYS', 'LIWAN_SECRET_KEY_ID', SHARED_ENV),
    ('ADMIN_SECRET_KEYS', 'ADMIN_SECRET_KEY_ID', CONTROL_ENV),
    ('PAYMENT_TOKEN_KEYS', 'PAYMENT_TOKEN_KEY_ID', CONTROL_ENV),
)
PASSWORD_FILES = (BOOTSTRAP_PASSWORD_FILE, OWNER_PASSWORD_FILE, APP_PASSWORD_FILE)
ITEM_NAMES = (
    *(name for ring, current, _ in RINGS for name in (ring, current)),
    *PASSWORD_FILES,
    PROOF_KEY_ITEM,
)


# --- the encrypted bundle -------------------------------------------------------------------------------


def _derive(passphrase: bytes, salt: bytes) -> tuple[str, bytes]:
    """The cipher secret (a key file line for ``openssl``) and the MAC key for one bundle."""
    master = hashlib.pbkdf2_hmac('sha256', passphrase, salt, KDF_ITERATIONS, dklen=32)
    cipher_secret = hmac.new(master, CIPHER_SECRET_LABEL, hashlib.sha256).hexdigest()
    return cipher_secret, hmac.new(master, MAC_KEY_LABEL, hashlib.sha256).digest()


def _scratch_directory() -> tempfile.TemporaryDirectory:
    """A private (0700) directory, in memory where the host has it, removed on exit."""
    memory = MEMORY_BACKED_DIRECTORY if os.access(MEMORY_BACKED_DIRECTORY, os.W_OK) else None
    return tempfile.TemporaryDirectory(prefix='liwan-recovery-', dir=memory)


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


def _read_regular_file(path: Path, what: str, limit: int) -> bytes:
    """The bytes of a regular file that is not a symlink, never larger than ``limit``."""
    try:
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode), f'{what} must be a regular file that is not a link: {path}')
        require(info.st_size <= limit, f'{what} is larger than {limit} bytes: {path}')
        return path.read_bytes()
    except OSError as error:
        raise BackupError(f'{what} cannot be read: {path} ({error.strerror})') from error


def _read_env(path: Path, what: str) -> dict[str, str]:
    try:
        return common.parse_env_text(_read_regular_file(path, what, MAX_SECRET_FILE_BYTES).decode('utf-8'))
    except UnicodeDecodeError as error:
        raise BackupError(f'{what} is not UTF-8 text: {path}') from error


def _read_text_file(path: Path, what: str) -> str:
    try:
        return _read_regular_file(path, what, MAX_SECRET_FILE_BYTES).decode('utf-8')
    except UnicodeDecodeError as error:
        raise BackupError(f'{what} is not UTF-8 text: {path}') from error


def _require_real(name: str, value: str | None) -> str:
    """The value, unless it is absent, blank or a template placeholder. Only the name is ever reported."""
    require(value is not None and bool(value.strip()), f'{name} is missing or empty')
    assert value is not None
    require(not any(marker in value for marker in PLACEHOLDER_MARKERS), f'{name} is still a placeholder')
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
        ring = _require_real(ring_name, env.get(ring_name))
        current = _require_real(current_name, env.get(current_name)).strip()
        ring_ids(ring_name, ring, current_name, current)
        items[ring_name], items[current_name] = ring, current
    return items


def _collect_passwords(private_dir: Path) -> dict[str, str]:
    return {
        name: _require_real(name, _read_text_file(private_dir / name, f'the control database password {name}')).strip()
        for name in PASSWORD_FILES
    }


def _collect_proof_key(path: Path) -> str:
    text = _require_real(PROOF_KEY_ITEM, _read_text_file(path, 'the release proof signing key'))
    require(PRIVATE_KEY_MARKER in text, 'the release proof signing key is not a PEM private key')
    return text


def _collect_backup_keyring(config: Mapping[str, str]) -> dict[str, object]:
    ring = keyring_from_environment(config)
    return {
        'current_id': ring.current_id,
        'keys': {key_id: read_passphrase(ring.key_file(key_id)).decode('utf-8') for key_id in ring.key_ids()},
    }


def _require_absolute_setting(config: Mapping[str, str], key: str, where: str) -> Path:
    value = _require_real(key, config.get(key)).strip()
    require(Path(value).is_absolute(), f'{key} in {where} must be an absolute path')
    return Path(value)


def collect(release_config: Mapping[str, str], *, now: datetime | None = None) -> dict[str, object]:
    """The whole recovery set, from the files the release config leads to."""
    shared = _read_env(
        _require_absolute_setting(release_config, SHARED_ENV_FILE_KEY, 'the release config'), 'the shared env file',
    )
    control = _read_env(
        _require_absolute_setting(shared, CONTROL_ENV_FILE_KEY, 'the shared env file'), 'the control env file',
    )
    items = _collect_rings({SHARED_ENV: shared, CONTROL_ENV: control})
    items.update(_collect_passwords(_require_absolute_setting(shared, CONTROL_PRIVATE_DIR_KEY, 'the shared env file')))
    items[PROOF_KEY_ITEM] = _collect_proof_key(
        _require_absolute_setting(release_config, PROOF_KEY_FILE_KEY, 'the release config'),
    )
    return {
        'created_at': (now or datetime.now(timezone.utc)).strftime(RECORD_TIME_FORMAT),
        'backup_keyring': _collect_backup_keyring(release_config),
        'items': items,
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
            and all(is_key_id(key_id) and isinstance(line, str) for key_id, line in keyring_part['keys'].items()),
            'the bundle does not hold a usable backup keyring',
        )
        require(isinstance(payload['created_at'], str), 'the bundle has no creation time')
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
    """Write ``data`` to a file that did not exist, mode 0600, never exposing a partial file at ``path``."""
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix='.recovery-bundle-')
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError as error:
            raise BackupError(f'the output already exists; refusing to overwrite: {path}') from error
    finally:
        os.unlink(temporary)


def _require_new_output(path: Path) -> Path:
    require(path.is_absolute(), 'the output must be an absolute path')
    require(path.parent.is_dir(), f'the output directory does not exist: {path.parent}')
    require(not os.path.lexists(path), f'the output already exists; refusing to overwrite: {path}')
    return path


def export_bundle(
    release_config: Mapping[str, str],
    output: Path,
    passphrase: bytes,
    *,
    now: datetime | None = None,
    runner: Callable[..., object] = subprocess.run,
) -> list[str]:
    """Write the encrypted bundle and return the names of the items it holds (never a value)."""
    _require_new_output(output)
    payload = collect(release_config, now=now)
    plaintext = json.dumps(payload, sort_keys=True).encode('utf-8')
    _write_new_private_file(output, seal(plaintext, passphrase, runner=runner))
    return ['backup-keyring', *ITEM_NAMES]


def _materialize_keyring(keyring_part: Mapping[str, object], directory: Path) -> Keyring:
    """The backup keyring of a bundle as the 0700 directory of 0600 key files the backup package reads."""
    directory.mkdir(mode=0o700)
    directory.chmod(0o700)
    keys = keyring_part['keys']
    assert isinstance(keys, dict)
    for key_id, line in keys.items():
        _write_private(directory / key_id, (line + '\n').encode('utf-8'))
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


def verify_artifact(
    bundle: Path,
    artifact_dir: Path,
    passphrase: bytes,
    *,
    record_path: Path | None = None,
    now: datetime | None = None,
    runner: Callable[..., object] = subprocess.run,
) -> dict[str, object]:
    """Prove the bundle alone opens the fetched artifact, then write and return the verification record."""
    record_path = record_path or VERIFICATION_RECORD_PATH
    require(record_path.parent.is_dir(), f'the verification record directory does not exist: {record_path.parent}')
    require(artifact_dir.is_dir(), f'the artifact must be a directory: {artifact_dir}')
    payload = open_bundle(bundle, passphrase, runner=runner)
    keyring_part = payload['backup_keyring']
    assert isinstance(keyring_part, dict)
    with _scratch_directory() as scratch:
        keyring = _materialize_keyring(keyring_part, Path(scratch) / 'keyring')
        store = FilesystemStore(artifact_dir)
        fetched = fetch_artifact(
            store, _artifact_ref(store), Path(scratch) / 'artifact', keyring=keyring, runner=runner,
        )
        backup_key_ids = keyring.key_ids()
    manifest = fetched.manifest
    items = payload['items']
    assert isinstance(items, dict)
    record = {
        'contract': RECORD_CONTRACT,
        'verified_at': (now or datetime.now(timezone.utc)).strftime(RECORD_TIME_FORMAT),
        'bundle_version': FORMAT_VERSION,
        'bundle_created_at': payload['created_at'],
        'artifact': {
            'tenant': manifest.tenant,
            'kind': manifest.kind,
            'captured_at': manifest.captured_at.strftime(STAMP_FORMAT),
            'key_id': manifest.key_id,
        },
        'key_ids': {
            'backup_current': str(keyring_part['current_id']),
            'backup': backup_key_ids,
            **{
                ring: ring_ids(ring, items[ring], current, items[current])
                for ring, current, _ in RINGS
            },
        },
    }
    common.write_json(record_path, record)
    return record


# --- command line ---------------------------------------------------------------------------------------


def read_passphrase_input(descriptor: int | None, *, confirm: bool) -> bytes:
    """The passphrase from an inherited file descriptor, or typed at a prompt (twice when ``confirm``)."""
    if descriptor is not None:
        with os.fdopen(descriptor, 'rb', closefd=False) as handle:
            value = handle.readline(MAX_PASSPHRASE_INPUT_BYTES + 2).rstrip(b'\r\n')
    else:
        typed = getpass.getpass('Recovery bundle passphrase: ')
        if confirm:
            require(getpass.getpass('Repeat the passphrase: ') == typed, 'the two passphrases differ')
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
    verify = commands.add_parser('verify', help='open a fetched backup artifact with the bundle alone')
    verify.add_argument('--bundle', required=True, type=Path)
    verify.add_argument('--artifact', required=True, type=Path,
                        help='a directory holding the fetched manifest.json and artifact.tar.enc')
    for command in (export, verify):
        command.add_argument('--passphrase-fd', type=int, help='read the passphrase from this file descriptor')
    return parser


def main(
    argv: list[str] | None = None,
    *,
    paths: Paths | None = None,
    record_path: Path | None = None,
    runner: Callable[..., object] = subprocess.run,
) -> int:
    """Run one command; exit 0 done, 2 refused. A refusal is one line on stderr and carries no value."""
    args = build_parser().parse_args(argv)
    try:
        passphrase = read_passphrase_input(args.passphrase_fd, confirm=args.command == 'export')
        if args.command == 'export':
            config = load_config(paths or Paths(), args.environment)
            names = export_bundle(config, args.output, passphrase, runner=runner)
            sys.stdout.write(f'recovery_bundle: wrote {args.output} holding {len(names)} items: {", ".join(names)}\n')
        else:
            record = verify_artifact(
                args.bundle, args.artifact.resolve(), passphrase, record_path=record_path, runner=runner,
            )
            sys.stdout.write(
                'recovery_bundle: verified the artifact '
                f'{record["artifact"]["tenant"]}/{record["artifact"]["kind"]}/{record["artifact"]["captured_at"]} '
                f'with the bundle alone; record written to {record_path or VERIFICATION_RECORD_PATH}\n',
            )
    except ReleaseError as error:
        sys.stderr.write(f'recovery_bundle: {error.reason}: {error.detail}\n')
        return EXIT_REFUSED
    except (BackupError, StorageError) as error:
        sys.stderr.write(f'recovery_bundle: {error}\n')
        return EXIT_REFUSED
    return EXIT_OK


if __name__ == '__main__':
    raise SystemExit(main())
