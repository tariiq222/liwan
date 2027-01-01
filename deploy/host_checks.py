# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The host's measuring alert checks, and the watcher that probes the other host from outside.

``python3 -B -m deploy.host_checks`` (``liwan-host-checks.timer``) runs the checks of ``deploy/alerts.py`` that measure for
themselves: the certificate, the disk space, the inodes and the PostgreSQL connections once, the databases the runtime role can be served
that the registry does not bind (``database_unbound``) once, and the stuck queues, the stuck crons, the unresolved Paymob
checkouts and the daily SMS budgets for every tenant the published registry still binds.

``python3 -B -m deploy.host_checks watch`` (``liwan-host-watch.timer``) runs on the OTHER host (owner decision D1: the two
Oracle VMs watch each other) with bucket and HTTPS probes only: the watched host's public health addresses must answer over
HTTPS with a valid certificate, and its newest tenant and control plane backups in the bucket must be fresh. It opens no
database. An optional trusted local copy of the watched host's published registry checks source coverage.
The watch list and alert channels come from its own environment file. A Jeddah-wide outage takes both hosts down and nobody watches then.

Each check goes through ``alerts.dispatch``, so a threshold crossed, a check that cannot measure and a delivery that fails are
exactly what the single command already does; this module decides which commands run and how their outcomes add up.

Rules, each with a test that fails when it is removed:

* One failing check never stops the others. Every command runs, whatever happened to the one before, including an exception.
* The run ends non-zero when any check did not end well: an alert no channel delivered, a check that could not measure, a
  tenant list or binding that could not be read, a state file that cannot be written. A clean run exits 0 and only then calls
  the optional heartbeat address.
