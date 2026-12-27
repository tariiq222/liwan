# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Idle watcher of the x86 staging host: after a quiet period it asks OCI to stop this same instance.

Only an OCI stop ends compute billing (an OS shutdown does not), so the stop goes through the OCI API with the instance principal
of the host. Run by liwan-idle-stop.timer every ten minutes. The file is self-contained on purpose (standard library plus the
``oci`` SDK, imported only when stopping): the host that runs it has no Liwan release yet. Staging only; never enable it on production.

Web activity is a snapshot, on purpose: an outside visitor counts only while its connection to port 80 or 443 is open at the moment
of the check. Counting every connection that ever opened would let internet scanners keep the host up forever.

Exit codes: 0 the run finished (waiting, postponed or stopped), 1 a probe or the OCI call failed (nothing is stopped; the next run
tries again), 2 invalid configuration or this is not the configured instance.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

INSTANCE_ID_VARIABLE = 'LIWAN_IDLE_STOP_INSTANCE_ID'
AFTER_SECONDS_VARIABLE = 'LIWAN_IDLE_STOP_AFTER_SECONDS'
DEFAULT_AFTER_SECONDS = 10800
STATE_FILE = 'state.json'
DEFAULT_STATE_DIR = '/var/lib/liwan-idle-stop'
METADATA_URL = 'http://169.254.169.254/opc/v2/instance/id'
# The conntrack tool (package conntrack) is used because the host has no /proc/net/nf_conntrack. Without -f it may list IPv4 only,
# so each family is asked for by name and either one failing fails the run.
CONNTRACK_COMMANDS = tuple(('conntrack', '-L', '-f', family, '-p', 'tcp') for family in ('ipv4', 'ipv6'))
BOOT_ID_FILE = '/proc/sys/kernel/random/boot_id'
UPTIME_FILE = '/proc/uptime'
ESTABLISHED_TIMEOUT_FILE = '/proc/sys/net/netfilter/nf_conntrack_tcp_timeout_established'
SITE_PORTS = ('80', '443')
SSH_PORT = '22'
# The timer does not fire to the second; a connection that spoke just before the previous run must not be missed.
WINDOW_SLACK_SECONDS = 60
COMMAND_TIMEOUT_SECONDS = 30
# What the control-plane worker started for somebody, the on-demand backup included: a running one counts as activity.
EFFECT_UNIT_PATTERNS = ('liwan-effect@*.service', 'liwan-effect-network@*.service', 'liwan-tenant-backup-now@*.service')
# Only these long jobs postpone the stop (an interrupted backup is the damage the postponement exists to avoid). Every other liwan-*
# unit is a short periodic oneshot (host checks, the health alert, the freshness checks) that would postpone every run.
# A backup that postpones writes no activity, so the next run stops as soon as the unit has ended.
POSTPONING_UNIT_PATTERNS = ('liwan-tenant-backup.service', 'liwan-control-backup@*.service')
RELEASE_COMMAND_SUFFIX = 'deploy/release/release.py'
RELEASE_READ_ONLY_SUBCOMMAND = 'status'
PACKAGE_PROCESSES = ('apt', 'apt-get', 'dpkg', 'unattended-upgrade')


class ConfigError(Exception):
    """Invalid or missing configuration, or the host is not the configured instance (exit 2)."""


class ProbeError(Exception):
    """A fact about the host could not be read (exit 1, never a stop)."""


class StopError(Exception):
    """The OCI stop request failed (exit 1, retried by the next run)."""


@dataclass(frozen=True)
class Config:
    instance_id: str
    after_seconds: int


@dataclass(frozen=True)
class Probes:
    """Everything the decision reads from the host, so a test replaces each reading."""
    clock: Callable[[], float]
    uptime: Callable[[], float]
    boot_id: Callable[[], str]
    instance_id: Callable[[], str]
    conntrack_lines: Callable[[], List[str]]
    established_timeout: Callable[[], int]
    own_addresses: Callable[[], Set[str]]
    ssh_sessions: Callable[[], int]
    effect_units: Callable[[], List[str]]
    processes: Callable[[], List[List[str]]]
    busy_units: Callable[[], List[str]]


