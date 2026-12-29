"""Private two-slot demo rollout journal and decisions, without host or routing effects.

Only a trusted local collector/orchestrator may supply inventory or act on decisions.
The journal is not a deployment runner, session registry, health probe or cleanup tool.
"""
from __future__ import annotations

import argparse
import copy
import fcntl
import hashlib
import json
import os
import re
import stat
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy.release import (  # noqa: E402 -- support direct local CLI invocation
    proof,
    source,
)
from deploy.release.common import Runner  # noqa: E402 -- path set above

MAX_BYTES = 1024 * 1024
MAX_INVENTORY_AGE = 120
TRIAL_TTL_SECONDS = 86400
IDENTITY_FIELDS = {'tag', 'commit', 'releaseDocumentDigest'}
SLOT_NAME = re.compile(r'demo-[a-z0-9](?:[a-z0-9-]{0,25}[a-z0-9])?')
TOKEN = re.compile(r'[0-9a-f]{32}')
RUN = Runner(lambda _: None)


class RolloutError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def require(condition, reason):
    if not condition:
        raise RolloutError(reason)


def integer(value, minimum=0):
    return type(value) is int and minimum <= value <= 2**63 - 1


def identity(value):
    require(isinstance(value, dict) and set(value) == IDENTITY_FIELDS, 'release_identity_invalid')
    require(isinstance(value['tag'], str) and len(value['tag']) <= 128 and source.release_version(value['tag']) is not None,
            'release_identity_invalid')
    require(isinstance(value['commit'], str) and source.COMMIT.fullmatch(value['commit']) is not None,
            'release_identity_invalid')
    require(isinstance(value['releaseDocumentDigest'], str)
            and re.fullmatch(r'[0-9a-f]{64}', value['releaseDocumentDigest']) is not None, 'release_identity_invalid')
    return value


def target(value):
    require(isinstance(value, dict) and set(value) == {'slot', 'release', 'operationId'}, 'target_invalid')
    require(isinstance(value['slot'], str) and SLOT_NAME.fullmatch(value['slot']) is not None, 'target_invalid')
    require(isinstance(value['operationId'], str) and TOKEN.fullmatch(value['operationId']) is not None,
            'target_invalid')
    identity(value['release'])
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


def parse_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, 'json_duplicate_key')
            result[key] = value
        return result

    def invalid_constant(_):
        require(False, 'json_invalid')

    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=unique, parse_constant=invalid_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        reason = 'json_invalid'
        raise RolloutError(reason) from None


def trusted_parents(path):
    """Canonical paths only; sticky system temporary ancestors are permitted."""
    require(path.is_absolute(), 'path_untrusted')
    for parent in (path, *path.parents):
        info = parent.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid in (0, os.geteuid()), 'path_untrusted')
        require(not info.st_mode & 0o022 or (parent != path and info.st_mode & stat.S_ISVTX), 'path_untrusted')


def read_fd(fd):
    info = os.fstat(fd)
    require(stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.geteuid())
            and info.st_nlink == 1 and not info.st_mode & 0o077, 'file_untrusted')
    require(info.st_size <= MAX_BYTES, 'file_too_large')
    chunks = []
    size = 0
    while chunk := os.read(fd, min(65536, MAX_BYTES + 1 - size)):
        chunks.append(chunk)
        size += len(chunk)
        require(size <= MAX_BYTES, 'file_too_large')
    return b''.join(chunks)