* No alert channel configured is a refusal at the start (exit 2 and a line on stderr), never a run that tells nobody.
* A run has a memory (the unit's ``StateDirectory``): what was announced for a check and target is announced again only when
  its measured value changed or after ``RENOTIFY_AFTER``, and a cleared condition forgets it, so a standing problem does not
  repeat every five minutes. A damaged state file is announced once, the checks run on an empty memory, the run exits 1 and
  the file is rewritten only after that announcement was delivered. A state file that cannot be written is announced alone:
  every other alert is withheld for that run (the checks still run and count), because nothing could remember them.
* ``database_unbound`` names a database only once it was first seen longer ago than its worst case: a tenant database
  ``PROVISIONING_WORST_CASE_SECONDS`` (it is cloned and granted before the registry is published), a template build
  ``tenant_template.BUILD_WORST_CASE_SECONDS`` (the release builds it while customers are served), a demo template build
  ``demo_template.DEMO_BUILD_WORST_CASE_SECONDS``. The memory holds when each database was first seen, because PostgreSQL keeps
  no creation time and the host-checks role cannot read file times, and it clears when they are gone. A registry or a query
  that cannot be read is a failed check, never a clean one.
* The live 24-hour demos (the optional ``LIWAN_DEMO_REGISTRY_PATH``) count as bound databases and as nothing else: a demo is no
  tenant, so no queue, cron, checkout or backup check ever runs for one. A demo registry that cannot be trusted is its own
  failed check (``demo_registry``) and binds nothing; every check of the paying tenants still runs.
* After the first database timeout of a run the remaining database checks are not run: a dead database costs one wait.

Environment (names only; see ``host-checks.env.example`` and ``host-watch.env.example``). Exit codes: 0 every check ended
well, 1 at least one did not (or the heartbeat call failed), 2 refused (configuration).
"""
from __future__ import annotations

import http.client
import json
import os
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from deploy import alerts
from deploy.backup import cli, reports, schedule
from deploy.backup.errors import BackupError
from deploy.backup.manifest import CONTROL_PLANE_SOURCE, require_tenant
from deploy.release import demo_state, demo_template, tenant_postgres, tenant_template

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    Dispatch = Callable[[list[str], Callable[[tuple[str, str], alerts.AlertMessage], bool]], alerts.Outcome]

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2
HEARTBEAT_TIMEOUT_SECONDS = 30
PROBE_TIMEOUT_SECONDS = 30
WATCH_ARGUMENT = 'watch'
# The longest a tenant database holds CONNECT before the registry publishes it (the clone grants it, the control plane publishes
# after the provisioning steps): the clone, the two Odoo shells, the HTTP password check and the AI setup, all from tenant_template.
PROVISIONING_WORST_CASE_SECONDS = (tenant_template.CLONE_TIMEOUT_SECONDS + 2 * tenant_template.SHELL_TIMEOUT_SECONDS
                                   + tenant_template.PASSWORD_CHECK_TIMEOUT_SECONDS + tenant_template.AI_SETUP_TIMEOUT_SECONDS)

# The same alert is repeated after this long even when nothing changed, so a problem nobody answered is not forgotten.
RENOTIFY_AFTER = timedelta(hours=24)
STATE_VERSION = 1
# Events told once per text, never again after the interval: the text names its day, so a repeat is a second alert about it.
ONCE_EVENTS = frozenset({alerts.AlertEvent.SMS_BUDGET_HIGH.value.name})
# Events whose text is a count or a closed reason: a change of it is news. The others (certificate days, disk, inode and connection
# percentages, a backup's age) drift every run, so only the interval repeats them.
VALUE_TRACKED_EVENTS = frozenset({
    alerts.AlertEvent.QUEUE_STUCK.value.name, alerts.AlertEvent.CRON_STUCK.value.name,
    alerts.AlertEvent.CHECKOUT_UNRESOLVED.value.name, alerts.AlertEvent.CHECK_FAILED.value.name,
    alerts.AlertEvent.BACKUP_FAILED.value.name, alerts.AlertEvent.DATABASE_UNBOUND.value.name,
}) | ONCE_EVENTS
DATABASE_COMMANDS = alerts.TENANT_CHECK_COMMANDS | {alerts.AlertEvent.DB_CONNECTIONS_HIGH.value.name}

# The rules of the release's runtime role assertion that name a database the runtime role can be served.
UNBOUND_RULES = ('database_owner_rejected', 'unbound_database_granted')

ENV_HOST = 'LIWAN_HOST_CHECKS_HOST'
ENV_TLS_HOST = 'LIWAN_HOST_CHECKS_TLS_HOST'
ENV_TLS_PORT = 'LIWAN_HOST_CHECKS_TLS_PORT'
ENV_INODES_PATH = 'LIWAN_HOST_CHECKS_INODES_PATH'
ENV_PSQL = 'LIWAN_HOST_CHECKS_PSQL'
ENV_HEARTBEAT_URL = 'LIWAN_HOST_CHECKS_HEARTBEAT_URL'
ENV_STATE_FILE = 'LIWAN_HOST_CHECKS_STATE_FILE'
ENV_DEMO_REGISTRY = 'LIWAN_DEMO_REGISTRY_PATH'
ENV_WATCH_NAME = 'LIWAN_HOST_WATCH_NAME'
ENV_WATCH_URLS = 'LIWAN_HOST_WATCH_URLS'
ENV_WATCH_SOURCES = 'LIWAN_HOST_WATCH_BACKUP_SOURCES'
ENV_WATCH_STATE_FILE = 'LIWAN_HOST_WATCH_STATE_FILE'
ENV_WATCH_EXPECTED_REGISTRY = 'LIWAN_HOST_WATCH_EXPECTED_REGISTRY_PATH'
ENV_WATCH_REPORT_DIR = 'LIWAN_HOST_WATCH_REPORT_DIR'

REASON_TENANT_LIST = 'the list of tenants could not be read'
REASON_TENANT_BINDING = 'the database of the tenant could not be read from the registry'
REASON_STATE_FILE = 'the state file was damaged or unreadable, so earlier announcements are forgotten'
REASON_STATE_UNWRITABLE = 'the state file cannot be written, so other alerts are withheld until it can'
REASON_FRESHNESS = 'the freshness check could not run'
REASON_BOUND_DATABASES = 'the databases the registry binds could not be read'
REASON_UNBOUND_DATABASES = 'the databases granted to the runtime role could not be read'
REASON_DEMO_REGISTRY = 'the registry of the 24-hour demos could not be trusted, so no demo counts as bound'
TARGET_REGISTRY = 'tenant-registry'
TARGET_DEMO_REGISTRY = 'demo-registry'
CODE_TENANT_LIST = 'tenant_list'
CODE_TENANT_BINDING = 'tenant_binding'
CODE_HTTPS_PROBE = 'https_probe'
CODE_BACKUP_AGE = 'backup_age'
CODE_BACKUP_COVERAGE = 'backup_coverage'
CODE_BACKUP_EVIDENCE = 'backup_watch_evidence'
CODE_BOUND_DATABASES = 'bound_databases'
CODE_UNBOUND_DATABASES = 'unbound_databases'
CODE_DEMO_REGISTRY = 'demo_registry'
CODE_STATE_FILE = 'state_file'
CHECK_FAILED_PREFIX = f'{alerts.AlertEvent.CHECK_FAILED.value.name}.'
STATE_CHECK = f'{CHECK_FAILED_PREFIX}{CODE_STATE_FILE}'

Check = tuple[str, str]
# Whatever a check or a registry read can throw (a library error, argparse's SystemExit): the run counts it, names its type and
# goes on, because one check that breaks must not hide the others.
UNEXPECTED_FAILURE = (Exception, SystemExit)


class ConfigError(Exception):
    """The environment does not say what to measure."""


class StateError(Exception):
    """The memory between runs cannot be read or written; the text never carries the file's content."""


class HeartbeatError(Exception):
    """The heartbeat address did not answer; the text never carries the address."""


class RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """A 3xx is an answer of its own, never a page to follow: a redirect to a login page or to http is not a healthy address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)


OPENER = urllib.request.build_opener(RefuseRedirects)


class ProbeError(Exception):
    """An address did not answer well; the text is closed and never carries the address."""


def https_address(value: str, name: str) -> str:
    """An https address with no whitespace or control character, so no library error can quote part of it."""
    if any(character.isspace() or not character.isprintable() for character in value):
        raise ConfigError(f'{name} holds a space or a control character')
    parts = urllib.parse.urlsplit(value)
    if parts.scheme != 'https' or not parts.hostname:
        raise ConfigError(f'{name} is not an https address')
    return value


def address_label(url: str) -> str:
    """The address as an alert names it: host and path only, never a query or credentials."""
    parts = urllib.parse.urlsplit(url)
    port = f':{parts.port}' if parts.port else ''
    return f'{parts.hostname}{port}{parts.path}'


def optional(env: Mapping[str, str], name: str) -> str | None:
    return env.get(name, '').strip() or None


def state_path(env: Mapping[str, str], variable: str, filename: str) -> Path:
    explicit = optional(env, variable)
    if explicit:
        return Path(explicit)
    directory = optional(env, 'STATE_DIRECTORY')
    if directory:
        return Path(directory.split(':')[0]) / filename
    raise ConfigError(f'{variable} is not set (and there is no systemd STATE_DIRECTORY)')


class Announcements:
    """What earlier runs announced per (check, target), and when each database the runtime role is served
    without a registry binding was first seen; a missing file is an empty memory, a damaged one an empty memory that is rewritten only after its own
    announcement (``state_file``) was delivered."""

    def __init__(self, path: Path, now: datetime, entries: dict[str, dict[str, str]] | None = None,
                 sightings: dict[str, datetime] | None = None) -> None:
        self.path = path
        self.now = now
        self.entries = entries if entries is not None else {}
        self.sightings = sightings if sightings is not None else {}
        self.dirty = False
        self.damaged = False

    @classmethod
    def load_or_reset(cls, path: Path, now: datetime) -> Announcements:
        """The memory, or an empty one marked damaged (not rewritten until announced) when the file cannot be used."""
        try:
            return cls.load(path, now)
        except StateError:
            memory = cls(path, now)
            memory.damaged = True
            return memory

    @classmethod
    def load(cls, path: Path, now: datetime) -> Announcements:
        try:
            text = path.read_text(encoding='utf-8')
        except FileNotFoundError:
            return cls(path, now)
        except OSError as error:
            raise StateError(f'the state file {path} cannot be read ({type(error).__name__})') from error
        try:
            data = json.loads(text)
            entries = data['announced']
            sightings = {name: datetime.fromisoformat(seen) for name, seen in data.get('sightings', {}).items()}
            valid = (data['version'] == STATE_VERSION and isinstance(entries, dict)
                     and all(isinstance(key, str) and isinstance(entry, dict)
                             and all(isinstance(entry.get(field), str) for field in ('event', 'signature', 'at'))
                             and datetime.fromisoformat(entry['at']).utcoffset() is not None
                             for key, entry in entries.items())
                     and all(isinstance(name, str) and seen.utcoffset() is not None for name, seen in sightings.items()))
        except (ValueError, KeyError, TypeError, AttributeError):
            valid = False
        if not valid:
            raise StateError(f'the state file {path} is damaged; fix or remove it')
        return cls(path, now, entries, sightings)

    @staticmethod
    def _key(check: Check) -> str:
        return f'{check[0]}|{check[1]}'

    @staticmethod
    def _signature(message: alerts.AlertMessage) -> str:
        return message.observed if message.event.value.name in VALUE_TRACKED_EVENTS else ''

    @classmethod
    def _failure_key(cls, check: Check) -> str:
        return f'{CHECK_FAILED_PREFIX}{cls._key(check)}'

    def _slot(self, check: Check, message: alerts.AlertMessage) -> str:
        """Where an announcement is remembered: a failed run of a once-told check is kept apart, so it never replaces
        what the check told."""
        if message.event is alerts.AlertEvent.CHECK_FAILED and check[0].partition('.')[0] in ONCE_EVENTS:
            return self._failure_key(check)
        return self._key(check)

    def _forget(self, key: str) -> None:
        if self.entries.pop(key, None) is not None:
            self.dirty = True

    def stray_databases(self, names: Iterable[str]) -> list[str]:
        """The databases to announce out of the ones seen now, sorted; remembers when each was first seen and forgets the
        ones gone. A database is announced only once it is older than its worst case: a template build's
        ``tenant_template.BUILD_WORST_CASE_SECONDS`` or, for a demo template, ``demo_template.DEMO_BUILD_WORST_CASE_SECONDS``
        (a failed build drops its own database, so an older one is a stray), any other database's
        ``PROVISIONING_WORST_CASE_SECONDS`` (a tenant database is cloned and granted before the registry publishes it)."""
        seen = set(names)
        for name in [name for name in self.sightings if name not in seen]:
            del self.sightings[name]
            self.dirty = True
        announce = []
        for name in sorted(seen):
            first = self.sightings.get(name)
            if first is None or first > self.now:  # a first sighting, or one stamped by a clock that jumped back
                self.sightings[name] = self.now
                self.dirty = True
            elif self.now - first > timedelta(seconds=worst_case_seconds(name)):
                announce.append(name)
        return announce

    def gate(self, check: Check, message: alerts.AlertMessage) -> bool:
        """True to send: nothing was announced for it, its value changed, or the interval ran out (never for a once event)."""
        entry = self.entries.get(self._slot(check, message))
        if entry is None:
            return True
        same = entry['event'] == message.event.value.name and entry['signature'] == self._signature(message)
        announced_at = datetime.fromisoformat(entry['at'])
        # An entry stamped in the future (a clock that jumped and was corrected) would mute the alert for good.
        due = self.now - announced_at >= RENOTIFY_AFTER and entry['event'] not in ONCE_EVENTS
        return not same or announced_at > self.now or due

    def settle(self, outcome: alerts.Outcome) -> None:
        """Remember an announcement the owner got, forget a condition that cleared, keep what is still waiting."""
        if outcome.check is None:
            return
        if outcome.message is None:
            self.clear(outcome.check)
            return
        if outcome.message.event is not alerts.AlertEvent.CHECK_FAILED:
            self._forget(self._failure_key(outcome.check))  # it measured again, so its next failure is news
        if not outcome.suppressed and (outcome.code == alerts.EXIT_OK or outcome.delivered):
            if outcome.check[0] == STATE_CHECK:
                self.damaged = False
            self.entries[self._slot(outcome.check, outcome.message)] = {
                'event': outcome.message.event.value.name, 'signature': self._signature(outcome.message),
                'at': self.now.isoformat(),
            }
            self.dirty = True

    def clear(self, check: Check) -> None:
        self._forget(self._key(check))
        self._forget(self._failure_key(check))

    def retain(self, checks: Iterable[Check]) -> None:
        """Forget the checks a complete run no longer made (a retired tenant)."""
        keep = {key for check in checks for key in (self._key(check), self._failure_key(check))}
        for key in [key for key in self.entries if key not in keep]:
            self._forget(key)

    def writable(self) -> bool:
        """Whether a file can be created next to the state file, tried before the checks so a run knows if it can remember."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix='.state.')
        except OSError:
            return False
        os.close(handle)
        Path(temporary).unlink(missing_ok=True)
        return True

    def save(self) -> None:
        # A damaged file stays as it is until the announcement of the damage was delivered, so the next run tells it again.
        if not self.dirty or self.damaged:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix='.state.')
            try:
                with os.fdopen(handle, 'w', encoding='utf-8') as out:
                    json.dump({'version': STATE_VERSION, 'announced': dict(sorted(self.entries.items())),
                               'sightings': {name: seen.isoformat() for name, seen in sorted(self.sightings.items())}}, out)
                    out.flush()
                    os.fsync(out.fileno())
                os.chmod(temporary, 0o600)
                os.replace(temporary, self.path)
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
        except OSError as error:
            raise StateError(f'the state file {self.path} cannot be written ({type(error).__name__})') from error
        self.dirty = False