def load_config(env: Mapping[str, str]) -> Config:
    instance_id = env.get(INSTANCE_ID_VARIABLE, '').strip()
    if not instance_id:
        raise ConfigError('%s is required' % INSTANCE_ID_VARIABLE)
    raw = env.get(AFTER_SECONDS_VARIABLE, '').strip() or str(DEFAULT_AFTER_SECONDS)
    try:
        after_seconds = int(raw)
    except ValueError:
        raise ConfigError('%s must be a whole number of seconds, got %r' % (AFTER_SECONDS_VARIABLE, raw))
    if after_seconds <= 0:
        raise ConfigError('%s must be positive, got %d' % (AFTER_SECONDS_VARIABLE, after_seconds))
    return Config(instance_id, after_seconds)


def run_command(command: Sequence[str]) -> str:
    try:
        done = subprocess.run(list(command), capture_output=True, text=True, timeout=COMMAND_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ProbeError('%s: %s' % (command[0], error))
    if done.returncode != 0:
        raise ProbeError('%s exited %d: %s' % (command[0], done.returncode, done.stderr.strip()))
    return done.stdout


def read_text(path: str) -> str:
    try:
        return Path(path).read_text()
    except OSError as error:
        raise ProbeError('cannot read %s: %s' % (path, error))


def read_instance_id() -> str:
    request = urllib.request.Request(METADATA_URL, headers={'Authorization': 'Bearer Oracle'})
    try:
        with urllib.request.urlopen(request, timeout=COMMAND_TIMEOUT_SECONDS) as response:
            return response.read().decode().strip()
    except (OSError, ValueError) as error:
        raise ProbeError('instance metadata unreadable: %s' % error)


def read_uptime() -> float:
    return float(read_text(UPTIME_FILE).split()[0])


def read_boot_id() -> str:
    return read_text(BOOT_ID_FILE).strip()


def read_conntrack_lines() -> List[str]:
    return [line for command in CONNTRACK_COMMANDS for line in run_command(command).splitlines()]


def read_own_addresses() -> Set[str]:
    addresses = set()
    for line in run_command(['ip', '-o', 'addr', 'show']).splitlines():
        fields = line.split()
        if len(fields) >= 4 and fields[2] in ('inet', 'inet6'):
            addresses.add(fields[3].split('/')[0])
    return addresses


def count_ssh_sessions() -> int:
    output = run_command(['ss', '-H', '-t', '-n', 'state', 'established', '( sport = :%s )' % SSH_PORT])
    return len([line for line in output.splitlines() if line.strip()])


def list_units(states: str, patterns: Sequence[str]) -> List[str]:
    output = run_command(['systemctl', 'list-units', '--type=service', '--no-legend', '--no-pager', '--plain',
                          '--state=' + states, *patterns])
    return [line.split()[0] for line in output.splitlines() if line.strip()]


def read_effect_units() -> List[str]:
    return list_units('active,activating,deactivating,reloading', EFFECT_UNIT_PATTERNS)


def read_busy_units() -> List[str]:
    return list_units('activating', POSTPONING_UNIT_PATTERNS)


def read_processes() -> List[List[str]]:
    processes = []
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / 'cmdline').read_bytes()
        except OSError:
            continue  # the process ended while the list was read
        argv = [part for part in raw.decode(errors='replace').split('\0') if part]
        if argv:
            processes.append(argv)
    return processes


def live_probes() -> Probes:
    return Probes(
        clock=time.time,
        uptime=read_uptime,
        boot_id=read_boot_id,
        instance_id=read_instance_id,
        conntrack_lines=read_conntrack_lines,
        established_timeout=lambda: int(read_text(ESTABLISHED_TIMEOUT_FILE).strip()),
        own_addresses=read_own_addresses,
        ssh_sessions=count_ssh_sessions,
        effect_units=read_effect_units,
        processes=read_processes,
        busy_units=read_busy_units,
    )


