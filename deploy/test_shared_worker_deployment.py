# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The shared control-plane worker must actually be started by a deployment file.

Issue #444: `apps/control-plane/src/shared-worker-main.ts` is the only process that
runs the commercial scheduler and pushes tenant status to Odoo, but no deployment
file started it, so a suspension or a renewal never reached Odoo. These tests read
the deployment files (no service is started):

* `run-local.sh` decides the shared worker from `LIWAN_TENANCY_MODE` only, and the
  decision block is executed here in bash for both modes;
* `local-process.sh` knows the process name `shared-worker` and its exact argv;
* the systemd unit is a real supervisor for `run-shared-worker.sh` and names every
  environment variable that entrypoint or `getConfig()` requires.

Compose is deliberately not covered: `deploy/stack/compose.yml` has no
control-plane service because the guard image holds neither the control-plane code,
its Node/tsx dependencies nor a Docker client, and the worker needs the Docker socket
to run its Odoo effects. `deploy/test_image_pins.py` would fail any service added
there without a recorded image, which is the check that keeps that decision honest.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.shared_saas_lifecycle import effect_gate

ROOT = Path(__file__).resolve().parents[1]
CONTROL = ROOT / 'deploy' / 'control-plane'
RUN_LOCAL = CONTROL / 'run-local.sh'
LOCAL_PROCESS = CONTROL / 'local-process.sh'
TENANCY = CONTROL / 'runtime-tenancy.sh'
UNIT = CONTROL / 'liwan-shared-worker.service'
EFFECT_SOCKET = CONTROL / 'liwan-effect.socket'
EFFECT_UNIT = CONTROL / 'liwan-effect@.service'
NETWORK_SOCKET = CONTROL / 'liwan-effect-network.socket'
NETWORK_UNIT = CONTROL / 'liwan-effect-network@.service'
NETWORK_ENV_EXAMPLE = CONTROL / 'effect-network.env.example'
BACKUP_SOCKET = CONTROL / 'liwan-tenant-backup-now.socket'
BACKUP_UNIT = CONTROL / 'liwan-tenant-backup-now@.service'
SCHEDULED_BACKUP_UNIT = CONTROL / 'liwan-tenant-backup.service'
ENTRYPOINT = CONTROL / 'run-shared-worker.sh'
WORKER_MAIN = ROOT / 'apps' / 'control-plane' / 'src' / 'shared-worker-main.ts'
MAIL_ADAPTER = ROOT / 'apps' / 'control-plane' / 'src' / 'commercial' / 'mail-adapter.ts'
RUNBOOK = ROOT / 'docs' / 'operations' / 'saas-commercial-runbook.md'
NODE_BIN = '/opt/homebrew/opt/node@22/bin'  # only interpolated into argv strings; never executed


def _between(text: str, start: str, end: str) -> str:
    """The text from the first `start` up to and including the matching `end`."""
    left = text.index(start)
    right = text.index(end, left)
    return text[left:right + len(end)]


