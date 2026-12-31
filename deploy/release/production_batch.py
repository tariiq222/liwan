"""Local, explicit two-destination production coordination; no host driver or CLI.

Injected trusted executors own durable operation-id deduplication, host-local runtime
checks and migration recovery. ``prepare`` is private preflight only: it must change
neither live data nor public routing. ``activate`` is a separate explicit invocation.
A timed-out dispatch is never retried, even when status reports it absent. Reconcile
actual served identity first; uncertainty after activation closes new admissions on
Germany while preserving existing sessions and Saudi customer traffic. An admissions
hold is sticky: this core never authorizes reopening or completion after a hold.
Separate verified operator recovery is outside this command. This is not distributed
atomicity.

Only target-specific public identity reaches callbacks. Proofs, release documents,
approvals and signing material remain local. Company environment is explicit because
the existing release driver signs its configured environment, not a fixed company name.
"""
from __future__ import annotations

import copy
import hashlib
import math
import os
import queue
import re
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

from deploy.ci.lib.release_manifest import IMAGE, parse_release_document
from deploy.release import demo_rollout, proof, source
from deploy.release.common import Runner

RolloutError = demo_rollout.RolloutError
TARGETS = ('saudi', 'germany')
# Positive public-runtime inventory. A signed product document also contains
# company/control builds; neither destination is authorized to receive those.
PUBLIC_RUNTIME_IMAGES = frozenset({'liwan-web', 'liwan-odoo', 'liwan-guard', 'liwan-caddy',
                                   'liwan-ai-service', 'liwan-ai-egress', 'liwan-odoo-mail'})
MAX_EVIDENCE_AGE = 86400
MAX_RECEIPT_AGE = 120
RUN = Runner(lambda _: None)


class BatchError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def require(condition, reason):
    if not condition:
        raise BatchError(reason)


def sha(value):
    return hashlib.sha256(demo_rollout.canonical(value)).hexdigest()


def hex_value(value, size):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{' + str(size) + '}', value) is not None


def fresh(at, now, age):
    return type(at) is int and 0 <= now - at <= age


def validate_plan(value):
    require(isinstance(value, dict) and set(value) == {
        'contract', 'operationId', 'release', 'targets', 'site', 'demoContract'}, 'batch_invalid')
    require(type(value['contract']) is int and value['contract'] == 1
            and hex_value(value['operationId'], 32) and type(value['demoContract']) is int
            and value['demoContract'] == 1, 'batch_invalid')
    demo_rollout.identity(value['release'])
    require(isinstance(value['targets'], dict) and set(value['targets']) == set(TARGETS), 'batch_invalid')
    for target in value['targets'].values():
        require(isinstance(target, dict) and set(target) == {'images', 'platform'}
                and target['platform'] == 'linux/amd64', 'batch_invalid')
        images = target['images']
        require(isinstance(images, dict) and 2 <= len(images) <= 64
                and {'liwan-odoo', 'liwan-web'} <= images.keys()
                and images.keys() <= PUBLIC_RUNTIME_IMAGES, 'batch_images_invalid')
        for name, image in images.items():
            match = IMAGE.fullmatch(image) if isinstance(image, str) else None
            require(match is not None and match.group(1) == name and not name.endswith('-vendor'),
                    'batch_images_invalid')
    site = value['site']
    require(isinstance(site, dict) and set(site) == {'commit', 'buildDigest'}
            and hex_value(site['commit'], 40) and hex_value(site['buildDigest'], 64), 'site_identity_invalid')
    return value


def commands(plan):
    digest = sha(plan)
    result = {}
    for target in TARGETS:
        command = {'target': target, 'operationId': plan['operationId'], 'batchDigest': digest,
                   'release': plan['release'], **plan['targets'][target]}
        if target == 'germany':
            command.update(site=plan['site'], demoContract=plan['demoContract'])
        result[target] = copy.deepcopy(command)
    return result


def require_approval(path, plan, now):
    value = demo_rollout.parse_json(demo_rollout.read_input(path))
    require(isinstance(value, dict) and set(value) == {
        'contract', 'scope', 'batchDigest', 'approvedAt', 'expiresAt'}
        and type(value['contract']) is int and value['contract'] == 1
        and value['scope'] == 'production-sa-de' and value['batchDigest'] == sha(plan)
        and fresh(value['approvedAt'], now, MAX_EVIDENCE_AGE)
        and type(value['expiresAt']) is int and now < value['expiresAt']
        <= value['approvedAt'] + MAX_EVIDENCE_AGE, 'production_approval_invalid')
    return sha(value)


