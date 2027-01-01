"""Trusted staging-only selector transaction; no CLI, commands or network calls.

The coordinator owns the existing global and pool release locks for the entire
call, including every probe. `restore` deliberately needs no live approval: it
can only return to the baseline generation, never promote a candidate.
After possible exposure, recovery serves the baseline plus both immutable asset
generations until a separately authorized drain. Operator roots, socket listeners
and permissions must already exist.
"""
from __future__ import annotations

import copy
import os
import re
import stat
import time
import uuid

from . import proof, web_delivery, web_staging
from .common import ReleaseError

REFUSED = 'web_switch_refused'
JOURNAL = 'web-activation.json'
RESULT = 'web-activation-result.json'
REPLAY = 'web-staging.json'
FIELDS = {'contract', 'phase', 'delivery', 'tenant', 'previousRunId', 'endpoints', 'locks', 'exposed'}


def _require(condition):
    if not condition:
        raise ReleaseError(REFUSED, 2)


def _identity(info):
    return [info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_mode, info.st_nlink]


def _tenant(value):
    _require(type(value) is dict and set(value) == web_staging.TENANT_FIELDS
             and value['enabled'] is True and web_staging._integer(value['registryRevision'], 1))
    for field in ('tenantId', 'database', 'filestore'):
        _require(type(value[field]) is str and re.fullmatch(
            '[a-z][a-z0-9_-]{0,62}' if field == 'tenantId' else '[a-z][a-z0-9_]{0,62}', value[field]))
    _require(value['database'] == value['filestore'] and type(value['host']) is str
             and re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.stg\\.liwanos\\.com', value['host']))
    label = value['host'].split('.')[0]
    _require(label not in {'app', 'admin', 'restore', 'demo'} and not label.startswith(('demo-', 'r-')))


def _journal(value, *, phases):
    _require(type(value) is dict and set(value) == FIELDS and type(value['contract']) is int
             and value['contract'] == 1 and value['phase'] in phases and type(value['exposed']) is bool)
    _require(value['phase'] != 'activated' or value['exposed'])
    web_delivery._payload(value['delivery'])
    _tenant(value['tenant'])
    _require(web_staging._integer(value['previousRunId'])
             and value['previousRunId'] < value['delivery']['runId'])
    for name, length in (('endpoints', 3), ('locks', 2)):
        rows = value[name]
        _require(type(rows) is list and len(rows) == length
                 and all(type(row) is list and len(row) == 6
                         and all(type(part) is int and 0 <= part < 2 ** 64 for part in row) for row in rows))
    return value


class _Transaction:
    def __init__(self, layout):
        self.layout = layout
        self.runtime = layout.path('/run/liwan-staging-web')
        self.paths = (layout.state, layout.operator, self.runtime)
        self.descriptors = []

    def __enter__(self):
        try:
            for path in self.paths:
                self.descriptors.append(self.layout.open(path, directory=True))
            self.state, self.operator, self.sockets = self.descriptors
            self.identities = [_identity(os.fstat(fd))[:5] for fd in self.descriptors]
            self.locks = []
            for path in (self.layout.path('/var/lib/liwan-release/lock'), self.layout.state / 'lock'):
                fd = self.layout.open(path, mode=0o600)
                try:
                    identity = _identity(os.fstat(fd))
                    _require(identity[-1] == 1)
                    self.locks.append(identity)
                finally:
                    os.close(fd)
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_):
        for fd in self.descriptors:
            os.close(fd)
        self.descriptors.clear()

    def check(self):
        for path, expected in zip(self.paths, self.identities):
            fd = self.layout.open(path, directory=True)
            try:
                _require(_identity(os.fstat(fd))[:5] == expected)
            finally:
                os.close(fd)
        for path, expected in zip((self.layout.path('/var/lib/liwan-release/lock'), self.layout.state / 'lock'), self.locks):
            fd = self.layout.open(path, mode=0o600)
            try:
                _require(_identity(os.fstat(fd)) == expected)
            finally:
                os.close(fd)

    def info(self, name):
        try:
            info = os.stat(name, dir_fd=self.state, follow_symlinks=False)
        except FileNotFoundError:
            return None
        _require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
                 and info.st_uid == self.layout.owner and info.st_nlink == 1)
        return _identity(info) + [info.st_size, info.st_mtime_ns, info.st_ctime_ns]

    def read(self, name):
        before = self.info(name)
        if before is None:
            return None, None
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.state)
        with os.fdopen(descriptor, 'rb') as handle:
            info = os.fstat(handle.fileno())
            _require(_identity(info) + [info.st_size, info.st_mtime_ns, info.st_ctime_ns] == before
                     and 0 < info.st_size <= 65536)
            raw = handle.read(65537)
            _require(len(raw) == info.st_size and self.info(name) == before)
        return web_staging._json(raw), before

    def write(self, name, value, expected):
        self.check()
        _require(self.info(name) == expected)
        raw = proof.canonical(value)
        _require(len(raw) <= 65536)
        temporary = '.web-switch-' + uuid.uuid4().hex
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=self.state)
        try:
            with os.fdopen(descriptor, 'wb') as handle:
                _require(os.fstat(handle.fileno()).st_uid == self.layout.owner)
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            self.check()
            _require(self.info(name) == expected)
            os.replace(temporary, name, src_dir_fd=self.state, dst_dir_fd=self.state)
            os.fsync(self.state)
        finally:
            try:
                os.unlink(temporary, dir_fd=self.state)
            except FileNotFoundError:
                pass
        value_read, identity = self.read(name)
        _require(value_read == value)
        return identity

    def endpoints(self):
        result = []
        for name in ('original.sock', 'candidate.sock', 'recovery.sock'):
            info = os.stat(name, dir_fd=self.sockets, follow_symlinks=False)
            _require(stat.S_ISSOCK(info.st_mode) and info.st_uid == self.layout.owner
                     and info.st_nlink == 1 and not info.st_mode & 0o022)
            result.append(_identity(info))
        return result

    def selector(self):
        info = os.stat('selected.sock', dir_fd=self.operator, follow_symlinks=False)
        _require(stat.S_ISLNK(info.st_mode) and info.st_uid == self.layout.owner and info.st_nlink == 1)
        target = os.readlink('selected.sock', dir_fd=self.operator)
        choices = [str(self.runtime / name) for name in ('original.sock', 'candidate.sock', 'recovery.sock')]
        _require(target in choices)
        return choices.index(target), _identity(info)

    def select(self, index, expected, endpoints):
        self.check()
        _require(self.endpoints() == endpoints and self.selector() == expected)
        if expected[0] == index:
            os.fsync(self.operator)
            return
        temporary = '.selected-' + uuid.uuid4().hex
        target = str(self.runtime / ('original.sock', 'candidate.sock', 'recovery.sock')[index])
        os.symlink(target, temporary, dir_fd=self.operator)
        try:
            info = os.stat(temporary, dir_fd=self.operator, follow_symlinks=False)
            _require(stat.S_ISLNK(info.st_mode) and info.st_uid == self.layout.owner and info.st_nlink == 1
                     and os.readlink(temporary, dir_fd=self.operator) == target)
            self.check()
            _require(self.endpoints() == endpoints and self.selector() == expected)
            os.replace(temporary, 'selected.sock', src_dir_fd=self.operator, dst_dir_fd=self.operator)
            os.fsync(self.operator)
            _require(self.selector() == (index, _identity(info)) and self.endpoints() == endpoints)
        finally:
            try:
                os.unlink(temporary, dir_fd=self.operator)
            except FileNotFoundError:
                pass

    def records(self):
        journal, ji = self.read(JOURNAL)
        result, ri = self.read(RESULT)
        replay, pi = self.read(REPLAY)
        _require(type(replay) is dict and set(replay) == {'lastRunId'}
                 and web_staging._integer(replay['lastRunId']))
        if journal is not None:
            _journal(journal, phases={'intent', 'activated'})
            _require(replay['lastRunId'] in {journal['previousRunId'], journal['delivery']['runId']})
            _require(journal['phase'] != 'activated' or replay['lastRunId'] == journal['delivery']['runId'])
        if result is not None:
            _journal(result, phases={'restored'})
            _require(result['delivery']['runId'] <= replay['lastRunId'])
            if journal is None:
                _require(result['delivery']['runId'] == replay['lastRunId'])
            else:
                _require(result['delivery']['runId'] <= journal['delivery']['runId'])
                if result['delivery']['runId'] == journal['delivery']['runId']:
                    _require({k: v for k, v in result.items() if k != 'phase'}
                             == {k: v for k, v in journal.items() if k != 'phase'})
        return journal, ji, result, ri, replay, pi