def _bash(script: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(['/bin/bash', '-c', script], env=env, capture_output=True, text=True, timeout=20)


def _clean_env(**extra: str) -> dict[str, str]:
    """The host PATH plus exactly the variables under test; no inherited mode/paths."""
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin')}
    env.update(extra)
    return env


class RunLocalSharedMode(unittest.TestCase):
    """`run-local.sh` must start the shared worker for shared mode and nothing else."""

    @classmethod
    def setUpClass(cls):
        cls.source = RUN_LOCAL.read_text(encoding='utf-8')
        # The mode decision is one block; executing it in bash is the behavioural
        # check, not a string match on a whole script that needs Docker and Postgres.
        cls.block = _between(cls.source, 'tenancy_mode="$(runtime_tenancy_mode)"', 'shared_worker=1\nfi')
        # The mode comes from the shared helper, and the value sourced from runtime.env
        # is dropped before the decision, so the file is the only input.
        assert cls.block.index('unset LIWAN_TENANCY_MODE') < cls.block.index('shared_worker=0')

    def decide(self, runtime_env: str, **env: str) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory(prefix='liwan-run-local-mode-') as home:
            Path(home, 'runtime.env').write_text(runtime_env)
            # run-local.sh sources runtime.env under `set -a` and the mode helper before the
            # decision block; the block then reads the mode from that same file again.
            script = (f'set -euo pipefail\nHOME_DIR={home!r}\nDEPLOY={str(CONTROL)!r}\n'
                      'set -a; . "$HOME_DIR/runtime.env"; set +a\n'
                      'source "$DEPLOY/runtime-tenancy.sh"\n'
                      f'{self.block}\n'
                      'printf "shared_worker=%s\\n" "$shared_worker"')
            return _bash(script, _clean_env(**env))

    def test_dedicated_mode_starts_api_and_worker_only(self):
        for runtime_env in ('', 'export LIWAN_TENANCY_MODE=dedicated\n'):
            with self.subTest(runtime_env=runtime_env):
                result = self.decide(runtime_env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), 'shared_worker=0')

    def test_an_exported_shell_mode_does_not_override_the_private_runtime_file(self):
        # The decision must match what the child will read from runtime.env; a stray
        # exported variable in the operator's shell must not start a process the
        # child would then refuse or misconfigure.
        (result,) = [self.decide('', LIWAN_TENANCY_MODE='shared',
                                LIWAN_SHARED_RUNTIME_CONFIG='/etc/liwan/shared-runtime.json',
                                LIWAN_TENANT_REGISTRY_PATH='/etc/liwan/registry.json')]
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'shared_worker=0')

    def test_shared_mode_with_absolute_paths_starts_the_third_process(self):
        result = self.decide('export LIWAN_TENANCY_MODE=shared\n'
                             'export LIWAN_SHARED_RUNTIME_CONFIG=/etc/liwan/shared-runtime.json\n'
                             'export LIWAN_TENANT_REGISTRY_PATH=/etc/liwan/registry.json\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'shared_worker=1')

    def test_shared_mode_refuses_missing_or_relative_paths_before_starting_anything(self):
        for runtime_env in ('export LIWAN_TENANCY_MODE=shared\n'
                            'export LIWAN_TENANT_REGISTRY_PATH=/etc/liwan/registry.json\n',
                            'export LIWAN_TENANCY_MODE=shared\n'
                            'export LIWAN_SHARED_RUNTIME_CONFIG=/etc/liwan/shared-runtime.json\n',
                            'export LIWAN_TENANCY_MODE=shared\n'
                            'export LIWAN_SHARED_RUNTIME_CONFIG=relative/shared-runtime.json\n'
                            'export LIWAN_TENANT_REGISTRY_PATH=/etc/liwan/registry.json\n'):
            with self.subTest(runtime_env=runtime_env):
                result = self.decide(runtime_env)
                self.assertEqual(result.returncode, 8, result.stdout + result.stderr)
                self.assertIn('absolute', result.stderr)

    def test_the_start_calls_are_gated_on_the_decision(self):
        # Unconditional children stay exactly what a dedicated runtime has today.
        self.assertIn('"$DEPLOY/local-process.sh" start api\n', self.source)
        self.assertIn('"$DEPLOY/local-process.sh" start worker\n', self.source)
        gated = '[[ "$shared_worker" == 0 ]] || "$DEPLOY/local-process.sh" start shared-worker'
        self.assertIn(gated, self.source)
        # No other line starts it: exactly one start of the shared worker, and it is gated.
        starts = [line for line in self.source.splitlines()
                  if 'local-process.sh" start shared-worker' in line]
        self.assertEqual(starts, [gated])
        # The generation record is published for the shared worker only in shared mode.
        self.assertIn('children=(api worker); [[ "$shared_worker" == 0 ]] || children+=(shared-worker)',
                      self.source)

    def test_dedicated_paths_do_not_name_the_shared_worker_entrypoint(self):
        # The only reference to the shared worker outside the decision block is the
        # gated start and the gated generation record above.
        lines = [line for line in self.source.splitlines()
                 if 'shared-worker' in line or 'shared_worker' in line]
        allowed = re.compile(r'shared_worker|shared-worker-main|start shared-worker|children\+=\(')
        for line in lines:
            with self.subTest(line=line):
                self.assertRegex(line, allowed)


class LocalProcessSharedWorker(unittest.TestCase):
    """`local-process.sh` owns the process name and its exact argv."""

    @classmethod
    def setUpClass(cls):
        cls.source = LOCAL_PROCESS.read_text(encoding='utf-8')

    def expected_argv(self, name: str) -> str:
        script = (f'NODE_BIN={NODE_BIN!r}; ROOT={str(ROOT)!r}\n'
                  f'{_between(self.source, "expected() {", "esac; }")}\n'
                  f'expected {name}')
        result = _bash(script, _clean_env())
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_start_status_stop_accept_the_shared_worker(self):
        usage = _between(self.source, 'case "$mode:$name" in', 'exit 2;;')
        for action in ('start', 'status', 'stop'):
            self.assertIn(f'{action}:shared-worker', usage)
        self.assertIn('recover:runtime', usage)

    def test_expected_argv_is_the_shared_worker_entrypoint(self):
        self.assertTrue(WORKER_MAIN.is_file(), 'the shared worker entrypoint must exist')
        argv = self.expected_argv('shared-worker')
        self.assertEqual(argv, f'{NODE_BIN}/node {ROOT}/node_modules/tsx/dist/cli.mjs '
                               f'{ROOT}/apps/control-plane/src/shared-worker-main.ts')
        # api and worker keep their argv, so a dedicated generation is unchanged.
        self.assertEqual(self.expected_argv('api'),
                         f'{NODE_BIN}/node {ROOT}/node_modules/tsx/dist/cli.mjs '
                         f'{ROOT}/apps/control-plane/src/main.ts')
        self.assertEqual(self.expected_argv('worker'),
                         f'{NODE_BIN}/node {ROOT}/node_modules/tsx/dist/cli.mjs '
                         f'{ROOT}/apps/control-plane/src/worker-main.ts')

    def test_start_maps_the_name_to_the_entrypoint_and_gates_on_shared_mode(self):
        self.assertIn('shared-worker) script=shared-worker-main;;', self.source)
        self.assertIn('if [[ "$n" == shared-worker && "$(runtime_tenancy_mode)" != shared ]]; then', self.source)
        # The gate reads the mode through the helper that every script shares, from the
        # same private runtime.env the child would be started from.
        self.assertIn('source "$(dirname "$0")/runtime-tenancy.sh"', self.source)
        self.assertIn('. "$HOME_DIR/runtime.env"', TENANCY.read_text(encoding='utf-8'))

    def test_shared_worker_stop_budget_is_derived_from_the_scheduled_mail_bound(self):
        # A stop waits for the mail in flight; its bound lives in TypeScript and the stop
        # budget in bash, so this keeps the two numbers one decision.
        bound_ms = re.search(r'export const SCHEDULED_MAIL_SEND_TIMEOUT_MS = ([\d_]+);',
                             MAIL_ADAPTER.read_text(encoding='utf-8'))
        self.assertIsNotNone(bound_ms, 'the scheduled mail bound must be a named constant')
        inflight = re.search(r'^SHARED_WORKER_INFLIGHT_SECONDS=(\d+)$', self.source, re.MULTILINE)
        self.assertIsNotNone(inflight)
        self.assertEqual(int(inflight.group(1)) * 1000, int(bound_ms.group(1).replace('_', '')))
        script = (f'STOP_SECONDS=30\n{inflight.group(0)}\n'
                  f'{_between(self.source, "stop_budget() {", "fi; }")}\n'
                  'printf "%s %s %s" "$(stop_budget shared-worker)" "$(stop_budget worker)" "$(stop_budget api)"')
        result = _bash(script, _clean_env())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f'{int(inflight.group(1)) + 30} 30 30')

    def test_generation_records_include_the_shared_worker(self):
        records = _between(self.source, 'RECORD_NAMES=(', ')')
        self.assertIn('shared-worker.pid', records)
        self.assertIn('shared-worker.start', records)
        self.assertIn('shared-worker.generation', records)
        # Stop and status must handle it, otherwise it is started and never supervised.
        self.assertIn('"$state/shared-worker.pid" "$state/shared-worker.start" "$state/shared-worker.generation"',
                      self.source)
        self.assertIn('valid shared-worker || { printf \'Shared worker identity mismatch.', self.source)

    def test_a_dedicated_generation_without_the_record_is_still_complete(self):
        # prevalidate_owners must not require shared-worker.* when it was never written.
        self.assertIn('[[ "$(owner_state shared-worker)" == missing ]] || names="$names shared-worker"',
                      self.source)


