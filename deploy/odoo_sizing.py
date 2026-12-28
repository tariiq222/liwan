# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The production Odoo sizing plan for one application server, computed, never typed in.

One fact lives here: how many Odoo processes, connections and mebibytes a box
may spend, given the box and the stated assumptions. The plan is a pure
function of those inputs, so it can be recomputed for a smaller staging box or
a larger future server, and its stated invariants are checked before it is
returned. The rendered settings are applied by ``deploy/stack/compose.yml`` and ``deploy/stack/odoo.conf.template`` (rendered by ``deploy/stack/render.py``);
``docs/operations/odoo-sizing.md`` records the arithmetic and the assumptions.

Assumptions that are measurements or policies, not arithmetic, are named
constants with their origin: Odoo's own worker formula, its default 128-connection
pool, and the plan's own memory reality checks. Nothing here is a secret: the
fragment carries no credentials and no host name.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from typing import Sequence

# Odoo's documented worker formula: (CPU * 2) + 1.
WORKERS_PER_CPU_FORMULA = 2
WORKERS_FORMULA_OFFSET = 1
# Odoo's default pool per process is 64 connections; two processes' worth is already
# more than a shared box's PostgreSQL should serve, so the plan sets it explicitly.
ODOO_DEFAULT_DB_MAXCONN = 64
# PostgreSQL keeps superuser_reserved_connections (default 3) plus monitoring and an
# operator's psql session out of max_connections.
POSTGRES_RESERVED_CONNECTIONS = 20
# The reserve kept free between pgbouncer's server connections and PostgreSQL's
# max_connections: room for one whole default Odoo pool of a new process, so a
# restart or a second app server is not refused for lack of a connection.
POSTGRES_HEADROOM_CONNECTIONS = 2 * ODOO_DEFAULT_DB_MAXCONN
# Memory the finished plan must still leave to the box, so a measurement error in
# one assumption does not become an out-of-memory kill.
MEMORY_RESERVE_MIB = 1024
# A worker that crosses the soft limit is recycled; the hard limit is the ceiling
# Odoo enforces per process before it becomes a memory risk to the box. The plan
# reasons in MiB; Odoo's limit_memory_* options take bytes, so rendering converts.
BYTES_PER_MIB = 1024 * 1024
LIMIT_MEMORY_SOFT_MIB = 640
LIMIT_MEMORY_HARD_MIB = 800
# Odoo 19 prefork starts one gevent (longpolling/websocket) process besides the workers and the cron
# threads (`odoo/service/server.py:944-948`). Named assumption: with `limit_memory_hard_gevent` unset its memory ceiling
# falls back to `limit_memory_hard`, so the plan budgets it at the worker's hard limit.
ODOO_GEVENT_PROCESSES = 1
# That process takes its pool size from `db_maxconn_gevent` and falls back to `db_maxconn` when it is unset
# (`odoo/sql_db.py:823`), so the plan sets it. One connection is held for good by `LISTEN imbus`
# (`addons/bus/models/bus.py:240`); the rest serve the bus polls and websocket requests.
GEVENT_LISTEN_CONNECTIONS = 1
GEVENT_WORKING_CONNECTIONS = 7
ODOO_DB_MAXCONN_GEVENT = GEVENT_LISTEN_CONNECTIONS + GEVENT_WORKING_CONNECTIONS
# The AI service connects to PostgreSQL directly, not through pgbouncer. One process keeps at most 32 tenant pools of 5
# connections open: `MAX_STATE_CONNECTIONS` in `apps/ai-service/src/liwan_ai_service/tenant_state.py`, mirrored here
# because `deploy/` imports no app package; `test_odoo_sizing.py` reads that file and fails when the two differ.
AI_STATE_CONNECTIONS_PER_PROCESS = 160
# Processes that hold the tenant pools at once. The long-lived service counts. The scheduled retention cleanup
# (`python -m liwan_ai_service.cleanup`) builds its own pools too, but counting it as well (2) at the plan's 10 MiB per
# backend takes a box down by about a worker and a pool of tenants, so it stays outside the default by the owner's
# decision (2026-12-07); the cleanup then borrows the connection headroom while it runs.
AI_STATE_PROCESSES = 1
# One application server's Odoo-side ceiling: nine workers + 2 cron threads at 8 connections each (the most one instance runs), plus the
# gevent process's pool, shared with the runtime gate in deploy/shared/validate_odoo_config.py
# (MAX_ODOO_CLIENT_CONNECTIONS).
MAX_ODOO_CLIENT_CONNECTIONS = 96
# The database that serves `LISTEN imbus` and `cron_trigger` notifications: one long-lived session per Odoo process
# that listens, which transaction pooling cannot keep.
PGBOUNCER_SESSION_DATABASE = 'postgres'
PGBOUNCER_SESSION_POOL_MODE = 'session'
PGBOUNCER_TRANSACTION_POOL_MODE = 'transaction'
# The smallest PostgreSQL plan worth running: one backend per cron and worker
# process plus the reserve, so a probe never asks for a pool nobody can hold.
MIN_PG_BACKENDS = 20
# The smallest reserve pool pgbouncer is given beside a per-database pool that leaves room for it under the ceiling.
PGBOUNCER_MIN_RESERVE_POOL_SIZE = 2
# The reserve pool is this fraction (one over it) of the per-database pool.
PGBOUNCER_RESERVE_POOL_DIVISOR = 4
# The connection of a tenant's pool left for a storage ledger writer while every other connection stays pinned.
LEDGER_WRITER_PROGRESS_CONNECTIONS = 1
# An Odoo cron thread pins two tenant connections for a whole job: `cron_cr`, which holds the job row lock, and `job_cr`
# (`odoo/addons/base/models/ir_cron.py`).
CRON_PINNED_CONNECTIONS = 2
# Odoo's registry cache holds `limit_memory_soft / 15` registries per instance (`odoo/service/server.py:1556-1562`), so
# one Odoo pool keeps at most that many tenant databases loaded without evicting one it must load again. This is the
# per-pool ceiling and the single place the number exists: `deploy/release/pools.py` reads it for `LIWAN_TENANT_CAPACITY`
# and this plan's default assumption reads `DEFAULT_TENANT_CAPACITY` here. 40 is the owner's default.
ODOO_REGISTRY_MIB = 15
TENANT_CAPACITY_CEILING = LIMIT_MEMORY_SOFT_MIB // ODOO_REGISTRY_MIB
DEFAULT_TENANT_CAPACITY = 40
# The kill order when the host runs out of memory: the kernel kills the highest `oom_score_adj` first. PostgreSQL is
# protected (negative, last); the services without a score (`web`, `proxy`, `guard`, `tiktok-relay` and the rest) come next;
# live Odoo and its one-off runs are 500 (a worker that dies is restarted by the Odoo master); the four services at
# `OPTIONAL_SERVICE_OOM_SCORE_ADJ` go first.
# `deploy/stack/compose.yml` and `deploy/control-plane/compose.production.yml` carry these values; a test reads them.
DATABASE_OOM_SCORE_ADJ = -900
ODOO_OOM_SCORE_ADJ = 500
# At least two HTTP workers: one worker cannot serve a request while another waits on a long one, and the web tier's
# session-check concurrency (`max(1, workers // 2)`) needs a second worker to leave capacity for real requests.
MIN_HTTP_WORKERS = 2
# Web and guard admission defaults and buffer bounds, mirrored from:
# - `DEFAULT_POOL_LIMITS` in `apps/web/server/utils/bufferAdmission.mjs`
# - `MAX_REQUEST` and `MAX_RESPONSE` in `apps/web/server/utils/tenantTransport.ts`
# - the session body queues (`acquireExternalBody`, `acquireInternalBody`) and 16 MiB bound in `deploy/shared/guard.mjs`
# `deploy/` imports no app package, so `test_odoo_sizing.py` reads those source files and fails when any mirrored number drifts.
WEB_DEFAULT_POOL_LIMITS: dict[str, tuple[int, int]] = {
    'session': (4, 64),
    'public': (2, 16),
    'booking': (2, 16),
    'integration': (2, 16),
    'heavy': (2, 8),
    'pdf': (1, 4),
}
WEB_MAX_REQUEST_MIB = 16
WEB_MAX_RESPONSE_MIB = 32
GUARD_MAX_REQUEST_MIB = 16
# `guard.mjs` owns two full-body (16 MiB) session queues (`acquireExternalBody` and `acquireInternalBody`);
# its third session queue (`acquireDemoBody`) is bounded by `DEMO_BODY_LIMIT` (8 KiB) and is negligible.
GUARD_FULL_BODY_QUEUES = 2
# Minimum Node.js runtime headroom kept inside the container limit on top of worst-case admission buffers:
# 128 MiB for the bare `node:http` guard process (4 session credits = 128 MiB buffers fit a 256 MiB container, while
# 7 credits = 224 MiB buffers require raising the limit to 384 MiB) and 256 MiB for the Nuxt/Nitro web process
# (all six pools' active credits: session plus the five default pools).
GUARD_RUNTIME_HEADROOM_MIB = 128
WEB_RUNTIME_HEADROOM_MIB = 256
# Session pool sizing from Odoo HTTP workers: keep two workers outside the session pool for probes/health/non-session
# traffic, never below the 4-active code default, with 16 queued slots per active credit (the 4 -> 64 default ratio).
WEB_SESSION_POOL_WORKER_RESERVE = 2
WEB_SESSION_POOL_MIN_ACTIVE = WEB_DEFAULT_POOL_LIMITS['session'][0]
WEB_SESSION_POOL_QUEUED_PER_ACTIVE = WEB_DEFAULT_POOL_LIMITS['session'][1] // WEB_DEFAULT_POOL_LIMITS['session'][0]
WEB_SESSION_POOL_ACTIVE_KEY = 'NUXT_ODOO_POOL_SESSION_ACTIVE'
WEB_SESSION_POOL_QUEUED_KEY = 'NUXT_ODOO_POOL_SESSION_QUEUED'
WEB_SESSION_CHECK_CONCURRENCY_KEY = 'NUXT_SESSION_CHECK_CONCURRENCY'
# `maintenance_work_mem` is a setting, not a reservation: autovacuum workers allocate it lazily, up to the setting, and
# tenant databases at this scale rarely reach it, so the plan has no separate line for them. The bound is the database
# container limit, rounded up to a whole GiB and counted as written. How far autovacuum really goes is UNMEASURED: the
# capacity drill (H12) measures it.
MAINTENANCE_WORK_MEM_MIB = 256