class Session:
    """One run: dispatches commands through the memory and adds the outcomes up."""

    def __init__(self, dispatch: Dispatch, memory: Announcements) -> None:
        self.dispatch = dispatch
        self.memory = memory
        self.failures = 0
        self.checked: set[Check] = set()
        self.complete = True
        self.database_down = False
        self.skipped = 0
        self.withholding = False

    def gate(self, check: Check, message: alerts.AlertMessage) -> bool:
        """The memory's gate, except that a run that cannot keep its memory sends only the state alert."""
        if self.withholding and check[0] != STATE_CHECK:
            return False
        return self.memory.gate(check, message)

    def skip_while_database_down(self) -> bool:
        """True (and counted as not run) once a database check of this run timed out."""
        if self.database_down:
            self.skipped += 1
            self.complete = False
        return self.database_down

    def check(self, argv: list[str]) -> None:
        """Run one command: never raises, and counts every way it can end badly."""
        database = argv[0] in DATABASE_COMMANDS
        if database and self.skip_while_database_down():
            return
        try:
            outcome = self.dispatch(argv, self.gate)
        except UNEXPECTED_FAILURE as error:
            self.failures += 1
            self.complete = False
            sys.stderr.write(f'host-checks: {argv[0]} stopped with {type(error).__name__}\n')
            return
        if outcome.code != alerts.EXIT_OK:
            self.failures += 1
        if outcome.check is not None:
            self.checked.add(outcome.check)
        if database and outcome.timed_out:
            self.database_down = True
        self.memory.settle(outcome)

    def failed(self, check_code: str, target: str, reason: str, error: BaseException | None = None) -> None:
        """A check that could not run at all: counted, written for the journal and told to the owner."""
        self.failures += 1
        self.complete = False
        named = f' ({type(error).__name__})' if error is not None else ''
        sys.stderr.write(f'host-checks: {check_code} {target}: {reason}{named}\n')
        self.check(['check_failed', '--check', check_code, '--target', target, '--reason', reason])

    def report_state(self) -> None:
        """Say once that the memory is unusable. A damaged file: the run goes on with an empty memory. A file that cannot
        be written: every other send is withheld, or each run would repeat all of them."""
        if not self.memory.writable():
            self.withholding = True
            sys.stderr.write('host-checks: the state file cannot be written, so the other alerts are withheld in this run\n')
            self.failed(CODE_STATE_FILE, self.memory.path.name, REASON_STATE_UNWRITABLE)
        elif self.memory.damaged:
            self.failed(CODE_STATE_FILE, self.memory.path.name, REASON_STATE_FILE)

    def passed(self, check_code: str, target: str) -> None:
        self.memory.clear((f'{CHECK_FAILED_PREFIX}{check_code}', target))

    def finish(self) -> int:
        if self.complete:
            self.memory.retain(self.checked)
        try:
            self.memory.save()
        except StateError as error:
            self.failures += 1
            sys.stderr.write(f'host-checks: {error}\n')
        if self.skipped:
            sys.stderr.write(f'host-checks: {self.skipped} database check(s) were not run after the database did not answer\n')
        if self.failures:
            sys.stderr.write(f'host-checks: {self.failures} check(s) did not end well\n')
            return EXIT_FAILED
        return EXIT_OK