class SupervisorUnit(unittest.TestCase):
    """The systemd unit is the deployment file that actually starts the worker."""

    @classmethod
    def setUpClass(cls):
        cls.text = UNIT.read_text(encoding='utf-8')
        cls.sections: dict[str, dict[str, str]] = {}
        section = None
        for line in cls.text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith('#') or stripped.startswith(';'):
                continue
            if stripped.startswith('[') and stripped.endswith(']'):
                section = stripped[1:-1]
                cls.sections[section] = {}
            elif section is not None and '=' in stripped:
                key, value = stripped.split('=', 1)
                cls.sections[section][key.strip()] = value.strip()

    def test_entrypoint_exists_is_executable_and_runs_the_worker_main(self):
        self.assertTrue(ENTRYPOINT.is_file())
        self.assertTrue(os.access(ENTRYPOINT, os.X_OK), 'systemd ExecStart needs an executable file')
        entrypoint = ENTRYPOINT.read_text(encoding='utf-8')
        self.assertIn('apps/control-plane/src/shared-worker-main.ts', entrypoint)
        self.assertIn('LIWAN_TENANCY_MODE', entrypoint)
        self.assertIn('LIWAN_SHARED_RUNTIME_CONFIG', entrypoint)
        self.assertIn('LIWAN_TENANT_REGISTRY_PATH', entrypoint)

    def test_unit_runs_the_shared_entrypoint(self):
        service = self.sections['Service']
        # A unit on a host names the deployment prefix, not this checkout; the tail must
        # still be the repository's own entrypoint.
        self.assertTrue(service['ExecStart'].endswith('/deploy/control-plane/run-shared-worker.sh'),
                        service['ExecStart'])
        self.assertEqual(Path(service['WorkingDirectory']).name, 'current')
        self.assertEqual(service['Type'], 'simple')
        self.assertNotEqual(service.get('User', '').strip(), 'root')
        self.assertIn(service.get('Restart'), ('on-failure', 'always'))
        self.assertIn('KillSignal', service)

    def test_unit_injects_every_required_variable_from_a_private_file(self):
        service = self.sections['Service']
        env_file = Path(service['EnvironmentFile'].lstrip('-'))
        self.assertEqual(env_file, Path('/etc/liwan/shared-worker.env'))
        # The unit comments carry the required names; the EnvironmentFile carries values.
        # LIWAN_CLI_PYTHON is optional (getConfig defaults it), so it is not in this list.
        required = ('LIWAN_TENANCY_MODE', 'LIWAN_SHARED_RUNTIME_CONFIG', 'LIWAN_TENANT_REGISTRY_PATH',
                    'CONTROL_DATABASE_URL', 'CONTROL_INSTALLATION_ID', 'CONTROL_SERVICE_KEY',
                    'LIWAN_CLI_INVENTORY', 'LIWAN_CLI_STATE_DIR', 'LIWAN_REPOSITORY_ROOT')
        for name in required:
            with self.subTest(name=name):
                self.assertIn(name, self.text)
        # Every name getConfig() calls required() on must be covered above.
        config = (ROOT / 'apps' / 'control-plane' / 'src' / 'config.ts').read_text(encoding='utf-8')
        self.assertIn("required('CONTROL_INSTALLATION_ID')", config)
        self.assertIn("required('LIWAN_CLI_INVENTORY')", config)
        self.assertIn("required('LIWAN_CLI_STATE_DIR')", config)
        self.assertIn("required('LIWAN_REPOSITORY_ROOT')", config)
        self.assertIn("required('CONTROL_DATABASE_URL')", config)
        self.assertIn("LIWAN_CLI_PYTHON ?? 'python3'", config)
        for name in required:
            with self.subTest(name=name):
                self.assertIn(name, self.text)
        # No value of a secret is written here.
        self.assertNotRegex(self.text, r'(?m)^(?:Environment=)?[A-Z_]*(?:KEY|SECRET|PASSWORD|TOKEN)=[^\s<]')

    def test_unit_documents_the_install_and_the_health_signal(self):
        self.assertIn('/etc/systemd/system/', self.text)
        self.assertIn('systemctl enable --now liwan-shared-worker', self.text)


