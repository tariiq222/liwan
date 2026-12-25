"""Split the release modules and the tested vendored dependencies into balanced Odoo test shards for the CI ``odoo`` stage.

    python3 -B tools/odoo_shards.py matrix [--modules a,b]   # JSON array of shard numbers, for the workflow matrix
    python3 -B tools/odoo_shards.py tags 2/12 [--modules a,b] # --test-tags value of shard 2 of 12
    python3 -B tools/odoo_shards.py extras-shard N [--modules a,b] # the shard that runs the once-only extra runs (registry-probe, platform-center)
    python3 -B tools/odoo_shards.py plan [N]          # every shard with its units and test weight
    python3 -B tools/odoo_shards.py run [N]           # N shards (6) in parallel locally (deploy/ci/odoo.sh --shard k/N each)

``run`` needs the environment of ``deploy/ci/odoo.sh`` (ODOO_ROOT, ODOO_PYTHON, ODOO_PORT, PG*); shard k
uses ODOO_PORT + k - 1 and its own scratch database. Logs go to a temporary directory it prints.
Six local Odoo processes (the default) on one Postgres can be slow enough to hit the 12 s HTTP test timeout (finance
report tests); a red local run under load is not proof of a defect, so re-run the failing shard alone.

Every shard still installs the whole release module list, which brings in ``TESTED_DEPENDENCIES`` (two to three
minutes on the CI runner, and one more to set the job up); a shard only differs in the tests it runs. The planning unit
is a whole module, or one test file (``<module>/tests/<file>.py``) of a module that is split: a module heavier than the
mean shard (total weight / N) is cut automatically into the fewest groups of whole test files that fit that mean. One
shard never splits anything.

Weights are the static ``test_`` method counts under ``odoo-addons/<module>/tests`` (each subclass's own ``test_``
methods, plus methods inherited from same-addon base classes only when the class sets, or inherits from them,
``allow_inherited_tests_method = True``, plus the suites a file of ``RERUN_SUITES`` generates again), so no history
file exists to go stale, times ``COST_FACTOR`` for modules whose tests run measurably slower or faster per static test;
modules and file groups are assigned heaviest first to the lightest shard.

On a pull request ``--modules`` restricts the run to the affected modules (``tools/ci_scope.py``): only
those are planned, over as few shards as ``shard_count_for`` allows, so a small change does not queue every
shard. Push and full runs pass no ``--modules`` and keep ``SHARD_COUNT`` shards over everything.
"""
from __future__ import annotations

import argparse
import ast
import functools
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from fnmatch import fnmatchcase
from pathlib import Path
from typing import NamedTuple, TypeVar

REPO = Path(__file__).resolve().parents[1]
ADDONS = REPO / 'odoo-addons'
SHARD_COUNT = 12
LOCAL_SHARD_COUNT = 6  # default of `run`: one machine cannot carry the twelve processes of the CI matrix
# Measured seconds per static test relative to the median module (0.87 s across 58 modules), summed from odoo.tests.stats
# of the six shards. Each module's figure is its median over the seven full runs 51702365873, 51711924776, 51722289740,
# 51742598568, 51746685713, 51758826824 and 51767647131 (2026-12-25): one run cannot tell a slow module from a slow
# runner, and the total for nearly the same tests went from 238 to 341 minutes. The static count is each subclass's own test_
# methods, plus methods inherited from resolved same-addon bases only when the class sets, or inherits from them,
# allow_inherited_tests_method = True, plus the suites of RERUN_SUITES. Only modules with at least 20 static tests whose
# factor differs from 1 by more than 1.4x (above 1.4 or below 1/1.4) are listed, rounded to one decimal.
# Refit when the shard times drift apart.
COST_FACTOR = {
    'base_tier_validation': 1.6,
    'liwan_ai': 0.6,
    'liwan_api_account': 2.4,
    'liwan_core': 0.5,
    'liwan_crm': 0.7,
    'liwan_customers': 1.8,
    'liwan_finance': 2.1,
    'liwan_hr_expense_finance': 2.2,
    'liwan_hr_finance': 2.6,
    'liwan_integrations_sa': 0.6,
    'liwan_inventory_finance': 2.0,
    'liwan_inventory_sales': 1.9,
    'liwan_meetings_pmo': 2.2,
    'liwan_notify': 0.4,
    'liwan_platform': 0.3,
    'liwan_pmo_finance': 1.9,
    'liwan_products': 2.2,
    'liwan_sales': 1.5,
    'liwan_sales_finance': 3.1,
    'liwan_sales_subscriptions': 2.4,
    'liwan_subscriptions_finance': 2.6,
}
# Test files that generate their classes at import from the suites of other modules, by pattern under the addons folder:
# the static count cannot see those classes, so such a file also counts the tests of the suites it runs again.
RERUN_SUITES = {'liwan_inventory_sales/tests/test_sales_modes_*.py': ('liwan_sales', 'liwan_sales_finance')}
# Vendored addons that release modules depend on and whose tests include ones written by this team. `-i <release>`
# installs them as dependencies, so their tests run in a shard like a release module's. They stay out of the release
# list (and so out of the catalog and the production install list). `liwan_registry_probe` is not here on purpose:
# it contributes to the registries, so `deploy/ci/odoo.sh` tests it on a database of its own.
TESTED_DEPENDENCIES = ('base_tier_validation',)
IMPORT_ALL_TESTS = re.compile(r'^import_all_tests\(__name__\)', re.MULTILINE)
Key = TypeVar('Key', str, tuple[str, ...])


