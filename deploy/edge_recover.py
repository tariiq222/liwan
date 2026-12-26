# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Host recovery watcher for the shared stack's edge proxy container (compose service ``proxy``).

Run once a minute by ``liwan-edge-recover.timer``. It finds the stack's ``proxy`` container by its Docker Compose labels
(``com.docker.compose.project`` and ``com.docker.compose.service=proxy``), inspects Docker's health status, and restarts
the container when Docker reports ``unhealthy``. A ``healthy`` or ``starting`` container, a container with no
healthcheck, or a missing container is never restarted.

Restarts are bounded to at most 3 in any rolling 30-minute window (configurable). Once the bound is reached, automatic
restarts stop and one alert tells the owner that the edge needs a person. One alert is sent per incident (on the first
restart attempt, and once more if the bound is reached). A ``healthy`` run always ends the incident, so the next one
restarts and alerts normally. An alert no channel delivered stays owed after the incident ends: each ``healthy`` run
sends it late until it is delivered, and a new incident folds it into its own alert. The transition table is above
``State``. Alerts go through ``deploy/alerts.py`` using the ``LIWAN_ALERT_*`` environment variables.

Exit codes: 0 run finished cleanly, 1 a Docker command, state I/O or alert delivery failed, 2 invalid configuration or
damaged state file.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Callable, Mapping, Optional, Protocol, Sequence, Tuple

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from deploy import alerts
from deploy.release import common

PROJECT_VARIABLE = 'LIWAN_RELEASE_PROJECT'
MAX_RESTARTS_VARIABLE = 'LIWAN_EDGE_RECOVER_MAX_RESTARTS'
WINDOW_SECONDS_VARIABLE = 'LIWAN_EDGE_RECOVER_WINDOW_SECONDS'
STATE_FILE_VARIABLE = 'LIWAN_EDGE_RECOVER_STATE_FILE'

DEFAULT_MAX_RESTARTS = 3
DEFAULT_WINDOW_SECONDS = 1800
DEFAULT_STATE_DIR = '/var/lib/liwan-edge-recover'
STATE_FILE_NAME = 'state.json'
STATE_VERSION = 1
STATE_KEYS = frozenset({'version', 'restarts', 'incident', 'alert_owed_since'})
# The last second a UTC datetime can represent (9999-12-31T23:59:59Z).
MAX_TIMESTAMP = 253_402_300_799

COMPOSE_PROJECT_LABEL = 'com.docker.compose.project'
COMPOSE_SERVICE_LABEL = 'com.docker.compose.service'
PROXY_SERVICE = 'proxy'
HEALTH_NONE = 'none'
VALID_HEALTH_STATES = frozenset({alerts.DOCKER_HEALTHY, alerts.DOCKER_STARTING, alerts.DOCKER_UNHEALTHY, HEALTH_NONE})
INSPECT_FORMAT = '{{.Name}}\t{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}'
# One run's declared maxima: ps (10s) + inspect (10s) + restart (45s) + two alert channels (2 * 30s) = 125s,
# leaving 55s under TimeoutStartSec=180 for alert channels that need several socket operations.
LOOKUP_TIMEOUT_SECONDS = 10
RESTART_TIMEOUT_SECONDS = 45
PROJECT_PATTERN = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')

EXIT_OK = alerts.EXIT_OK
EXIT_FAILED = alerts.EXIT_DELIVERY_FAILED
EXIT_REFUSED = alerts.EXIT_REFUSED


class ConfigError(Exception):
    """Invalid or missing configuration (exit 2)."""


class DockerError(Exception):
    """A Docker command failed, timed out, or returned unexpected output (exit 1)."""


class StateError(Exception):
    """The state file could not be read or written (exit 1)."""


class StateDataError(StateError):
    """The state file exists but is damaged or has an unsupported shape (exit 2)."""


