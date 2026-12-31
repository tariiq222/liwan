"""Private, pre-staged German endpoint for production_batch.Coordinator.

No subprocess, network, image installation or health collector lives here. A trusted
consumer must apply the atomic publication and return independently collected serving
evidence. Existing sessions retain their allocator-owned slot binding.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from deploy.release import demo_rollout as demo, production_batch as batch

require = batch.require
MAX_OPERATIONS = 64
MAX_SITE_FILES = 2048
MAX_SITE_BYTES = 64 * 1024 * 1024
MAX_ASSET_BYTES = 16 * 1024 * 1024
POLICIES = {'prepare': 'no_live_data_change_or_publication', 'activate': 'approved_activation',
            'close_admissions': 'preserve_existing_sessions'}


def command_identity(value):
    require(isinstance(value, dict) and set(value) == {
        'target', 'operationId', 'batchDigest', 'release', 'images', 'platform', 'site', 'demoContract'}
        and value['target'] == 'germany', 'ovh_command_invalid')
    plan = {'contract': 1, 'operationId': value['operationId'], 'release': value['release'],
            'targets': {name: {'images': value['images'], 'platform': value['platform']} for name in batch.TARGETS},
            'site': value['site'], 'demoContract': value['demoContract']}
    batch.validate_plan(plan)
    require(batch.hex_value(value['batchDigest'], 64), 'ovh_command_invalid')
    return copy.deepcopy(value)


def _site_file(path):
    """Public-readable static bytes are allowed; writable/untrusted inputs are not."""
    demo.trusted_parents(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.geteuid())
                and info.st_nlink == 1 and not info.st_mode & 0o022, 'ovh_site_untrusted')
        require(info.st_size <= MAX_ASSET_BYTES, 'ovh_site_too_large')
        digest, size = hashlib.sha256(), 0
        while chunk := os.read(fd, 65536):
            size += len(chunk)
            require(size <= MAX_ASSET_BYTES, 'ovh_site_too_large')
            digest.update(chunk)
        return digest.hexdigest(), size
    finally:
        os.close(fd)


def site_manifest(directory):
    """Hash bounded trusted regular files, with UTF-8 POSIX paths in sorted JSON."""
    root = Path(directory)
    demo.trusted_parents(root)
    manifest, size = {}, 0
    pending = [root]
    directories = 0
    while pending:
        parent = pending.pop()
        directories += 1
        require(directories <= MAX_SITE_FILES, 'ovh_site_too_large')
        demo.trusted_parents(parent)
        with os.scandir(parent) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                require(not stat.S_ISLNK(info.st_mode), 'ovh_site_untrusted')
                path = Path(entry.path)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                    require(len(pending) <= MAX_SITE_FILES, 'ovh_site_too_large')
                else:
                    require(stat.S_ISREG(info.st_mode), 'ovh_site_untrusted')
                    digest, file_size = _site_file(path)
                    size += file_size
                    require(len(manifest) < MAX_SITE_FILES and size <= MAX_SITE_BYTES, 'ovh_site_too_large')
                    manifest[path.relative_to(root).as_posix()] = digest
    require(bool(manifest), 'ovh_site_empty')
    return dict(sorted(manifest.items()))


def site_digest(directory):
    raw = json.dumps(site_manifest(directory), sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


class FileAdapter:
    """One nonblocking private Store lock fences every operation and publication.

    All input producers and the publication consumer must use this same outer lock.
    The separate existing demo journal is always acquired after this lock. File
    ownership is the trust boundary; receipt contents are not remote attestation.
    """
    def __init__(self, directory, *, demo_directory, inventory_file, health_file, site_directories, clock=time.time):
        self.files, self.demo = demo.Store(directory), demo.Store(demo_directory)
        require(self.files.directory != self.demo.directory, 'ovh_directories_conflict')
        self.inventory_file, self.health_file = Path(inventory_file), Path(health_file)
        require(isinstance(site_directories, dict) and 1 <= len(site_directories) <= MAX_OPERATIONS
                and all(batch.hex_value(digest, 64) and isinstance(root, (str, os.PathLike))
                        for digest, root in site_directories.items()), 'ovh_site_roots_invalid')
        self.site_directories = {digest: Path(root) for digest, root in site_directories.items()}
        require(len(set(self.site_directories.values())) == len(self.site_directories), 'ovh_site_roots_invalid')
        for root in self.site_directories.values():
            require(root.is_absolute() and root == root.resolve(), 'ovh_site_roots_invalid')
            demo.trusted_parents(root)
        self.clock = clock

    def _now(self):
        now = self.clock()
        require(isinstance(now, (int, float)) and not isinstance(now, bool)
                and math.isfinite(now) and now >= 0, 'clock_invalid')
        return int(now)

    def initialize(self):
        """Explicit empty-installation initialization; never infer existing runtime."""
        with self.files.locked() as directory:
            require(not os.listdir(directory) or set(os.listdir(directory)) == {'rollout.lock'},
                    'ovh_already_initialized')
            self.files._write(directory, {'contract': 1, 'hold': False, 'publication': None,
                                         'operations': {}, 'healthSequence': 0, 'healthDigest': None})

    def _load(self, directory):
        state = self.files._read(directory, 'state.json')
        require(isinstance(state, dict) and set(state) == {
            'contract', 'hold', 'publication', 'operations', 'healthSequence', 'healthDigest'}
            and type(state['contract']) is int and state['contract'] == 1 and type(state['hold']) is bool
            and isinstance(state['operations'], dict) and len(state['operations']) <= MAX_OPERATIONS
            and demo.integer(state['healthSequence']), 'ovh_state_invalid')
        require((state['healthSequence'] == 0 and state['healthDigest'] is None)
                or (state['healthSequence'] > 0 and batch.hex_value(state['healthDigest'], 64)), 'ovh_state_invalid')
        for operation_id, operation in state['operations'].items():
            require(isinstance(operation, dict) and set(operation) == {'command', 'prepared', 'published', 'target'}
                    and type(operation['prepared']) is bool and type(operation['published']) is bool
                    and (not operation['published'] or operation['prepared']), 'ovh_state_invalid')
            command_identity(operation['command'])
            require(operation_id == operation['command']['operationId'], 'ovh_state_invalid')
            require(not operation['prepared'] or operation['target'] is not None, 'ovh_state_invalid')
            if operation['target'] is not None:
                demo.target(operation['target'])
                require(operation['target']['release'] == operation['command']['release'], 'ovh_state_invalid')
        publication = state['publication']
        if publication is not None:
            require(isinstance(publication, dict) and set(publication) == {'command', 'admission', 'admissions'}
                    and publication['admissions'] in ('open', 'closed'), 'ovh_state_invalid')
            command_identity(publication['command'])
            demo.target(publication['admission'])
            operation = state['operations'].get(publication['command']['operationId'])
            require(operation is not None and operation['command'] == publication['command']
                    and operation['published'] and operation['target'] == publication['admission']
                    and (not state['hold'] or publication['admissions'] == 'closed'), 'ovh_state_invalid')
        os.fsync(directory)
        return state

    def _operation(self, state, command):
        operation = state['operations'].get(command['operationId'])
        if operation is None:
            require(len(state['operations']) < MAX_OPERATIONS, 'ovh_operation_capacity')
            operation = {'command': command, 'prepared': False, 'published': False, 'target': None}
            state['operations'][command['operationId']] = operation
        require(operation['command'] == command, 'ovh_operation_conflict')
        return operation

    def _require_site(self, command):
        digest = command['site']['buildDigest']
        require(digest in self.site_directories, 'ovh_site_unknown')
        require(site_digest(self.site_directories[digest]) == digest, 'ovh_site_mismatch')

    def _evidence(self, state, command=None):
        now = self._now()
        inventory = demo.parse_json(demo.read_input(self.inventory_file))
        health = demo.parse_json(demo.read_input(self.health_file))
        if command is None:
            # Allocation follows the actual serving observation, while the
            # collector may inspect B before its first status call. Shape-check
            # B without enrolling it; only an already published serving binding
            # below can authorize allocation.
            require(isinstance(health, dict) and 'command' in health, 'ovh_health_invalid')
            command = command_identity(health['command'])
            observed = state['operations'].get(command['operationId'])
            require(observed is None or observed['command'] == command, 'ovh_operation_conflict')
        require(isinstance(health, dict) and set(health) == {
            'contract', 'command', 'observedAt', 'sequence', 'inventoryDigest', 'checks', 'serving'}
            and type(health['contract']) is int and health['contract'] == 1
            and health['command'] == command and batch.fresh(health['observedAt'], now, batch.MAX_RECEIPT_AGE)
            and demo.integer(health['sequence'], 1) and health['inventoryDigest'] == batch.sha(inventory)
            and isinstance(health['checks'], dict) and set(health['checks']) == {'tls', 'disk'}
            and all(type(v) is bool for v in health['checks'].values()), 'ovh_health_invalid')
        digest = batch.sha(health)
        require(health['sequence'] > state['healthSequence'] or (health['sequence'] == state['healthSequence']
                and digest == state['healthDigest']), 'ovh_health_replayed')
        serving = health['serving']
        if serving is not None:
            require(isinstance(serving, dict) and set(serving) == {
                'publicationDigest', 'command', 'admission', 'admissions'}
                and batch.hex_value(serving['publicationDigest'], 64)
                and serving['admissions'] in ('open', 'closed'), 'ovh_serving_invalid')
            command_identity(serving['command'])
            demo.target(serving['admission'])
            known = state['operations'].get(serving['command']['operationId'])
            require(known is not None and known['command'] == serving['command'] and known['published']
                    and known['target'] == serving['admission'], 'ovh_serving_unknown')
            published = {key: serving[key] for key in ('command', 'admission', 'admissions')}
            require(serving['publicationDigest'] == batch.sha(published), 'ovh_serving_invalid')
        elif state['publication'] is not None:
            # Null may be a real no-serving observation after publication; it
            # cannot establish readiness or a completed activation.
            require(inventory['admission'] is None, 'ovh_serving_invalid')
        require(inventory.get('admission') == (None if serving is None else serving['admission']),
                'ovh_inventory_serving_conflict')
        decision = self.demo.reconcile(inventory, now=now)
        if serving is not None:
            served_slot = next(slot for slot in inventory['slots'] if slot['id'] == serving['admission']['slot'])
            require(demo.ready(served_slot) and all(health['checks'].values()), 'ovh_serving_unhealthy')
            self._require_site(serving['command'])
        state['healthSequence'], state['healthDigest'] = health['sequence'], digest
        return health, decision

    def _candidate(self, command, health, decision):
        require(decision['action'] == 'switch_new_admissions' and decision['target'] is not None
                and decision['target']['release'] == command['release'], 'ovh_candidate_unavailable')
        require(all(health['checks'].values()), 'ovh_health_failed')
        self._require_site(command)
        return copy.deepcopy(decision['target'])

    def _status(self, state, command, operation, health, decision):
        publication, serving = state['publication'], health['serving']
        active = serving is not None and serving['command'] == command
        published = publication is not None and publication['command'] == command
        readiness = None
        phase = 'active' if active else ('activating' if published else 'absent')
        if operation['prepared'] and not published:
            self._candidate(command, health, decision)
            phase = 'ready'
            readiness = {'checks': dict(inventory=True, template=True, tls=True, disk=True, site=True),
                         'publicCandidate': False, 'liveDataChanged': False, 'lastSafePoint': 'no_live_migration'}
        return {**copy.deepcopy(command), 'state': phase, 'observedAt': health['observedAt'],
                'served': None if serving is None else copy.deepcopy(serving['command']),
                'admissions': 'open' if serving is None else serving['admissions'],
                'oldSessionsPreserved': True, 'readiness': readiness}

    def status(self, command):
        command = command_identity(command)
        with self.files.locked() as directory:
            state = self._load(directory)
            operation = self._operation(state, command)
            health, decision = self._evidence(state, command)
            result = self._status(state, command, operation, health, decision)
            self.files._write(directory, state)
            return result

    def execute(self, value):
        require(isinstance(value, dict) and value.get('phase') in POLICIES
                and value.get('policy') == POLICIES[value['phase']], 'ovh_phase_invalid')
        phase = value['phase']
        command = command_identity({key: item for key, item in value.items() if key not in ('phase', 'policy')})
        with self.files.locked() as directory:
            state = self._load(directory)
            require(phase != 'close_admissions' or command['operationId'] in state['operations'],
                    'ovh_operation_unknown')
            operation = self._operation(state, command)
            if phase == 'close_admissions':
                state['hold'] = True
                if state['publication'] is not None:
                    state['publication']['admissions'] = 'closed'
                self.files._write(directory, state)
                return
            require(not state['hold'], 'ovh_admissions_held')
            # A restart or lost reply never republishes, even with stale evidence.
            if state['publication'] is not None and state['publication']['command'] == command:
                return
            health, decision = self._evidence(state, command)
            target = self._candidate(command, health, decision)
            require(state['publication'] is None or state['publication']['admission'] != target,
                    'ovh_target_already_published')
            require(not any(other['prepared'] and not other['published'] and other is not operation
                            for other in state['operations'].values()), 'ovh_operation_in_flight')
            require(operation['target'] in (None, target), 'ovh_target_changed')
            if phase == 'prepare':
                operation['prepared'], operation['target'] = True, target
            else:
                require(operation['prepared'], 'ovh_not_prepared')
                # One fsynced rename publishes the site identity and admissions
                # target together. A separate consumer must prove actual serving.
                state['publication'] = {'command': command, 'admission': target, 'admissions': 'open'}
                operation['published'] = True
            self.files._write(directory, state)

    @contextmanager
    def publication_locked(self):
        """Hold the host lock while a trusted consumer applies one pointer."""
        with self.files.locked() as directory:
            yield copy.deepcopy(self._load(directory)['publication'])

    def publication(self):
        """Private pointer snapshot; never a runtime observation."""
        with self.publication_locked() as publication:
            return publication

    @contextmanager
    def admission_locked(self):
        """Hold the host lock until the allocator persists its reservation."""
        with self.files.locked() as directory:
            state = self._load(directory)
            require(not state['hold'] and state['publication'] is not None, 'ovh_admissions_held')
            health, _ = self._evidence(state)
            serving = health['serving']
            require(serving is not None and serving['admissions'] == 'open', 'ovh_publication_unconfirmed')
            self.files._write(directory, state)
            yield copy.deepcopy(serving['admission'])

    def new_admission(self):
        """Read-only binding snapshot. Use admission_locked for allocation."""
        with self.admission_locked() as binding:
            return binding