class _TestClass(NamedTuple):
    methods: frozenset[str]
    bases: tuple[tuple[str, str] | None, ...]  # None is a base from outside the addon's test files; object is left out
    allow_inherited: bool | None  # None when the body does not assign allow_inherited_tests_method


class _Hierarchy(NamedTuple):
    methods: frozenset[str]
    allow_inherited: bool | None
    is_test_case: bool


class _TestFile(NamedTuple):
    classes: dict[str, _TestClass]
    reexports: dict[str, tuple[str, str]]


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


def _same_addon_imports(tree: ast.Module, module: str) -> dict[str, tuple[str, str | None]]:
    """Local name -> ``(sibling stem, imported name or None for a sibling module)`` inside ``<module>/tests``."""
    tests_pkg = f'odoo.addons.{module}.tests'
    tests_prefix = tests_pkg + '.'
    imports: dict[str, tuple[str, str | None]] = {}
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom):
            continue
        target = node.module or ''
        if (node.level == 1 and not target) or (node.level == 0 and target == tests_pkg):
            stem = None
        elif node.level == 1 and '.' not in target:
            stem = target
        elif node.level == 0 and target.startswith(tests_prefix) and '.' not in target.removeprefix(tests_prefix):
            stem = target.removeprefix(tests_prefix)
        else:
            continue
        for alias in node.names:
            if alias.name != '*':
                imports[alias.asname or alias.name] = (alias.name, None) if stem is None else (stem, alias.name)
    return imports


def _resolve_base(
    stem: str,
    class_names: set[str],
    imports: dict[str, tuple[str, str | None]],
    current_class: str,
    base: ast.expr,
) -> tuple[str, str] | None:
    """Target ``(file stem, class name)`` inside ``<module>/tests`` for a base expression, or None if outside."""
    if isinstance(base, ast.Name):
        if base.id in class_names and base.id != current_class:
            return (stem, base.id)
        imported = imports.get(base.id)
        return (imported[0], imported[1]) if imported is not None and imported[1] is not None else None
    if isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name):
        imported = imports.get(base.value.id)
        return (imported[0], base.attr) if imported is not None and imported[1] is None else None
    return None


def _assigned_allow_inherited(node: ast.ClassDef) -> bool | None:
    """Whether ``node``'s body assigns ``allow_inherited_tests_method = True``; None when it does not assign it."""
    allowed = None
    for item in node.body:
        if isinstance(item, ast.Assign):
            targets = item.targets
        elif isinstance(item, ast.AnnAssign) and item.value is not None:
            targets = [item.target]
        else:
            continue
        if any(isinstance(target, ast.Name) and target.id == 'allow_inherited_tests_method' for target in targets):
            allowed = isinstance(item.value, ast.Constant) and item.value.value is True
    return allowed


@functools.lru_cache(maxsize=None)
def _parse_test_file(module: str, path: Path) -> _TestFile:
    """Parse ``path`` once per process, extracting top-level classes and same-addon base targets."""
    try:
        tree = ast.parse(path.read_bytes(), filename=str(path))
    except (SyntaxError, ValueError) as error:  # ValueError: a NUL byte before Python 3.12
        version = '%d.%d.%d' % sys.version_info[:3]
        raise ShardError(f'cannot parse {path} with Python {version}: {error}') from error
    imports = _same_addon_imports(tree, module)
    class_defs = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    class_names = {node.name for node in class_defs}
    classes: dict[str, _TestClass] = {}
    for node in class_defs:
        methods = frozenset(
            item.name for item in node.body
            if isinstance(item, ast.FunctionDef) and item.name.startswith('test_')
        )
        bases = tuple(
            _resolve_base(path.stem, class_names, imports, node.name, base) for base in node.bases
            if not (isinstance(base, ast.Name) and base.id == 'object')
        )
        classes[node.name] = _TestClass(methods, bases, _assigned_allow_inherited(node))
    reexports = {name: (stem, target) for name, (stem, target) in imports.items() if target is not None}
    return _TestFile(classes, reexports)


