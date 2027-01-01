"""Locked Saudi endpoint for the local two-destination Coordinator.

This is a host integration boundary, not an installed production executor. All
runtime observations, private preparation and host checks are explicit trusted
local hooks. There is no default subprocess runner, remote shell or receipt maker.
Only the supported tagged production command is constructed. Its invocation needs
an explicitly supplied local runner and separate operational authorization.
"""
from __future__ import annotations

import copy
import math
import os
import sys
import time
from pathlib import Path

from deploy.release import demo_rollout as demo
from deploy.release import production_batch as batch
from deploy.release import source

require = batch.require
MAX_OPERATIONS = 64
POLICIES = {'prepare': 'no_live_data_change_or_publication', 'activate': 'approved_activation'}
READINESS_CHECKS = frozenset({'inventory', 'template', 'tls', 'disk'})
LOCAL_CHECKS = frozenset({'source', 'backup', 'restore', 'migrations', 'noOverlap'})


def command_identity(value):
    require(isinstance(value, dict) and set(value) == {
        'target', 'operationId', 'batchDigest', 'release', 'images', 'platform'}
        and value['target'] == 'saudi' and batch.hex_value(value['batchDigest'], 64), 'saudi_command_invalid')
    batch.validate_plan(_plan(value))
    return copy.deepcopy(value)


def _plan(command):
    # The Saudi gate receives no website or German operation material. These
    # placeholders only reuse the public image/document contract validator.
    return {'contract': 1, 'operationId': command['operationId'], 'release': command['release'],
            'targets': {name: {'images': command['images'], 'platform': command['platform']} for name in batch.TARGETS},
            'site': {'commit': '0' * 40, 'buildDigest': '0' * 64}, 'demoContract': 1}


def activation_argv(identity):
    """The existing CLI supports run + explicit tag, but no prepare-only flag."""
    command = command_identity(identity)
    return [sys.executable, '-B', str(Path(__file__).resolve().with_name('release.py')),
            'run', '--environment', 'production', '--tag', command['release']['tag']]


class ReleaseOperations:
    """Explicit local hooks; no callable is inferred from a receipt or shell text.

    ``invoke(argv)`` follows the release Runner's ``(exit_code, output)`` API.
    It must take the release driver's own host/pool locks. The gate must establish
    that it will start the exact pinned candidate, with no unrelated unfinished
    run; the existing run CLI otherwise resumes its saved journal. Output is never
    retained and successful exit never substitutes for a runtime observation.
    """
    def __init__(self, *, observe, gate, prepare, invoke):
        require(all(callable(value) for value in (observe, gate, prepare, invoke)), 'saudi_operations_invalid')
        self.observe, self.gate, self.prepare, self.invoke = observe, gate, prepare, invoke

    def activate(self, command):
        result = self.invoke(activation_argv(command))
        require(isinstance(result, tuple) and len(result) == 2 and type(result[0]) is int and result[0] == 0,
                'saudi_release_failed')


