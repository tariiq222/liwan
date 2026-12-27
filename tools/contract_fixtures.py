"""Refresh or check the contract fixtures in packages/contracts/fixtures.

``LiwanApiCase`` records real JSON responses of the routes listed in
``packages/contracts/fixtures/manifest.json`` while the Odoo tests of their addons
run (opt-in through ``LIWAN_CONTRACT_FIXTURES``). The vitest suite in
``packages/contracts`` parses every committed fixture with its zod schema.

    python3 -B tools/contract_fixtures.py            # regenerate the committed fixtures
    python3 -B tools/contract_fixtures.py --check    # fail when their structure differs from a fresh run
    python3 -B tools/contract_fixtures.py --tags --shard k/N     # the Odoo test tags of shard k of N, comma-separated
    python3 -B tools/contract_fixtures.py --mark k/N DIR         # write the shard marker into a recording directory
    python3 -B tools/contract_fixtures.py --compare DIR [DIR ...]  # merge the shard recordings, compare with the committed fixtures

The recorder keeps, per route, the response that is largest in ``fixture_rank`` order (size, then serialised
text; ``odoo-addons/liwan_api/tests/common.py``). Merging shard directories applies that same function, so the
merged result equals a single run whatever the split. Every recording directory carries a ``shard.txt``
marker (``k/N``). In CI (``deploy/ci/contract-fixtures.sh``) it is written only after that shard's Odoo run is
green; the local ``record()`` marks its single 1/1 recording whatever the exit code and judges the code itself.
``--compare`` fails unless the directories are exactly the N shards 1/N..N/N, so a missing, duplicated,
unfinished or empty CI recording cannot pass.

Drift is judged on structure (key paths, JSON types, nullness), not bytes, so dates, numbers
and ids cannot make the check flaky. Writing refuses when the Odoo run fails.

This runs the Odoo tests of the fixture addons on a scratch database (slow), so it is
not part of ``npm test``. Full CI on main pushes and full dispatches (``deploy/ci/contract-fixtures.sh --shard k/N``) records
the fixtures of its shard's test tags (``--tags --shard``), one job per shard, and a final job
calls ``--compare`` with every shard's directory.
"""
from __future__ import annotations

import argparse
import ast
import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import odoo_shards

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / 'packages' / 'contracts' / 'fixtures'
ENV_VAR = 'LIWAN_CONTRACT_FIXTURES'
RECORDER = REPO / 'odoo-addons' / 'liwan_api' / 'tests' / 'common.py'
SHARD_COUNT = 4  # shards of the CI run; the workflow matrix must list exactly 1..SHARD_COUNT
MARKER = 'shard.txt'  # not a dotfile: actions/upload-artifact skips hidden files
EVENTS_DIR = 'events'  # hand-written event fixtures (fixtures/events/README.md), never recorded, listed or deleted here


class RecordingError(Exception):
    """The recording directories are not the complete, finished set of shards of one run."""

    def __init__(self, problems):
        super().__init__('; '.join(problems))
        self.problems = problems


def manifest_entries():
    return json.loads((FIXTURES / 'manifest.json').read_text())['fixtures']


def fixture_addons():
    return sorted({entry['addon'] for entry in manifest_entries()})


def shard_tags(selector):
    """The Odoo test tags of shard ``selector`` (k/N) over the fixture addons, dividing heavy addons by test file."""
    index, count = odoo_shards.parse_selector(selector)
    units = odoo_shards.planning_units(fixture_addons(), odoo_shards.require_count(count))
    shard = odoo_shards.split(units, count)[index - 1]
    if not shard:
        raise odoo_shards.ShardError('shard %s has no fixture addon to test' % selector)
    return ['/' + unit for group in shard for unit in group]


@functools.lru_cache(maxsize=1)
def recorder_rank():
    """``fixture_rank`` of the recorder, the one definition of which recorded response wins.

    ``common.py`` imports odoo, so only that pure function is compiled out of it.
    """
    tree = ast.parse(RECORDER.read_text(encoding='utf-8'))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'fixture_rank')
    namespace = {'json': json}
    exec(compile(ast.Module([function], []), str(RECORDER), 'exec'), namespace)
    return namespace['fixture_rank']


def fixture_rank(body):
    return recorder_rank()(body)


def mark(directory, selector):
    """Declare ``directory`` the finished recording of shard ``selector``."""
    odoo_shards.parse_selector(selector)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / MARKER).write_text(selector + '\n')


def shard_problems(directories):
    """Why ``directories`` are not exactly the N finished shards 1/N..N/N of one run (empty when they are)."""
    problems, found = [], {}
    for directory in directories:
        marker = directory / MARKER
        if not directory.is_dir():
            problems.append('%s: not a directory' % directory)
            continue
        if not marker.is_file():
            problems.append('%s: no %s, so its Odoo run did not finish' % (directory, MARKER))
            continue
        try:
            found.setdefault(odoo_shards.parse_selector(marker.read_text().strip()), []).append(directory)
        except odoo_shards.ShardError as error:
            problems.append('%s: %s: %s' % (directory, MARKER, error))
    counts = {count for _, count in found}
    if len(counts) > 1:
        problems.append('the shards disagree on the shard count: %s' % ', '.join(sorted('%d/%d' % key for key in found)))
    elif counts:
        count = counts.pop()
        problems += ['shard %d/%d is recorded in %d directories' % (index, count, len(dirs))
                     for (index, _), dirs in sorted(found.items()) if len(dirs) > 1]
        problems += ['shard %d/%d is missing' % (index, count) for index in range(1, count + 1) if (index, count) not in found]
    if not directories:
        problems.append('no recording directory given')
    return problems


