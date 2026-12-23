"""Split the release modules and the tested vendored dependencies into balanced Odoo test shards for the CI ``odoo`` stage.

    python3 -B tools/odoo_shards.py matrix [--modules a,b]   # JSON array of shard numbers, for the workflow matrix
    python3 -B tools/odoo_shards.py tags 2/6 [--modules a,b] # --test-tags value of shard 2 of 6
    python3 -B tools/odoo_shards.py extras-shard N [--modules a,b] # the shard that runs the once-only extra runs (registry-probe, platform-center)
    python3 -B tools/odoo_shards.py plan [N]          # every shard with its units and test weight
    python3 -B tools/odoo_shards.py run [N]           # all N shards in parallel locally (deploy/ci/odoo.sh --shard k/N each)

``run`` needs the environment of ``deploy/ci/odoo.sh`` (ODOO_ROOT, ODOO_PYTHON, ODOO_PORT, PG*); shard k
uses ODOO_PORT + k - 1 and its own scratch database. Logs go to a temporary directory it prints.
Six local Odoo processes on one Postgres can be slow enough to hit the 12 s HTTP test timeout (finance
report tests); a red local run under load is not proof of a defect, so re-run the failing shard alone.

Every shard still installs the whole release module list (which brings in ``TESTED_DEPENDENCIES``) (about 17 s on the CI runner, so a shard costs
little); a shard only differs in the tests it runs. The planning unit is a whole module, or one test file
(``<module>/tests/<file>.py``) of a module that is split: a module heavier than the mean shard (total weight / N) is
cut automatically into the fewest groups of whole test files that fit that mean. One shard never splits anything.

Weights are the ``def test_`` counts under ``odoo-addons/<module>/tests``, so no history file exists to go
stale, times ``COST_FACTOR`` for a module whose tests are measurably slower per test; modules and file groups are
assigned heaviest first to the lightest shard.

On a pull request ``--modules`` restricts the run to the affected modules (``tools/ci_scope.py``): only
those are planned, over as few shards as ``shard_count_for`` allows, so a small change does not queue six
full jobs. Push and full runs pass no ``--modules`` and keep ``SHARD_COUNT`` shards over everything.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import TypeVar

REPO = Path(__file__).resolve().parents[1]
ADDONS = REPO / 'odoo-addons'
SHARD_COUNT = 6
# Seconds per test relative to the median module (about 0.43 s on the CI runner with the whole release installed),
# for the modules that differ by more than 1.4x. Measured 2026-11-07: a serial full-release run logged the time of
# each of its 5534 tests per module (locally: finance 498 s, hr 267 s, inbox 241 s, pmo 214 s of 2042 s), then the
# CI shard times of main run 42368275830 (finance-only shard 1 about 920 s, shard 2 about 950 s, shard 3 about
# 1920 s) set the scale: finance, hr and pmo, which many bridges extend, run slower in the full install than the
# rest. Refit when the shard times drift apart.
COST_FACTOR = {'liwan_finance': 2.7, 'liwan_hr': 2.4, 'liwan_pmo': 2.1, 'liwan_hr_finance': 3.3,
               'liwan_hr_expense_finance': 2.2, 'liwan_meetings_pmo': 4.9, 'liwan_pmo_finance': 2.2}
# Vendored addons that release modules depend on and whose tests include ones written by this team. `-i <release>`
# installs them as dependencies, so their tests run in a shard like a release module's. They stay out of the release
# list (and so out of the catalog and the production install list). `liwan_registry_probe` is not here on purpose:
# it contributes to the registries, so `deploy/ci/odoo.sh` tests it on a database of its own.
TESTED_DEPENDENCIES = ('base_tier_validation',)
TEST_DEF = re.compile(r'^\s*def test_', re.MULTILINE)
IMPORT_ALL_TESTS = re.compile(r'^import_all_tests\(__name__\)', re.MULTILINE)
Key = TypeVar('Key', str, tuple[str, ...])


class ShardError(Exception):
    """A malformed shard selector, an unreadable module list or a module that cannot be split by test file."""


def release_modules() -> list[str]:
    result = subprocess.run([sys.executable, '-B', 'tools/catalog_check.py', '--release-modules'],
                            cwd=REPO, capture_output=True, text=True, check=False)
    if result.returncode:
        raise ShardError('catalog_check --release-modules failed: ' + result.stderr.strip())
    return result.stdout.strip().split(',')


def tested_modules() -> list[str]:
    """Every module whose tests the odoo stage runs: the release modules plus TESTED_DEPENDENCIES."""
    return [*release_modules(), *TESTED_DEPENDENCIES]


def test_files(module: str, addons: Path = ADDONS) -> list[Path]:
    return sorted((addons / module / 'tests').glob('test_*.py'))


def files_weight(module: str, files: list[Path]) -> int:
    """Test count of ``files`` times the COST_FACTOR of their module; files without tests count as one test."""
    count = sum(len(TEST_DEF.findall(f.read_text(encoding='utf-8'))) for f in files)
    return round(max(count, 1) * COST_FACTOR.get(module, 1))


def weight(module: str, addons: Path = ADDONS) -> int:
    """Test count of a module times its COST_FACTOR; a module without tests weighs 1 so it still lands in a shard."""
    return files_weight(module, test_files(module, addons))


def unit_weight(unit: str) -> int:
    """Weight of a planned unit: a module name or ``<module>/tests/<file>.py``."""
    module, _, file = unit.partition('/')
    return files_weight(module, [ADDONS / unit]) if file else weight(module)


def split(weights: dict[Key, int], count: int) -> list[list[Key]]:
    """Greedy longest-processing-time split; ties break by key so the result is stable."""
    shards: list[list[Key]] = [[] for _ in range(count)]
    totals = [0] * count
    for key in sorted(weights, key=lambda k: (-weights[k], k)):
        lightest = totals.index(min(totals))
        shards[lightest].append(key)
        totals[lightest] += weights[key]
    return [sorted(shard) for shard in shards]


def require_splittable(module: str, addons: Path) -> None:
    """Refuse a module whose tests Odoo does not collect exactly from ``tests/test_*.py``: a file tag would miss some."""
    tests = addons / module / 'tests'
    init = tests / '__init__.py'
    if not init.is_file() or not IMPORT_ALL_TESTS.search(init.read_text(encoding='utf-8')):
        raise ShardError('%s is too heavy for one shard but its tests/__init__.py does not call import_all_tests' % module)
    scripts = (addons / module / 'migrations', addons / module / 'upgrades')  # Odoo collects tests/test_*.py of both
    if any(tests.glob('*/__init__.py')) or any(any(folder.glob('**/tests')) for folder in scripts):
        raise ShardError('%s is too heavy for one shard but has tests outside tests/test_*.py' % module)


def planning_units(modules: list[str], count: int, addons: Path = ADDONS) -> dict[tuple[str, ...], int]:
    """The groups of units that ``split`` distributes over ``count`` shards, each with its weight.

    ``modules`` are the addons to test, weighed by ``weight`` from their files under ``addons``. A key is ``(module,)``
    for a whole module, or the ``<module>/tests/<file>.py`` units of one chunk of a module heavier than the mean shard;
    the chunks of a module hold each of its test files once. A module with fewer than two test files stays whole.
    """
    weights = {module: weight(module, addons) for module in modules}
    target = sum(weights.values()) / count
    units: dict[tuple[str, ...], int] = {}
    for module, module_weight in weights.items():
        files = {'%s/tests/%s' % (module, f.name): files_weight(module, [f]) for f in test_files(module, addons)}
        if module_weight <= target or len(files) < 2:
            units[module,] = module_weight
            continue
        require_splittable(module, addons)
        chunks = split(files, min(math.ceil(module_weight / target), len(files)))
        units.update({tuple(chunk): sum(files[unit] for unit in chunk) for chunk in chunks})
    return units


def parse_modules(text: str) -> list[str]:
    modules = [module for module in text.split(',') if module]
    if not modules:
        raise ShardError('--modules needs at least one module name')
    return modules


def shard_count_for(affected_weight: int, total_weight: int) -> int:
    """Shards for an affected subset: one per sixth of the release's test weight it fills (SHARD_COUNT at most)."""
    return min(SHARD_COUNT, max(1, -(-SHARD_COUNT * affected_weight // total_weight)))


def shard_numbers(modules: list[str] | None = None) -> list[int]:
    """The matrix of a run: every shard of SHARD_COUNT, or just enough for the affected modules."""
    if modules is None:
        return list(range(1, SHARD_COUNT + 1))
    total = sum(weight(module) for module in tested_modules())
    count = shard_count_for(sum(weight(module) for module in modules), total)
    while len(planning_units(modules, count)) < count:
        count -= 1
    return list(range(1, count + 1))


def parse_selector(selector: str) -> tuple[int, int]:
    match = re.fullmatch(r'([1-9][0-9]*)/([1-9][0-9]*)', selector)
    if not match or int(match[1]) > int(match[2]):
        raise ShardError('shard selector must look like k/N with 1 <= k <= N, got %r' % selector)
    return int(match[1]), int(match[2])


def require_count(count: int) -> int:
    if count < 1:
        raise ShardError('shard count must be at least 1, got %d' % count)
    return count


def plan(count: int, modules: list[str] | None = None) -> list[list[str]]:
    """The units of each shard: module names, and ``<module>/tests/<file>.py`` for a split module."""
    tested = tested_modules()
    unknown = sorted(set(modules or ()) - set(tested))
    if unknown:
        raise ShardError('not tested modules: ' + ', '.join(unknown))
    units = planning_units(tested if modules is None else modules, require_count(count))
    return [[unit for group in shard for unit in group] for shard in split(units, count)]


def shard_weight(shard: list[str]) -> int:
    return sum(unit_weight(unit) for unit in shard)


def extras_shard(count: int, modules: list[str] | None = None) -> int:
    """The shard that hosts the once-only extra runs of ``deploy/ci/odoo.sh``: the lightest one of the plan."""
    weights = [shard_weight(shard) for shard in plan(count, modules)]
    return weights.index(min(weights)) + 1


def tags(selector: str, modules: list[str] | None = None) -> str:
    index, count = parse_selector(selector)
    shard = plan(count, modules)[index - 1]
    if not shard:
        raise ShardError('shard %s has no module to test' % selector)
    return ','.join('/' + unit for unit in shard)


def run_all(count: int) -> int:
    """Run every shard in parallel; returns 0 only when all of them passed."""
    require_count(count)
    if not os.environ.get('ODOO_PORT', '').isdigit():
        raise ShardError('ODOO_PORT must be set to the first HTTP port')
    port = int(os.environ['ODOO_PORT'])
    run_id = os.environ.get('GITHUB_RUN_ID') or 'local%d' % time.time()
    logs = tempfile.mkdtemp(prefix='odoo-shards-')
    started = time.monotonic()
    processes = []
    for number in range(1, count + 1):
        env = dict(os.environ, ODOO_PORT=str(port + number - 1), GITHUB_RUN_ID=run_id)
        log = open(os.path.join(logs, 'shard-%d.log' % number), 'w', encoding='utf-8')
        command = ['bash', 'deploy/ci/odoo.sh', '--shard', '%d/%d' % (number, count)]
        processes.append((number, log, subprocess.Popen(command, cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT)))
    failed = 0
    for number, log, process in processes:
        code = process.wait()
        log.close()
        failed += bool(code)
        print('shard %d/%d: %s' % (number, count, 'passed' if code == 0 else 'FAILED (rc=%d), log %s' % (code, log.name)))
    print('logs: %s; wall time %.0f s' % (logs, time.monotonic() - started))
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('matrix').add_argument('--modules')
    tagging = sub.add_parser('tags')
    tagging.add_argument('selector')
    tagging.add_argument('--modules')
    extras = sub.add_parser('extras-shard')
    extras.add_argument('count', type=int)
    extras.add_argument('--modules')
    sub.add_parser('plan').add_argument('count', nargs='?', type=int, default=SHARD_COUNT)
    sub.add_parser('run').add_argument('count', nargs='?', type=int, default=SHARD_COUNT)
    args = parser.parse_args(argv)
    only = None
    try:
        if args.command in ('matrix', 'tags', 'extras-shard') and args.modules is not None:
            only = parse_modules(args.modules)
        if args.command == 'matrix':
            print(json.dumps(shard_numbers(only)))
        elif args.command == 'tags':
            print(tags(args.selector, only))
        elif args.command == 'extras-shard':
            print(extras_shard(args.count, only))
        elif args.command == 'run':
            return run_all(args.count)
        else:
            for number, shard in enumerate(plan(args.count), 1):
                print('%d/%d  %4d weight  %s' % (number, args.count, shard_weight(shard), ','.join(shard)))
    except ShardError as error:
        print('odoo_shards: %s' % error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
