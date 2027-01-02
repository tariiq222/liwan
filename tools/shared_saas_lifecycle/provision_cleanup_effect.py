# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Remove what one failed provision left behind, so its database name can be reserved again and the project gate is free.

JSON on stdin and stdout like the other effects. The request is the identity of the failed job (attempt, fence, digest, the job itself);
the only names used are the job's scratch database and what `odoo_effect.py` derives from it. Everything runs under the project's
`RuntimeLock`, so no provision, backup or restore starts meanwhile.

The reservation (`<stateDir>/reservations/<database>.json`) is the one proof that the database, the filestore and the side files belong to
the attempt: it must name the same attempt, request and digest, under a fence at or below the job's (an expired lease raises the job's).
The runtime gate alone never proves it, because a provision refused with `existing_target_refused` leaves its gate beside somebody else's
workspace. Without a matching reservation only the gate of this attempt, and a reservation its own crash left half written, can go, and
only when nothing else is there. A workspace with a `.complete` file is never touched, whatever state it is in: every customer database has
the same form of name as a failed one, so that file is what tells them apart. A record that cannot be examined is never taken as absent.

Order: database, filestore, credential, classification, pending write, reservation, gate. The proof goes after everything it proves, so a
run stopped at any point is finished by the next one. The gate moves to `runtime-gate-history`; the founding admission and its `.stopped`
receipt stay. The effect asks for one permit before its first change and proves everything again after it. `dryRun: true` runs every check
and reports what would go. Nothing returned holds a secret or file content.
"""
from __future__ import annotations

import json
import os
import signal
import sys

from deploy.release.tenant_postgres import POSTGRES_ADMIN_ROLE
from deploy.release.tenant_template import FILESTORE_ROOT
from tools.shared_saas_lifecycle import tenant_drop_files as files
from tools.shared_saas_lifecycle.effect_schema import SchemaError, validate
from tools.shared_saas_lifecycle.odoo_effect import (
    GATE_NAME,
    MAX_OUTPUT,
    TERMINATION_SIGNALS,
    EffectError,
    Runner,
    RuntimeGate,
    RuntimeLock,
    install_termination_handler,
    permit,
    same_json,
)
from tools.shared_saas_lifecycle.tenant_drop_effect import ComposeBackend, quote_literal, run_local

PERMIT = 'clean-up'
UNREADABLE = object()  # a record whose write was cut short: it is there, and says nothing

# Non-secret refusal codes that may cross the boundary; anything else is reported as `provision_cleanup_failed`.
ERROR_CODES = frozenset({
    'input_invalid', 'runtime_invalid', 'runtime_path_invalid', 'modules_invalid', 'host_invalid', 'founding_execution_invalid',
    'state_unreadable', 'provision_completed', 'provision_attempt_mismatch', 'provision_gate_unreadable', 'provision_unreserved',
    'runtime_requires_intervention', 'runtime_writer_present', 'writer_observation_invalid',
    'runtime_command_failed', 'runtime_timeout', 'runtime_completion_conflict',
    'database_command_failed', 'database_drop_failed', 'database_still_present',
    'files_command_failed', 'files_still_present', 'filestore_ambiguous', 'path_invalid', 'path_symlink', 'remove_failed',
    'authority_lost',
})

# Runs inside the `odoo` container. A Compose client that was killed proves nothing about the copy it started there, so the process table
# is read. The names come on stdin: on the command line the probe would find itself.
COPY_PROBE = '''
import json
import os
import sys

request = json.load(sys.stdin)
needles = [text.encode() for text in request['needles']]
found = False
for entry in os.listdir(request['processes']):
    if not entry.isdigit():
        continue
    try:
        with open(os.path.join(request['processes'], entry, 'cmdline'), 'rb') as stream:
            command = stream.read()
    except (FileNotFoundError, ProcessLookupError):
        continue
    found = found or all(needle in command for needle in needles)
print(json.dumps(found))
'''


def copy_probe_input(database, processes='/proc'):
    """Both the filestore root and the database: an Odoo cron worker carries the bare database name in its process title."""
    return json.dumps({'processes': processes, 'needles': [FILESTORE_ROOT, database]})


def writer_sql(database):
    """Counts the clients still working on this database: an active statement that names it, or an active admin session inside it. The
    serving role's own sessions there are no provisioning, and the drop ends them."""
    name = quote_literal(database)
    return ("SELECT count(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND backend_type = 'client backend' "
            "AND COALESCE(state, '') NOT LIKE 'idle%' "
            f'AND (strpos(query, {name}) > 0 OR (datname = {name} AND usename = {quote_literal(POSTGRES_ADMIN_ROLE)}))')


