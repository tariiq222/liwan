# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The host's measuring alert checks, run once per start by ``liwan-host-checks.timer``.

``python3 -B -m deploy.host_checks`` runs the checks of ``deploy/alerts.py`` that measure for themselves: the certificate,
the inodes and the PostgreSQL connections once, and the stuck queues, the stuck crons and the unresolved Paymob checkouts for
every tenant the published registry still binds. Each check goes through ``alerts.dispatch``, so a threshold crossed, a check that
cannot measure and a delivery that fails are exactly what the single command already does; this module only decides which
commands run and how their outcomes add up.

Three rules shape it, each with a test that fails when the rule is removed:

* One failing check never stops the others. Every command runs, whatever the outcome of the one before.
* The run ends non-zero when any check did not end well: an alert no channel delivered, a check that could not measure, a tenant
  list or binding that could not be read. A clean run exits 0 and only then calls the optional heartbeat address.
* No alert channel configured is a refusal at the start (exit 2 and a line on stderr), never a run that measures and tells nobody.

Environment (names only; see ``host-checks.env.example``): LIWAN_HOST_CHECKS_HOST and LIWAN_HOST_CHECKS_TLS_HOST and
LIWAN_HOST_CHECKS_INODES_PATH (required), LIWAN_HOST_CHECKS_TLS_PORT / _PSQL / _HEARTBEAT_URL (optional), LIWAN_TENANT_REGISTRY_PATH
(the registry the backup reads), the ``PG*`` variables ``psql`` connects with, and the LIWAN_ALERT_* channels of ``alerts.py``.
The heartbeat address is a secret: it is never printed and never part of an alert.

Exit codes: 0 every check ended well, 1 at least one did not (or the heartbeat call failed), 2 refused (configuration).
"""
from __future__ import annotations

import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING

from deploy import alerts
from deploy.backup import cli
from deploy.backup.errors import BackupError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2
HEARTBEAT_TIMEOUT_SECONDS = 30

ENV_HOST = 'LIWAN_HOST_CHECKS_HOST'
ENV_TLS_HOST = 'LIWAN_HOST_CHECKS_TLS_HOST'
ENV_TLS_PORT = 'LIWAN_HOST_CHECKS_TLS_PORT'
ENV_INODES_PATH = 'LIWAN_HOST_CHECKS_INODES_PATH'
ENV_PSQL = 'LIWAN_HOST_CHECKS_PSQL'
ENV_HEARTBEAT_URL = 'LIWAN_HOST_CHECKS_HEARTBEAT_URL'

REASON_TENANT_LIST = 'the list of tenants could not be read'
REASON_TENANT_BINDING = 'the database of the tenant could not be read from the registry'
TARGET_REGISTRY = 'tenant-registry'


class ConfigError(Exception):
    """The environment does not say what to measure."""


class HeartbeatError(Exception):
    """The heartbeat address did not answer; the text never carries the address."""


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
        def value(name: str) -> str | None:
            return env.get(name, '').strip() or None

        missing = [name for name in (ENV_HOST, ENV_TLS_HOST, ENV_INODES_PATH) if value(name) is None]
        if missing:
            raise ConfigError(f'{" and ".join(missing)} {"is" if len(missing) == 1 else "are"} not set')
        heartbeat_url = value(ENV_HEARTBEAT_URL)
        if heartbeat_url is not None and urllib.parse.urlsplit(heartbeat_url).scheme != 'https':
            raise ConfigError(f'{ENV_HEARTBEAT_URL} is not an https address')
        port = value(ENV_TLS_PORT)
        if port is not None and not port.isdigit():
            raise ConfigError(f'{ENV_TLS_PORT} is not a port number')
        return cls(host=value(ENV_HOST), tls_host=value(ENV_TLS_HOST),
                   tls_port=int(port) if port is not None else alerts.DEFAULT_TLS_PORT,
                   inodes_path=value(ENV_INODES_PATH), psql=value(ENV_PSQL), heartbeat_url=heartbeat_url)

    def psql_arguments(self) -> list[str]:
        return ['--psql', self.psql] if self.psql else []

    def host_commands(self) -> list[list[str]]:
        """The three checks of the host itself, each run once."""
        return [
            ['tls_expiring', '--host', self.tls_host, '--port', str(self.tls_port)],
            ['inodes_high', '--host', self.host, '--path', self.inodes_path],
            ['db_connections_high', '--host', self.host, *self.psql_arguments()],
        ]

    def tenant_commands(self, database: str) -> list[list[str]]:
        """The checks of one tenant database."""
        return [[event.value.name, '--database', database, *self.psql_arguments()]
                for event in alerts.TENANT_CHECKS]


def send_heartbeat(url: str) -> None:
    """Call the heartbeat address once; any answer that is not a success raises, without the address."""
    try:
        with urllib.request.urlopen(url, timeout=HEARTBEAT_TIMEOUT_SECONDS):  # noqa: S310 (https is enforced above)
            pass
    except (urllib.error.URLError, OSError) as error:
        raise HeartbeatError(f'the heartbeat call failed ({type(error).__name__})') from error


def run(config: HostChecksConfig, dispatch: Callable[[list[str]], alerts.Outcome], *,
        tenants: Callable[[], list[str]] = cli.registry_tenants,
        binding: Callable[[str], dict[str, object]] = cli.registry_binding,
        heartbeat: Callable[[str], None] = send_heartbeat) -> int:
    """Run every check, and call the heartbeat only when all of them ended well."""
    failures = 0

    def check(argv: list[str]) -> None:
        nonlocal failures
        if dispatch(argv).code != alerts.EXIT_OK:
            failures += 1

    def could_not_run(check_code: str, target: str, reason: str) -> None:
        nonlocal failures
        failures += 1
        sys.stderr.write(f'host-checks: {check_code} {target}: {reason}\n')
        dispatch(['check_failed', '--check', check_code, '--target', target, '--reason', reason])

    for argv in config.host_commands():
        check(argv)
    try:
        registered = tenants()
    except BackupError:
        could_not_run('tenant_list', TARGET_REGISTRY, REASON_TENANT_LIST)
        registered = []
    for tenant in registered:
        try:
            database = str(binding(tenant)['database'])
        except BackupError:
            could_not_run('tenant_binding', tenant, REASON_TENANT_BINDING)
            continue
        for argv in config.tenant_commands(database):
            check(argv)

    if failures:
        sys.stderr.write(f'host-checks: {failures} check(s) did not end well\n')
        return EXIT_FAILED
    if config.heartbeat_url is None:
        return EXIT_OK
    try:
        heartbeat(config.heartbeat_url)
    except HeartbeatError as error:
        sys.stderr.write(f'host-checks: {error}\n')
        return EXIT_FAILED
    return EXIT_OK


def main(env: Mapping[str, str] | None = None, *, dispatch: Callable[[list[str]], alerts.Outcome] | None = None) -> int:
    environment = env if env is not None else os.environ
    try:
        # Refused before anything is measured: a run that finds a problem and has nobody to tell must fail, not pass.
        alerts.AlertConfig.from_environment(environment).build_notifier_set()
        config = HostChecksConfig.from_environment(environment)
    except (alerts.AlertError, ConfigError) as error:
        sys.stderr.write(f'host-checks: {error}\n')
        return EXIT_REFUSED
    send = dispatch if dispatch is not None else lambda argv: alerts.dispatch(argv, env=environment)
    return run(config, send)


if __name__ == '__main__':
    raise SystemExit(main())