def _receipt(journal, status):
    return {'contract': 1, 'runId': journal['delivery']['runId'], 'status': status,
            'image': journal['delivery']['images']['linux/amd64'], 'tenant': copy.deepcopy(journal['tenant']),
            'selector': 'candidate' if status == 'activated' else ('recovery' if journal['exposed'] else 'original')}


def _restore(transaction, probe):
    journal, ji, result, ri, replay, pi = transaction.records()
    record = journal if journal is not None else result
    _require(record is not None and record['locks'] == transaction.locks
             and record['endpoints'] == transaction.endpoints())
    transaction.check()
    selection = transaction.selector()
    target = 2 if record['exposed'] else 0
    _require(journal is not None or selection[0] == target)
    _require(record['exposed'] or selection[0] == 0)
    run_id = record['delivery']['runId']
    if journal is None:
        journal = {**record, 'phase': 'intent'}
        ji = transaction.write(JOURNAL, journal, None)
    if replay['lastRunId'] < run_id:
        transaction.write(REPLAY, {'lastRunId': run_id}, pi)
    try:
        if record['exposed']:
            _require(probe('recovery') is None)
        transaction.select(target, selection, record['endpoints'])
        _require(probe('restored' if record['exposed'] else 'unexposed') is None)
    except Exception:
        # A proven baseline is an emergency return, never a successful recovery.
        # Keep the journal: candidate clients may still need retained chunks.
        _require(probe('original') is None)
        transaction.select(0, transaction.selector(), record['endpoints'])
        raise
    transaction.check()
    _require(transaction.selector()[0] == target and transaction.endpoints() == record['endpoints'])
    if journal is not None:
        restored = {**journal, 'phase': 'restored'}
        transaction.write(RESULT, restored, ri)
        _require(transaction.info(JOURNAL) == ji)
        os.unlink(JOURNAL, dir_fd=transaction.state)
        os.fsync(transaction.state)
    return _receipt(record, 'restored')