class LocalAdapter:
    """One nonblocking private lock spans gates, durable intent and each hook.

    A durable dispatched phase is never called again, including after exceptions,
    a lost reply, restart or a failed state sync. Recover by observing actual state,
    never by replaying migrations. All local hook writers must use this same lock;
    other release tools must also honor their own existing host/pool locks.
    """
    def __init__(self, directory, *, operations, release_document_file, staging_proof_file,
                 company_proof_file, staging_keys, company_keys, company_environment,
                 acceptance_receipt, clock=time.time, run=batch.RUN):
        require(isinstance(operations, ReleaseOperations), 'saudi_operations_invalid')
        require(isinstance(company_environment, str) and source.ENVIRONMENT_NAME.fullmatch(company_environment)
                and company_environment != 'staging', 'company_environment_invalid')
        self.files, self.operations = demo.Store(directory), operations
        self.release_document_file, self.staging_proof_file = Path(release_document_file), Path(staging_proof_file)
        self.company_proof_file, self.acceptance_receipt = Path(company_proof_file), Path(acceptance_receipt)
        self.staging_keys, self.company_keys = staging_keys, company_keys
        self.company_environment, self.clock, self.run = company_environment, clock, run

    def _now(self):
        now = self.clock()
        require(isinstance(now, (int, float)) and not isinstance(now, bool)
                and math.isfinite(now) and now >= 0, 'clock_invalid')
        return int(now)

    def initialize(self, *, served=None):
        """Explicit verified baseline only. Never initialize after journal loss."""
        if served is not None:
            served = command_identity(served)
        with self.files.locked() as directory:
            require(set(os.listdir(directory)) == {'rollout.lock'}, 'saudi_already_initialized')
            fd = os.open('initialized.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                         0o600, dir_fd=directory)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(demo.canonical({'contract': 1}))
                stream.flush()
                os.fsync(stream.fileno())
            os.fsync(directory)
            self.files._write(directory, {'contract': 1, 'baseline': served, 'operations': {},
                                         'sequence': 0, 'observationDigest': None})

    def _load(self, directory):
        state = self.files._read(directory, 'state.json')
        require(isinstance(state, dict) and set(state) == {
            'contract', 'baseline', 'operations', 'sequence', 'observationDigest'}
            and type(state['contract']) is int and state['contract'] == 1
            and demo.integer(state['sequence']) and isinstance(state['operations'], dict)
            and len(state['operations']) <= MAX_OPERATIONS, 'saudi_state_invalid')
        require((state['sequence'] == 0 and state['observationDigest'] is None)
                or (state['sequence'] > 0 and batch.hex_value(state['observationDigest'], 64)), 'saudi_state_invalid')
        if state['baseline'] is not None:
            command_identity(state['baseline'])
        for operation_id, operation in state['operations'].items():
            require(isinstance(operation, dict) and set(operation) == {'command', 'prepare', 'activate', 'confirmed'}
                    and operation['prepare'] in ('pending', 'dispatched')
                    and operation['activate'] in ('pending', 'dispatched')
                    and type(operation['confirmed']) is bool
                    and (not operation['confirmed'] or operation['activate'] == 'dispatched')
                    and (operation['activate'] == 'pending' or operation['prepare'] == 'dispatched'), 'saudi_state_invalid')
            command_identity(operation['command'])
            require(operation_id == operation['command']['operationId'], 'saudi_state_invalid')
        require(self.files._read(directory, 'initialized.json') == {'contract': 1}, 'saudi_state_invalid')
        os.fsync(directory)
        return state

    def _operation(self, state, command):
        operation = state['operations'].get(command['operationId'])
        if operation is None:
            require(len(state['operations']) < MAX_OPERATIONS, 'saudi_operation_capacity')
            operation = {'command': command, 'prepare': 'pending', 'activate': 'pending', 'confirmed': False}
            state['operations'][command['operationId']] = operation
        require(operation['command'] == command, 'saudi_operation_conflict')
        return operation

    def _observe(self, state, command):
        receipt = copy.deepcopy(self.operations.observe(copy.deepcopy(command)))
        require(isinstance(receipt, dict) and set(receipt) == {
            'contract', 'command', 'observedAt', 'sequence', 'served', 'candidate', 'admissions', 'oldSessionsPreserved'}
            and type(receipt['contract']) is int and receipt['contract'] == 1 and receipt['command'] == command
            and batch.fresh(receipt['observedAt'], self._now(), batch.MAX_RECEIPT_AGE)
            and demo.integer(receipt['sequence'], 1) and receipt['admissions'] == 'open'
            and receipt['oldSessionsPreserved'] is True, 'saudi_observation_invalid')
        digest = batch.sha(receipt)
        require(receipt['sequence'] > state['sequence'] or (receipt['sequence'] == state['sequence']
                and digest == state['observationDigest']), 'saudi_observation_replayed')
        served = receipt['served']
        if served is not None:
            command_identity(served)
        require(served == state['baseline'] or any(op['command'] == served and op['activate'] == 'dispatched'
                for op in state['operations'].values()), 'saudi_served_unknown')
        candidate = receipt['candidate']
        if candidate is not None:
            require(isinstance(candidate, dict) and set(candidate) == {
                'command', 'checks', 'publicCandidate', 'liveDataChanged', 'lastSafePoint'}
                and candidate['command'] == command and isinstance(candidate['checks'], dict)
                and set(candidate['checks']) == READINESS_CHECKS
                and all(type(value) is bool for value in candidate['checks'].values())
                and candidate['publicCandidate'] is False and candidate['liveDataChanged'] is False
                and candidate['lastSafePoint'] == 'before_live_migration', 'saudi_readiness_invalid')
        state['sequence'], state['observationDigest'] = receipt['sequence'], digest
        for operation in state['operations'].values():
            if operation['command'] == served and operation['activate'] == 'dispatched':
                operation['confirmed'] = True
        return receipt

    def _gate(self, command):
        # These files stay on the trusted local side; neither destination receives
        # approvals, signed proofs, private images or operator credentials.
        now = self._now()
        document = demo.read_input(self.release_document_file)
        demo.parse_json(document)
        batch.require_document(document, _plan(command))
        batch.independent_keys(self.staging_keys, self.company_keys, self.run)
        expires = []
        for path, keys, environment in ((self.staging_proof_file, self.staging_keys, 'staging'),
                                       (self.company_proof_file, self.company_keys, self.company_environment)):
            expires.append(batch.require_evidence(demo.read_input(path), keys, environment,
                                                  command['release'], now, self.run))
        demo.require_acceptance(self.acceptance_receipt, command['release'])
        accepted_at = int(self.acceptance_receipt.stat(follow_symlinks=False).st_mtime)
        require(batch.fresh(accepted_at, now, batch.MAX_EVIDENCE_AGE), 'staging_acceptance_expired')
        expires.append(accepted_at + batch.MAX_EVIDENCE_AGE)
        value = copy.deepcopy(self.operations.gate(copy.deepcopy(command)))
        require(isinstance(value, dict) and set(value) == {'contract', 'command', 'observedAt', 'checks'}
                and type(value['contract']) is int and value['contract'] == 1 and value['command'] == command
                and batch.fresh(value['observedAt'], self._now(), batch.MAX_RECEIPT_AGE)
                and isinstance(value['checks'], dict) and set(value['checks']) == LOCAL_CHECKS
                and all(item is True for item in value['checks'].values()), 'saudi_local_checks_failed')
        require(self._now() < min(expires), 'evidence_expired')
        return min(expires)

    def local_gate(self, command):
        command = command_identity(command)
        with self.files.locked() as directory:
            state = self._load(directory)
            self._operation(state, command)
            expires = self._gate(command)
            self._observe(state, command)
            require(self._now() < expires, 'evidence_expired')
            self.files._write(directory, state)
            return True

    @staticmethod
    def _ready(operation, receipt):
        return operation['prepare'] == 'dispatched' and receipt['candidate'] is not None\
            and all(receipt['candidate']['checks'].values())

    def status(self, command):
        command = command_identity(command)
        with self.files.locked() as directory:
            state = self._load(directory)
            operation = self._operation(state, command)
            receipt = self._observe(state, command)
            phase, readiness = 'absent', None
            if operation['activate'] == 'dispatched':
                phase = 'active' if receipt['served'] == command else 'activating'
            elif operation['prepare'] == 'dispatched':
                phase = 'preparing'
                if self._ready(operation, receipt):
                    phase = 'ready'
                    readiness = {key: value for key, value in receipt['candidate'].items() if key != 'command'}
            self.files._write(directory, state)
            return {**command, 'state': phase, 'observedAt': receipt['observedAt'], 'served': receipt['served'],
                    'admissions': receipt['admissions'], 'oldSessionsPreserved': True, 'readiness': readiness}

    def execute(self, value):
        require(isinstance(value, dict) and value.get('phase') in POLICIES
                and value.get('policy') == POLICIES[value['phase']], 'saudi_phase_invalid')
        phase = value['phase']
        command = command_identity({key: item for key, item in value.items() if key not in ('phase', 'policy')})
        with self.files.locked() as directory:
            state = self._load(directory)
            operation = self._operation(state, command)
            if operation[phase] == 'dispatched':
                return  # Lost replies and uncertain side effects never repeat a phase.
            expires = self._gate(command)
            receipt = self._observe(state, command)
            require(self._now() < expires, 'evidence_expired')
            require(receipt['served'] != command, 'saudi_candidate_already_public')
            require(not any(other is not operation and other['prepare'] == 'dispatched'
                            and not other['confirmed'] for other in state['operations'].values()),
                    'saudi_operation_in_flight')
            if phase == 'activate':
                require(self._ready(operation, receipt), 'saudi_not_ready')
            # Persist before calling any hook; even a failed fsync is recovered
            # from the on-disk journal rather than dispatching from memory.
            operation[phase] = 'dispatched'
            self.files._write(directory, state)
            if phase == 'prepare':
                require(self.operations.prepare(copy.deepcopy(command)) is True, 'saudi_prepare_unconfirmed')
            else:
                self.operations.activate(copy.deepcopy(command))