def merge(directories, target):
    """Write into ``target`` the response of highest ``fixture_rank`` per fixture across the shard directories."""
    problems = shard_problems(directories)
    if problems:
        raise RecordingError(problems)
    target.mkdir(parents=True, exist_ok=True)
    best = {}
    for directory in directories:
        for name in fixture_files(directory):
            rank = fixture_rank(json.loads((directory / name).read_text(encoding='utf-8')))
            if name not in best or rank > best[name]:
                best[name] = rank
    for name, (_, text) in sorted(best.items()):
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        (target / name).write_text(text, encoding='utf-8')


def record(directory, base):
    """Run every fixture addon in one Odoo process (shard 1/1) and record into ``directory``."""
    command = [sys.executable, '-B', str(REPO / 'tools' / 'odoo_test.py'),
               '--addons', ','.join(fixture_addons()), '--no-dependents', '--base', base]
    code = subprocess.run(command, env=dict(os.environ, **{ENV_VAR: str(directory)}), cwd=REPO, check=False).returncode
    mark(directory, '1/1')
    return code


def fixture_files(directory):
    """The recorded fixture files under ``directory``; the hand-written ``events/`` tree is not one of them."""
    names = (path.relative_to(directory).as_posix() for path in directory.rglob('*.json') if path.name != 'manifest.json')
    return sorted(name for name in names if name.split('/', 1)[0] != EVENTS_DIR)


def signature(value):
    """Structure of a JSON value: key paths, JSON types and nullness, with list elements merged by shape.

    ``--check`` compares signatures, not bytes, so dates, document numbers and ids that change
    between runs cannot make it flaky while an added, removed or retyped key still does.
    """
    if isinstance(value, dict):
        return {key: signature(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        shapes = []
        for item in value:
            shape = signature(item)
            if shape not in shapes:
                shapes.append(shape)
        return sorted(shapes, key=json.dumps)
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'boolean'
    return 'number' if isinstance(value, (int, float)) else 'string'


def same_structure(left, right):
    return signature(json.loads(left.read_text())) == signature(json.loads(right.read_text()))


def differences(fresh):
    expected = {entry['name'] + '.json' for entry in manifest_entries()}
    produced = set(fixture_files(fresh))
    problems = [] if expected else ['the manifest lists no fixture, so nothing was compared']
    problems += [f'{name}: the Odoo tests did not record this route' for name in sorted(expected - produced)]
    problems += [f'{name}: no manifest entry' for name in sorted(produced - expected)]
    problems += [f'{name}: structure differs from the committed fixture' for name in sorted(expected & produced)
                 if not (FIXTURES / name).exists() or not same_structure(fresh / name, FIXTURES / name)]
    return problems


def install(fresh):
    """Make the committed fixtures match the manifest: write changed ones, delete unlisted files."""
    names = {entry['name'] + '.json' for entry in manifest_entries()}
    for name in fixture_files(FIXTURES):
        if name not in names:
            (FIXTURES / name).unlink()
    for name in sorted(names):
        target = FIXTURES / name
        if not target.exists() or not same_structure(fresh / name, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(fresh / name, target)
    return len(names)


def report(problems, context):
    for problem in problems:
        sys.stderr.write('contract_fixtures: %s (%s)\n' % (problem, context))
    return 1 if problems else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--check', action='store_true', help='fail when the regenerated fixture structure differs from the committed one')
    parser.add_argument('--compare', type=Path, nargs='+', metavar='DIR',
                        help='merge the shard recordings in the DIRs (exactly shards 1/N..N/N) and compare their structure with the committed fixtures; runs no tests')
    parser.add_argument('--tags', action='store_true', help='with --shard: print the Odoo test tags of that shard, comma-separated, and exit')
    parser.add_argument('--shard', metavar='k/N', help='the shard --tags prints')
    parser.add_argument('--mark', nargs=2, metavar=('k/N', 'DIR'), help='write the finished-shard marker of shard k/N into DIR and exit')
    parser.add_argument('--base', default='main', help='base ref passed to odoo_test.py (default: main)')
    args = parser.parse_args(argv)
    if args.tags != bool(args.shard):
        parser.error('--tags and --shard go together')
    try:
        if args.tags:
            sys.stdout.write(','.join(shard_tags(args.shard)) + '\n')
            return 0
        if args.mark:
            mark(Path(args.mark[1]), args.mark[0])
            return 0
        with tempfile.TemporaryDirectory(prefix='liwan-contract-fixtures-') as tmp:
            work = Path(tmp)
            merged = work / 'merged'
            if args.compare:
                merge(args.compare, merged)
                return report(differences(merged), 'recorded run')
            code = record(work / 'recorded', args.base)
            merge([work / 'recorded'], merged)
            problems = differences(merged)
            if args.check:
                # The Odoo suites are gated elsewhere; the rc is shown so a failing run is not mistaken for drift.
                return report(problems, 'odoo tests rc=%d' % code)
            if code or any('did not record' in problem for problem in problems):
                sys.stderr.write('contract_fixtures: refusing to write: odoo tests rc=%d, %s\n' % (code, '; '.join(problems) or 'all routes recorded'))
                return 1
            sys.stdout.write('contract_fixtures: %d fixtures match the manifest\n' % install(merged))
            return 0
    except RecordingError as error:
        return report(error.problems, 'shard recordings')
    except odoo_shards.ShardError as error:
        sys.stderr.write('contract_fixtures: %s\n' % error)
        return 1


if __name__ == '__main__':
    sys.exit(main())