def restore(layout, probe):
    """Trusted recovery entry; caller holds both release locks throughout.

    Never checks expired permissions or invokes admission, and never creates
    operator files/listeners. An uncertain journal remains available to retry.
    """
    try:
        with _Transaction(layout) as transaction:
            return _restore(transaction, probe)
    except Exception:
        raise ReleaseError(REFUSED, 2) from None


def _clock():
    return int(time.time())


def switch(guard, delivery, probe, *, clock=_clock):
    """First forward switch only, under the coordinator's held staging guard.

    `probe(phase)` raises on failure and returns None on success. A rejected
    post-switch proof returns a restored receipt only after proving the original;
    an uncertain restore raises and retains its durable intent.
    """
    try:
        _require(isinstance(guard, web_staging.StagingGuard) and guard._held
                 and delivery is guard.delivery and guard._snapshot is not None)
        verified = web_delivery._snapshot(delivery)
        web_delivery._payload(verified)
        permit = guard._snapshot['permit']
        tenant = guard.tenant
        _tenant(tenant)
        _require(verified['evidence'] == permit['expectedEvidence'] and verified['audience'] == permit['audience'])
        with _Transaction(guard._layout) as transaction:
            journal, _, _, _, replay, pi = transaction.records()
            _require(journal is None and len(guard._locks) == 2 and replay['lastRunId'] == guard.last_run_id
                     and verified['runId'] > replay['lastRunId'])
            expected_paths = (guard._layout.path('/var/lib/liwan-release/lock'), guard._layout.state / 'lock')
            _require(all(path == wanted and tuple(actual[:2] + actual[-1:]) == identity
                         for (path, identity), wanted, actual in zip(guard._locks, expected_paths, transaction.locks)))
            original = transaction.selector()
            endpoints = transaction.endpoints()
            _require(original[0] == 0)
            guard.recheck()
            _require(probe('before') is None)
            now = clock()
            _require(web_staging._integer(now, 1) and verified['issuedAt'] <= now < verified['expiresAt']
                     and now < permit['expiresAt'] and delivery is guard.delivery and delivery == verified
                     and tenant == guard.tenant and transaction.endpoints() == endpoints
                     and transaction.selector() == original)
            journal = {'contract': 1, 'phase': 'intent', 'delivery': verified, 'tenant': tenant,
                       'previousRunId': replay['lastRunId'], 'endpoints': endpoints, 'locks': transaction.locks, 'exposed': False}
            # Evidence is durable before replay consumption or any routing change.
            transaction.write(JOURNAL, journal, None)
            try:
                transaction.write(REPLAY, {'lastRunId': verified['runId']}, pi)
                now = clock()
                _require(web_staging._integer(now, 1) and verified['issuedAt'] <= now < verified['expiresAt']
                         and now < permit['expiresAt'])
                _require(probe('recovery') is None)
                now = clock()
                _require(web_staging._integer(now, 1) and verified['issuedAt'] <= now < verified['expiresAt']
                         and now < permit['expiresAt'])
                current, ji, _, _, _, _ = transaction.records()
                _require(current == journal)
                journal = {**journal, 'exposed': True}
                transaction.write(JOURNAL, journal, ji)
                now = clock()
                _require(web_staging._integer(now, 1) and verified['issuedAt'] <= now < verified['expiresAt']
                         and now < permit['expiresAt'])
                transaction.select(1, original, endpoints)
                _require(probe('after') is None)
                transaction.check()
                _require(transaction.selector()[0] == 1 and transaction.endpoints() == endpoints)
                current, ji, _, _, consumed, _ = transaction.records()
                _require(current == journal and consumed == {'lastRunId': verified['runId']}
                         and delivery is guard.delivery and delivery == verified and tenant == guard.tenant)
                transaction.write(JOURNAL, {**journal, 'phase': 'activated'}, ji)
                return _receipt(journal, 'activated')
            except Exception:
                return _restore(transaction, probe)
    except Exception:
        raise ReleaseError(REFUSED, 2) from None
