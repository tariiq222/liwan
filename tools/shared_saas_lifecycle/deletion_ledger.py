"""The gate's own record of which tenants may be deleted: the deletion ledger (`<stateDir>/deletion-ledger/<tenantId>.json`).

The gate refuses every real destructive deletion effect unless this ledger holds an entry for the tenant that the gate itself wrote
earlier ("armed", `tenant_deletion_arm_effect`), whose bindings match the request and whose delay has passed. The directory belongs to the
effect account (0700): the control-plane worker can ask the gate to arm, but it cannot write, back-date or restore an entry, and it cannot
move the gate's clock. The local gate writes; the network gate only reads.

An entry is `{schemaVersion, requestId, controlTenantId, tenantId, database, offsitePrefix, armedAt}` (`armedAt` in epoch seconds from the
gate's own clock). It is live from `armedAt + ARM_HOURS` (matured) until `armedAt + TTL_HOURS` (dead: the same as no entry).

Settings, from the gate's own environment (a malformed value is `deletion_arm_settings_invalid`, never a silent default):
`LIWAN_TENANT_DELETION_ARM_HOURS` (default 72, the final hold of a due request), `LIWAN_TENANT_DELETION_MAX_ARMED` (default 3, live entries at
once) and `LIWAN_TENANT_DELETION_ARM_TTL_HOURS` (default `ARM_HOURS` + 14 days: the steps after the commit include an off-site purge that the
bucket's 7-day retention rule can make retry for a week, and a second week is the margin; it must be larger than `ARM_HOURS`).
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import stat
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from tools.shared_saas_lifecycle.odoo_effect import EffectError, no_symlink

LEDGER_DIRECTORY = 'deletion-ledger'
LOCK_NAME = '.lock'
SCHEMA_VERSION = 1
MAX_ENTRY = 4096
SECONDS_PER_HOUR = 3600

ARM_HOURS_ENV = 'LIWAN_TENANT_DELETION_ARM_HOURS'
ARM_TTL_HOURS_ENV = 'LIWAN_TENANT_DELETION_ARM_TTL_HOURS'
MAX_ARMED_ENV = 'LIWAN_TENANT_DELETION_MAX_ARMED'
SETTINGS_ENV = (ARM_HOURS_ENV, ARM_TTL_HOURS_ENV, MAX_ARMED_ENV)
DEFAULT_ARM_HOURS = 72
DEFAULT_MAX_ARMED = 3
TTL_MARGIN_HOURS = 14 * 24

TENANT_ID = re.compile(r'[a-z][a-z0-9_-]{0,62}')
DATABASE = re.compile(r'[a-z][a-z0-9_]{0,62}')
UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
ENTRY_FILE = re.compile(r'([a-z][a-z0-9_-]{0,62})\.json')
HOURS = re.compile(r'[1-9][0-9]{0,4}', re.ASCII)
COUNT = re.compile(r'[1-9][0-9]{0,2}', re.ASCII)
ENTRY_KEYS = frozenset({'schemaVersion', 'requestId', 'controlTenantId', 'tenantId', 'database', 'offsitePrefix', 'armedAt'})


class LedgerError(Exception):
    """A refusal carries only its code: `deletion_unarmed`, `deletion_arm_maturing`, `deletion_binding_mismatch`, `deletion_arm_limit`,
    `deletion_arm_settings_invalid`, `runtime_untrusted` or `runtime_invalid`."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Settings:
    arm_hours: int
    ttl_hours: int
    max_armed: int


def _number(environ, name, pattern, default):
    raw = environ.get(name)
    if raw is None:
        return default
    if not isinstance(raw, str) or not pattern.fullmatch(raw):
        raise LedgerError('deletion_arm_settings_invalid')
    return int(raw)


def settings(environ):
    arm_hours = _number(environ, ARM_HOURS_ENV, HOURS, DEFAULT_ARM_HOURS)
    ttl_hours = _number(environ, ARM_TTL_HOURS_ENV, HOURS, arm_hours + TTL_MARGIN_HOURS)
    if ttl_hours <= arm_hours:
        raise LedgerError('deletion_arm_settings_invalid')
    return Settings(arm_hours, ttl_hours, _number(environ, MAX_ARMED_ENV, COUNT, DEFAULT_MAX_ARMED))


# ---- the record ----------------------------------------------------------------------------------------------------


def directory(state_dir):
    return Path(state_dir) / LEDGER_DIRECTORY


def entry_ok(value):
    return (isinstance(value, dict) and set(value) == ENTRY_KEYS and value['schemaVersion'] == SCHEMA_VERSION
            and all(isinstance(value[key], str) for key in ('requestId', 'controlTenantId', 'tenantId', 'database', 'offsitePrefix'))
            and UUID.fullmatch(value['requestId']) is not None and UUID.fullmatch(value['controlTenantId']) is not None
            and TENANT_ID.fullmatch(value['tenantId']) is not None and TENANT_ID.fullmatch(value['offsitePrefix']) is not None
            and DATABASE.fullmatch(value['database']) is not None and type(value['armedAt']) is int and value['armedAt'] >= 0)