def read_input(path):
    path = Path(path)
    trusted_parents(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        return read_fd(fd)
    finally:
        os.close(fd)


def require_acceptance(path, candidate):
    require(isinstance(path, (str, os.PathLike)), 'staging_acceptance_missing')
    try:
        receipt = parse_json(read_input(path))
    except FileNotFoundError:
        reason = 'staging_acceptance_missing'
        raise RolloutError(reason) from None
    require(isinstance(receipt, dict) and set(receipt) == {
        'contract', 'environment', 'release', 'smoke', 'acceptance', 'sourceConfirmed'}
        and type(receipt['contract']) is int and receipt['contract'] == 1
        and receipt['environment'] == 'staging' and receipt['release'] == candidate
        and receipt['smoke'] == 'passed' and receipt['acceptance'] == 'passed'
        and receipt['sourceConfirmed'] is True, 'staging_acceptance_invalid')


def validate_state(state):
    fields = {'contract', 'revision', 'bindings', 'emptyReceipts', 'highest', 'queued', 'admission', 'stage', 'switch',
              'sequence', 'inventoryDigest', 'decision'}
    require(isinstance(state, dict) and set(state) == fields and type(state['contract']) is int
            and state['contract'] == 1 and integer(state['revision']), 'state_invalid')
    bindings = state['bindings']
    require(isinstance(bindings, dict) and len(bindings) == 2
            and all(isinstance(slot, str) and SLOT_NAME.fullmatch(slot) for slot in bindings), 'state_invalid')
    receipts = state['emptyReceipts']
    require(isinstance(receipts, dict) and receipts.keys() == bindings.keys(), 'state_invalid')
    for receipt in receipts.values():
        require(receipt is None or (isinstance(receipt, dict) and set(receipt) == {'operationId', 'status'}
                and receipt['status'] == 'failed_clean' and isinstance(receipt['operationId'], str)
                and TOKEN.fullmatch(receipt['operationId'])), 'state_invalid')
    for value in [state['highest'], state['queued'], *bindings.values()]:
        if value is not None:
            identity(value)
    for field in ('admission', 'stage', 'switch'):
        if state[field] is not None:
            item = target(state[field])
            require(item['slot'] in bindings and bindings[item['slot']] == item['release'], 'state_invalid')
    require(state['switch'] is None or (state['stage'] is not None
            and state['switch']['slot'] == state['stage']['slot']
            and state['switch']['release'] == state['stage']['release']), 'state_invalid')
    present = [value for value in bindings.values() if value is not None]
    require(len({value['tag'] for value in present}) == len(present), 'state_invalid')
    require(integer(state['sequence']), 'state_invalid')
    for value in [state['queued'], *present]:
        if value is not None:
            require(state['highest'] is not None
                    and source.tag_order(value['tag']) <= source.tag_order(state['highest']['tag']), 'state_invalid')
    if state['sequence'] == 0:
        require(state['inventoryDigest'] is None and state['decision'] is None, 'state_invalid')
    else:
        validate_decision(state['decision'], state)
        require(isinstance(state['inventoryDigest'], str)
                and re.fullmatch(r'[0-9a-f]{64}', state['inventoryDigest']) is not None
                and isinstance(state['decision'], dict), 'state_invalid')
    return state


def validate_decision(decision, state):
    require(isinstance(decision, dict) and set(decision) == {
        'contract', 'stateRevision', 'inventorySequence', 'action', 'reason', 'admission', 'queued',
        'target', 'retained'}, 'state_invalid')
    require(type(decision['contract']) is int and decision['contract'] == 1
            and integer(decision['stateRevision']) and decision['stateRevision'] <= state['revision']
            and decision['inventorySequence'] == state['sequence']
            and decision['action'] in ('wait', 'stage_empty_slot', 'switch_new_admissions',
                                       'keep_old_until_confirmed_idle')
            and isinstance(decision['reason'], str) and re.fullmatch(r'[a-z_]{1,64}', decision['reason'])
            and decision['admission'] == state['admission'] and isinstance(decision['retained'], list),
            'state_invalid')
    if decision['queued'] is not None:
        identity(decision['queued'])
    if decision['action'] in ('stage_empty_slot', 'switch_new_admissions'):
        expected = state['stage'] if decision['action'] == 'stage_empty_slot' else state['switch']
        require(expected is not None and decision['target'] == expected, 'state_invalid')
    else:
        require(decision['target'] is None, 'state_invalid')


def validate_inventory(inventory, slots, now):
    require(isinstance(inventory, dict) and set(inventory) == {
        'contract', 'sequence', 'observedAt', 'trialTtlSeconds', 'admission', 'slots'}, 'inventory_invalid')
    require(type(inventory['contract']) is int and inventory['contract'] == 1
            and integer(inventory['sequence'], 1) and integer(inventory['observedAt'])
            and 0 <= now - inventory['observedAt'] <= MAX_INVENTORY_AGE
            and type(inventory['trialTtlSeconds']) is int
            and inventory['trialTtlSeconds'] == TRIAL_TTL_SECONDS, 'inventory_invalid')
    if inventory['admission'] is not None:
        target(inventory['admission'])
    require(isinstance(inventory['slots'], list) and len(inventory['slots']) == 2, 'inventory_invalid')
    indexed = {}
    for slot in inventory['slots']:
        require(isinstance(slot, dict) and set(slot) == {
            'id', 'release', 'healthy', 'templateClean', 'smokePassed', 'active', 'reserved',
            'pendingCleanup', 'emptyConfirmed', 'stageReceipt'}, 'inventory_invalid')
        require(isinstance(slot['id'], str) and slot['id'] in slots and slot['id'] not in indexed,
                'inventory_invalid')
        for field in ('healthy', 'templateClean', 'smokePassed', 'emptyConfirmed'):
            require(type(slot[field]) is bool, 'inventory_invalid')
        for field in ('active', 'reserved', 'pendingCleanup'):
            require(integer(slot[field]), 'inventory_invalid')
        if slot['release'] is not None:
            identity(slot['release'])
            require(not slot['emptyConfirmed'], 'inventory_invalid')
        else:
            require(slot['emptyConfirmed'] and idle(slot), 'inventory_invalid')
        receipt = slot['stageReceipt']
        if receipt is not None:
            require(isinstance(receipt, dict) and set(receipt) == {'operationId', 'status'}
                    and isinstance(receipt['operationId'], str) and TOKEN.fullmatch(receipt['operationId'])
                    and receipt['status'] in ('ready', 'failed_clean'), 'inventory_invalid')
            require((receipt['status'] == 'failed_clean') == (slot['release'] is None), 'inventory_invalid')
        indexed[slot['id']] = slot
    return indexed


def idle(slot):
    return all(slot[field] == 0 for field in ('active', 'reserved', 'pendingCleanup'))


def ready(slot):
    return all(slot[field] for field in ('healthy', 'templateClean', 'smokePassed'))


def operation(slot, release):
    return {'slot': slot, 'release': copy.deepcopy(release), 'operationId': uuid.uuid4().hex}


def decide(state, inventory, slots):
    """Mutate only a private copy after validating the complete observation."""
    stage, switch, admission = state['stage'], state['switch'], state['admission']
    if inventory['admission'] != admission:
        require(switch is not None and inventory['admission'] == switch, 'admission_receipt_conflict')
        slot = slots[switch['slot']]
        require(slot['release'] == switch['release'] and ready(slot) and slot['stageReceipt'] == {
            'operationId': stage['operationId'], 'status': 'ready'}, 'admission_not_ready')
        state['admission'] = admission = switch
        state['stage'] = state['switch'] = stage = switch = None
        if state['queued'] == admission['release']:
            state['queued'] = None
    for name, binding in state['bindings'].items():
        slot = slots[name]
        receipt = slot['stageReceipt']
        previous = state['emptyReceipts'][name]
        if binding is None:
            require(slot['release'] is None and (receipt is None or receipt == previous), 'slot_unbound')
        elif slot['release'] != binding:
            require(slot['release'] is None, 'slot_release_conflict')
            require(admission is None or name != admission['slot'], 'admission_slot_missing')
            if stage is not None and name == stage['slot']:
                terminal = {'operationId': stage['operationId'], 'status': 'failed_clean'}
                require(switch is None or receipt == terminal, 'switch_slot_missing')
                require(receipt is None or receipt == previous or receipt == terminal, 'stage_receipt_conflict')
                if receipt == terminal:
                    # Actual admission was checked above: this switch was never applied.
                    state['bindings'][name] = None
                    state['emptyReceipts'][name] = receipt
                    state['stage'] = state['switch'] = stage = switch = None
            else:
                require(switch is None or name != switch['slot'], 'switch_slot_missing')
                require(receipt is None, 'stage_receipt_conflict')
                state['bindings'][name] = None
        else:
            state['emptyReceipts'][name] = None
        if receipt is None:
            state['emptyReceipts'][name] = None
    if stage is not None:
        slot = slots[stage['slot']]
        if slot['release'] is None:
            return 'stage_empty_slot', 'stage_receipt_pending', stage
        receipt = slot['stageReceipt']
        if (receipt is None or receipt != {'operationId': stage['operationId'], 'status': 'ready'}
                or not ready(slot) or not idle(slot)):
            return 'wait', 'candidate_not_ready', None
        if admission is not None and not ready(slots[admission['slot']]):
            return 'wait', 'current_admission_unhealthy', None
        if switch is None:
            state['switch'] = switch = operation(stage['slot'], stage['release'])
        return 'switch_new_admissions', 'candidate_ready', switch
    if state['queued'] is None:
        return 'wait', 'no_queued_release', None
    if admission is not None and not ready(slots[admission['slot']]):
        return 'wait', 'current_admission_unhealthy', None
    for name, binding in state['bindings'].items():
        if binding is None:
            state['bindings'][name] = copy.deepcopy(state['queued'])
            state['stage'] = operation(name, state['queued'])
            return 'stage_empty_slot', 'empty_slot_confirmed', state['stage']
    return 'keep_old_until_confirmed_idle', 'two_slots_occupied', None


class Store:
    """All operations take one nonblocking flock and replace a fsynced private journal."""
    def __init__(self, directory):
        self.directory = Path(directory)

    @contextmanager
    def locked(self):
        try:
            with self._locked() as directory:
                yield directory
        except OSError:
            reason = 'file_unavailable'
            raise RolloutError(reason) from None

    @contextmanager
    def _locked(self):
        trusted_parents(self.directory)
        directory = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        lock = None
        try:
            info = os.fstat(directory)
            require(stat.S_IMODE(info.st_mode) == 0o700, 'state_directory_not_private')
            lock = os.open('rollout.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                           0o600, dir_fd=directory)
            read_fd(lock)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                reason = 'state_busy'
                raise RolloutError(reason) from None
            yield directory
        finally:
            if lock is not None:
                os.close(lock)
            os.close(directory)

    def _read(self, directory, name):
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
        except FileNotFoundError:
            reason = 'state_missing'
            raise RolloutError(reason) from None
        try:
            return parse_json(read_fd(fd))
        finally:
            os.close(fd)

    def _write(self, directory, state):
        temporary = 'state-' + uuid.uuid4().hex + '.tmp'
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(canonical(state) + b'\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, 'state.json', src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
        finally:
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass

    def _state(self, directory):
        require(self._read(directory, 'initialized.json') == {'contract': 1}, 'state_invalid')
        state = validate_state(self._read(directory, 'state.json'))
        # A previous rename may have succeeded before its directory fsync failed.
        # Re-sync before returning even a cached decision or duplicate offer.
        os.fsync(directory)
        return state

    def initialize(self, slots):
        require(isinstance(slots, (list, tuple)) and len(slots) == 2
                and all(isinstance(slot, str) and SLOT_NAME.fullmatch(slot) for slot in slots)
                and len(set(slots)) == 2, 'slots_invalid')
        with self.locked() as directory:
            for name in ('initialized.json', 'state.json'):
                try:
                    os.stat(name, dir_fd=directory, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                reason = 'state_already_initialized'
                raise RolloutError(reason)
            marker = os.open('initialized.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=directory)
            with os.fdopen(marker, 'wb') as stream:
                stream.write(b'{"contract":1}\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.fsync(directory)
            state = {'contract': 1, 'revision': 0, 'bindings': dict.fromkeys(sorted(slots)),
                     'emptyReceipts': dict.fromkeys(sorted(slots)), 'highest': None,
                     'queued': None, 'admission': None, 'stage': None, 'switch': None,
                     'sequence': 0, 'inventoryDigest': None, 'decision': None}
            self._write(directory, state)
            return {'contract': 1, 'action': 'initialized', 'slots': sorted(slots), 'stateRevision': 0}

    def offer(self, candidate, raw_proof, public_keys, *, acceptance_receipt=None, run=RUN):
        candidate = identity(copy.deepcopy(candidate))
        require(isinstance(raw_proof, bytes) and len(raw_proof) <= proof.MAX_PROOF_BYTES, 'proof_invalid')
        parse_json(raw_proof)  # reject ambiguous JSON before the shared signature verifier
        payload = proof.require(raw_proof, tag=candidate['tag'], commit=candidate['commit'],
                                digest=candidate['releaseDocumentDigest'], public_key_files=public_keys, run=run)
        require(payload['environment'] == 'staging', 'proof_environment_invalid')
        require_acceptance(acceptance_receipt, candidate)
        with self.locked() as directory:
            state = self._state(directory)
            highest = state['highest']
            if highest is not None:
                require(source.tag_order(candidate['tag']) >= source.tag_order(highest['tag']), 'release_rollback')
                if candidate['tag'] == highest['tag']:
                    require(candidate == highest, 'release_identity_conflict')
                    return {'contract': 1, 'action': 'accepted', 'stateRevision': state['revision'],
                            'queued': state['queued']}
            for known in [highest, *state['bindings'].values()]:
                if known is not None:
                    require(candidate['commit'] != known['commit'], 'release_identity_conflict')
            state['highest'] = state['queued'] = candidate
            state['revision'] += 1
            self._write(directory, state)
            return {'contract': 1, 'action': 'accepted', 'stateRevision': state['revision'], 'queued': candidate}

    def reconcile(self, inventory, *, now=None):
        now = time.time() if now is None else now
        inventory = copy.deepcopy(inventory)
        with self.locked() as directory:
            state = self._state(directory)
            slots = validate_inventory(inventory, state['bindings'], now)
            digest = hashlib.sha256(canonical(inventory)).hexdigest()
            if inventory['sequence'] <= state['sequence']:
                require(inventory['sequence'] == state['sequence'] and digest == state['inventoryDigest'],
                        'inventory_replay')
                return state['decision']
            action, reason, proposed = decide(state, inventory, slots)
            state['revision'] += 1
            result = {'contract': 1, 'stateRevision': state['revision'], 'inventorySequence': inventory['sequence'],
                      'action': action, 'reason': reason, 'admission': state['admission'], 'queued': state['queued'],
                      'target': proposed, 'retained': [
                          {'slot': name, 'release': value, 'active': slots[name]['active'],
                           'reserved': slots[name]['reserved'], 'pendingCleanup': slots[name]['pendingCleanup']}
                          for name, value in state['bindings'].items()
                          if value is not None and (state['admission'] is None or name != state['admission']['slot'])]}
            state['sequence'], state['inventoryDigest'], state['decision'] = inventory['sequence'], digest, result
            self._write(directory, state)
            return copy.deepcopy(result)


def main(argv=None, *, now=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    for action in ('init', 'offer', 'reconcile'):
        command = actions.add_parser(action)
        command.add_argument('--state-dir', required=True)
        if action == 'init':
            command.add_argument('--slot', action='append', required=True)
        elif action == 'offer':
            command.add_argument('--candidate', required=True)
            command.add_argument('--proof', required=True)
            command.add_argument('--staging-acceptance', required=True)
            command.add_argument('--public-key', action='append', required=True)
        else:
            command.add_argument('--inventory', required=True)
    args = parser.parse_args(argv)
    try:
        store = Store(args.state_dir)
        if args.action == 'init':
            result = store.initialize(args.slot)
        elif args.action == 'offer':
            result = store.offer(parse_json(read_input(args.candidate)), read_input(args.proof), args.public_key,
                                 acceptance_receipt=args.staging_acceptance)
        else:
            result = store.reconcile(parse_json(read_input(args.inventory)), now=now)
    except (RolloutError, proof.ProofError, OSError) as error:
        # Never echo file paths, untrusted input, proof payloads or command output.
        result = {'contract': 1, 'action': 'refused', 'reason': getattr(error, 'reason', 'file_unavailable')}
        sys.stdout.write(json.dumps(result, sort_keys=True) + '\n')
        return 2
    sys.stdout.write(json.dumps(result, sort_keys=True) + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