# Every service of the two compose files is classified here, and `deploy/test_odoo_sizing.py` fails when a service is
# in no group or a group names a service that does not exist. The limits below are ASSUMPTIONS, not measurements:
# drill H12 measures the real footprint of each and corrects them. Nothing enforces capacity when a customer is created yet.
DEPLOY_DIRECTORY = Path(__file__).resolve().parent
STACK_COMPOSE = DEPLOY_DIRECTORY / 'stack' / 'compose.yml'
STACK_CADDYFILE = DEPLOY_DIRECTORY / 'stack' / 'Caddyfile'
CONTROL_PLANE_COMPOSE = DEPLOY_DIRECTORY / 'control-plane' / 'compose.production.yml'
# Measured on the proxy image on 2026-12-25: per-key overhead of a caddy-ratelimit ring buffer in bytes.
PROXY_ZONE_KEY_BYTES = 760
# Measured on the proxy image on 2026-12-25: per-event storage of a caddy-ratelimit ring buffer in bytes.
PROXY_ZONE_EVENT_BYTES = 30
# Measured on the proxy image on 2026-12-25: Caddy base footprint in MiB (about 13 MiB, budgeted as 16 MiB).
PROXY_BASE_MIB = 16
# Chosen: Go heap soft limit (GOMEMLIMIT) share of the proxy container memory limit.
PROXY_GOMEMLIMIT_SHARE = Fraction(7, 8)
# Chosen: proxy container memory limit rounding step in MiB.
PROXY_LIMIT_STEP_MIB = 64
# Client-address budgets across all Caddyfile and mounted commercial-snippet rate zones per box profile.
DEFAULT_PROXY_ADDRESS_BUDGET = 1000
E5_PROXY_ADDRESS_BUDGET = 4000
STAGING_PROXY_ADDRESS_BUDGET = 750
PROXY_MEM_LIMIT_KEY = 'LIWAN_PROXY_MEM_LIMIT'
PROXY_GOMEMLIMIT_KEY = 'LIWAN_PROXY_GOMEMLIMIT'
COMMERCIAL_CADDY_DIR = '/etc/caddy/commercial'
COMMERCIAL_CADDY_MOUNT_PREFIX = COMMERCIAL_CADDY_DIR + '/'
# Long-running containers whose `mem_limit` is a literal in a compose file: the reservation reads that number, so the
# limit and the reservation are one fact. `control-worker` is not here: it is off in shared mode (dedicated mode only).
STEADY_COMPOSE_LIMITED = (
    ('control-db', CONTROL_PLANE_COMPOSE),
    ('control-api', CONTROL_PLANE_COMPOSE),
    ('vendor-console', CONTROL_PLANE_COMPOSE),
    ('odoo-mail', STACK_COMPOSE),
)
# `control-migrate` (before the control API starts) and `control-admin` (`docker compose run --rm`) are one-shot jobs
# that run one at a time and exit: the plan reserves the largest of them once.
ONE_SHOT_CONTAINERS = ('control-migrate', 'control-admin')
DEDICATED_MODE_ONLY = ('control-worker',)
# The three containers whose limit the plan derives from the worker, connection and edge rate-zone formulas below.
PLAN_DERIVED_SERVICES = ('odoo', 'db', 'proxy')


@dataclass(frozen=True)
class PlanService:
    """A container whose memory limit the plan sets: the one table the reservation, the memory table and the compose
    variables are all built from. ``runs`` says when it is on the host: always, with the ``ai`` profile, with the
    ``web_egress`` assumption, with the named optional service (``OPTIONAL_SERVICES``, selected by ``LIWAN_SIZING_SERVICES``; see the comment below)."""

    name: str
    field: str
    variable: str
    runs: str = 'always'


PLAN_SERVICES = (
    PlanService('guard', 'guard_mib', 'LIWAN_GUARD_MEM_LIMIT'),
    PlanService('web', 'web_rss_mib', 'LIWAN_WEB_MEM_LIMIT'),
    PlanService('pgbouncer', 'pgbouncer_mib', 'LIWAN_PGBOUNCER_MEM_LIMIT'),
    PlanService('odoo-egress', 'egress_mib', 'LIWAN_EGRESS_MEM_LIMIT'),
    PlanService('web-egress', 'egress_mib', 'LIWAN_EGRESS_MEM_LIMIT', 'web-egress'),
    PlanService('ai', 'ai_mib', 'LIWAN_AI_MEM_LIMIT', 'ai'),
    PlanService('ai-egress', 'egress_mib', 'LIWAN_EGRESS_MEM_LIMIT', 'ai'),
    PlanService('tiktok-relay', 'tiktok_relay_mib', 'LIWAN_TIKTOK_RELAY_MEM_LIMIT', 'tiktok'),
    PlanService('tenant-storage', 'tenant_storage_mib', 'LIWAN_TENANT_STORAGE_MEM_LIMIT', 'tenant-storage'),
    PlanService('tenant-storage-egress', 'egress_mib', 'LIWAN_EGRESS_MEM_LIMIT', 'tenant-storage'),
    PlanService('restore-db', 'restore_db_mib', 'LIWAN_RESTORE_DB_MEM_LIMIT', 'restore'),
    PlanService('restore-odoo', 'restore_odoo_mib', 'LIWAN_RESTORE_ODOO_MEM_LIMIT', 'restore'),
)
# The services the plan reserves only when the shared env file names them in `LIWAN_SIZING_SERVICES` (comma separated,
# empty by default), and the Assumptions field each name turns on. One explicit key, because nothing else says what runs:
# `tenant-storage` is enabled by `LIWAN_TENANT_STORAGE_ENABLED=true` in the worker's env file and its effect starts it with
# no profile flag; `tiktok-relay` is started by hand with `--profile tiktok`; the restore services are started by the
# restore effects with `--profile restore` (`tools/shared_saas_lifecycle/odoo_backup.py:360`) and are
# `restart: unless-stopped`, so nothing stops them afterwards (only the bring-up's manual `down`). An operator who runs
# one of them adds its name to the key; otherwise it runs outside the plan.
SIZING_SERVICES_KEY = 'LIWAN_SIZING_SERVICES'
OPTIONAL_SERVICES = {'tiktok': 'tiktok_relay', 'tenant-storage': 'tenant_storage', 'restore': 'restore_slot'}
# The limits of all of them are in compose in every case. The 800 score is carried by `restore-db`, `restore-odoo`,
# `tenant-storage` and `tenant-storage-egress` only (retryable work, not a live customer path) and is static: they are
# killed first whether or not `LIWAN_SIZING_SERVICES` reserves them, and never PostgreSQL. A restore therefore can itself
# be killed under pressure, which bears on the RTO. `tiktok-relay` carries no score: it serves a customer channel and
# killing it frees at most its 256 MiB.
OPTIONAL_SERVICE_OOM_SCORE_ADJ = 800
_SERVICE_LINE = re.compile(r'^  ([A-Za-z0-9_-]+):\s*$')
_MEM_LIMIT_LINE = re.compile(r'^    mem_limit:\s*(\d+)([mg])\s*$')
_VOLUMES_LINE = re.compile(r'^    volumes:\s*(?:#.*)?$')
_INLINE_VOLUMES_LINE = re.compile(r'^    volumes:\s*[^\s#]')
_SERVICE_PROPERTY_LINE = re.compile(r'^    [A-Za-z0-9_-]+:')
_SHORT_COMMERCIAL_VOLUME = re.compile(
    r'^      -\s+["\']?(.+?):(/etc/caddy/commercial/[^:\s"\']+)(?::[^\s"\']+)?["\']?\s*$'
)
_LONG_VOLUME_START = re.compile(r'^      -\s+([a-z_]+):\s+(.+?)(?:\s+#.*)?\s*$')
_LONG_VOLUME_FIELD = re.compile(r'^        ([a-z_]+):\s+(.+?)(?:\s+#.*)?\s*$')
_RATE_LIMIT_OPEN = re.compile(r'^rate_limit(?:\s+[^\s{]+)?\s*\{$')
_RATE_ZONE_OPEN = re.compile(r'^zone\s+(\S+)\s*\{$')
_BLOCK_OPEN = re.compile(r'(?:^|\s)\{$')

# A1.Flex shapes Oracle publishes. The Jeddah 4/24 one was the production box and is the default profile until its host is retired.
BOX_JEDDAH_A1 = 'VM.Standard.A1.Flex 4 OCPU / 24 GB (Jeddah, production)'


class SizingError(Exception):
    """The inputs or the resulting plan are not safe to run."""


@dataclass(frozen=True)
class RateZone:
    """One ``caddy-ratelimit`` zone parsed from ``deploy/stack/Caddyfile`` or a mounted commercial snippet."""

    name: str
    events: int
    window: str


def _merge_rate_zones(zones: Sequence[RateZone]) -> tuple[RateZone, ...]:
    """Deduplicate identical zone declarations and refuse conflicting declarations for the same zone name."""
    seen: dict[str, RateZone] = {}
    for zone in zones:
        existing = seen.get(zone.name)
        if existing is None:
            seen[zone.name] = zone
        elif existing != zone:
            raise SizingError(
                f'rate_limit zone {zone.name!r} declared with conflicting settings: '
                f'events={existing.events} window={existing.window} vs '
                f'events={zone.events} window={zone.window}'
            )
    return tuple(seen.values())