def _parse_unit(path: Path) -> dict[str, list[tuple[str, str]]]:
    """Every `Key=value` of a unit file in order, per section (a key may repeat, as SystemCallFilter does)."""
    sections: dict[str, list[tuple[str, str]]] = {}
    section = None
    for line in path.read_text(encoding='utf-8').splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(('#', ';')):
            continue
        if stripped.startswith('[') and stripped.endswith(']'):
            section = stripped[1:-1]
            sections[section] = []
        elif section is not None and '=' in stripped:
            key, value = stripped.split('=', 1)
            sections[section].append((key.strip(), value.strip()))
    return sections


# The directives both services carry (docs: the common sandbox set of the effect boundary).
COMMON_SANDBOX = [
    ('NoNewPrivileges', 'true'), ('PrivateTmp', 'true'), ('ProtectSystem', 'strict'), ('ProtectHome', 'true'),
    ('PrivateDevices', 'true'), ('ProtectKernelTunables', 'true'), ('ProtectKernelModules', 'true'),
    ('ProtectKernelLogs', 'true'), ('ProtectControlGroups', 'true'), ('ProtectClock', 'true'),
    ('ProtectHostname', 'true'), ('ProtectProc', 'invisible'), ('ProcSubset', 'pid'), ('CapabilityBoundingSet', ''),
    ('AmbientCapabilities', ''), ('RestrictNamespaces', 'true'), ('RestrictRealtime', 'true'),
    ('RestrictSUIDSGID', 'true'), ('LockPersonality', 'true'), ('SystemCallArchitectures', 'native'),
    ('SystemCallFilter', '@system-service'), ('SystemCallFilter', '~@privileged'), ('SystemCallErrorNumber', 'EPERM'),
]