def _class_hierarchy(
    module: str,
    tests_dir: Path,
    target: tuple[str, str] | None,
    visiting: frozenset[tuple[str, str]] = frozenset(),
) -> _Hierarchy:
    """What the class ``target`` has through its bases: the ``test_`` methods of the addon's test files, the nearest
    ``allow_inherited_tests_method`` (its own, else that of its bases in order) and whether it reaches a base outside
    those files, which stands for ``TestCase``."""
    if target is None:
        return _Hierarchy(frozenset(), None, True)
    if target in visiting:
        return _Hierarchy(frozenset(), None, False)
    stem, name = target
    path = tests_dir / f'{stem}.py'
    parsed = _parse_test_file(module, path) if path.is_file() else _TestFile({}, {})
    visiting = visiting | {target}
    info = parsed.classes.get(name)
    if info is None:
        return _class_hierarchy(module, tests_dir, parsed.reexports.get(name), visiting)
    bases = [_class_hierarchy(module, tests_dir, base, visiting) for base in info.bases]
    flags = [info.allow_inherited, *(base.allow_inherited for base in bases)]
    return _Hierarchy(
        info.methods.union(*(base.methods for base in bases)),
        next((flag for flag in flags if flag is not None), None),
        any(base.is_test_case for base in bases),
    )


@functools.lru_cache(maxsize=None)
def _file_test_count(module: str, path: Path) -> int:
    """Count each ``TestCase`` subclass's own ``test_`` methods in ``path``, plus same-addon inherited ones when flagged."""
    total = 0
    for name, info in _parse_test_file(module, path).classes.items():
        hierarchy = _class_hierarchy(module, path.parent, (path.stem, name))
        if hierarchy.is_test_case:
            total += len(hierarchy.methods if hierarchy.allow_inherited else info.methods)
    return total


def _rerun_test_count(module: str, path: Path) -> int:
    """The tests of the suites that ``path`` runs again (``RERUN_SUITES``)."""
    suites = [suite for pattern, modules in RERUN_SUITES.items() if fnmatchcase(f'{module}/tests/{path.name}', pattern)
              for suite in modules]
    return sum(_file_test_count(suite, f) for suite in suites for f in test_files(suite, path.parents[2]))


def files_weight(module: str, files: list[Path]) -> int:
    """Test count of ``files`` times the COST_FACTOR of their module; files without tests count as one test."""
    count = sum(_file_test_count(module, f) + _rerun_test_count(module, f) for f in files)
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


def file_chunks(module: str, parts: int, addons: Path = ADDONS) -> list[list[str]]:
    """The ``<module>/tests/<file>.py`` units of a module cut into ``parts`` balanced groups that hold each file once."""
    require_splittable(module, addons)
    return split({'%s/tests/%s' % (module, f.name): files_weight(module, [f]) for f in test_files(module, addons)}, parts)


def module_units(module: str, target: float, addons: Path = ADDONS) -> dict[tuple[str, ...], int]:
    """A module as one unit, or as the fewest chunks of whole test files that each weigh at most ``target``; a file
    heavier than ``target`` is a chunk of its own. A module with fewer than two test files stays whole."""
    module_weight, file_count = weight(module, addons), len(test_files(module, addons))
    if module_weight <= target or file_count < 2:
        return {(module,): module_weight}
    for parts in range(min(math.ceil(module_weight / target), file_count), file_count + 1):
        units = {tuple(chunk): sum(files_weight(module, [addons / unit]) for unit in chunk)
                 for chunk in file_chunks(module, parts, addons)}
        if all(len(chunk) == 1 or chunk_weight <= target for chunk, chunk_weight in units.items()):
            break
    return units


def planning_units(modules: list[str], count: int, addons: Path = ADDONS) -> dict[tuple[str, ...], int]:
    """The groups of units that ``split`` distributes over ``count`` shards, each with its weight.

    ``modules`` are the addons to test, weighed by ``weight`` from their files under ``addons``. A key is ``(module,)``
    for a whole module, or the units of one chunk of a module heavier than the mean shard (``module_units``).
    """
    target = sum(weight(module, addons) for module in modules) / count
    units: dict[tuple[str, ...], int] = {}
    for module in modules:
        units.update(module_units(module, target, addons))
    return units


def parse_modules(text: str) -> list[str]:
    modules = [module for module in text.split(',') if module]
    if not modules:
        raise ShardError('--modules needs at least one module name')
    return modules


def shard_count_for(affected_weight: int, total_weight: int, full_count: int) -> int:
    """Jobs for an affected subset: its share of the ``full_count`` jobs that carry the total weight, rounded up."""
    return min(full_count, max(1, -(-full_count * affected_weight // total_weight)))


def shard_numbers(modules: list[str] | None = None) -> list[int]:
    """The matrix of a run: every shard of SHARD_COUNT, or just enough for the affected modules."""
    if modules is None:
        return list(range(1, SHARD_COUNT + 1))
    total = sum(weight(module) for module in tested_modules())
    count = shard_count_for(sum(weight(module) for module in modules), total, SHARD_COUNT)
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
    sub.add_parser('run').add_argument('count', nargs='?', type=int, default=LOCAL_SHARD_COUNT)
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