def same_attempt(record, identity):
    """The record is exactly this identity, except that it may hold an earlier fence of the same attempt."""
    fence = record.get('fence')
    return type(fence) is int and 0 <= fence <= identity['fence'] and same_json({**record, 'fence': identity['fence']}, identity)


def present(path):
    """Only "not found" means absent: every other error would make a record that is there look like one that is not."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        raise EffectError('state_unreadable') from None
    return True


def record_present(directory, name):
    if not present(directory):
        return False
    run_local(files.require_directory, directory)
    return present(directory / name)


class ProvisionCleanup:
    """One failed attempt. `backend` and `permit_fn` are seams for tests."""

    def __init__(self, request, backend=None, permit_fn=permit):
        try:
            validate('provision_cleanup_effect', {key: value for key, value in request.items() if key != 'config'})
        except SchemaError:
            raise EffectError('input_invalid') from None
        self.dry_run = request.get('dryRun', False)
        # The runner reads the job as an observation does; it never applies anything here.
        self.runner = Runner({**{key: value for key, value in request.items() if key != 'dryRun'}, 'action': 'observe'})
        self.request, self.database = request, self.runner.database
        self.backend, self.permit = backend or ComposeBackend(request['config']), permit_fn

    def run(self):
        lock = RuntimeLock(self.runner.root)
        lock.acquire()
        try:
            left = self._inspect()
            if not self.dry_run and any(step['state'] != 'absent' for step in left.values()):
                self.permit(PERMIT)
                self._inspect()  # the permit can take a while: the state is proven again right before the first change
                left = self._sweep(dry_run=False)
            return {'dryRun': self.dry_run, **left}
        finally:
            lock.release()

    # ---- what authorises it ----------------------------------------------------------------------------

    def _inspect(self):
        """Every refusal, in one place; returns what is left of the attempt and would go."""
        if present(self.runner.reservation.with_suffix('.complete')):
            raise EffectError('provision_completed')
        gate = self._own_gate()
        self._refuse_live_writer()
        left = self._sweep(dry_run=True)
        self._refuse_unproven(left, gate)
        return left

    def _own_gate(self):
        """The recorded owner of the project gate, or None when there is no gate; another attempt's gate is refused."""
        gate = self.runner.root / GATE_NAME
        if not present(gate):
            return None
        owner = self._record(gate, 'owner.json')
        if owner is None or owner is UNREADABLE:
            raise EffectError('provision_gate_unreadable')
        self._require_same_attempt(owner, self.runner.gate_identity())
        return owner

    def _refuse_live_writer(self):
        self.runner.assert_no_effect_containers()
        writers = self.backend.psql('db', 'postgres', writer_sql(self.database)).strip()
        copying = json.loads(self.runner.command(
            self.runner.base + ['exec', '-T', 'odoo', '/opt/venv/bin/python', '-c', COPY_PROBE], stdin=copy_probe_input(self.database)))
        if not writers.isdigit() or type(copying) is not bool:
            raise EffectError('writer_observation_invalid')
        if int(writers) or copying:
            raise EffectError('runtime_writer_present')

    def _refuse_unproven(self, left, gate):
        reservation = self._record(self.runner.reservation.parent, self.runner.reservation.name)
        if reservation is None or reservation is UNREADABLE:
            unproven = any(step['state'] != 'absent' for word, step in left.items() if word not in ('reservation', 'gate'))
            if unproven or (reservation is UNREADABLE and gate is None):
                raise EffectError('provision_unreserved')
            return
        self._require_same_attempt(reservation, {
            'requestId': self.request['job']['requestId'], 'digest': self.request['payloadDigest'],
            'attemptId': self.request['attemptId'], 'fence': self.request['fence'], 'state': 'reserved'})
        pending = self._record(*self._pending)
        if pending is not None and pending is not UNREADABLE:
            self._require_same_attempt(pending, self.runner.gate_identity())

    @staticmethod
    def _require_same_attempt(record, identity):
        if not same_attempt(record, identity):
            raise EffectError('provision_attempt_mismatch')

    @staticmethod
    def _record(directory, name):
        """The JSON record, None when there is none, or UNREADABLE when its write was cut short."""
        def read():
            try:
                return files.read_record(directory, name)
            except files.RecordUnreadable:
                return UNREADABLE
        if not record_present(directory, name):
            return None
        record = run_local(read)
        if record is None:
            raise EffectError('state_unreadable')
        return record

    # ---- what goes -------------------------------------------------------------------------------------

    @property
    def _pending(self):
        return self.runner.root / 'founding-executions', self.database + '.pending'

    def _sweep(self, dry_run):
        """The steps in their order. The reservation proves the ones before it, so it goes after them."""
        runner = self.runner
        database = self.backend.drop_database('db', self.database, dry_run)
        return {
            'database': database,
            'filestore': self._remove_filestore(dry_run, root_required=database['state'] != 'absent'),
            'credential': self._remove_file(runner.credential.parent, runner.credential.name, dry_run),
            'classification': self._remove_file(runner.classification.parent, runner.classification.name, dry_run),
            'pending': self._remove_file(*self._pending, dry_run),
            'reservation': self._remove_file(runner.reservation.parent, runner.reservation.name, dry_run),
            'gate': self._release_gate(dry_run),
        }

    def _remove_filestore(self, dry_run, root_required):
        """A provision can fail before this host ever had a `filestore/`. Beside the database a missing one is refused: the clone makes the
        files right after the database, so the volume would not be the one they are on. One that exists is checked the same either way."""
        def remove(dry):
            return self.backend.filestore('odoo', files.filestore_payload(
                self.backend.data_dir('odoo'), self.database, self.request['job']['requestId'], dry, root_required))
        done = remove(dry_run)
        if not dry_run and remove(True)['state'] != 'absent':
            raise EffectError('files_still_present')
        return done

    @staticmethod
    def _remove_file(directory, name, dry_run):
        if not record_present(directory, name):
            return {'state': 'absent'}
        step = run_local(files.remove_file, directory, name, dry_run)
        if step['state'] == 'absent':
            raise EffectError('state_unreadable')
        if not dry_run and present(directory / name):
            raise EffectError('files_still_present')
        return step

    def _release_gate(self, dry_run):
        owner = self._own_gate()
        if owner is None:
            return {'state': 'absent'}
        if dry_run:
            return {'state': 'would_release'}
        RuntimeGate(self.runner.root, owner).complete(release_lock=False)
        return {'state': 'released'}


def classify_error(error):
    code = str(error) if isinstance(error, EffectError) else ''
    return code if code in ERROR_CODES else 'provision_cleanup_failed'


def main(stdin=None, stdout=None):
    out = stdout or sys.stdout
    previous = {signum: signal.getsignal(signum) for signum in TERMINATION_SIGNALS}
    try:
        raw = (stdin or sys.stdin).readline(MAX_OUTPUT + 1)
        if len(raw) > MAX_OUTPUT:
            raise EffectError('input_invalid')
        cleanup = ProvisionCleanup(json.loads(raw))
        install_termination_handler(cleanup.runner)
        answer, status = {'result': cleanup.run()}, 0
    except Exception as error:
        # Never disclose input, command output, paths or exception text: only an allowlisted code.
        answer, status = {'error_code': classify_error(error)}, 1
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    print(json.dumps(answer, separators=(',', ':')), file=out, flush=True)
    return status


if __name__ == '__main__':
    sys.exit(main())