@dataclass(frozen=True)
class HostChecksConfig:
    host: str
    tls_host: str
    tls_port: int
    inodes_path: str
    psql: str | None
    heartbeat_url: str | None

    @classmethod
    def from_environment(cls, env: Mapping[str, str]) -> HostChecksConfig:
        missing = [name for name in (ENV_HOST, ENV_TLS_HOST, ENV_INODES_PATH) if optional(env, name) is None]
        if missing:
            raise ConfigError(f'{" and ".join(missing)} {"is" if len(missing) == 1 else "are"} not set')
        heartbeat_url = optional(env, ENV_HEARTBEAT_URL)
        if heartbeat_url is not None:
            https_address(heartbeat_url, ENV_HEARTBEAT_URL)
        port = optional(env, ENV_TLS_PORT)
        if port is not None and not port.isdigit():
            raise ConfigError(f'{ENV_TLS_PORT} is not a port number')
        return cls(host=optional(env, ENV_HOST), tls_host=optional(env, ENV_TLS_HOST),
                   tls_port=int(port) if port is not None else alerts.DEFAULT_TLS_PORT,
                   inodes_path=optional(env, ENV_INODES_PATH), psql=optional(env, ENV_PSQL),
                   heartbeat_url=heartbeat_url)

    def psql_arguments(self) -> list[str]:
        return ['--psql', self.psql] if self.psql else []

    def host_commands(self) -> list[list[str]]:
        """The four checks of the host itself, each run once."""
        return [
            ['tls_expiring', '--host', self.tls_host, '--port', str(self.tls_port)],
            ['disk_high', '--host', self.host, '--path', self.inodes_path],
            ['inodes_high', '--host', self.host, '--path', self.inodes_path],
            ['db_connections_high', '--host', self.host, *self.psql_arguments()],
        ]

    def tenant_commands(self, database: str) -> list[list[str]]:
        """The checks of one tenant database."""
        return [[command, '--database', database, *options, *self.psql_arguments()]
                for command, *options in alerts.TENANT_CHECK_RUNS]