def _strip_caddy_comment(line: str) -> str:
    """Strip a Caddyfile ``#`` comment outside double quotes."""
    in_quotes = False
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
            continue
        if char == '\\' and in_quotes:
            escaped = True
        elif char == '"':
            in_quotes = not in_quotes
        elif char == '#' and not in_quotes and (index == 0 or line[index - 1].isspace()):
            return line[:index]
    return line


def parse_rate_zones(text: str, *, require_zones: bool = True) -> tuple[RateZone, ...]:
    """Parse every ``rate_limit`` ``zone`` block (name, ``events``, ``window``) from Caddyfile text."""
    zones: list[RateZone] = []
    rate_limit_depth = 0
    zone_name: str | None = None
    zone_depth = 0
    zone_events: int | None = None
    zone_window: str | None = None
    for number, raw in enumerate(text.splitlines(), 1):
        line = _strip_caddy_comment(raw).strip()
        if not line:
            continue
        if rate_limit_depth == 0:
            if _RATE_LIMIT_OPEN.match(line):
                rate_limit_depth = 1
            continue
        if zone_name is None:
            if line == '}':
                rate_limit_depth -= 1
                continue
            matched = _RATE_ZONE_OPEN.match(line)
            if matched:
                zone_name = matched.group(1)
                zone_depth = 1
                zone_events = None
                zone_window = None
                rate_limit_depth += 1
                continue
            if _BLOCK_OPEN.search(line):
                rate_limit_depth += 1
            continue
        if line == '}':
            zone_depth -= 1
            rate_limit_depth -= 1
            if zone_depth == 0:
                if zone_events is None:
                    raise SizingError(f'rate_limit zone {zone_name!r} has no events directive')
                if zone_window is None:
                    raise SizingError(f'rate_limit zone {zone_name!r} has no window directive')
                zones.append(RateZone(name=zone_name, events=zone_events, window=zone_window))
                zone_name = None
            continue
        if _BLOCK_OPEN.search(line):
            zone_depth += 1
            rate_limit_depth += 1
            continue
        if zone_depth == 1:
            parts = line.split()
            if parts[0] == 'events':
                if len(parts) != 2 or not (parts[1].isascii() and parts[1].isdigit()) or int(parts[1]) <= 0:
                    raise SizingError(f'line {number}: rate_limit zone {zone_name!r} has invalid events')
                if zone_events is not None:
                    raise SizingError(f'line {number}: rate_limit zone {zone_name!r} sets events more than once')
                zone_events = int(parts[1])
            elif parts[0] == 'window':
                if len(parts) != 2:
                    raise SizingError(f'line {number}: rate_limit zone {zone_name!r} has invalid window')
                if zone_window is not None:
                    raise SizingError(f'line {number}: rate_limit zone {zone_name!r} sets window more than once')
                zone_window = parts[1]
    if rate_limit_depth != 0 or zone_name is not None:
        raise SizingError('unclosed rate_limit block in Caddyfile')
    if require_zones and not zones:
        raise SizingError('no rate_limit zone found in Caddyfile')
    return _merge_rate_zones(zones)