def require_evidence(raw, keys, environment, candidate, now, run):
    require(isinstance(raw, bytes) and 0 < len(raw) <= proof.MAX_PROOF_BYTES, 'proof_invalid')
    demo_rollout.parse_json(raw)
    payload = proof.require(raw, tag=candidate['tag'], commit=candidate['commit'],
                            digest=candidate['releaseDocumentDigest'], public_key_files=keys, run=run)
    require(payload['environment'] == environment, 'proof_environment_invalid')
    try:
        at = datetime.fromisoformat(payload['at'])
        require(at.tzinfo is not None, 'proof_time_invalid')
        timestamp = int(at.timestamp())
    except (ValueError, OverflowError, TypeError):
        raise BatchError('proof_time_invalid') from None
    require(fresh(timestamp, now, MAX_EVIDENCE_AGE), 'proof_expired')
    return timestamp + MAX_EVIDENCE_AGE


def independent_keys(staging, company, run):
    sets = []
    with tempfile.TemporaryDirectory(prefix='liwan-batch-public-') as directory:
        for keys in (staging, company):
            public = set()
            for key in proof.public_key_paths(keys):
                der = proof.public_key_der(key, Path(directory, 'public.der'), run=run)
                require(der is not None, 'proof_key_invalid')
                public.add(der)
            require(bool(public), 'proof_key_invalid')
            sets.append(public)
    require(not sets[0] & sets[1], 'proof_roles_not_independent')


def require_document(raw, plan):
    require(isinstance(raw, bytes) and 0 < len(raw) <= demo_rollout.MAX_BYTES
            and proof.document_digest(raw) == plan['release']['releaseDocumentDigest'], 'release_document_invalid')
    try:
        document = parse_release_document(raw.decode('utf-8'), plan['release']['commit'], ('linux/amd64',), strict=True)
    except (ValueError, TypeError, KeyError):
        raise BatchError('release_document_invalid') from None
    # The document binds all roles and platforms. Private vendor entries are never
    # forwarded; each destination gets exactly the public customer image set.
    images = {name: image.split('@')[0] + '@' + document['platforms'][name]['linux/amd64']
              for name, image in document['images'].items() if name in PUBLIC_RUNTIME_IMAGES}
    require(all(target['images'] == images for target in plan['targets'].values()), 'batch_images_mismatch')