@dataclass(frozen=True)
class Config:
    project: str
    max_restarts: int = DEFAULT_MAX_RESTARTS
    window_seconds: int = DEFAULT_WINDOW_SECONDS


@dataclass(frozen=True)
class ContainerHealth:
    container_id: str
    name: str
    status: str


# The state machine. Two independent facts, so no combination of them is contradictory:
#   incident          whether the proxy is in an incident, and whether that incident reached the restart bound.
#   alert_owed_since  None when every alert reached the owner, else the time of the oldest one no channel delivered. It
#                     outlives the incident: a late alert pays it, or the next incident's alert, which names that time.
#                     One message pays the whole debt, so nothing is sent twice and a run sends at most one alert.
#
#   State name           incident    alert_owed_since
#   idle                 none        None
#   idle, owed           none        time              (the incident ended, its alert was never delivered)
#   alerted              restarting  None
#   pending              restarting  time
#   exhausted            exhausted   None
#   exhausted, pending   exhausted   time
#
#   Event                       From                  Action and next state
#   healthy                     idle                  nothing (a run also drops restarts that left the window)
#                               alerted, exhausted    idle, no alert
#                               any owed or pending   write "idle, owed", send the late alert
#   starting, no healthcheck,   any                   nothing, state unchanged
#   not found
#   unhealthy, under the bound  idle, owed or not     write the attempt and "pending", restart, send the restart alert
#                               pending               the same
#                               alerted               write the attempt, restart, no alert, stays "alerted"
#   unhealthy, at the bound     idle, owed or not,    write "exhausted, pending", no restart, send "needs a person"
#   (or already exhausted,      alerted, pending,
#   whatever the window holds)  exhausted, pending
#                               exhausted             no restart, no alert, stays "exhausted"
#   restart fails               under the bound       the attempt still counts, the alert says it failed, exit 1
#   alert delivered             owed or pending       write alert_owed_since=None: "idle", "alerted" or "exhausted"
#   (by at least one channel)                         (exit 1 when another channel failed)
#   alert delivery fails        owed or pending       state unchanged, the next healthy or unhealthy run sends again,
#   (on every channel)                                exit 1
#   state write fails           before the action     no restart and no alert, exit 1; the next run starts over
#                               after a delivery      the alert is still owed: one extra alert at most, exit 1 (a run
#                                                     killed there is the same)
#   Docker lookup fails         any                   nothing, state unchanged, exit 1
#
# The write before an alert happens even when it changes nothing: while the state file cannot be written, no run sends an
# alert it could not record, so a full disk does not repeat the same alert every minute.
class Incident(Enum):
    NONE = 'none'
    RESTARTING = 'restarting'
    EXHAUSTED = 'exhausted'


@dataclass(frozen=True)
class State:
    restarts: Tuple[float, ...] = ()
    incident: Incident = Incident.NONE
    alert_owed_since: Optional[float] = None


@dataclass(frozen=True)
class AlertOutcome:
    delivered: bool
    failed: bool
    detail: str = ''


class DockerRunner(Protocol):
    def __call__(self, command: Sequence[str], timeout: int = LOOKUP_TIMEOUT_SECONDS) -> str: ...


Alerter = Callable[[alerts.AlertMessage], AlertOutcome]


def _parse_positive_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, '').strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise ConfigError('%s must be a whole number, got %r' % (name, raw)) from error
    if value <= 0:
        raise ConfigError('%s must be positive, got %d' % (name, value))
    return value


def load_config(env: Mapping[str, str]) -> Config:
    project = env.get(PROJECT_VARIABLE, '').strip()
    if not project:
        raise ConfigError('%s is required' % PROJECT_VARIABLE)
    if not PROJECT_PATTERN.fullmatch(project):
        raise ConfigError('%s must be a valid compose project name, got %r' % (PROJECT_VARIABLE, project))
    max_restarts = _parse_positive_int(env, MAX_RESTARTS_VARIABLE, DEFAULT_MAX_RESTARTS)
    window_seconds = _parse_positive_int(env, WINDOW_SECONDS_VARIABLE, DEFAULT_WINDOW_SECONDS)
    return Config(project=project, max_restarts=max_restarts, window_seconds=window_seconds)