def stop_instance(instance_id: str) -> None:
    """Ask OCI to soft-stop the instance (the only action that ends compute billing). Never falls back to an OS shutdown."""
    try:
        import oci
        signer = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
        client = oci.core.ComputeClient(config={'region': signer.region}, signer=signer)
        client.instance_action(instance_id, 'SOFTSTOP')
    except Exception as error:  # noqa: BLE001 - every SDK failure becomes one logged StopError
        raise StopError('%s status=%s code=%s: %s' % (type(error).__name__, getattr(error, 'status', 'n/a'),
                                                       getattr(error, 'code', 'n/a'), error))


class Flow(NamedTuple):
    source: str
    dport: str
    remaining: int


def parse_established_flows(lines: Sequence[str]) -> List[Flow]:
    """The ESTABLISHED TCP entries of ``conntrack -L -p tcp`` (either family), by the source and destination port of their original direction."""
    flows = []
    for line in lines:
        fields = line.split()
        if len(fields) < 4 or fields[0] != 'tcp' or fields[3] != 'ESTABLISHED':
            continue
        original: Dict[str, str] = {}
        for field in fields[4:]:
            name, _, value = field.partition('=')
            if value:
                original.setdefault(name, value)  # the first src and dport are the original direction
        try:
            flows.append(Flow(original['src'], original['dport'], int(fields[2])))
        except (KeyError, ValueError):
            raise ProbeError('unreadable conntrack line: %s' % line)
    return flows


def is_outside_visitor(source: str, own: Set[str]) -> bool:
    try:
        address = ipaddress.ip_address(source)
    except ValueError:
        raise ProbeError('unreadable conntrack source: %s' % source)
    internal = address.is_loopback or address.is_private or address.is_link_local or address.is_unspecified
    return not internal and source not in own and not any(address == ipaddress.ip_address(item) for item in own)


def site_visits(probes: Probes, window: float) -> int:
    """Outside visitors of port 80 or 443 whose connection is open now and saw a packet within ``window`` seconds.

    A snapshot of the connections open at this moment, not a count of every connection that opened since the last run (scanners would
    keep the host up forever). The entry timer restarts on every packet, so its age is the established timeout minus what remains of it; entries of connections
    that were never closed cleanly stay for days and are old by that measure.
    """
    established = probes.established_timeout()
    own = probes.own_addresses()
    count = 0
    for flow in parse_established_flows(probes.conntrack_lines()):
        if flow.dport in SITE_PORTS and established - flow.remaining <= window and is_outside_visitor(flow.source, own):
            count += 1
    return count


def release_running(processes: Sequence[Sequence[str]]) -> bool:
    for argv in processes:
        for index, part in enumerate(argv):
            if part.endswith(RELEASE_COMMAND_SUFFIX):
                subcommand = argv[index + 1:index + 2]
                if subcommand != [RELEASE_READ_ONLY_SUBCOMMAND]:
                    return True
    return False


def package_manager_running(processes: Sequence[Sequence[str]]) -> bool:
    return any(os.path.basename(name) in PACKAGE_PROCESSES for argv in processes for name in argv[:2])


def live_work_reasons(probes: Probes) -> List[str]:
    """What a person or a deployment is doing right now; read again just before a stop."""
    reasons = []
    sessions = probes.ssh_sessions()
    if sessions:
        reasons.append('ssh sessions: %d' % sessions)
    units = probes.effect_units()
    if units:
        reasons.append('deployment units: %s' % ','.join(units))
    if release_running(probes.processes()):
        reasons.append('release process')
    return reasons


def activity_reasons(probes: Probes, window: float) -> List[str]:
    visits = site_visits(probes, window)
    return (['site visits: %d' % visits] if visits else []) + live_work_reasons(probes)


def busy_reasons(probes: Probes) -> List[str]:
    reasons = []
    units = probes.busy_units()
    if units:
        reasons.append('running jobs: %s' % ','.join(units))
    if package_manager_running(probes.processes()):
        reasons.append('package manager')
    return reasons


class State(NamedTuple):
    """What a run leaves for the next: the boot it ran in and, for the last activity and the run itself, the wall time and the uptime.

    The uptime does not follow a step of the wall clock, so the next run measures each age by the smaller of the two.
    """
    boot_id: str
    last_activity: float
    last_activity_uptime: float
    last_run: float
    last_run_uptime: float