def send_heartbeat(url: str) -> None:
    """Call the heartbeat address once; any answer that is not a success raises, without the address."""
    try:
        with OPENER.open(url, timeout=HEARTBEAT_TIMEOUT_SECONDS):
            pass
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as error:
        raise HeartbeatError(f'the heartbeat call failed ({type(error).__name__})') from error


def registered_tenants() -> list[str]:
    """The tenants the registry binds; a registry file that is not there is an error here, not an empty host."""
    registry = Path(os.environ.get(cli.REGISTRY_ENVIRONMENT_VARIABLE, ''))
    if not registry.is_file():
        message = 'the tenant registry file does not exist'
        raise BackupError(message)
    return cli.registry_tenants()


def registered_databases() -> list[str]:
    """Every database a registry binds: the tenants', retired ones included (a retired tenant keeps its database until the drop
    step), and the live demos'. A demo registry that cannot be trusted binds nothing here and is reported by
    ``check_demo_registry``, so it never costs the paying tenants this check."""
    bound = cli.registry_databases(cli.registry_path())
    try:
        return bound + registered_demos()
    except demo_state.DemoRegistryError:
        return bound


def registered_demos() -> list[str]:
    """The databases of the live 24-hour demos; none on a host that names no demo registry or has not published one."""
    registry = optional(os.environ, ENV_DEMO_REGISTRY)
    return demo_state.published_databases(Path(registry)) if registry else []


def worst_case_seconds(database: str) -> int:
    """How long ``database`` may exist unbound without being a stray."""
    if demo_state.is_template_build(database):
        return demo_template.DEMO_BUILD_WORST_CASE_SECONDS
    return tenant_template.BUILD_WORST_CASE_SECONDS if is_template_build(database) else PROVISIONING_WORST_CASE_SECONDS