def resolve_state_path(env: Mapping[str, str]) -> Path:
    explicit = env.get(STATE_FILE_VARIABLE, '').strip()
    if explicit:
        return Path(explicit)
    directory = env.get('STATE_DIRECTORY', '').strip()
    if directory:
        return Path(directory.split(':')[0]) / STATE_FILE_NAME
    return Path(DEFAULT_STATE_DIR) / STATE_FILE_NAME


def run_docker(command: Sequence[str], timeout: int = LOOKUP_TIMEOUT_SECONDS) -> str:
    try:
        done = subprocess.run(list(command), capture_output=True, text=True,
                              timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise DockerError('%s: %s' % (command[0], error)) from error
    if done.returncode != 0:
        detail = done.stderr.strip() or done.stdout.strip()
        suffix = ': %s' % detail if detail else ''
        raise DockerError('%s exited %d%s' % (command[0], done.returncode, suffix))
    return done.stdout


def find_proxy_container(project: str, runner: DockerRunner) -> Optional[ContainerHealth]:
    ps_command = [
        'docker', 'ps', '--quiet',
        '--filter', 'label=%s=%s' % (COMPOSE_PROJECT_LABEL, project),
        '--filter', 'label=%s=%s' % (COMPOSE_SERVICE_LABEL, PROXY_SERVICE),
    ]
    ids = [line.strip() for line in runner(ps_command, timeout=LOOKUP_TIMEOUT_SECONDS).splitlines() if line.strip()]
    if not ids:
        return None
    if len(ids) > 1:
        raise DockerError('expected at most one %s container for project %s, found %d' % (
            PROXY_SERVICE, project, len(ids)))
    container_id = ids[0]
    inspected = runner(['docker', 'inspect', '--format', INSPECT_FORMAT, container_id],
                       timeout=LOOKUP_TIMEOUT_SECONDS).strip()
    parts = inspected.split('\t')
    if len(parts) != 2:
        raise DockerError('unexpected docker inspect output for %s: %r' % (container_id, inspected))
    name = parts[0].lstrip('/').strip()
    status = parts[1].strip()
    if not name or status not in VALID_HEALTH_STATES:
        raise DockerError('unexpected docker health state for %s: %r' % (container_id, inspected))
    return ContainerHealth(container_id=container_id, name=name, status=status)


def restart_container(container_id: str, runner: DockerRunner) -> None:
    runner(['docker', 'restart', container_id], timeout=RESTART_TIMEOUT_SECONDS)


def _valid_timestamp(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= MAX_TIMESTAMP


def read_state(path: Path) -> State:
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return State()
    except OSError as error:
        raise StateError('cannot read state file %s: %s' % (path, error)) from error
    try:
        raw = json.loads(text)
    except ValueError as error:
        raise StateDataError('state file %s is damaged; fix or remove it' % path) from error
    if not isinstance(raw, dict) or raw.get('version') != STATE_VERSION or raw.keys() != STATE_KEYS:
        raise StateDataError('state file %s has an unsupported shape; fix or remove it' % path)
    restarts = raw['restarts']
    alert_owed_since = raw['alert_owed_since']
    if (not isinstance(restarts, list) or not all(_valid_timestamp(item) for item in restarts)
            or raw['incident'] not in [incident.value for incident in Incident]
            or not (alert_owed_since is None or _valid_timestamp(alert_owed_since))):
        raise StateDataError('state file %s is damaged; fix or remove it' % path)
    return State(
        restarts=tuple(float(item) for item in restarts),
        incident=Incident(raw['incident']),
        alert_owed_since=None if alert_owed_since is None else float(alert_owed_since),
    )


def write_state(path: Path, state: State) -> None:
    payload = {
        'version': STATE_VERSION,
        'restarts': list(state.restarts),
        'incident': state.incident.value,
        'alert_owed_since': state.alert_owed_since,
    }
    try:
        common.write_json(path, payload, mode=0o600)
    except OSError as error:
        raise StateError('cannot write state file %s: %s' % (path, error)) from error


def prune_restarts(restarts: Sequence[float], now_ts: float, window_seconds: int) -> Tuple[float, ...]:
    return tuple(ts for ts in restarts if 0 <= now_ts - ts < window_seconds)


def build_alerter(env: Mapping[str, str], transports: Optional[alerts.Transports] = None) -> Alerter:
    notifiers = alerts.AlertConfig.from_environment(env).build_notifier_set(transports)

    def send(message: alerts.AlertMessage) -> AlertOutcome:
        report = notifiers.notify(message)
        delivered = any(delivery.delivered for delivery in report.deliveries)
        try:
            report.raise_for_failures()
        except alerts.AlertDeliveryError as error:
            return AlertOutcome(delivered=delivered, failed=True, detail=str(error))
        return AlertOutcome(delivered=delivered, failed=False)

    return send


def _window_label(window_seconds: int) -> str:
    if window_seconds % 60 == 0:
        return '%d minutes' % (window_seconds // 60)
    return '%d seconds' % window_seconds


def _undelivered_note(alert_owed_since: Optional[float]) -> str:
    if alert_owed_since is None:
        return ''
    return '; an alert due since %s was not confirmed delivered' % (
        datetime.fromtimestamp(alert_owed_since, timezone.utc).isoformat(timespec='seconds'))


def restart_message(container: ContainerHealth, count: int, config: Config, now: datetime,
                    alert_owed_since: Optional[float], *, succeeded: bool) -> alerts.AlertMessage:
    window = _window_label(config.window_seconds)
    summary = (
        'edge proxy was unhealthy and restarted automatically'
        if succeeded else
        'edge proxy was unhealthy; automatic restart failed or timed out'
    )
    return alerts.AlertMessage(
        event=alerts.AlertEvent.CONTAINER_UNHEALTHY,
        target=container.name,
        observed='%s (%d/%d in %s)%s' % (
            summary, count, config.max_restarts, window, _undelivered_note(alert_owed_since)),
        threshold='healthy (at most %d restarts in %s)' % (config.max_restarts, window),
        timestamp=now,
    )


def late_message(container: ContainerHealth, count: int, config: Config, now: datetime,
                 alert_owed_since: Optional[float]) -> alerts.AlertMessage:
    window = _window_label(config.window_seconds)
    return alerts.AlertMessage(
        event=alerts.AlertEvent.CONTAINER_UNHEALTHY,
        target=container.name,
        observed='edge proxy was unhealthy and is healthy again (%d/%d restarts in %s)%s' % (
            count, config.max_restarts, window, _undelivered_note(alert_owed_since)),
        threshold='healthy (at most %d restarts in %s)' % (config.max_restarts, window),
        timestamp=now,
    )


def needs_person_message(container: ContainerHealth, count: int, config: Config, now: datetime,
                         alert_owed_since: Optional[float]) -> alerts.AlertMessage:
    window = _window_label(config.window_seconds)
    shown = max(count, config.max_restarts)
    return alerts.AlertMessage(
        event=alerts.AlertEvent.CONTAINER_UNHEALTHY,
        target=container.name,
        observed='edge proxy is still unhealthy; restart limit reached (%d/%d in %s), automatic restarts stopped: edge needs a person%s' % (
            shown, config.max_restarts, window, _undelivered_note(alert_owed_since)),
        threshold='at most %d restarts in %s' % (config.max_restarts, window),
        timestamp=now,
    )


def _send_owed_alert(alerter: Alerter, message: alerts.AlertMessage, state: State, state_path: Path) -> AlertOutcome:
    """Send the alert ``state`` owes; once a channel delivered it, record that nothing is owed any more."""
    outcome = alerter(message)
    if outcome.failed:
        print('edge-recover: alert delivery failed: %s' % outcome.detail, file=sys.stderr)
    if outcome.delivered:
        write_state(state_path, replace(state, alert_owed_since=None))
    return outcome


def _handle_healthy(config: Config, container: ContainerHealth, state: State, state_path: Path,
                    alerter: Alerter, now_ts: float, dry_run: bool) -> int:
    recent = prune_restarts(state.restarts, now_ts, config.window_seconds)
    ended = State(restarts=recent, incident=Incident.NONE, alert_owed_since=state.alert_owed_since)
    if state.alert_owed_since is None:
        decision = 'noop' if state.incident is Incident.NONE else 'cleared'
        print('edge-recover: project=%s container=%s status=healthy restarts=%d/%d decision=%s%s' % (
            config.project, container.name, len(recent), config.max_restarts, decision,
            ' (dry run)' if dry_run else ''))
        if not dry_run and ended != state:
            write_state(state_path, ended)
        return EXIT_OK
    if dry_run:
        print('edge-recover: project=%s container=%s status=healthy restarts=%d/%d alert=late decision=cleared (dry run)' % (
            config.project, container.name, len(recent), config.max_restarts))
        return EXIT_OK
    write_state(state_path, ended)
    message = late_message(container, len(recent), config, datetime.fromtimestamp(now_ts, timezone.utc),
                           state.alert_owed_since)
    outcome = _send_owed_alert(alerter, message, ended, state_path)
    print('edge-recover: project=%s container=%s status=healthy restarts=%d/%d alert=late decision=%s' % (
        config.project, container.name, len(recent), config.max_restarts,
        'cleared' if outcome.delivered else 'alert_owed'))
    return EXIT_FAILED if outcome.failed else EXIT_OK


def _owed_since(state: State, now_ts: float) -> float:
    return now_ts if state.alert_owed_since is None else state.alert_owed_since


def _attempt_restart(config: Config, container: ContainerHealth, state: State, state_path: Path,
                     recent: Tuple[float, ...], runner: DockerRunner, alerter: Alerter,
                     now_ts: float, dry_run: bool) -> int:
    will_alert = state.incident is Incident.NONE or state.alert_owed_since is not None
    attempted = State(restarts=recent + (now_ts,), incident=Incident.RESTARTING,
                      alert_owed_since=_owed_since(state, now_ts) if will_alert else None)
    count = len(attempted.restarts)
    if dry_run:
        print('edge-recover: project=%s container=%s status=unhealthy restarts=%d/%d alert=%s decision=restart (dry run)' % (
            config.project, container.name, count, config.max_restarts,
            'restarted' if will_alert else 'suppressed'))
        return EXIT_OK
    write_state(state_path, attempted)
    restart_error: Optional[DockerError] = None
    try:
        restart_container(container.container_id, runner)
    except DockerError as error:
        restart_error = error
    succeeded = restart_error is None
    decision = 'restart' if succeeded else 'restart_failed'
    alert_label = ('restarted' if succeeded else 'restart_failed') if will_alert else 'suppressed'
    print('edge-recover: project=%s container=%s status=unhealthy restarts=%d/%d alert=%s decision=%s' % (
        config.project, container.name, count, config.max_restarts, alert_label, decision))
    if restart_error is not None:
        print('edge-recover: restart failed: %s' % restart_error, file=sys.stderr)
    alert_failed = False
    if will_alert:
        message = restart_message(container, count, config, datetime.fromtimestamp(now_ts, timezone.utc),
                                  state.alert_owed_since, succeeded=succeeded)
        alert_failed = _send_owed_alert(alerter, message, attempted, state_path).failed
    return EXIT_FAILED if (restart_error is not None or alert_failed) else EXIT_OK


def _stop_at_bound(config: Config, container: ContainerHealth, state: State, state_path: Path,
                   recent: Tuple[float, ...], alerter: Alerter, now_ts: float, dry_run: bool) -> int:
    will_alert = state.incident is not Incident.EXHAUSTED or state.alert_owed_since is not None
    print('edge-recover: project=%s container=%s status=unhealthy restarts=%d/%d alert=%s decision=exhausted%s' % (
        config.project, container.name, len(recent), config.max_restarts,
        'needs_person' if will_alert else 'suppressed', ' (dry run)' if dry_run else ''))
    if dry_run:
        return EXIT_OK
    stopped = State(restarts=recent, incident=Incident.EXHAUSTED,
                    alert_owed_since=_owed_since(state, now_ts) if will_alert else None)
    if not will_alert:
        if stopped != state:
            write_state(state_path, stopped)
        return EXIT_OK
    write_state(state_path, stopped)
    message = needs_person_message(container, len(recent), config, datetime.fromtimestamp(now_ts, timezone.utc),
                                   state.alert_owed_since)
    return EXIT_FAILED if _send_owed_alert(alerter, message, stopped, state_path).failed else EXIT_OK


def _handle_unhealthy(config: Config, container: ContainerHealth, state: State, state_path: Path,
                      runner: DockerRunner, alerter: Alerter, now_ts: float, dry_run: bool) -> int:
    recent = prune_restarts(state.restarts, now_ts, config.window_seconds)
    if state.incident is Incident.EXHAUSTED or len(recent) >= config.max_restarts:
        return _stop_at_bound(config, container, state, state_path, recent, alerter, now_ts, dry_run)
    return _attempt_restart(config, container, state, state_path, recent, runner, alerter, now_ts, dry_run)


def run(config: Config, runner: DockerRunner, alerter: Alerter, state_path: Path,
        clock: Callable[[], float] = time.time, dry_run: bool = False) -> int:
    state = read_state(state_path)
    container = find_proxy_container(config.project, runner)
    if container is None:
        print('edge-recover: project=%s container=none status=not_found decision=noop' % config.project)
        return EXIT_OK
    now_ts = clock()
    if container.status == alerts.DOCKER_HEALTHY:
        return _handle_healthy(config, container, state, state_path, alerter, now_ts, dry_run)
    if container.status in (alerts.DOCKER_STARTING, HEALTH_NONE):
        print('edge-recover: project=%s container=%s status=%s decision=noop' % (
            config.project, container.name, container.status))
        return EXIT_OK
    return _handle_unhealthy(config, container, state, state_path, runner, alerter, now_ts, dry_run)


def main(
    argv: Optional[Sequence[str]] = None,
    env: Optional[Mapping[str, str]] = None,
    runner: Optional[DockerRunner] = None,
    alerter: Optional[Alerter] = None,
    clock: Callable[[], float] = time.time,
    transports: Optional[alerts.Transports] = None,
) -> int:
    parser = argparse.ArgumentParser(description='Restart an unhealthy Liwan edge proxy container with bounded retries.')
    parser.add_argument('--dry-run', action='store_true',
                        help='print the decision without restarting, alerting or saving state')
    args = parser.parse_args(argv)
    environment = os.environ if env is None else env
    try:
        config = load_config(environment)
        state_path = resolve_state_path(environment)
        send_alert = alerter if alerter is not None else build_alerter(environment, transports)
        return run(config, runner or run_docker, send_alert, state_path, clock, args.dry_run)
    except (ConfigError, StateDataError, alerts.AlertError) as error:
        print('edge-recover: refused: %s' % error, file=sys.stderr)
        return EXIT_REFUSED
    except (DockerError, StateError) as error:
        print('edge-recover: failed: %s' % error, file=sys.stderr)
        return EXIT_FAILED


if __name__ == '__main__':
    sys.exit(main())