def read_state(path: Path) -> Optional[State]:
    """The saved state, or None when it is missing or unusable (the caller then treats the run as activity)."""
    try:
        raw = json.loads(path.read_text())
        state = State(str(raw['boot_id']), *(float(raw[key]) for key in State._fields[1:]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return state if state.boot_id and all(math.isfinite(value) and value >= 0 for value in state[1:]) else None


def write_state(path: Path, state: State) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + '.')
    try:
        with os.fdopen(handle, 'w') as stream:
            json.dump(state._asdict(), stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, str(path))
    except BaseException:
        os.unlink(temporary)
        raise


def ages(state: Optional[State], now: float, uptime: float, boot_id: str) -> Tuple[float, float, List[str]]:
    """``(idle, since_last_run, notes)`` in seconds.

    A boot is activity and so is a state that is missing, unusable or from the future: the idle period then starts at the boot, or now.
    Within one boot each age is the smaller of the wall-clock age and the uptime age, so a forward step of the wall clock cannot
    make the host look idle for longer than it has been up.
    """
    if state is None:
        return 0.0, uptime, ['state missing or unreadable']
    if state.boot_id != boot_id:
        return uptime, uptime, ['boot after last activity']
    idle = (now - state.last_activity, uptime - state.last_activity_uptime)
    since_run = (now - state.last_run, uptime - state.last_run_uptime)
    if min(idle + since_run) < 0:
        return 0.0, uptime, ['clock moved back']
    return min(idle), min(since_run), []


def decide(idle: float, after_seconds: int, active: bool, busy: Sequence[str]) -> str:
    if active:
        return 'active'
    if idle < after_seconds:
        return 'wait'
    return 'postpone' if busy else 'stop'


def check_instance(probes: Probes, config: Config) -> None:
    actual = probes.instance_id()
    if actual != config.instance_id:
        raise ConfigError('this host is %r, not the configured instance; refusing' % actual)


def run(config: Config, probes: Probes, state_dir: Path, dry_run: bool, stop: Callable[[str], None]) -> int:
    check_instance(probes, config)
    now, uptime, boot_id = probes.clock(), probes.uptime(), probes.boot_id()
    state_path = state_dir / STATE_FILE
    idle, since_run, notes = ages(read_state(state_path), now, uptime, boot_id)
    reasons = activity_reasons(probes, since_run + WINDOW_SLACK_SECONDS)
    idle = 0.0 if reasons else idle
    busy = busy_reasons(probes)
    decision = decide(idle, config.after_seconds, bool(reasons), busy)
    if decision == 'stop':  # something may have started since the first reading; an unreadable second one stops nothing
        reasons = live_work_reasons(probes)
        if reasons:
            idle, decision = 0.0, 'active'
            notes.append('activity appeared just before the stop')
    print('idle-stop: idle=%ds of %ds activity=[%s] notes=[%s] busy=[%s] decision=%s%s' % (
        idle, config.after_seconds, '; '.join(reasons), '; '.join(notes), '; '.join(busy), decision,
        ' (dry run)' if dry_run else ''))
    if dry_run:
        return 0
    write_state(state_path, State(boot_id, now - idle, uptime - idle, now, uptime))
    if decision == 'stop':
        stop(config.instance_id)
        print('idle-stop: stop requested, idle for %ds with no activity' % idle)
    return 0


def main(argv: Optional[Sequence[str]] = None, env: Optional[Mapping[str, str]] = None, probes: Optional[Probes] = None,
         stop: Callable[[str], None] = stop_instance) -> int:
    parser = argparse.ArgumentParser(description='Stop this OCI instance after a quiet period.')
    parser.add_argument('--dry-run', action='store_true', help='print the decision without stopping or saving state')
    args = parser.parse_args(argv)
    env = os.environ if env is None else env
    try:
        config = load_config(env)
        return run(config, probes or live_probes(), Path(env.get('STATE_DIRECTORY') or DEFAULT_STATE_DIR), args.dry_run, stop)
    except ConfigError as error:
        print('idle-stop: refused: %s' % error, file=sys.stderr)
        return 2
    except (ProbeError, StopError) as error:
        print('idle-stop: failed, nothing stopped: %s' % error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