def is_template_build(database: str) -> bool:
    """A template database, of the tenants or of the demos, that is being built while customers are served."""
    tenant_build = bool(tenant_template.TEMPLATE_DATABASE.fullmatch(database)) and database.endswith(tenant_template.BUILD_SUFFIX)
    return tenant_build or demo_state.is_template_build(database)


def unbound_databases(psql: str, bound: list[str], probes: alerts.Probes = alerts.Probes()) -> list[str]:
    """The databases the runtime role can be served (the release refuses the same two rules) that ``bound`` lacks, sorted.

    The rules of ``tenant_postgres.RUNTIME_ROLE_RULES`` answer a comma-separated list of names, one row per name here. An
    ephemeral demo database is listed whatever its grants: a drop closes it and revokes ``CONNECT`` first, so one that stopped
    there is served to nobody and would otherwise stay on the host unseen.
    """
    offenders = ', '.join(f"({tenant_postgres.runtime_role_offenders_sql(reason, tenant_postgres.ODOO_RUNTIME_ROLE, bound)})"
                          for reason in UNBOUND_RULES)
    sql = f"SELECT unnest(string_to_array(offenders, ', ')) FROM (VALUES {offenders}) AS v(offenders)"
    answer = probes.query(psql, alerts.MAINTENANCE_DATABASE, sql)
    names = {name.strip() for name in answer.splitlines() if name.strip()}
    if not all(alerts.DATABASE_PATTERN.fullmatch(name) for name in names):
        message = 'psql answered something that is not a list of database names'
        raise alerts.CheckError(message)
    demos = probes.query(psql, alerts.MAINTENANCE_DATABASE, demo_state.DEMO_DATABASES_SQL)
    names.update(name for name in demos.splitlines() if demo_state.is_ephemeral(name))
    return sorted(names.difference(bound))


def check_demo_registry(session: Session, demos: Callable[[], list[str]]) -> None:
    try:
        demos()
    except UNEXPECTED_FAILURE as error:
        session.failed(CODE_DEMO_REGISTRY, TARGET_DEMO_REGISTRY, REASON_DEMO_REGISTRY, error)
    else:
        session.passed(CODE_DEMO_REGISTRY, TARGET_DEMO_REGISTRY)


def check_unbound_databases(session: Session, config: HostChecksConfig, *,
                            databases: Callable[[], list[str]], unbound: Callable[[str, list[str]], list[str]]) -> None:
    """Alert on databases the runtime role is granted that the registry does not bind; clear when there are none."""
    try:
        bound = databases()
    except UNEXPECTED_FAILURE as error:
        session.failed(CODE_BOUND_DATABASES, TARGET_REGISTRY, REASON_BOUND_DATABASES, error)
        return
    session.passed(CODE_BOUND_DATABASES, TARGET_REGISTRY)
    if session.skip_while_database_down():
        return
    try:
        stray = unbound(config.psql or alerts.DEFAULT_PSQL, bound)
    except UNEXPECTED_FAILURE as error:
        session.database_down = isinstance(error, alerts.CheckTimeout)
        session.failed(CODE_UNBOUND_DATABASES, config.host, REASON_UNBOUND_DATABASES, error)
        return
    session.passed(CODE_UNBOUND_DATABASES, config.host)
    stray = session.memory.stray_databases(stray)
    if stray:
        session.check([alerts.AlertEvent.DATABASE_UNBOUND.value.name, '--host', config.host, '--databases', ','.join(stray)])
    else:
        session.memory.clear((alerts.AlertEvent.DATABASE_UNBOUND.value.name, config.host))


def run(config: HostChecksConfig, dispatch: Dispatch, memory: Announcements, *,
        tenants: Callable[[], list[str]] = registered_tenants,
        binding: Callable[[str], dict[str, object]] = cli.registry_binding,
        databases: Callable[[], list[str]] = registered_databases,
        demos: Callable[[], list[str]] = registered_demos,
        unbound: Callable[[str, list[str]], list[str]] = unbound_databases,
        heartbeat: Callable[[str], None] = send_heartbeat) -> int:
    """Run every check, and call the heartbeat only when all of them ended well."""
    session = Session(dispatch, memory)
    session.report_state()
    for argv in config.host_commands():
        session.check(argv)
    try:
        registered = tenants()
    except UNEXPECTED_FAILURE as error:
        session.failed(CODE_TENANT_LIST, TARGET_REGISTRY, REASON_TENANT_LIST, error)
        registered = []
    else:
        session.passed(CODE_TENANT_LIST, TARGET_REGISTRY)
    for tenant in registered:
        try:
            database = str(binding(tenant)['database'])
        except UNEXPECTED_FAILURE as error:
            session.failed(CODE_TENANT_BINDING, tenant, REASON_TENANT_BINDING, error)
            continue
        session.passed(CODE_TENANT_BINDING, tenant)
        for argv in config.tenant_commands(database):
            session.check(argv)
    check_demo_registry(session, demos)
    check_unbound_databases(session, config, databases=databases, unbound=unbound)

    code = session.finish()
    if code != EXIT_OK or config.heartbeat_url is None:
        return code
    try:
        heartbeat(config.heartbeat_url)
    except HeartbeatError as error:
        sys.stderr.write(f'host-checks: {error}\n')
        return EXIT_FAILED
    return EXIT_OK