class EffectBoundaryUnits(unittest.TestCase):
    """The worker has no docker access; tenant effects run as `liwan-effect`, started per connection by a socket."""

    @classmethod
    def setUpClass(cls):
        cls.worker = _parse_unit(UNIT)
        cls.socket = _parse_unit(EFFECT_SOCKET)
        cls.effect = _parse_unit(EFFECT_UNIT)
        cls.network_socket = _parse_unit(NETWORK_SOCKET)
        cls.network = _parse_unit(NETWORK_UNIT)
        cls.backup_socket = _parse_unit(BACKUP_SOCKET)
        cls.backup = _parse_unit(BACKUP_UNIT)

    @staticmethod
    def values(section: list[tuple[str, str]], key: str) -> list[str]:
        return [value for name, value in section if name == key]

    def test_the_socket_is_root_owned_group_shared_with_the_worker_and_accepts_per_connection(self):
        self.assertEqual([('ListenStream', '/run/liwan-effect.sock'), ('SocketUser', 'root'), ('SocketGroup', 'liwan-worker'),
                          ('SocketMode', '0660'), ('Accept', 'yes'), ('MaxConnections', '8')], self.socket['Socket'])
        self.assertEqual([('WantedBy', 'sockets.target')], self.socket['Install'])

    def test_the_effect_service_runs_the_gate_as_its_own_account_with_the_socket_as_stdio(self):
        service = dict(self.effect['Service'])
        self.assertEqual('liwan-effect', service['User'])
        self.assertEqual('liwan-worker', service['Group'])
        self.assertEqual('docker', service['SupplementaryGroups'])
        self.assertEqual('0077', service['UMask'])
        self.assertEqual('socket', service['StandardInput'])
        self.assertEqual('socket', service['StandardOutput'])
        self.assertEqual('journal', service['StandardError'])
        self.assertEqual('/opt/liwan/current', service['WorkingDirectory'])
        self.assertEqual('/usr/bin/python3 -E -s -B -m tools.shared_saas_lifecycle.effect_gate --scope local', service['ExecStart'])
        self.assertEqual('control-group', service['KillMode'])
        self.assertEqual('90', service['TimeoutStopSec'])
        self.assertEqual('infinity', service['RuntimeMaxSec'])  # the gate ends an effect that stands still (effect_gate.SILENCE_LIMIT)
        self.assertEqual(['docker.service'], self.values(self.effect['Unit'], 'After'))
        self.assertNotIn('Install', self.effect, 'a template instance is started by its socket, never enabled')
        # The gate reads its runtime config from its own environment and the docker client config from a root-owned directory.
        self.assertEqual(['PATH=/usr/bin:/bin', 'HOME=/nonexistent', 'DOCKER_CONFIG=/etc/liwan/docker',
                          'LIWAN_SHARED_RUNTIME_CONFIG=/srv/liwan/control/config/shared-runtime.json'],
                         self.values(self.effect['Service'], 'Environment'))

    def test_the_deletion_kill_switch_is_set_for_the_gate_only_by_an_optional_operator_file(self):
        self.assertEqual(['-/etc/liwan/effect.env'], self.values(self.effect['Service'], 'EnvironmentFile'))
        text = EFFECT_UNIT.read_text(encoding='utf-8')
        # Disabled by default: the unit never names the flag with a value.
        self.assertNotRegex(text, r'(?m)^(?:Environment=)?LIWAN_TENANT_DELETION_ENABLED=')
        self.assertIn('LIWAN_TENANT_DELETION_ENABLED=true', text)  # the header tells the operator what to put in the file

    def test_the_network_socket_is_root_owned_group_shared_with_the_worker_and_accepts_per_connection(self):
        self.assertEqual([('ListenStream', '/run/liwan-effect-network.sock'), ('SocketUser', 'root'), ('SocketGroup', 'liwan-worker'),
                          ('SocketMode', '0660'), ('Accept', 'yes'), ('MaxConnections', '8')], self.network_socket['Socket'])
        self.assertEqual([('WantedBy', 'sockets.target')], self.network_socket['Install'])

    def test_the_network_service_runs_the_same_gate_without_docker_and_in_the_network_scope(self):
        service = dict(self.network['Service'])
        self.assertEqual('liwan-effect', service['User'])
        self.assertEqual('liwan-worker', service['Group'])
        self.assertNotIn('SupplementaryGroups', service)
        # The same gate, told its scope on the command line: the environment cannot set it, and an EnvironmentFile= line cannot change it.
        self.assertEqual('/usr/bin/python3 -E -s -B -m tools.shared_saas_lifecycle.effect_gate --scope network', service['ExecStart'])
        self.assertEqual(dict(self.effect['Service'])['ExecStart'].replace('--scope local', '--scope network'), service['ExecStart'])
        for key in ('UMask', 'StandardInput', 'StandardOutput', 'StandardError', 'WorkingDirectory', 'KillMode', 'TimeoutStopSec'):
            self.assertEqual(dict(self.effect['Service'])[key], service[key], key)
        self.assertEqual('7500', service['RuntimeMaxSec'])  # it only deletes objects and records
        # No docker: nothing orders it after docker, it has no docker client config, and the docker and keyring paths are closed to it.
        self.assertEqual([], self.values(self.network['Unit'], 'After'))
        self.assertEqual([], [v for k, v in self.network['Unit'] if k in ('After', 'Requires', 'Wants', 'BindsTo')])
        self.assertNotIn('Install', self.network, 'a template instance is started by its socket, never enabled')
        self.assertEqual(['PATH=/usr/bin:/bin', 'HOME=/nonexistent', 'LIWAN_SHARED_RUNTIME_CONFIG=/srv/liwan/control/config/shared-runtime.json'],
                         self.values(self.network['Service'], 'Environment'))
        self.assertEqual(['-/etc/liwan/effect.env', '-/etc/liwan/effect-network.env'], self.values(self.network['Service'], 'EnvironmentFile'))
        state = '/srv/liwan/control/state'
        hidden = ' '.join(f'-{state}/{name}' for name in ('reservations', 'credentials', 'classifications', 'restore-effects', 'reconfigure',
                                                         'runtime-gate-history', 'tenant-storage', 'backups', 'restore-registry', 'demo-registry', 'backup-locks'))
        self.assertEqual([f'-/run/docker.sock -/run/containerd -/etc/liwan/backup-keys {hidden}'], self.values(self.network['Service'], 'InaccessiblePaths'))
        text = NETWORK_UNIT.read_text(encoding='utf-8')
        for unit in (self.network, self.effect):
            self.assertNotIn('LIWAN_EFFECT_SCOPE', ' '.join(v for k, v in unit['Service']), 'the scope is a command-line argument, not a variable')
        self.assertNotRegex(text, r'(?m)^(?:Environment=)?(?:LIWAN_TENANT_DELETION_ENABLED|LIWAN_BACKUP_S3_\w+|LIWAN_TELEPHONY_\w+)=')
        self.assertNotIn('DOCKER_CONFIG', [v.split('=')[0] for v in self.values(self.network['Service'], 'Environment')], 'no docker client configuration')

    def test_the_network_service_has_the_common_sandbox_and_fails_closed_on_the_network(self):
        service = self.network['Service']
        for entry in COMMON_SANDBOX:
            with self.subTest(directive=entry):
                self.assertIn(entry, service)
        self.assertIn(('MemoryDenyWriteExecute', 'true'), service)
        # It writes only in the telephony purge's lock directory and the example drill root of effect-network.env.example (init-host.sh creates both,
        # the gate refuses a link in either); the other state directories are hidden above. The drill root's `-` tolerates a host init-host.sh has not reached.
        self.assertEqual(['/srv/liwan/control/state/tenant-telephony -/srv/liwan/control/state/offsite-drill'], self.values(service, 'ReadWritePaths'))
        example = NETWORK_ENV_EXAMPLE.read_text(encoding='utf-8')
        self.assertIn('# LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT=/srv/liwan/control/state/offsite-drill\n', example)
        self.assertEqual(['AF_UNIX AF_INET AF_INET6'], self.values(service, 'RestrictAddressFamilies'))
        # The repository allows loopback only; the bucket's ranges are a host drop-in, so a fresh install reaches nothing else.
        self.assertEqual(['any'], self.values(service, 'IPAddressDeny'))
        self.assertEqual(['localhost'], self.values(service, 'IPAddressAllow'))

    def test_the_backup_socket_belongs_to_the_worker_group_and_takes_one_connection_at_a_time(self):
        self.assertEqual([('ListenStream', '/run/liwan-tenant-backup-now.sock'), ('SocketUser', 'root'), ('SocketGroup', 'liwan-worker'),
                          ('SocketMode', '0660'), ('Accept', 'yes'), ('MaxConnections', '1')], self.backup_socket['Socket'])
        self.assertEqual([('WantedBy', 'sockets.target')], self.backup_socket['Install'])

    def test_the_backup_service_runs_the_same_gate_in_the_backup_scope_with_the_scheduled_backups_files(self):
        service, scheduled = dict(self.backup['Service']), dict(_parse_unit(SCHEDULED_BACKUP_UNIT)['Service'])
        self.assertEqual(dict(self.effect['Service'])['ExecStart'].replace('--scope local', '--scope backup'), service['ExecStart'])
        for key in ('UMask', 'StandardInput', 'StandardOutput', 'StandardError', 'WorkingDirectory', 'KillMode', 'TimeoutStopSec', 'RuntimeMaxSec'):
            self.assertEqual(dict(self.effect['Service'])[key], service[key], key)
        for key in ('EnvironmentFile', 'StateDirectory', 'RuntimeDirectory', 'RuntimeDirectoryMode', 'RuntimeDirectoryPreserve'):
            self.assertEqual(scheduled[key], service[key], key)
        self.assertNotIn('Install', self.backup, 'a template instance is started by its socket, never enabled')
        # The prune key of that shared file never reaches the gate, and no other line sets a lock directory of its own.
        self.assertEqual({'LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY', 'LIWAN_BACKUP_S3_PRUNE_SECRET_KEY'}, set(service['UnsetEnvironment'].split()))
        self.assertNotIn('Environment', service)

    def test_the_backup_service_is_root_without_docker_in_the_common_sandbox(self):
        service = self.backup['Service']
        self.assertFalse({'User', 'Group', 'SupplementaryGroups'} & {key for key, _ in service})
        self.assertEqual(['-/run/docker.sock -/run/containerd'], self.values(service, 'InaccessiblePaths'))
        self.assertEqual(['CAP_DAC_READ_SEARCH'], self.values(service, 'CapabilityBoundingSet'))  # other accounts' files, to read only
        for entry in COMMON_SANDBOX:
            if entry[0] != 'CapabilityBoundingSet':
                with self.subTest(directive=entry):
                    self.assertIn(entry, service)
        for key, value in _parse_unit(SCHEDULED_BACKUP_UNIT)['Service']:  # at least as tight as the scheduled backup
            if key in ('NoNewPrivileges', 'PrivateTmp', 'ProtectHome'):
                self.assertIn((key, value), service)
        self.assertEqual([], self.values(service, 'ReadWritePaths'))  # the state and lock directories only: no report directory
        self.assertNotIn('MemoryDenyWriteExecute', dict(service), 'node reads the registry and needs writable executable memory')
        self.assertEqual(['AF_UNIX AF_INET AF_INET6'], self.values(service, 'RestrictAddressFamilies'))

    def test_the_hidden_state_directories_are_every_gate_state_directory_but_the_ones_the_network_instance_uses(self):
        # The gate's own values, not a pattern over its source: a name added to EFFECT_STATE_DIRS (a constant or a literal) must be hidden here too.
        # `restore-registry` and `demo-registry` are checked by the gate apart from that list (registry_checked).
        names = set(effect_gate.EFFECT_STATE_DIRS) | {'restore-registry', 'demo-registry'}
        used = set(effect_gate.NETWORK_STATE_DIRS)
        hidden = {path.rsplit('/', 1)[1] for value in self.values(self.network['Service'], 'InaccessiblePaths') for path in value.split()
                  if path.startswith('-/srv/liwan/control/state/')}
        # The network instance uses the telephony lock directory and the drill root (it writes in both) and the deletion ledger (it only reads it).
        self.assertEqual({'tenant-telephony', 'offsite-drill', 'deletion-ledger'}, used)
        self.assertEqual(names - used, hidden)
        self.assertNotIn('deletion-ledger', hidden)

    def test_the_network_instance_reads_the_deletion_ledger_and_cannot_write_it(self):
        service = self.network['Service']
        state = '/srv/liwan/control/state/'
        # Written: only the two directories it purges in. The ledger is in no ReadWritePaths= entry, nor under one, and ProtectSystem=strict makes the rest read-only.
        writable = [path.lstrip('-') for value in self.values(service, 'ReadWritePaths') for path in value.split()]
        self.assertEqual([state + name for name in sorted(set(effect_gate.NETWORK_STATE_DIRS) - {'deletion-ledger'})], sorted(writable))
        ledger = state + 'deletion-ledger'
        self.assertFalse([path for path in writable if ledger == path or ledger.startswith(path.rstrip('/') + '/')], 'no writable path covers the ledger')
        self.assertIn(('ProtectSystem', 'strict'), service)
        # It is read-only there but visible: the armed check of its purges reads it.
        self.assertFalse([path for value in self.values(service, 'InaccessiblePaths') for path in value.split() if path.lstrip('-') in (ledger, state.rstrip('/'))])
        # The instance runs the network scope, in which the gate refuses the arm effect (the one writer of the ledger).
        self.assertIn('--scope network', ' '.join(self.values(service, 'ExecStart')))

    def test_the_deletion_ledger_directory_is_created_private_and_documented_for_both_gates(self):
        init_host = (CONTROL / 'init-host.sh').read_text(encoding='utf-8')
        self.assertIn(' deletion-ledger:0700 ', init_host)  # an effect-account directory like the neighbouring state directories
        for unit in (EFFECT_UNIT, NETWORK_UNIT):
            self.assertIn('deletion-ledger', unit.read_text(encoding='utf-8'))
        # The local instance can write the whole state directory; the network instance only reads the ledger.
        self.assertEqual(['/srv/liwan/control/state'], self.values(self.effect['Service'], 'ReadWritePaths'))
        header = EFFECT_UNIT.read_text(encoding='utf-8')
        for name, default in (('ARM_HOURS', '72'), ('ARM_TTL_HOURS', '408'), ('MAX_ARMED', '3')):
            self.assertIn(f'LIWAN_TENANT_DELETION_{name} ({default})', header)

    def test_the_staging_instructions_name_every_path_setting_and_the_verification_shows_both(self):
        # Every InaccessiblePaths= entry starts with `-`, so a staging host that rewrites ReadWritePaths= only ignores the rest without an error.
        header = NETWORK_UNIT.read_text(encoding='utf-8').split('[Unit]')[0]
        self.assertRegex(header, r'rewrites /srv/liwan in LIWAN_SHARED_RUNTIME_CONFIG, ReadWritePaths= AND InaccessiblePaths=')
        self.assertIn('-p InaccessiblePaths -p ReadWritePaths', header)
        bringup = (ROOT / 'docs' / 'operations' / 'environment-bringup.md').read_text(encoding='utf-8')
        row = next(line for line in bringup.splitlines() if line.startswith('| A6.1d |'))
        self.assertIn('-p IPAddressAllow -p IPAddressDeny -p InaccessiblePaths -p ReadWritePaths', row)
        # The migration check comes first and before the release that delivers the units.
        self.assertLess(row.index('(0) FIRST, and BEFORE the release'), row.index('(1) Install'))
        self.assertIn('ReadWritePaths=` AND `InaccessiblePaths=`', row)
        effects = (ROOT / 'docs' / 'operations' / 'tenant-deletion-effects.md').read_text(encoding='utf-8')
        self.assertIn('Do this before the release that delivers this change', effects)

    def test_the_effect_service_has_no_network_secret_and_no_network_instance_effects(self):
        text = EFFECT_UNIT.read_text(encoding='utf-8')
        self.assertNotRegex(text, r'(?m)^(?:Environment=)?(?:LIWAN_BACKUP_S3_\w+|LIWAN_TELEPHONY_\w+)=')
        self.assertEqual(['-/etc/liwan/effect.env'], self.values(self.effect['Service'], 'EnvironmentFile'))

    def test_every_env_example_names_the_network_secrets_only_where_they_belong(self):
        secrets = ('LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY', 'LIWAN_BACKUP_S3_PRUNE_SECRET_KEY', 'LIWAN_TELEPHONY_ADMIN_TOKEN')
        network = NETWORK_ENV_EXAMPLE.read_text(encoding='utf-8')
        names = set(re.findall(r'(?m)^#?\s*(LIWAN_[A-Z0-9_]+)=', network))
        self.assertEqual({'LIWAN_BACKUP_S3_ENDPOINT', 'LIWAN_BACKUP_S3_REGION', 'LIWAN_BACKUP_S3_BUCKET', *secrets[:2],
                          'LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT', 'LIWAN_TELEPHONY_AGENT_URL', 'LIWAN_TELEPHONY_ADMIN_TOKEN'}, names)
        # No value is written for a secret.
        self.assertNotRegex(network, r'(?m)^#?\s*[A-Z_]*(?:KEY|SECRET|TOKEN)=\S')
        worker = (CONTROL / 'shared-worker.env.example').read_text(encoding='utf-8')
        for name in (*secrets, 'LIWAN_TELEPHONY_AGENT_URL', 'LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT'):
            with self.subTest(name=name):
                self.assertNotIn(name, worker)
        self.assertNotRegex(worker, r'LIWAN_BACKUP_S3_')
        for path in (EFFECT_UNIT, NETWORK_UNIT):
            self.assertNotRegex(path.read_text(encoding='utf-8').split('[Unit]')[1], r'(?m)^[^#\n]*LIWAN_BACKUP_S3_PRUNE')
        self.assertNotRegex(BACKUP_UNIT.read_text(encoding='utf-8'), r'(?m)^(?!UnsetEnvironment=)[^#\n]*LIWAN_BACKUP_S3_PRUNE')

    def test_tenant_storage_is_off_by_default_in_the_worker_environment_example(self):
        for name in ('shared-worker.env.example', 'env.production.example'):
            with self.subTest(template=name):
                text = (CONTROL / name).read_text(encoding='utf-8')
                self.assertEqual(['LIWAN_TENANT_STORAGE_ENABLED=false'], re.findall(r'(?m)^LIWAN_TENANT_STORAGE_ENABLED=.*$', text))

    def test_the_effect_service_has_the_common_sandbox_and_its_own_network_and_write_scope(self):
        service = self.effect['Service']
        for entry in COMMON_SANDBOX:
            with self.subTest(directive=entry):
                self.assertIn(entry, service)
        self.assertIn(('MemoryDenyWriteExecute', 'true'), service)
        self.assertEqual(['/srv/liwan/control/state'], self.values(service, 'ReadWritePaths'))
        self.assertEqual(['AF_UNIX AF_INET AF_INET6'], self.values(service, 'RestrictAddressFamilies'))
        self.assertEqual(['any'], self.values(service, 'IPAddressDeny'))
        self.assertEqual(['localhost'], self.values(service, 'IPAddressAllow'))

    def test_the_worker_has_the_common_sandbox_without_docker_and_without_write_exec_denial(self):
        service = self.worker['Service']
        for entry in COMMON_SANDBOX:
            with self.subTest(directive=entry):
                self.assertIn(entry, service)
        self.assertEqual(['0007'], self.values(service, 'UMask'))
        self.assertEqual(['/srv/liwan/control/state /srv/liwan/state/registry'], self.values(service, 'ReadWritePaths'))
        self.assertEqual(['-/run/docker.sock -/run/containerd'], self.values(service, 'InaccessiblePaths'))
        self.assertEqual(['AF_INET AF_INET6 AF_UNIX AF_NETLINK'], self.values(service, 'RestrictAddressFamilies'))
        self.assertNotIn('MemoryDenyWriteExecute', dict(service), 'the V8 JIT needs writable executable memory')
        self.assertIn('Environment=LIWAN_EFFECT_SOCKET=/run/liwan-effect.sock', [f'{k}={v}' for k, v in service])
        self.assertIn('Environment=LIWAN_EFFECT_NETWORK_SOCKET=/run/liwan-effect-network.sock', [f'{k}={v}' for k, v in service])
        self.assertIn('Environment=LIWAN_BACKUP_SOCKET=' + dict(self.backup_socket['Socket'])['ListenStream'], [f'{k}={v}' for k, v in service])
        # Kept as before.
        self.assertIn(('User', 'liwan-worker'), service)
        self.assertIn(('Group', 'liwan-worker'), service)
        self.assertIn(('EnvironmentFile', '/etc/liwan/shared-worker.env'), service)
        self.assertIn(('TimeoutStopSec', '300'), service)

    def test_the_worker_waits_for_the_effect_socket_and_no_longer_requires_docker(self):
        unit = self.worker['Unit']
        self.assertIn(('Requires', 'liwan-effect.socket'), unit)
        self.assertIn('liwan-effect.socket', ' '.join(self.values(unit, 'After')))
        self.assertNotIn('docker', ' '.join(v for k, v in unit if k in ('After', 'Requires', 'Wants', 'BindsTo')))
        # The other two sockets are wanted, not required: a host without one still runs everything but what that instance serves, which then fails closed.
        for socket in ('liwan-effect-network.socket', 'liwan-tenant-backup-now.socket'):
            with self.subTest(socket=socket):
                self.assertIn(socket, ' '.join(self.values(unit, 'After')))
                self.assertIn(socket, ' '.join(self.values(unit, 'Wants')))
                self.assertNotIn(socket, ' '.join(self.values(unit, 'Requires')))

    def test_docker_access_exists_only_on_the_effect_service(self):
        for path in (UNIT, EFFECT_SOCKET, NETWORK_SOCKET, NETWORK_UNIT, BACKUP_SOCKET, BACKUP_UNIT):
            directives = [(k, v) for section in _parse_unit(path).values() for k, v in section]
            with self.subTest(file=path.name):
                self.assertNotIn('SupplementaryGroups', [k for k, _ in directives])
                self.assertEqual([], [d for d in directives if 'docker' in d[1].split()], directives)
        self.assertEqual([('Group', 'liwan-worker')], [(k, v) for k, v in self.network['Service'] if k in ('Group', 'SupplementaryGroups')])
        effect_groups = [(k, v) for k, v in self.effect['Service'] if k in ('Group', 'SupplementaryGroups')]
        self.assertEqual([('Group', 'liwan-worker'), ('SupplementaryGroups', 'docker')], effect_groups)
        self.assertNotIn('shared-worker', EFFECT_UNIT.read_text(encoding='utf-8').split('[Service]')[1])
        self.assertNotIn('liwan-worker', self.values(self.effect['Service'], 'User'))

    def test_the_worker_unit_header_installs_all_five_units(self):
        header = UNIT.read_text(encoding='utf-8').split('[Unit]')[0]
        for name in ('liwan-shared-worker.service', 'liwan-effect.socket', 'liwan-effect@.service',
                     'liwan-effect-network.socket', 'liwan-effect-network@.service'):
            self.assertIn(name, header)
        self.assertIn('systemctl enable --now liwan-effect.socket liwan-effect-network.socket', header)

    def test_the_effect_sockets_are_documented_where_the_code_reads_them(self):
        example = (CONTROL / 'shared-worker.env.example').read_text(encoding='utf-8')
        for name in ('LIWAN_EFFECT_SOCKET', 'LIWAN_EFFECT_NETWORK_SOCKET', 'LIWAN_BACKUP_SOCKET'):
            self.assertRegex(example, rf'(?m)^# {name}=/run/')  # named, and left to the unit


class RunbookNamesTheRealMechanism(unittest.TestCase):
    def test_runbook_names_the_unit_local_runtime_and_the_log_line(self):
        text = RUNBOOK.read_text(encoding='utf-8')
        self.assertIn('deploy/control-plane/liwan-shared-worker.service', text)
        self.assertIn('deploy/control-plane/run-shared-worker.sh', text)
        self.assertIn('status-local.sh', text)
        self.assertIn('commercial_scheduler_tick', text)
        # The scheduler line the runbook tells the operator to watch must exist.
        scheduler = (ROOT / 'apps' / 'control-plane' / 'src' / 'commercial' / 'scheduler.ts').read_text(encoding='utf-8')
        self.assertIn("event: 'commercial_scheduler_tick'", scheduler)


if __name__ == '__main__':
    unittest.main()