def _unquote_yaml_scalar(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        return text[1:-1]
    return text


def _refuse_uncountable_mount(volume: str) -> None:
    raise SizingError(
        f'proxy volume {volume!r} mounts {COMMERCIAL_CADDY_DIR} in a form whose rate_limit zones cannot be counted: '
        f'mount each snippet file under {COMMERCIAL_CADDY_MOUNT_PREFIX} by its own path'
    )


def _collect_commercial_mount(entry: dict[str, str], sources: list[str]) -> None:
    target = _unquote_yaml_scalar(entry.get('target', ''))
    if target.rstrip('/') == COMMERCIAL_CADDY_DIR:
        _refuse_uncountable_mount(target)
    if not target.startswith(COMMERCIAL_CADDY_MOUNT_PREFIX):
        return
    source = _unquote_yaml_scalar(entry.get('source', ''))
    if not source:
        raise SizingError(f'commercial Caddy mount for {target!r} has no source path')
    sources.append(source)


def compose_commercial_caddy_snippets(
    compose_path: Path = STACK_COMPOSE,
    *,
    base_dir: Path | None = None,
) -> tuple[Path, ...]:
    """Host paths of every snippet file mounted under ``/etc/caddy/commercial/`` on ``proxy`` in ``compose_path``."""
    sources: list[str] = []
    in_services = False
    service: str | None = None
    in_volumes = False
    current_entry: dict[str, str] | None = None

    def flush_entry() -> None:
        nonlocal current_entry
        if current_entry is not None:
            _collect_commercial_mount(current_entry, sources)
            current_entry = None

    for line in compose_path.read_text(encoding='utf-8').splitlines():
        if line.startswith('services:'):
            flush_entry()
            in_services, service, in_volumes = True, None, False
            continue
        if line and not line[0].isspace() and not line.startswith('#'):
            flush_entry()
            in_services, service, in_volumes = False, None, False
            continue
        if not in_services:
            continue
        named = _SERVICE_LINE.match(line)
        if named:
            flush_entry()
            service = named.group(1)
            in_volumes = False
            continue
        if service != 'proxy':
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        if _INLINE_VOLUMES_LINE.match(line):
            raise SizingError(
                f'proxy sets its volumes inline ({stripped!r}), so the rate_limit zones they mount cannot be counted: '
                'write one volume per line'
            )
        if _VOLUMES_LINE.match(line):
            flush_entry()
            in_volumes = True
            continue
        if in_volumes and _SERVICE_PROPERTY_LINE.match(line):
            flush_entry()
            in_volumes = False
            continue
        if not in_volumes:
            continue
        short_match = _SHORT_COMMERCIAL_VOLUME.match(line)
        if short_match:
            flush_entry()
            sources.append(short_match.group(1))
            continue
        long_start = _LONG_VOLUME_START.match(line)
        if long_start:
            flush_entry()
            current_entry = {long_start.group(1): long_start.group(2)}
            continue
        if line.startswith('      -'):
            if COMMERCIAL_CADDY_DIR in line:
                _refuse_uncountable_mount(stripped)
            flush_entry()
            continue
        long_field = _LONG_VOLUME_FIELD.match(line)
        if long_field and current_entry is not None:
            current_entry[long_field.group(1)] = long_field.group(2)
    flush_entry()

    root = compose_path.resolve().parent.parent if base_dir is None else base_dir
    paths: list[Path] = []
    for source in sources:
        if '${' in source:
            raise SizingError(f'commercial Caddy snippet mount uses an unresolved variable: {source!r}')
        resolved = (root / source).resolve()
        if not resolved.is_file():
            raise SizingError(f'mounted commercial Caddy snippet does not exist: {resolved}')
        paths.append(resolved)
    return tuple(paths)


def caddyfile_rate_zones(
    path: Path = STACK_CADDYFILE,
    compose_path: Path | None = STACK_COMPOSE,
) -> tuple[RateZone, ...]:
    """Read the rate-limit zones declared in ``deploy/stack/Caddyfile`` and every snippet mounted under
    ``/etc/caddy/commercial/`` in ``deploy/stack/compose.yml``."""
    zones = list(parse_rate_zones(path.read_text(encoding='utf-8')))
    if compose_path is not None:
        for snippet in compose_commercial_caddy_snippets(compose_path):
            zones.extend(parse_rate_zones(snippet.read_text(encoding='utf-8'), require_zones=False))
    return _merge_rate_zones(zones)


def proxy_bytes_per_address(zones: Sequence[RateZone]) -> int:
    """Memory in bytes one client address uses across every declared rate zone."""
    _require(bool(zones), 'no rate_limit zone found')
    return sum(PROXY_ZONE_KEY_BYTES + PROXY_ZONE_EVENT_BYTES * zone.events for zone in zones)


def compute_proxy_memory(address_budget: int, bytes_per_address: int) -> tuple[int, int]:
    """Return ``(proxy_mib, gomemlimit_mib)`` from the address budget and per-address rate-zone footprint."""
    _require(address_budget > 0, 'the proxy address budget must be positive')
    _require(bytes_per_address > 0, 'the proxy per-address bytes must be positive')
    heap_mib = Fraction(PROXY_BASE_MIB) + Fraction(address_budget * bytes_per_address, BYTES_PER_MIB)
    proxy_mib = _round_up(heap_mib / PROXY_GOMEMLIMIT_SHARE, PROXY_LIMIT_STEP_MIB)
    gomemlimit_mib = proxy_mib * PROXY_GOMEMLIMIT_SHARE.numerator // PROXY_GOMEMLIMIT_SHARE.denominator
    return proxy_mib, gomemlimit_mib


def compose_services(path: Path) -> dict[str, int | None]:
    """Every service of a compose file with its literal ``mem_limit`` in MiB (``512m`` or ``2g``), or ``None``.

    A limit written as an interpolation (``${...}``) reads as ``None``: the plan computes those itself.
    """
    services: dict[str, int | None] = {}
    in_services, service = False, None
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.startswith('services:'):
            in_services = True
        elif line and not line[0].isspace() and not line.startswith('#'):
            in_services = False
        if not in_services:
            continue
        named = _SERVICE_LINE.match(line)
        if named:
            service = named.group(1)
            services[service] = None
            continue
        limit = _MEM_LIMIT_LINE.match(line)
        if limit and service:
            services[service] = int(limit.group(1)) * (1024 if limit.group(2) == 'g' else 1)
    return services


def compose_limits_mib() -> dict[str, int]:
    """The literal limit of every service of both compose files that has one."""
    limits = {}
    for path in (STACK_COMPOSE, CONTROL_PLANE_COMPOSE):
        limits.update({name: mib for name, mib in compose_services(path).items() if mib is not None})
    return limits


def fixed_container_limits() -> tuple[tuple[str, int], ...]:
    """The compose-limited reservation lines: the steady containers at their limit, then the one-shot job slot."""
    limits = compose_limits_mib()
    missing = [name for name, _ in STEADY_COMPOSE_LIMITED + tuple((n, None) for n in ONE_SHOT_CONTAINERS)
               if name not in limits]
    if missing:
        raise SizingError(f'no literal mem_limit in its compose file for: {", ".join(missing)}')
    return (
        *((f'{name} (compose limit)', limits[name]) for name, _ in STEADY_COMPOSE_LIMITED),
        (f'one-shot job slot ({" or ".join(ONE_SHOT_CONTAINERS)}, one at a time)',
         max(limits[name] for name in ONE_SHOT_CONTAINERS)),
    )


@dataclass(frozen=True)
class Box:
    """An application server: its name, OCI OCPUs and memory in GiB.

    ``ocpu`` is counted as OCI sells it. One A1 (Arm) OCPU is one vCPU; one x86 OCPU is two vCPUs (hyperthreads), so the
    CPU worker formula reads an x86 box low. That is conservative and does not decide anything on the box the plan targets
    today: the connection gate (``MAX_ODOO_CLIENT_CONNECTIONS``) stops a single Odoo instance at nine workers from four
    OCPUs up, whichever way the cores are counted.
    """

    name: str
    ocpu: int
    memory_gib: int


BOX_JEDDAH_A1 = Box(name=BOX_JEDDAH_A1, ocpu=4, memory_gib=24)
# Staging runs on a 2 OCPU / 12 GiB Arm host alongside Openship (`deploy/environments/README.md`).
BOX_STAGING_12G = Box(name='VM.Standard.A1.Flex 2 OCPU / 12 GB (staging)', ocpu=2, memory_gib=12)
# The new production and staging hosts (the same shape, so staging behaves like production): x86_64, 12 vCPU, no swap.
BOX_E5_6_48 = Box(name='VM.Standard.E5.Flex 6 OCPU / 48 GB (x86, production and staging)', ocpu=6, memory_gib=48)


@dataclass(frozen=True)
class Assumptions:
    """The measurements and policies the arithmetic depends on.

    Each default is a stated assumption, not a fact about a specific tenant; the
    operations page names what would change it.
    """

    tenants: int = DEFAULT_TENANT_CAPACITY
    # Odoo's own recommendation is memory-based limits rather than a fixed worker
    # count. These are the per-process worst cases the plan budgets against.
    worker_rss_soft_mib: int = LIMIT_MEMORY_SOFT_MIB
    worker_rss_hard_mib: int = LIMIT_MEMORY_HARD_MIB
    max_cron_threads: int = 2
    # Odoo's default is 64, which no shared box can afford; the plan keeps a small
    # pool per process and lets pgbouncer absorb the concurrency.
    db_maxconn_per_process: int = 8
    # The gevent process's own pool (`db_maxconn_gevent`): the `LISTEN imbus` connection plus the working ones.
    db_maxconn_gevent: int = ODOO_DB_MAXCONN_GEVENT
    # Processes that open the AI service's tenant pools at once; 0 for a box that does not run the `ai` profile.
    ai_state_processes: int = AI_STATE_PROCESSES
    # PostgreSQL: a quarter of the box is the conventional shared_buffers size; when
    # it is not overridden the plan takes the fraction, so a smaller box is not
    # budgeted with a big box's buffers. `None` means "derive from the box".
    postgres_shared_buffers_mib: int | None = None
    postgres_shared_buffers_fraction: float = 0.25
    postgres_per_connection_mib: int = 10
    # pgbouncer's server side: one backend per active tenant keeps a tenant's pool
    # working without opening a connection for every idle tenant at once.
    postgres_backends_per_tenant: int = 2
    # The memory limits of the plan-set containers on the same box (`compose_variables` writes them as `mem_limit`):
    # the Nuxt server, the guard and the AI service. ASSUMPTIONS, not measurements: drill H12 measures them.
    # `guard_mib` is 384 MiB so a 9-worker box (7 session credits -> 224 MiB across its two 16 MiB body queues +
    # 128 MiB Node.js runtime = 352 MiB) satisfies `guard_buffers_fit`; `staging_12g` keeps 256 MiB at 4 credits.
    web_rss_mib: int = 1024
    guard_mib: int = 384
    ai_mib: int = 512
    # Edge proxy (`proxy`) client-address budget across every rate zone in `deploy/stack/Caddyfile` and the mounted
    # commercial snippets in `deploy/stack/compose.yml`; its container limit and Go heap target (`GOMEMLIMIT`) are
    # computed from these by `compute_proxy_memory`.
    proxy_address_budget: int = DEFAULT_PROXY_ADDRESS_BUDGET
    proxy_rate_zones: tuple[RateZone, ...] = field(default_factory=caddyfile_rate_zones)
    # `pgbouncer` and the egress proxies (`odoo-egress`, `web-egress`, and `ai-egress` beside the AI service): small
    # proxies. Assumed (H12).
    pgbouncer_mib: int = 128
    egress_mib: int = 128
    # `web-egress` is on every host of a release that carries it; a host kept on an older release has none.
    web_egress: bool = True
    # The optional services, reserved only when the shared env file names them (`LIWAN_SIZING_SERVICES`, see `OPTIONAL_SERVICES`).
    tiktok_relay: bool = False
    tenant_storage: bool = False
    tiktok_relay_mib: int = 256
    tenant_storage_mib: int = 256
    # The restore slot: `restore-db` (a small PostgreSQL for one tenant copy) and `restore-odoo` (one Odoo process, its hard
    # limit plus a margin). Reserved only when `LIWAN_SIZING_SERVICES` has `restore`; their limit and OOM score are in
    # compose either way. On a 4/24 box the slot does not fit, so a restore runs outside the plan there. Assumed (H12).
    restore_slot: bool = False
    # One Odoo or AI one-off run beside the live load (`one_off_slot_mib`); a host that over-commits by design may leave it out.
    one_off_slot: bool = True
    restore_db_mib: int = 512
    restore_odoo_mib: int = 1024
    # The containers whose `mem_limit` is a literal in a compose file (the control plane and `odoo-mail`), read from there.
    fixed_containers: tuple[tuple[str, int], ...] = field(default_factory=fixed_container_limits)
    # Odoo's HTTP worker count when the host's profile fixes it (staging); `None` lets the plan choose the most the box holds.
    fixed_workers: int | None = None
    # A customer-facing host never over-commits memory. A host that is not (staging) may, up to its swap, because its
    # databases, operating system and reserve still fit in RAM alone (`memory_fits_box` and its two companions).
    customer_facing: bool = True
    swap_gib: int = 0
    # The operating system, Docker daemon and page cache the box keeps for itself.
    os_headroom_mib: int = 2048


@dataclass(frozen=True)
class BoxProfile:
    """One named host shape and its matching service assumptions."""

    name: str
    box: Box
    assumptions: Assumptions


BOX_PROFILE_KEY = 'LIWAN_BOX_PROFILE'
DEFAULT_BOX_PROFILE = 'jeddah_a1'
# Named box profiles selectable by `LIWAN_BOX_PROFILE` in an environment file.
# Unset defaults to `jeddah_a1` (4 OCPU / 24 GiB). `e5_6ocpu_48g` is the x86 shape of the new production and staging hosts:
# customer-facing, so it never over-commits, and the same plan on both. The Openship panel runs on the production host; its
# total host use measured about 1 GiB before the stack starts, inside the plan's 2048 MiB operating-system line (the page
# cache the panel and the stack grow into is not measured). `staging_12g` is the 2 OCPU / 12 GiB host that also runs the Openship
# panel: it is not customer-facing, so it is over-committed by design, with 4 GiB of swap taking the difference (the
# databases, the operating system and the reserve fit in RAM alone). Its Odoo is fixed at two workers and one cron thread.
BOX_PROFILES: dict[str, BoxProfile] = {
    'jeddah_a1': BoxProfile(
        name='jeddah_a1',
        box=BOX_JEDDAH_A1,
        assumptions=Assumptions(proxy_address_budget=DEFAULT_PROXY_ADDRESS_BUDGET),
    ),
    'e5_6ocpu_48g': BoxProfile(
        name='e5_6ocpu_48g',
        box=BOX_E5_6_48,
        assumptions=Assumptions(proxy_address_budget=E5_PROXY_ADDRESS_BUDGET),
    ),
    'staging_12g': BoxProfile(
        name='staging_12g',
        box=BOX_STAGING_12G,
        assumptions=Assumptions(
            max_cron_threads=1,
            postgres_shared_buffers_mib=1024,
            web_rss_mib=512,
            guard_mib=256,
            proxy_address_budget=STAGING_PROXY_ADDRESS_BUDGET,
            os_headroom_mib=2048,
            fixed_workers=MIN_HTTP_WORKERS,
            customer_facing=False,
            swap_gib=4,
            # No one-off run slot here: the planned over-commit already takes the whole swap (4096 = 4096) and one-off runs
            # are not serialized, so a run is served from the 1024 MiB reserve, not from the swap.
            one_off_slot=False,
            # That host stays on release 22 (amd64-only tags), which has no `web-egress`.
            web_egress=False,
        ),
    ),
}


def profile_named(name: str | None) -> BoxProfile:
    """Return the named box profile, or the default when ``name`` is unset or blank."""
    key = (name or '').strip()
    if not key:
        return BOX_PROFILES[DEFAULT_BOX_PROFILE]
    if key not in BOX_PROFILES:
        choices = ', '.join(sorted(BOX_PROFILES))
        raise SizingError(f'{BOX_PROFILE_KEY} must be one of {choices}')
    return BOX_PROFILES[key]


def optional_service_assumptions(sizing_services: str | None) -> dict[str, bool]:
    """The Assumptions flags the shared env file's ``LIWAN_SIZING_SERVICES`` (comma separated) turns on; a name that is not
    in ``OPTIONAL_SERVICES`` is refused by name."""
    names = [name.strip() for name in (sizing_services or '').split(',') if name.strip()]
    unknown = sorted(set(names) - set(OPTIONAL_SERVICES))
    if unknown:
        raise SizingError(f'{SIZING_SERVICES_KEY} names unknown services: {", ".join(unknown)} '
                          f'(known: {", ".join(sorted(OPTIONAL_SERVICES))})')
    return {OPTIONAL_SERVICES[name]: True for name in names}


def plan_for_profile(name: str | None, *, tenants: int = DEFAULT_TENANT_CAPACITY,
                     sizing_services: str | None = None) -> Sizing:
    """Compute the sizing plan for one named box profile, tenant count and the optional services the env file names."""
    profile = profile_named(name)
    return compute(profile.box, replace(profile.assumptions, tenants=tenants,
                                        **optional_service_assumptions(sizing_services)))


@dataclass(frozen=True)
class WebAdmission:
    """The web and guard admission ceilings derived from the Odoo HTTP worker count.

    Only the ``session`` pool and ``session_check_concurrency`` are sized from the box profile; the other five pools
    (``public``, ``booking``, ``integration``, ``heavy``, ``pdf``) and ``NUXT_ODOO_MAX_CONCURRENCY`` keep their code defaults.
    """

    session_active: int
    session_queued: int
    session_check_concurrency: int

    def as_dict(self) -> dict[str, int]:
        return {
            'session_active': self.session_active,
            'session_queued': self.session_queued,
            'session_check_concurrency': self.session_check_concurrency,
        }


def compute_web_admission(workers: int) -> WebAdmission:
    """Every web/guard admission number the plan derives from Odoo's HTTP worker count.

    - ``session`` pool: ``active = max(4, workers - 2)``, ``queued = 16 * active``.
    - ``session_check_concurrency``: ``max(1, workers // 2)``, so forged cookies cannot hold every worker real requests need.
    """
    session_active = max(WEB_SESSION_POOL_MIN_ACTIVE, workers - WEB_SESSION_POOL_WORKER_RESERVE)
    session_queued = WEB_SESSION_POOL_QUEUED_PER_ACTIVE * session_active
    session_check_concurrency = max(1, workers // 2)
    return WebAdmission(
        session_active=session_active,
        session_queued=session_queued,
        session_check_concurrency=session_check_concurrency,
    )


def pooled_processes(workers: int, max_cron_threads: int) -> int:
    """The HTTP workers and cron threads: each opens its own pool of ``db_maxconn`` (the gevent process is apart)."""
    return workers + max_cron_threads


def pinned_connections(workers: int, max_cron_threads: int) -> int:
    """The connections one tenant can have pinned at once: one per HTTP worker and ``CRON_PINNED_CONNECTIONS`` per cron
    thread."""
    return workers + CRON_PINNED_CONNECTIONS * max_cron_threads


@dataclass(frozen=True)
class Sizing:
    """A computed plan, with the invariants that were checked to accept it."""

    box: Box
    assumptions: Assumptions
    workers: int
    max_cron_threads: int
    db_maxconn: int
    db_maxconn_gevent: int
    ai_state_connections: int
    pgbouncer_session_connections: int
    limit_memory_soft_mib: int
    limit_memory_hard_mib: int
    pgbouncer_max_client_conn: int
    pgbouncer_max_db_connections: int
    pgbouncer_pool_size: int
    pgbouncer_reserve_pool_size: int
    postgres_max_connections: int
    postgres_reserved_connections: int
    postgres_shared_buffers: str
    memory_plan: tuple[dict[str, object], ...]
    memory_total_mib: int
    memory_free_mib: int
    tenants_served: int
    odoo_limit_mib: int
    odoo_reservation_mib: int
    postgres_limit_mib: int
    proxy_mib: int
    proxy_gomemlimit_mib: int
    proxy_bytes_per_address: int
    overcommit_mib: int
    web_admission: WebAdmission
    caps_applied: tuple[str, ...] = ()
    invariants: tuple[dict[str, object], ...] = ()

    @property
    def tenants(self) -> int:
        return self.tenants_served

    @property
    def max_workers_ceiling(self) -> int:
        """The most workers one Odoo instance may run: the connection gate's ceiling, whatever the box."""
        return ((MAX_ODOO_CLIENT_CONNECTIONS - self.db_maxconn_gevent) // self.db_maxconn) - self.max_cron_threads

    @property
    def limit_memory_soft(self) -> int:
        """Odoo's ``limit_memory_soft`` option, which takes bytes, not MiB."""
        return self.limit_memory_soft_mib * BYTES_PER_MIB

    @property
    def limit_memory_hard(self) -> int:
        """Odoo's ``limit_memory_hard`` option, which takes bytes, not MiB."""
        return self.limit_memory_hard_mib * BYTES_PER_MIB

    @property
    def odoo_client_connections(self) -> int:
        """Every Odoo process opens its own pool: workers and cron threads at ``db_maxconn``, the gevent process at its own."""
        return pooled_processes(self.workers, self.max_cron_threads) * self.db_maxconn + self.db_maxconn_gevent

    @property
    def odoo_burst_mib(self) -> int:
        """What Odoo may use beyond its reservation (hard minus soft limit per process): the part an OOM takes back first."""
        return self.odoo_processes * (self.limit_memory_hard_mib - self.limit_memory_soft_mib)

    @property
    def odoo_processes(self) -> int:
        return pooled_processes(self.workers, self.max_cron_threads) + ODOO_GEVENT_PROCESSES

    def odoo_fragment(self) -> str:
        """The ``[options]`` lines the production override passes to Odoo."""
        return ''.join(f'{name} = {value}\n' for name, value in (
            ('workers', self.workers),
            ('max_cron_threads', self.max_cron_threads),
            ('db_maxconn', self.db_maxconn),
            ('db_maxconn_gevent', self.db_maxconn_gevent),
            ('limit_memory_soft', self.limit_memory_soft),
            ('limit_memory_hard', self.limit_memory_hard),
        ))

    def postgres_settings(self) -> dict[str, object]:
        return {
            'max_connections': self.postgres_max_connections,
            'superuser_reserved_connections': 3,
            'shared_buffers': self.postgres_shared_buffers,
            'effective_cache_size': f'{math.floor(self.box.memory_gib * 1024 * 0.5)}MB',
            'work_mem': f'{self.postgres_work_mem_kib}kB',
            'maintenance_work_mem': f'{MAINTENANCE_WORK_MEM_MIB}MB',
        }

    @property
    def postgres_work_mem_kib(self) -> int:
        """Sort/hash memory per sort step: a small slice, since many run at once."""
        return 4096

    def pgbouncer_settings(self) -> dict[str, object]:
        return {
            'pool_mode': PGBOUNCER_TRANSACTION_POOL_MODE,
            'session_database': PGBOUNCER_SESSION_DATABASE,
            'session_pool_mode': PGBOUNCER_SESSION_POOL_MODE,
            'session_pool_size': self.pgbouncer_session_connections,
            'max_client_conn': self.pgbouncer_max_client_conn,
            'default_pool_size': self.pgbouncer_pool_size,
            'max_db_connections': self.pgbouncer_max_db_connections,
            'reserve_pool_size': self.pgbouncer_reserve_pool_size,
        }

    def as_report(self) -> dict[str, object]:
        return {
            'box': {'name': self.box.name, 'ocpu': self.box.ocpu, 'memory_gib': self.box.memory_gib},
            'assumptions': {
                'tenants': self.assumptions.tenants,
                'worker_rss_soft_mib': self.assumptions.worker_rss_soft_mib,
                'worker_rss_hard_mib': self.assumptions.worker_rss_hard_mib,
                'max_cron_threads': self.assumptions.max_cron_threads,
                'db_maxconn_per_process': self.assumptions.db_maxconn_per_process,
                'db_maxconn_gevent': self.assumptions.db_maxconn_gevent,
                'ai_state_processes': self.assumptions.ai_state_processes,
                'postgres_shared_buffers_mib': self.assumptions.postgres_shared_buffers_mib,
                'postgres_per_connection_mib': self.assumptions.postgres_per_connection_mib,
                'proxy_address_budget': self.assumptions.proxy_address_budget,
                **{service.field: getattr(self.assumptions, service.field) for service in PLAN_SERVICES},
                **{field: getattr(self.assumptions, field) for field in OPTIONAL_SERVICES.values()},
                'one_off_slot': self.assumptions.one_off_slot,
                'one_off_slot_mib': one_off_slot_mib(self.assumptions),
                'fixed_containers': dict(self.assumptions.fixed_containers),
                'os_headroom_mib': self.assumptions.os_headroom_mib,
            },
            'odoo': {
                'workers': self.workers,
                'max_cron_threads': self.max_cron_threads,
                'db_maxconn': self.db_maxconn,
                'db_maxconn_gevent': self.db_maxconn_gevent,
                'limit_memory_soft': self.limit_memory_soft,
                'limit_memory_hard': self.limit_memory_hard,
                'limit_memory_soft_mib': self.limit_memory_soft_mib,
                'limit_memory_hard_mib': self.limit_memory_hard_mib,
                'client_connections': self.odoo_client_connections,
            },
            'ai_state_connections': self.ai_state_connections,
            'pgbouncer': self.pgbouncer_settings(),
            'postgres': self.postgres_settings(),
            'memory': {'plan': list(self.memory_plan), 'total_mib': self.memory_total_mib,
                       'free_mib': self.memory_free_mib},
            'tenants_served': self.tenants_served,
            'odoo_memory': {'limit_mib': self.odoo_limit_mib, 'reservation_mib': self.odoo_reservation_mib,
                            'burst_mib': self.odoo_burst_mib},
            'postgres_limit_mib': self.postgres_limit_mib,
            'proxy': {
                'address_budget': self.assumptions.proxy_address_budget,
                'bytes_per_address': self.proxy_bytes_per_address,
                'zones': len(self.assumptions.proxy_rate_zones),
                'limit_mib': self.proxy_mib,
                'gomemlimit_mib': self.proxy_gomemlimit_mib,
            },
            'overcommit_mib': self.overcommit_mib,
            'web_admission': self.web_admission.as_dict(),
            'oom_score_adj': {'database': DATABASE_OOM_SCORE_ADJ, 'odoo': ODOO_OOM_SCORE_ADJ,
                              'optional_services': OPTIONAL_SERVICE_OOM_SCORE_ADJ},
            'caps_applied': list(self.caps_applied),
            'invariants': list(self.invariants),
        }


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise SizingError(message)


def _validate_inputs(box: Box, assumptions: Assumptions) -> None:
    _require(isinstance(box.ocpu, int) and box.ocpu > 0, 'box needs at least one OCPU')
    _require(isinstance(box.memory_gib, int) and box.memory_gib > 0, 'box needs memory')
    _require(assumptions.tenants > 0, 'the plan serves at least one tenant')
    _require(assumptions.worker_rss_hard_mib > 0, 'a worker has a positive hard limit')
    _require(assumptions.worker_rss_soft_mib > 0, 'a worker has a positive soft limit')
    _require(assumptions.worker_rss_soft_mib < assumptions.worker_rss_hard_mib,
             'the soft worker limit is below the hard one')
    _require(assumptions.db_maxconn_per_process > 0, 'each process opens at least one connection')
    _require(assumptions.db_maxconn_gevent > GEVENT_LISTEN_CONNECTIONS,
             'the gevent process holds `LISTEN imbus` and needs at least one more connection')
    _require(assumptions.ai_state_processes >= 0, 'AI service processes cannot be negative')
    _require(assumptions.postgres_per_connection_mib > 0, 'a backend has a positive footprint')
    _require(assumptions.postgres_backends_per_tenant > 0, 'an active tenant needs a backend')
    _require(0 < assumptions.postgres_shared_buffers_fraction < 1,
             'shared buffers take a fraction of the box, not all of it')
    _require(assumptions.postgres_shared_buffers_mib is None
             or assumptions.postgres_shared_buffers_mib > 0, 'shared buffers are positive')
    for service in PLAN_SERVICES:
        # A `0m` limit is unlimited to Docker: every limit of the table is budgeted.
        _require(getattr(assumptions, service.field) > 0, f'{service.name} needs a positive memory limit ({service.field})')
    _require(assumptions.proxy_address_budget > 0, 'the proxy address budget must be positive')
    _require(bool(assumptions.proxy_rate_zones), 'the proxy needs at least one rate_limit zone')
    _require(all(mib > 0 for _, mib in assumptions.fixed_containers), 'the compose-limited containers are budgeted')
    _require(assumptions.os_headroom_mib > 0, 'the operating system keeps a reserve')
    _require(assumptions.max_cron_threads >= 0, 'cron threads cannot be negative')


def plan_service_runs(assumptions: Assumptions, service: PlanService) -> bool:
    """Whether a plan-set container is on the host under these assumptions."""
    if service.runs == 'always':
        return True
    if service.runs == 'ai':
        return assumptions.ai_state_processes > 0
    if service.runs == 'web-egress':
        return assumptions.web_egress
    return bool(getattr(assumptions, OPTIONAL_SERVICES[service.runs]))


def plan_service_limits(assumptions: Assumptions) -> tuple[tuple[str, int], ...]:
    """Each plan-set container that is on the host, with its limit: the one place that list exists."""
    return tuple((service.name, int(getattr(assumptions, service.field)))
                 for service in PLAN_SERVICES if plan_service_runs(assumptions, service))


def one_off_slot_mib(assumptions: Assumptions) -> int:
    """ONE reserved slot for an Odoo or AI one-off run beside the live load: ``compose run --rm odoo`` of an effect or the
    release, or ``run ai`` of an initialisation.

    Several can run at once today: the shared worker's job loop is serial (``apps/control-plane/src/shared/job-loop.ts:11-13``)
    and usage collection is single-flight and skips a tenant while a provision, backup or restore job runs
    (``commercial/scheduler.ts:72-83``), but runs for different purposes still overlap. One-off Odoo containers also start
    from background usage collection per tenant (``commercial/scheduler.ts:194-198``, ``tools/shared_saas_lifecycle/subscription_effect.py:887,907``),
    a reconfigure on another tenant, the invitation password effect (``shared-worker-main.ts:73-81``, locked per tenant only,
    ``shared/internal-effect-server.ts:61-62``), the storage loop (``shared-worker-main.ts:102-103``), and the effect socket
    accepts eight connections (``deploy/control-plane/liwan-effect.socket:15-16``). Only one run is reserved; each further
    run uses memory outside the reservation and, being Odoo-class, is killed together with the live service (after the four
    services at 800): its ``oom_score_adj`` is 500, the same as the live workers, so a kill under pressure can also hit a live worker. A host lock
    for one-off runs in the effect gate is a recorded follow-up.

    The size is an assumption: a one-off run reads ``workers = 3`` and starts a prefork parent that never calls
    ``set_limit_memory_hard`` (``odoo/service/server.py:1626-1630``; the limit is set at ``:639`` and in workers only), so its
    real ceiling is the container limit, not 800 MiB. The slot is the larger of an Odoo process at its hard limit and the
    AI service. The AI service has no ``oom_score_adj`` (score 0), so "same score as the live service" holds for Odoo only."""
    return max(assumptions.worker_rss_hard_mib, assumptions.ai_mib)


def container_lines(assumptions: Assumptions) -> tuple[tuple[str, int], ...]:
    """Every long-running or slotted container besides Odoo's own processes and PostgreSQL, at its reservation: the list
    the fit check sums and the memory table prints."""
    return (
        *((f'{name} (plan limit)', mib) for name, mib in plan_service_limits(assumptions)),
        *(((f'Odoo or AI one-off run slot (one reserved; more can run at once)', one_off_slot_mib(assumptions)),)
          if assumptions.one_off_slot else ()),
        *assumptions.fixed_containers,
    )


def postgres_limit_mib(assumptions: Assumptions, shared_buffers_mib: int, max_connections: int) -> int:
    """PostgreSQL's container limit, the one figure the fit check, the worker choice and compose all use: shared buffers,
    every backend, rounded up to a whole GiB (no autovacuum line: see ``MAINTENANCE_WORK_MEM_MIB``)."""
    return _round_up(shared_buffers_mib + max_connections * assumptions.postgres_per_connection_mib, 1024)


def _database_containers_mib(assumptions: Assumptions) -> int:
    """The control database's limit: the other database on the host, protected from the OOM killer like PostgreSQL."""
    return next(mib for item, mib in assumptions.fixed_containers if item.startswith('control-db '))


def compute(box: Box, assumptions: Assumptions) -> Sizing:
    """Compute one plan and refuse it unless every stated invariant holds.

    Every container has two numbers: its limit (``mem_limit``) and its reservation, the part the fit check counts.
    PostgreSQL and the control database reserve their whole limit (PostgreSQL's as written to compose, rounded up to a
    GiB). Odoo reserves each process at the soft limit (a worker above it is recycled after its request) and may burst to
    the hard limit, so an out-of-memory kill takes an Odoo worker first and never PostgreSQL. Every other container
    reserves its limit, and one Odoo or AI one-off run is reserved as a slot.

    The worker count is the most the box holds that still serves the tenants: past the CPU formula and the connection gate
    (``workers_gate_cap``) it does not grow. A box too small for that many tenants gets the most workers it holds and a
    plan that serves fewer tenants than asked (``tenants_memory_cap``); the stack render refuses such a plan by name.
    """
    _validate_inputs(box, assumptions)
    memory_total_mib = box.memory_gib * 1024
    shared_buffers_mib = assumptions.postgres_shared_buffers_mib
    if shared_buffers_mib is None:
        shared_buffers_mib = int(memory_total_mib * assumptions.postgres_shared_buffers_fraction)
    caps: list[str] = []
    reservation_mib = assumptions.worker_rss_soft_mib
    # Sessions PostgreSQL serves besides pgbouncer's tenant pools: the AI service's own pools (direct, not pooled) and
    # the session-mode `postgres` database (the gevent `LISTEN` plus one per cron thread), on top of the reserve.
    ai_state_connections = assumptions.ai_state_processes * AI_STATE_CONNECTIONS_PER_PROCESS
    session_connections = GEVENT_LISTEN_CONNECTIONS + assumptions.max_cron_threads
    extra_sessions = (POSTGRES_RESERVED_CONNECTIONS + POSTGRES_HEADROOM_CONNECTIONS
                      + ai_state_connections + session_connections)

    bytes_per_address = proxy_bytes_per_address(assumptions.proxy_rate_zones)
    proxy_mib, proxy_gomemlimit_mib = compute_proxy_memory(assumptions.proxy_address_budget, bytes_per_address)
    # What the box holds whatever the worker count, at reservations (PostgreSQL excluded: its line depends on the pool).
    others_mib = (
        assumptions.os_headroom_mib
        + proxy_mib
        + sum(mib for _, mib in container_lines(assumptions))
        + (assumptions.max_cron_threads + ODOO_GEVENT_PROCESSES) * reservation_mib
    )
    usable_mib = memory_total_mib - MEMORY_RESERVE_MIB

    def database_mib(pool: int) -> int:
        return postgres_limit_mib(assumptions, shared_buffers_mib, pool + extra_sessions)

    over_commit_allowed = not assumptions.customer_facing
    formula_workers = WORKERS_PER_CPU_FORMULA * box.ocpu + WORKERS_FORMULA_OFFSET
    # The gate: the most workers whose pools fit `MAX_ODOO_CLIENT_CONNECTIONS` (gevent pool and cron threads included).
    gate_workers = ((MAX_ODOO_CLIENT_CONNECTIONS - assumptions.db_maxconn_gevent) // assumptions.db_maxconn_per_process
                    - assumptions.max_cron_threads)
    cap_workers = min(formula_workers, gate_workers)
    if gate_workers < formula_workers:
        caps.append('workers_gate_cap')

    def pool_for(workers: int) -> tuple[int, int | None, int]:
        """The connections, the largest pgbouncer pool the database line affords (``None`` when not even the smallest
        does), and the pool the tenants ask for, for one worker count."""
        connections = pooled_processes(workers, assumptions.max_cron_threads) * assumptions.db_maxconn_per_process \
            + assumptions.db_maxconn_gevent
        desired = max(MIN_PG_BACKENDS, _round_up(assumptions.tenants * assumptions.postgres_backends_per_tenant
                                                 + connections, 10))
        budget = usable_mib - others_mib - workers * reservation_mib
        pool = next((candidate for candidate in range(desired, MIN_PG_BACKENDS - 1, -10)
                     if database_mib(candidate) <= budget), None)
        return connections, pool, desired

    def serves(pool: int) -> int:
        return min(assumptions.tenants, max(1, pool // assumptions.postgres_backends_per_tenant))

    if assumptions.fixed_workers is not None:
        workers = assumptions.fixed_workers
    else:
        candidates = [count for count in range(cap_workers, MIN_HTTP_WORKERS - 1, -1) if pool_for(count)[1] is not None]
        _require(bool(candidates), f'the box cannot hold its services, a PostgreSQL pool and {MIN_HTTP_WORKERS} Odoo workers '
                                   f'(name fewer optional services in {SIZING_SERVICES_KEY} or use a larger box)')
        # Tenants first (the owner was asked and did not choose otherwise): the most workers that still serve every
        # tenant; when none does, the most workers the box holds, and the plan says how many tenants that serves.
        workers = next((count for count in candidates if serves(pool_for(count)[1]) >= assumptions.tenants), candidates[0])
    _require(workers >= MIN_HTTP_WORKERS, f'a plan needs at least {MIN_HTTP_WORKERS} Odoo HTTP workers')
    if assumptions.fixed_workers is None and workers < cap_workers:
        caps.append('workers_memory_cap')

    client_connections, affordable_pool, desired_backends = pool_for(workers)
    pgbouncer_max_db_connections = MIN_PG_BACKENDS if affordable_pool is None else affordable_pool
    # Every one of those connections is an Odoo-side socket; past the gate's ceiling the box is not one application
    # server any more, so a fixed worker count over the gate is refused, never rendered.
    _require(client_connections <= MAX_ODOO_CLIENT_CONNECTIONS,
             f'{client_connections} Odoo client connections exceed the '
             f'{MAX_ODOO_CLIENT_CONNECTIONS} one application server may hold')
    # pgbouncer's client side holds one socket per Odoo process connection, plus a reserve for an operator's psql/console
    # session. It must never be the ceiling a worker hits before pgbouncer runs out of backends.
    pgbouncer_max_client_conn = _round_up(client_connections * 1.25 + 20, 10)
    if pgbouncer_max_db_connections < desired_backends:
        caps.append('pool_memory_cap')
    postgres_max_connections = pgbouncer_max_db_connections + extra_sessions
    # Every worker and cron thread may have its connections on one tenant pinned at once; the pool keeps one more for a
    # ledger writer. The guarantee is in the pool alone, never in the reserve.
    pinned = pinned_connections(workers, assumptions.max_cron_threads)
    pool_size = max(pgbouncer_max_db_connections // max(1, assumptions.tenants),
                    pinned + LEDGER_WRITER_PROGRESS_CONNECTIONS)
    # The reserve shrinks to what the ceiling has left beside the pool, never below zero.
    reserve_pool_size = min(max(PGBOUNCER_MIN_RESERVE_POOL_SIZE, pool_size // PGBOUNCER_RESERVE_POOL_DIVISOR),
                            max(0, pgbouncer_max_db_connections - pool_size))
    tenants_served = serves(pgbouncer_max_db_connections)
    if tenants_served < assumptions.tenants:
        caps.append('tenants_memory_cap')

    odoo_processes = pooled_processes(workers, assumptions.max_cron_threads) + ODOO_GEVENT_PROCESSES
    odoo_reservation_mib = odoo_processes * reservation_mib
    odoo_limit_mib = _round_up(odoo_processes * assumptions.worker_rss_hard_mib, 1024)
    postgres_mib = database_mib(pgbouncer_max_db_connections)
    backends_mib = postgres_max_connections * assumptions.postgres_per_connection_mib
    memory_plan = (
        {'item': 'operating system, Docker and page cache', 'mib': assumptions.os_headroom_mib},
        {'item': 'PostgreSQL shared buffers', 'mib': shared_buffers_mib},
        {'item': f'PostgreSQL {postgres_max_connections} backends', 'mib': backends_mib},
        {'item': 'PostgreSQL rounding up to a whole GiB (the container limit)',
         'mib': postgres_mib - shared_buffers_mib - backends_mib},
        {'item': f'Odoo {workers} HTTP workers at the soft limit', 'mib': workers * reservation_mib},
        {'item': f'Odoo {assumptions.max_cron_threads} cron threads at the soft limit',
         'mib': assumptions.max_cron_threads * reservation_mib},
        {'item': f'Odoo {ODOO_GEVENT_PROCESSES} gevent (websocket) process at the soft limit',
         'mib': ODOO_GEVENT_PROCESSES * reservation_mib},
        {'item': f'proxy ({assumptions.proxy_address_budget} addresses, GOMEMLIMIT {proxy_gomemlimit_mib} MiB)',
         'mib': proxy_mib},
        *({'item': item, 'mib': mib} for item, mib in container_lines(assumptions)),
    )
    planned_mib = sum(int(item['mib']) for item in memory_plan)
    free_mib = memory_total_mib - planned_mib
    overcommit_mib = max(0, planned_mib - usable_mib)
    databases_fit = (postgres_mib + _database_containers_mib(assumptions)
                     + assumptions.os_headroom_mib + MEMORY_RESERVE_MIB) <= memory_total_mib
    admission = compute_web_admission(workers)
    guard_buffers_mib = GUARD_FULL_BODY_QUEUES * admission.session_active * GUARD_MAX_REQUEST_MIB
    guard_required_mib = guard_buffers_mib + GUARD_RUNTIME_HEADROOM_MIB
    other_web_active = sum(active for pool, (active, _) in WEB_DEFAULT_POOL_LIMITS.items() if pool != 'session')
    web_active_credits = admission.session_active + other_web_active
    web_buffers_mib = web_active_credits * (WEB_MAX_REQUEST_MIB + WEB_MAX_RESPONSE_MIB)
    web_required_mib = web_buffers_mib + WEB_RUNTIME_HEADROOM_MIB
    web_overcommit_mib = max(0, web_required_mib - assumptions.web_rss_mib)

    invariants = (
        {'name': 'connections_fit_pgbouncer',
         'holds': client_connections <= pgbouncer_max_client_conn,
         'detail': f'{client_connections} client connections <= {pgbouncer_max_client_conn}'},
        {'name': 'pgbouncer_fits_postgres',
         'holds': pgbouncer_max_db_connections + extra_sessions == postgres_max_connections,
         'detail': f'{pgbouncer_max_db_connections} + {session_connections} session + {ai_state_connections} AI '
                   f'+ {POSTGRES_RESERVED_CONNECTIONS} reserved + {POSTGRES_HEADROOM_CONNECTIONS} headroom '
                   f'= {postgres_max_connections}'},
        {'name': 'ledger_writer_progress',
         'holds': pool_size >= pinned + LEDGER_WRITER_PROGRESS_CONNECTIONS,
         'detail': f'pool {pool_size} >= {workers} workers + {assumptions.max_cron_threads} cron threads x '
                   f'{CRON_PINNED_CONNECTIONS} + {LEDGER_WRITER_PROGRESS_CONNECTIONS} ledger writer'},
        {'name': 'tenant_pool_within_ceiling',
         'holds': pool_size + reserve_pool_size <= pgbouncer_max_db_connections,
         'detail': f'{pool_size} + {reserve_pool_size} reserve <= {pgbouncer_max_db_connections}'},
        {'name': 'memory_fits_box',
         'holds': overcommit_mib == 0 or (over_commit_allowed and overcommit_mib <= assumptions.swap_gib * 1024),
         'detail': f'{planned_mib} MiB reserved of {memory_total_mib} MiB, {free_mib} MiB free '
                   f'(reserve {MEMORY_RESERVE_MIB} MiB), over-commit {overcommit_mib} MiB '
                   f'of {assumptions.swap_gib * 1024} MiB swap'},
        {'name': 'databases_fit_in_ram',
         'holds': databases_fit,
         'detail': 'PostgreSQL, the control database, the operating system and the reserve fit in RAM alone'},
        {'name': 'only_non_customer_facing_overcommits',
         'holds': overcommit_mib == 0 or over_commit_allowed,
         'detail': f'over-commit {overcommit_mib} MiB, customer facing {assumptions.customer_facing}'},
        {'name': 'database_outlives_odoo',
         'holds': DATABASE_OOM_SCORE_ADJ < 0 < ODOO_OOM_SCORE_ADJ < OPTIONAL_SERVICE_OOM_SCORE_ADJ,
         'detail': f'oom_score_adj database {DATABASE_OOM_SCORE_ADJ} < 0 < odoo {ODOO_OOM_SCORE_ADJ} '
                   f'< optional services {OPTIONAL_SERVICE_OOM_SCORE_ADJ}'},
        {'name': 'workers_within_cpu_formula',
         'holds': workers <= formula_workers,
         'detail': f'{workers} <= {formula_workers}'},
        {'name': 'workers_at_least_two',
         'holds': workers >= MIN_HTTP_WORKERS,
         'detail': f'{workers} >= {MIN_HTTP_WORKERS}'},
        {'name': 'guard_buffers_fit',
         'holds': guard_required_mib <= assumptions.guard_mib,
         'detail': f'{guard_buffers_mib} MiB session buffers ({GUARD_FULL_BODY_QUEUES} x {admission.session_active} '
                   f'x {GUARD_MAX_REQUEST_MIB} MiB) + {GUARD_RUNTIME_HEADROOM_MIB} MiB runtime '
                   f'<= {assumptions.guard_mib} MiB guard limit'},
        {'name': 'web_buffers_fit',
         'holds': web_overcommit_mib == 0 or over_commit_allowed,
         'detail': f'{web_buffers_mib} MiB all-pools buffers '
                   f'(({admission.session_active} session + {other_web_active} other pools) x '
                   f'({WEB_MAX_REQUEST_MIB} + {WEB_MAX_RESPONSE_MIB}) MiB) + {WEB_RUNTIME_HEADROOM_MIB} MiB runtime '
                   f'= {web_required_mib} MiB of {assumptions.web_rss_mib} MiB web limit, '
                   f'over-commit {web_overcommit_mib} MiB, customer facing {assumptions.customer_facing}'},
    )
    failed = [item['name'] for item in invariants if not item['holds']]
    cause = (f'; the reservations exceed what this box holds: name fewer optional services in {SIZING_SERVICES_KEY} '
             f'or use a larger box') if 'memory_fits_box' in failed else ''
    _require(not failed, 'sizing invariant failed: ' + '; '.join(
        f'{item["name"]} ({item["detail"]})' for item in invariants if not item['holds']) + cause)

    return Sizing(
        box=box,
        assumptions=assumptions,
        workers=workers,
        max_cron_threads=assumptions.max_cron_threads,
        db_maxconn=assumptions.db_maxconn_per_process,
        db_maxconn_gevent=assumptions.db_maxconn_gevent,
        ai_state_connections=ai_state_connections,
        pgbouncer_session_connections=session_connections,
        limit_memory_soft_mib=assumptions.worker_rss_soft_mib,
        limit_memory_hard_mib=assumptions.worker_rss_hard_mib,
        pgbouncer_max_client_conn=pgbouncer_max_client_conn,
        pgbouncer_max_db_connections=pgbouncer_max_db_connections,
        pgbouncer_pool_size=pool_size,
        pgbouncer_reserve_pool_size=reserve_pool_size,
        postgres_max_connections=postgres_max_connections,
        postgres_reserved_connections=POSTGRES_RESERVED_CONNECTIONS,
        postgres_shared_buffers=_mib_as_postgres_size(shared_buffers_mib),
        memory_plan=memory_plan,
        memory_total_mib=planned_mib,
        memory_free_mib=free_mib,
        tenants_served=tenants_served,
        odoo_limit_mib=odoo_limit_mib,
        odoo_reservation_mib=odoo_reservation_mib,
        postgres_limit_mib=postgres_mib,
        proxy_mib=proxy_mib,
        proxy_gomemlimit_mib=proxy_gomemlimit_mib,
        proxy_bytes_per_address=bytes_per_address,
        overcommit_mib=overcommit_mib,
        web_admission=admission,
        caps_applied=tuple(caps),
        invariants=invariants,
    )


def _round_down(value: int, multiple: int) -> int:
    return max(0, int(value // multiple) * multiple)


def _round_up(value: float, multiple: int) -> int:
    return int(math.ceil(value / multiple) * multiple)


def _mib_as_postgres_size(mib: int) -> str:
    """Render a MiB budget in the largest whole PostgreSQL unit that divides it."""
    if mib % 1024 == 0:
        return f'{mib // 1024}GB'
    return f'{mib}MB'


def compose_variables(sizing: Sizing) -> dict[str, str]:
    """The values the one stack template interpolates for sizing: container ceilings and the database settings.

    The Odoo limit is its processes at their hard limit and its reservation the same processes at the soft limit; PostgreSQL's
    limit and reservation are its shared buffers plus every backend, rounded up to whole GiB; the proxy limit and Go heap
    target (``GOMEMLIMIT``) come from the Caddyfile rate zones and the profile's address budget. The other containers' limits
    are their plan lines as they stand (assumptions until drill H12 measures them).
    """
    postgres = sizing.postgres_settings()
    pgbouncer = sizing.pgbouncer_settings()
    return {
        'LIWAN_ODOO_MEM_LIMIT': f'{sizing.odoo_limit_mib}m',
        'LIWAN_ODOO_MEM_RESERVATION': f'{sizing.odoo_reservation_mib}m',
        'LIWAN_DB_MEM_LIMIT': f'{sizing.postgres_limit_mib}m',
        'LIWAN_DB_MEM_RESERVATION': f'{sizing.postgres_limit_mib}m',
        PROXY_MEM_LIMIT_KEY: f'{sizing.proxy_mib}m',
        PROXY_GOMEMLIMIT_KEY: f'{sizing.proxy_gomemlimit_mib}MiB',
        **{service.variable: f'{getattr(sizing.assumptions, service.field)}m' for service in PLAN_SERVICES},
        'LIWAN_PG_MAX_CONNECTIONS': str(postgres['max_connections']),
        'LIWAN_PG_SUPERUSER_RESERVED_CONNECTIONS': str(postgres['superuser_reserved_connections']),
        'LIWAN_PG_SHARED_BUFFERS': str(postgres['shared_buffers']),
        'LIWAN_PG_EFFECTIVE_CACHE_SIZE': str(postgres['effective_cache_size']),
        'LIWAN_PG_WORK_MEM': str(postgres['work_mem']),
        'LIWAN_PG_MAINTENANCE_WORK_MEM': str(postgres['maintenance_work_mem']),
        'LIWAN_PGBOUNCER_POOL_MODE': str(pgbouncer['pool_mode']),
        'LIWAN_PGBOUNCER_SESSION_DATABASE': str(pgbouncer['session_database']),
        'LIWAN_PGBOUNCER_SESSION_POOL_MODE': str(pgbouncer['session_pool_mode']),
        'LIWAN_PGBOUNCER_SESSION_POOL_SIZE': str(pgbouncer['session_pool_size']),
        'LIWAN_PGBOUNCER_MAX_CLIENT_CONN': str(pgbouncer['max_client_conn']),
        'LIWAN_PGBOUNCER_DEFAULT_POOL_SIZE': str(pgbouncer['default_pool_size']),
        'LIWAN_PGBOUNCER_MAX_DB_CONNECTIONS': str(pgbouncer['max_db_connections']),
        'LIWAN_PGBOUNCER_RESERVE_POOL_SIZE': str(pgbouncer['reserve_pool_size']),
        WEB_SESSION_POOL_ACTIVE_KEY: str(sizing.web_admission.session_active),
        WEB_SESSION_POOL_QUEUED_KEY: str(sizing.web_admission.session_queued),
        WEB_SESSION_CHECK_CONCURRENCY_KEY: str(sizing.web_admission.session_check_concurrency),
    }


def build_parser():
    parser = argparse.ArgumentParser(
        prog='odoo_sizing.py',
        description='Compute the production Odoo/PostgreSQL/pgbouncer sizing for one application server.',
    )
    parser.add_argument('--profile', default=None,
                        help=f'named box profile ({", ".join(sorted(BOX_PROFILES))}); cannot be combined with --ocpu or --memory-gib')
    parser.add_argument('--ocpu', type=int, default=None,
                        help=f'OCPUs of the application server (default {BOX_JEDDAH_A1.ocpu})')
    parser.add_argument('--memory-gib', type=int, default=None,
                        help=f'memory of the application server in GiB (default {BOX_JEDDAH_A1.memory_gib})')
    parser.add_argument('--tenants', type=int, default=Assumptions.tenants,
                        help='tenants the box must serve')
    parser.add_argument('--sizing-services', default=None,
                        help=f'the optional services the plan reserves, as {SIZING_SERVICES_KEY} of the shared env file '
                             f'(comma separated: {", ".join(sorted(OPTIONAL_SERVICES))}); empty by default')
    parser.add_argument('--render', choices=('odoo', 'json'), default='json',
                        help='odoo: the [options] lines the shared config file must carry; '
                             'json: the whole plan with its invariants')
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        # The CLI refuses what one pool may not serve, before any plan is printed: the pool's own reader
        # (`deploy/release/pools.py`) holds the same bound. `compute` keeps accepting any positive count, because the
        # tests drive it with numbers the CLI must never render.
        if not 1 <= args.tenants <= TENANT_CAPACITY_CEILING:
            raise SizingError(f'--tenants is a whole number from 1 to {TENANT_CAPACITY_CEILING}')
        if args.profile is not None:
            if args.ocpu is not None or args.memory_gib is not None:
                raise SizingError('--profile cannot be combined with --ocpu or --memory-gib')
            sizing = plan_for_profile(args.profile, tenants=args.tenants, sizing_services=args.sizing_services)
        else:
            ocpu = BOX_JEDDAH_A1.ocpu if args.ocpu is None else args.ocpu
            memory_gib = BOX_JEDDAH_A1.memory_gib if args.memory_gib is None else args.memory_gib
            box = Box(name=f'operator box {ocpu} OCPU / {memory_gib} GiB',
                      ocpu=ocpu, memory_gib=memory_gib)
            sizing = compute(box, Assumptions(tenants=args.tenants, **optional_service_assumptions(args.sizing_services)))
    except SizingError as error:
        sys.stderr.write(f'odoo_sizing: {error}\n')
        return 1
    if args.render == 'odoo':
        # The shared launcher accepts no sizing flags, so these lines belong in the
        # operator's external secret config file, which stays outside this repository.
        sys.stdout.write(sizing.odoo_fragment())
    else:
        sys.stdout.write(json.dumps(sizing.as_report(), indent=2) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