@dataclass(frozen=True)
class WatchConfig:
    """What the watcher probes on the other host: its public addresses and the backup sources in the bucket."""

    name: str
    urls: tuple[str, ...]
    sources: tuple[str, ...]
    expected_registry: Path | None = None
    report_dir: Path | None = None

    @classmethod
    def from_environment(cls, env: Mapping[str, str]) -> WatchConfig:
        missing = [name for name in (ENV_WATCH_NAME, ENV_WATCH_URLS, ENV_WATCH_SOURCES) if optional(env, name) is None]
        if missing:
            raise ConfigError(f'{" and ".join(missing)} {"is" if len(missing) == 1 else "are"} not set')
        urls = tuple(https_address(item.strip(), ENV_WATCH_URLS) for item in env[ENV_WATCH_URLS].split(',') if item.strip())
        try:
            sources = tuple(require_tenant(item.strip()) for item in env[ENV_WATCH_SOURCES].split(',') if item.strip())
        except BackupError as error:
            raise ConfigError(f'{ENV_WATCH_SOURCES} names a source that is not a tenant id or control-plane') from error
        if not urls or not sources:
            raise ConfigError(f'{ENV_WATCH_URLS} and {ENV_WATCH_SOURCES} must each name at least one entry')
        raw_registry = optional(env, ENV_WATCH_EXPECTED_REGISTRY)
        registry = Path(raw_registry) if raw_registry else None
        if registry is not None and not registry.is_absolute():
            raise ConfigError(f'{ENV_WATCH_EXPECTED_REGISTRY} must be an absolute path')
        raw_report = optional(env, ENV_WATCH_REPORT_DIR)
        report_dir = Path(raw_report) if raw_report else None
        if report_dir is not None and not report_dir.is_absolute():
            raise ConfigError(f'{ENV_WATCH_REPORT_DIR} must be an absolute path')
        return cls(name=optional(env, ENV_WATCH_NAME), urls=urls, sources=sources, expected_registry=registry,
                   report_dir=report_dir)


def expected_backup_sources(path: Path) -> dict[str, str | None]:
    """Resolve the binding digests from a trusted local registry copy."""
    try:
        if not path.is_file():
            raise BackupError('the expected backup registry copy is missing')
        code, raw = cli.resolve_registry(['node', str(cli.REGISTRY_RESOLVER), '--list', str(path)])
        if code != 0:
            raise BackupError('the expected backup registry could not be read')
        entries = json.loads(raw)
        if not isinstance(entries, list):
            raise BackupError('the expected backup registry is malformed')
        sources: dict[str, str | None] = {CONTROL_PLANE_SOURCE: None}
        for entry in entries:
            source = require_tenant(entry['tenantId'])
            database = entry['database']
            if (source in sources or not isinstance(database, str) or not tenant_postgres.IDENTIFIER.fullmatch(database)
                    or entry['filestore'] != database):
                raise BackupError('the expected backup registry binding is ambiguous or invalid')
            sources[source] = reports.binding_digest(source, entry)
        return sources
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as error:
        raise BackupError('the expected backup registry could not be read') from error


@dataclass(frozen=True)
class BucketStore:
    """The watcher reads the bucket the LIWAN_BACKUP_S3_* variables name, never a local store."""

    @staticmethod
    def store_arguments() -> list[str]:
        return []


def probe_address(url: str) -> None:
    """One HTTPS request with certificate verification; anything but a 2xx answer raises a closed reason."""
    try:
        with OPENER.open(url, timeout=PROBE_TIMEOUT_SECONDS) as response:
            status = response.status
    except urllib.error.HTTPError as error:
        raise ProbeError(f'the address answered HTTP {error.code}') from error
    except urllib.error.URLError as error:
        if isinstance(error.reason, ssl.SSLCertVerificationError):
            message = 'the certificate did not verify'
            raise ProbeError(message) from error
        raise ProbeError(f'the address did not answer ({type(error.reason).__name__})') from error
    except (OSError, http.client.HTTPException, ValueError) as error:
        raise ProbeError(f'the address did not answer ({type(error).__name__})') from error
    if not 200 <= status < 300:
        raise ProbeError(f'the address answered HTTP {status}')