class Coordinator:
    """A nonblocking private flock spans observation, durable intent and bounded calls.

    Each endpoint implements ``status(public_identity)`` and ``execute(command)``.
    Saudi additionally implements ``local_gate(public_identity) -> True``; this is
    mandatory on prepare and activate and supplements the existing production gate.
    Methods may still be running after the deadline: no second dispatch is issued.
    A production executor must deduplicate by (operationId, phase), reject another
    identity for that id, retain durable status, fence only admissions and keep old
    sessions. Its durable admissions hold must dominate delayed activation workers and
    survive restart; observing an open admission is never recovery authorization.
    This module supplies no production executor or authority to install one.
    """
    def __init__(self, directory, destinations, *, clock=time.time, timeout=10):
        require(isinstance(destinations, dict) and set(destinations) == set(TARGETS), 'destinations_invalid')
        require(isinstance(timeout, (int, float)) and not isinstance(timeout, bool)
                and math.isfinite(timeout) and 0 < timeout <= 120, 'timeout_invalid')
        self.files = demo_rollout.Store(directory)
        self.destinations, self.clock, self.timeout = destinations, clock, timeout

    def _now(self):
        now = self.clock()
        require(isinstance(now, (int, float)) and not isinstance(now, bool) and math.isfinite(now)
                and now >= 0, 'clock_invalid')
        return int(now)

    def _parallel(self, callbacks):
        """One total deadline, daemon threads, no waiting for a timed-out executor."""
        outcomes = queue.Queue()

        def invoke(name, function):
            try:
                outcomes.put((name, True, copy.deepcopy(function())))
            except Exception:
                # Untrusted diagnostics may include credentials; retain no text.
                outcomes.put((name, False, None))

        deadline = time.monotonic() + self.timeout
        for name, function in callbacks.items():
            threading.Thread(target=invoke, args=(name, function), daemon=True,
                             name='liwan-batch-' + name).start()
        results = {}
        while len(results) < len(callbacks):
            try:
                name, ok, result = outcomes.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                break
            results[name] = (ok, result)
        return {name: results.get(name, (False, None)) for name in callbacks}

    def _load(self, directory):
        state = self.files._read(directory, 'state.json')
        require(isinstance(state, dict) and set(state) == {
            'contract', 'plan', 'batchDigest', 'approvalDigest', 'evidenceExpiresAt', 'phase', 'targets'},
            'batch_state_invalid')
        validate_plan(state['plan'])
        require(type(state['contract']) is int and state['contract'] == 1 and state['batchDigest'] == sha(state['plan'])
                and hex_value(state['approvalDigest'], 64) and type(state['evidenceExpiresAt']) is int
                and state['phase'] in ('created', 'preparing', 'ready', 'activating', 'complete', 'blocked', 'awaiting_reopen')
                and isinstance(state['targets'], dict) and set(state['targets']) == set(TARGETS), 'batch_state_invalid')
        identities = commands(state['plan'])
        for name, target in state['targets'].items():
            require(isinstance(target, dict) and set(target) == {
                'prepare', 'activate', 'close', 'baselineKnown', 'baseline', 'observation'}
                and all(target[key] in ('pending', 'dispatched') for key in ('prepare', 'activate'))
                and target['close'] in ('pending', 'dispatched', 'confirmed')
                and type(target['baselineKnown']) is bool, 'batch_state_invalid')
            require(target['activate'] == 'pending' or target['prepare'] == 'dispatched', 'batch_state_invalid')
            require(target['close'] == 'pending' or (name == 'germany' and target['activate'] == 'dispatched'),
                    'batch_state_invalid')
            require(target['baselineKnown'] or (target['baseline'] is None and target['observation'] is None),
                    'batch_state_invalid')
            self._served_identity(target['baseline'], identities[name])
            observation = target['observation']
            if observation is not None:
                require(isinstance(observation, dict) and type(observation.get('observedAt')) is int,
                        'batch_state_invalid')
                self._validate_status(observation, identities[name], copy.deepcopy(target), observation['observedAt'])
        require(len({target['prepare'] for target in state['targets'].values()}) == 1
                and len({target['activate'] for target in state['targets'].values()}) == 1, 'batch_state_invalid')
        require(self.files._read(directory, 'initialized.json') == {'contract': 1, 'batchDigest': state['batchDigest']},
                'batch_state_invalid')
        os.fsync(directory)
        return state

    def _save(self, directory, state):
        self.files._write(directory, state)

    def create(self, plan, *, release_document, staging_proof, company_proof, staging_keys, company_keys,
               company_environment, acceptance_receipt, approval, run=RUN):
        plan = validate_plan(copy.deepcopy(plan))
        now = self._now()
        require(isinstance(company_environment, str) and source.ENVIRONMENT_NAME.fullmatch(company_environment)
                and company_environment != 'staging', 'company_environment_invalid')
        require_document(release_document, plan)
        independent_keys(staging_keys, company_keys, run)
        expires = [require_evidence(raw, keys, env, plan['release'], now, run)
                   for raw, keys, env in ((staging_proof, staging_keys, 'staging'),
                                         (company_proof, company_keys, company_environment))]
        demo_rollout.require_acceptance(acceptance_receipt, plan['release'])
        accepted_at = int(os.stat(acceptance_receipt, follow_symlinks=False).st_mtime)
        require(fresh(accepted_at, now, MAX_EVIDENCE_AGE), 'staging_acceptance_expired')
        expires.append(accepted_at + MAX_EVIDENCE_AGE)
        approval_digest = require_approval(approval, plan, now)
        with self.files.locked() as directory:
            try:
                existing = self._load(directory)
            except RolloutError as error:
                if error.reason != 'state_missing':
                    raise
            else:
                require(existing['plan'] == plan and existing['approvalDigest'] == approval_digest,
                        'batch_already_bound')
                return self._result(existing)
            # A marker is durable before the first state write. Losing state after
            # any intent can never silently reinitialize and repeat that intent.
            marker = os.open('initialized.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                             | os.O_CLOEXEC, 0o600, dir_fd=directory)
            with os.fdopen(marker, 'wb') as stream:
                stream.write(demo_rollout.canonical({'contract': 1, 'batchDigest': sha(plan)}))
                stream.flush()
                os.fsync(stream.fileno())
            os.fsync(directory)
            state = {'contract': 1, 'plan': plan, 'batchDigest': sha(plan), 'approvalDigest': approval_digest,
                     'evidenceExpiresAt': min(expires), 'phase': 'created', 'targets': {
                         name: {'prepare': 'pending', 'activate': 'pending', 'close': 'pending',
                                'baselineKnown': False, 'baseline': None, 'observation': None} for name in TARGETS}}
            self._save(directory, state)
            return self._result(state)

    def commands(self):
        """Public target-specific identities only; safe to pass to trusted endpoints."""
        with self.files.locked() as directory:
            return commands(self._load(directory)['plan'])

    def _served_identity(self, value, command):
        if value is None:
            return
        require(isinstance(value, dict) and set(value) == set(command)
                and value['target'] == command['target'] and hex_value(value['operationId'], 32)
                and hex_value(value['batchDigest'], 64), 'served_identity_invalid')
        plan = {'contract': 1, 'operationId': value['operationId'], 'release': value['release'],
                'targets': {name: {'images': value['images'], 'platform': value['platform']} for name in TARGETS},
                'site': value.get('site', {'commit': '0' * 40, 'buildDigest': '0' * 64}),
                'demoContract': value.get('demoContract', 1)}
        validate_plan(plan)

    def _validate_status(self, value, command, target, now):
        require(isinstance(value, dict) and set(value) == set(command) | {
            'state', 'observedAt', 'served', 'admissions', 'oldSessionsPreserved', 'readiness'}, 'status_invalid')
        require(all(value[key] == expected for key, expected in command.items())
                and value['state'] in ('absent', 'preparing', 'ready', 'activating', 'active', 'failed')
                and fresh(value['observedAt'], now, MAX_RECEIPT_AGE)
                and value['admissions'] in ('open', 'closed')
                and value['oldSessionsPreserved'] is True, 'status_invalid')
        previous = target['observation']
        require(previous is None or value['observedAt'] >= previous['observedAt'], 'status_replayed')
        served = value['served']
        if not target['baselineKnown']:
            require(value['state'] == 'absent' and served != command, 'unrecorded_public_candidate')
            self._served_identity(served, command)
            target['baselineKnown'], target['baseline'] = True, served
        require(served == target['baseline'] or served == command, 'served_identity_conflict')
        if value['state'] == 'active':
            require(target['activate'] == 'dispatched' and served == command, 'served_identity_conflict')
        else:
            require(served == target['baseline'], 'candidate_public_before_activation')
        if value['state'] == 'ready':
            receipt = value['readiness']
            fields = {'inventory', 'template', 'tls', 'disk'} | ({'site'} if command['target'] == 'germany' else set())
            require(isinstance(receipt, dict) and set(receipt) == {
                'checks', 'publicCandidate', 'liveDataChanged', 'lastSafePoint'}
                and isinstance(receipt['checks'], dict) and set(receipt['checks']) == fields
                and all(type(v) is bool for v in receipt['checks'].values())
                and receipt['publicCandidate'] is False and receipt['liveDataChanged'] is False
                and receipt['lastSafePoint'] in ('before_live_migration', 'no_live_migration'), 'readiness_invalid')
        else:
            require(value['readiness'] is None, 'readiness_invalid')
        return copy.deepcopy(value)

    def _observe(self, state, *, strict):
        identities = commands(state['plan'])
        outcomes = self._parallel({name: lambda name=name: self.destinations[name].status(
            copy.deepcopy(identities[name])) for name in TARGETS})
        valid = True
        for name, (ok, result) in outcomes.items():
            try:
                require(ok, 'status_unavailable')
                result = self._validate_status(result, identities[name], state['targets'][name], self._now())
            except BatchError:
                state['targets'][name]['observation'] = None
                valid = False
                if strict:
                    raise
            else:
                state['targets'][name]['observation'] = result
                if name == 'germany' and state['targets'][name]['close'] == 'dispatched'\
                        and result['admissions'] == 'closed':
                    state['targets'][name]['close'] = 'confirmed'
        return valid

    def _ready(self, state):
        return self._now() < state['evidenceExpiresAt'] and all(target['prepare'] == 'dispatched' and target['observation'] is not None
                   and target['observation']['state'] == 'ready'
                   and all(target['observation']['readiness']['checks'].values()) for target in state['targets'].values())

    def _local_gate(self, state):
        identity = commands(state['plan'])['saudi']
        result = self._parallel({'saudi': lambda: self.destinations['saudi'].local_gate(identity)})['saudi']
        require(result[0] is True and result[1] is True, 'saudi_local_gate_failed')

    def _dispatch(self, state, phase, names=TARGETS):
        identities = commands(state['plan'])
        policy = {'prepare': 'no_live_data_change_or_publication', 'activate': 'approved_activation',
                  'close_admissions': 'preserve_existing_sessions'}[phase]
        return self._parallel({name: lambda name=name: self.destinations[name].execute(
            {**copy.deepcopy(identities[name]), 'phase': phase, 'policy': policy}) for name in names})

    def _settle(self, directory, state):
        both_active = all(target['observation'] is not None and target['observation']['state'] == 'active'
                          for target in state['targets'].values())
        german = state['targets']['germany']
        observation = german['observation']
        if both_active and german['close'] == 'pending'\
                and all(target['observation']['admissions'] == 'open'
                               for target in state['targets'].values()):
            state['phase'] = 'complete'
        elif both_active and german['close'] == 'confirmed' and observation['admissions'] == 'closed':
            state['phase'] = 'awaiting_reopen'
        else:
            state['phase'] = 'blocked'
            if german['close'] == 'pending':
                german['close'] = 'dispatched'
                self._save(directory, state)
                self._dispatch(state, 'close_admissions', ('germany',))
                self._observe(state, strict=False)
        self._save(directory, state)
        return self._result(state)

    def prepare(self):
        with self.files.locked() as directory:
            state = self._load(directory)
            if any(target['activate'] == 'dispatched' for target in state['targets'].values()):
                self._observe(state, strict=False)
                return self._settle(directory, state)
            require(self._now() < state['evidenceExpiresAt'], 'evidence_expired')
            self._observe(state, strict=True)
            if all(target['prepare'] == 'pending' for target in state['targets'].values()):
                self._local_gate(state)
                for target in state['targets'].values():
                    target['prepare'] = 'dispatched'
                state['phase'] = 'preparing'
                self._save(directory, state)
                self._dispatch(state, 'prepare')
                self._observe(state, strict=False)
            state['phase'] = 'ready' if self._ready(state) else 'preparing'
            self._save(directory, state)
            return self._result(state)

    def activate(self, *, approval):
        with self.files.locked() as directory:
            state = self._load(directory)
            require(require_approval(approval, state['plan'], self._now()) == state['approvalDigest'],
                    'production_approval_changed')
            if any(target['activate'] == 'dispatched' for target in state['targets'].values()):
                self._observe(state, strict=False)
                return self._settle(directory, state)
            require(self._now() < state['evidenceExpiresAt'], 'evidence_expired')
            self._observe(state, strict=True)
            require(self._ready(state), 'both_destinations_not_ready')
            self._local_gate(state)
            # Refresh both readiness receipts after the local gate, immediately
            # before durable dispatch; a slow local gate cannot age them silently.
            self._observe(state, strict=True)
            require(self._ready(state), 'both_destinations_not_ready')
            require(self._now() < state['evidenceExpiresAt'], 'evidence_expired')
            require(require_approval(approval, state['plan'], self._now()) == state['approvalDigest'],
                    'production_approval_changed')
            for target in state['targets'].values():
                target['activate'] = 'dispatched'
            state['phase'] = 'activating'
            self._save(directory, state)
            self._dispatch(state, 'activate')
            self._observe(state, strict=False)
            return self._settle(directory, state)

    def reconcile(self):
        with self.files.locked() as directory:
            state = self._load(directory)
            self._observe(state, strict=False)
            if any(target['activate'] == 'dispatched' for target in state['targets'].values()):
                return self._settle(directory, state)
            state['phase'] = 'ready' if self._ready(state) else ('created' if all(
                target['prepare'] == 'pending' for target in state['targets'].values()) else 'preparing')
            self._save(directory, state)
            return self._result(state)

    def _result(self, state):
        german = state['targets']['germany']
        observation = german['observation']
        if german['close'] == 'pending':
            closure = 'not_required'
        elif observation is None or not fresh(observation['observedAt'], self._now(), MAX_RECEIPT_AGE):
            closure = 'unknown'
        elif german['close'] == 'confirmed':
            # Confirmation is historical intent receipt. Only a fresh closed
            # observation establishes the current hold; open means the fence
            # was lost, never that another action authorized recovery.
            closure = 'confirmed' if observation['admissions'] == 'closed' else 'lost'
        else:
            closure = 'unknown'
        return copy.deepcopy({'contract': 1, 'operationId': state['plan']['operationId'],
            'batchDigest': state['batchDigest'], 'phase': state['phase'],
            'admissionClosure': closure, 'targets': state['targets']})