def new_entry(binding, armed_at):
    return {'schemaVersion': SCHEMA_VERSION, 'requestId': binding['requestId'], 'controlTenantId': binding['controlTenantId'],
            'tenantId': binding['tenantId'], 'database': binding['database'], 'offsitePrefix': binding['offsitePrefix'], 'armedAt': armed_at}


def read(state_dir, tenant_id, euid):
    """The tenant's entry, or None when there is none. The file must be a regular file of the gate's own account that group and other
    cannot write, and must name the tenant it is filed under: a link, a foreign owner, a group-writable file or a body that does not
    fit is `runtime_untrusted`."""
    if not isinstance(tenant_id, str) or not TENANT_ID.fullmatch(tenant_id):
        return None
    path = directory(state_dir) / (tenant_id + '.json')
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError:
        raise LedgerError('runtime_untrusted') from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != euid or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH) or info.st_size > MAX_ENTRY:
            raise LedgerError('runtime_untrusted')
        body = os.read(fd, MAX_ENTRY + 1)
    except OSError:
        raise LedgerError('runtime_untrusted') from None
    finally:
        os.close(fd)
    try:
        value = json.loads(body)
    except (ValueError, RecursionError):
        value = None
    if not entry_ok(value) or value['tenantId'] != tenant_id:
        raise LedgerError('runtime_untrusted')
    return value


def read_all(state_dir, euid):
    """Every entry, for the cap. A name that is neither an entry nor one of this module's own dot-files is `runtime_untrusted`."""
    try:
        names = sorted(os.listdir(directory(state_dir)))
    except FileNotFoundError:
        return []
    except OSError:
        raise LedgerError('runtime_untrusted') from None
    entries = []
    for name in names:
        if name.startswith('.'):
            continue
        match = ENTRY_FILE.fullmatch(name)
        if match is None:
            raise LedgerError('runtime_untrusted')
        entries.append(read(state_dir, match.group(1), euid))
    return entries


# ---- time and decision ---------------------------------------------------------------------------------------------


def age(entry, now):
    return now - entry['armedAt']


def is_live(entry, now, config):
    """Not past its TTL. A live entry may still be maturing."""
    return age(entry, now) < config.ttl_hours * SECONDS_PER_HOUR


def mature_at(entry, config):
    return entry['armedAt'] + config.arm_hours * SECONDS_PER_HOUR


def expires_at(entry, config):
    return entry['armedAt'] + config.ttl_hours * SECONDS_PER_HOUR


def check(entry, binding, now, config):
    """Raises the refusal the gate gives a real deletion request that carries `binding`. No entry or a dead one: `deletion_unarmed`; a
    request that differs from the entry in any bound field: `deletion_binding_mismatch`; an entry whose delay has not passed:
    `deletion_arm_maturing`."""
    if entry is None or not is_live(entry, now, config):
        raise LedgerError('deletion_unarmed')
    if any(entry.get(key) != value for key, value in binding.items()):
        raise LedgerError('deletion_binding_mismatch')
    if now < mature_at(entry, config):
        raise LedgerError('deletion_arm_maturing')


# ---- writing (the local gate's arm effect only) --------------------------------------------------------------------


@contextmanager
def locked(state_dir):
    """One arm or disarm at a time: the cap counts the directory, so the count and the write must not interleave. The kernel drops the
    lock when the effect dies."""
    try:
        directory(state_dir).mkdir(mode=0o700, exist_ok=True)
        path = no_symlink(directory(state_dir) / LOCK_NAME)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except (OSError, EffectError):
        raise LedgerError('runtime_invalid') from None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError:
            raise LedgerError('runtime_invalid') from None
        yield
    finally:
        os.close(fd)


def write(state_dir, entry):
    """The whole entry under its final name: the body goes to a temporary sibling, is forced to disk, then renamed over the entry, so a
    crash leaves the previous entry whole."""
    try:
        path = no_symlink(directory(state_dir) / (entry['tenantId'] + '.json'))
    except EffectError:
        raise LedgerError('runtime_invalid') from None
    temporary = path.parent / ('.' + path.name + '.tmp')
    body = json.dumps(entry, separators=(',', ':')).encode()
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError:
        raise LedgerError('runtime_invalid') from None
    try:
        try:
            view = memoryview(body)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temporary, path)
        _sync_directory(path.parent)
    except OSError:
        with suppress(OSError):
            os.unlink(temporary)  # the entry keeps its previous body; the leftover temporary is ours alone to remove
        raise LedgerError('runtime_invalid') from None


def remove(state_dir, tenant_id):
    try:
        _unlink(directory(state_dir) / (tenant_id + '.json'))
        _sync_directory(directory(state_dir))
    except OSError:
        raise LedgerError('runtime_invalid') from None


def _unlink(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