def _watch_registry(config: WatchConfig, session: Session) -> dict[str, str | None]:
    if config.expected_registry is not None:
        try:
            expected = expected_backup_sources(config.expected_registry)
        except BackupError as error:
            session.failed(CODE_BACKUP_COVERAGE, config.name, 'expected backup sources are unavailable', error)
        else:
            session.passed(CODE_BACKUP_COVERAGE, config.name)
            return expected
    elif config.report_dir is not None and any(source != CONTROL_PLANE_SOURCE for source in config.sources):
        session.failed(CODE_BACKUP_COVERAGE, config.name, 'tenant backup evidence needs the watched registry copy')
    return {CONTROL_PLANE_SOURCE: None}


def _watch_backup_age(session: Session, source: str, invoke: schedule.Invoke) -> str:
    reported = False

    def report(target: str, reason: str, alert_arguments: list[str] | None = None) -> None:
        nonlocal reported
        reported = True
        session.check(alert_arguments or ['backup_failed', '--database', target, '--reason', reason])

    try:
        age = schedule.check_freshness(BucketStore(), source, invoke, report)
    except UNEXPECTED_FAILURE as error:
        session.failed(CODE_BACKUP_AGE, source, REASON_FRESHNESS, error)
        return 'unknown'
    if not reported:
        session.memory.clear((alerts.AlertEvent.BACKUP_STALE.value.name, source))
        session.memory.clear((alerts.AlertEvent.BACKUP_FAILED.value.name, source))
        session.passed(CODE_BACKUP_AGE, source)
    if not age.known or age.retired:
        return 'unknown'
    return 'stale' if age.age is None or age.age > schedule.RPO_SECONDS else 'fresh'


def _publish_watch_evidence(
    config: WatchConfig, session: Session, expected: Mapping[str, str | None],
    observed: Mapping[str, tuple[str, datetime]],
) -> None:
    if config.report_dir is None:
        return
    # Resolve again after the probes. A newer binding must not inherit the previous measurement.
    current = _watch_registry(config, session) if config.expected_registry is not None else expected
    for source, digest in expected.items():
        if source not in current or current[source] != digest:
            session.failed(CODE_BACKUP_EVIDENCE, source, 'backup binding changed during the watch run')
            continue
        result, checked_at = observed[source]
        try:
            reports.write_watch_report(config.report_dir, source, binding_sha256=digest, checked_at=checked_at, status=result)
        except (OSError, BackupError, ValueError) as error:
            session.failed(CODE_BACKUP_EVIDENCE, source, 'backup watch evidence could not be written', error)
        else:
            session.passed(CODE_BACKUP_EVIDENCE, source)


def watch(config: WatchConfig, dispatch: Dispatch, memory: Announcements, *,
          probe: Callable[[str], None] = probe_address,
          invoke: schedule.Invoke = schedule.invoke_cli) -> int:
    """Probe the watched host's addresses and backups; every probe runs whatever the others found."""
    session = Session(dispatch, memory)
    session.report_state()
    expected = _watch_registry(config, session)
    configured = set(config.sources)
    observations: dict[str, tuple[str, datetime]] = {}
    if config.expected_registry is not None or config.report_dir is not None:
        for source in sorted(expected.keys() - configured):
            session.failed(CODE_BACKUP_COVERAGE, source, 'expected source is missing from the backup watch list')
            observations[source] = ('uncovered', datetime.now(timezone.utc))
        for source in sorted(expected.keys() & configured):
            session.passed(CODE_BACKUP_COVERAGE, source)
    for url in config.urls:
        label = address_label(url)
        try:
            probe(url)
        except ProbeError as error:
            session.failed(CODE_HTTPS_PROBE, f'{config.name} {label}', str(error))
        else:
            session.passed(CODE_HTTPS_PROBE, f'{config.name} {label}')
    for source in config.sources:
        status = _watch_backup_age(session, source, invoke)
        observations[source] = (status, datetime.now(timezone.utc))
    _publish_watch_evidence(config, session, expected, observations)
    return session.finish()


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None, *,
         dispatch: Dispatch | None = None, now: datetime | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if arguments not in ([], [WATCH_ARGUMENT]):
        sys.stderr.write(f'host-checks: the only argument is {WATCH_ARGUMENT!r}; the rest is environment\n')
        return EXIT_REFUSED
    watching = arguments == [WATCH_ARGUMENT]
    environment = env if env is not None else os.environ
    try:
        # Refused before anything is measured: a run that finds a problem and has nobody to tell must fail, not pass.
        alerts.AlertConfig.from_environment(environment).build_notifier_set()
        config = (WatchConfig if watching else HostChecksConfig).from_environment(environment)
        path = state_path(environment, ENV_WATCH_STATE_FILE if watching else ENV_STATE_FILE,
                          'host-watch.json' if watching else 'host-checks.json')
        memory = Announcements.load_or_reset(path, now if now is not None else datetime.now(timezone.utc))
    except (alerts.AlertError, ConfigError) as error:
        sys.stderr.write(f'host-checks: {error}\n')
        return EXIT_REFUSED
    send = dispatch if dispatch is not None else (lambda command, gate: alerts.dispatch(command, env=environment, gate=gate))
    return watch(config, send, memory) if watching else run(config, send, memory)


if __name__ == '__main__':
    raise SystemExit(main())
