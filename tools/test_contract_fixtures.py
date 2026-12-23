"""tools/contract_fixtures.py: structure, not bytes, nothing compared is a failure, and shard merging equals one run."""
import ast
import contextlib
import io
import itertools
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import contract_fixtures


class FixtureDirectories(unittest.TestCase):
    """A committed directory with its manifest, and a fresh one marked as the single shard."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.committed = self.root / 'committed'
        self.fresh = self.root / 'fresh'
        for directory in (self.committed, self.fresh):
            directory.mkdir()
        contract_fixtures.mark(self.fresh, '1/1')
        manifest = [{'name': 'app/list', 'addon': 'liwan_a'}, {'name': 'app/detail', 'addon': 'liwan_b'},
                    {'name': 'other/list', 'addon': 'liwan_a'}]
        (self.committed / 'manifest.json').write_text(json.dumps({'fixtures': manifest}))
        patcher = mock.patch.object(contract_fixtures, 'FIXTURES', self.committed)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, directory, name, value):
        target = directory / (name + '.json')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(value))

    def both(self, value, fresh=None):
        for name in ('app/list', 'app/detail', 'other/list'):
            self.write(self.committed, name, value)
            self.write(self.fresh, name, value if fresh is None else fresh)

    def run_compare(self, *directories):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            return contract_fixtures.main(['--compare', *map(str, directories)]), err.getvalue()


class CompareTest(FixtureDirectories):
    def test_the_addons_come_from_the_manifest(self):
        self.assertEqual(contract_fixtures.fixture_addons(), ['liwan_a', 'liwan_b'])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(contract_fixtures.main(['--tags', '--shard', '1/1']), 0)
        self.assertEqual(out.getvalue(), '/liwan_a,/liwan_b\n')

    def test_shards_of_a_temporary_manifest_cover_every_fixture_addon_once(self):
        manifest = [{'name': 'a/x', 'addon': 'liwan_a'}, {'name': 'b/x', 'addon': 'liwan_b'},
                    {'name': 'c/x', 'addon': 'liwan_c'}, {'name': 'a/y', 'addon': 'liwan_a'}]
        (self.committed / 'manifest.json').write_text(json.dumps({'fixtures': manifest}))
        addons = ['liwan_a', 'liwan_b', 'liwan_c']
        for count in range(1, len(addons) + 1):
            with self.subTest(count=count):
                shards = [contract_fixtures.shard_tags('%d/%d' % (index, count)) for index in range(1, count + 1)]
                self.assertTrue(all(shards))
                self.assertEqual(sorted(itertools.chain(*shards)), ['/' + addon for addon in addons])
        with self.assertRaisesRegex(contract_fixtures.odoo_shards.ShardError, 'no fixture addon'):
            contract_fixtures.shard_tags('4/4')

    def test_changed_values_with_the_same_structure_pass(self):
        self.both({'items': [{'id': 1, 'name': 'a', 'due': None}], 'total': 1},
                  {'items': [{'id': 9, 'name': 'b', 'due': None}, {'id': 2, 'name': 'c', 'due': None}], 'total': 2})
        self.assertEqual(self.run_compare(self.fresh), (0, ''))

    def test_an_added_removed_or_retyped_key_fails(self):
        for fresh in ({'id': 1, 'extra': 1}, {}, {'id': 'x'}, {'id': None}):
            with self.subTest(fresh=fresh):
                self.both({'id': 1}, fresh)
                code, err = self.run_compare(self.fresh)
                self.assertEqual(code, 1)
                self.assertIn('app/list.json: structure differs', err)

    def test_a_route_the_tests_did_not_record_fails(self):
        self.both({'id': 1})
        (self.fresh / 'app' / 'detail.json').unlink()
        code, err = self.run_compare(self.fresh)
        self.assertEqual(code, 1)
        self.assertIn('app/detail.json: the Odoo tests did not record this route', err)

    def test_an_empty_or_missing_directory_fails(self):
        self.both({'id': 1})
        (self.root / 'empty').mkdir()
        for directory, problem in ((self.root / 'empty', 'no shard.txt'), (self.root / 'absent', 'not a directory')):
            with self.subTest(directory=directory.name):
                code, err = self.run_compare(directory)
                self.assertEqual(code, 1)
                self.assertIn(problem, err)

    def test_a_directory_with_a_marker_but_no_recordings_fails(self):
        self.both({'id': 1})
        empty = self.root / 'marked'
        contract_fixtures.mark(empty, '1/1')
        code, err = self.run_compare(empty)
        self.assertEqual(code, 1)
        self.assertEqual(err.count('did not record this route'), 3)

    def test_a_fixture_without_a_manifest_entry_fails(self):
        self.both({'id': 1})
        self.write(self.fresh, 'app/stray', {'id': 1})
        code, err = self.run_compare(self.fresh)
        self.assertEqual(code, 1)
        self.assertIn('app/stray.json: no manifest entry', err)

    def test_the_hand_written_event_fixtures_are_never_reported_or_deleted(self):
        self.both({'id': 1})
        event = {'event': {'id': 'x'}, 'signed': {}}
        for directory in (self.committed, self.fresh):
            self.write(directory, 'events/subscription.created', event)
        self.assertEqual(self.run_compare(self.fresh), (0, ''))
        self.assertEqual(contract_fixtures.install(self.fresh), 3)
        self.assertEqual(json.loads((self.committed / 'events' / 'subscription.created.json').read_text()), event)

    def test_an_empty_manifest_compares_nothing_and_fails(self):
        (self.committed / 'manifest.json').write_text(json.dumps({'fixtures': []}))
        code, err = self.run_compare(self.fresh)
        self.assertEqual(code, 1)
        self.assertIn('nothing was compared', err)


class ShardsTest(FixtureDirectories):
    """Several recording directories: exactly the N finished shards compare, and they merge like one run."""

    def shard(self, name, selector, **fixtures):
        directory = self.root / name
        for fixture, value in fixtures.items():
            self.write(directory, fixture.replace('__', '/'), value)
        contract_fixtures.mark(directory, selector)
        return directory

    def three_routes(self, value):
        return {'app__list': value, 'app__detail': value, 'other__list': value}

    def test_shards_that_together_record_every_route_compare(self):
        for name in ('app/list', 'app/detail', 'other/list'):
            self.write(self.committed, name, {'id': 1})
        first = self.shard('one', '1/2', app__list={'id': 7}, other__list={'id': 8})
        second = self.shard('two', '2/2', app__detail={'id': 9})
        self.assertEqual(self.run_compare(first, second), (0, ''))
        self.assertEqual(self.run_compare(second, first), (0, ''))

    def test_a_route_no_shard_recorded_still_fails(self):
        for name in ('app/list', 'app/detail', 'other/list'):
            self.write(self.committed, name, {'id': 1})
        code, err = self.run_compare(self.shard('one', '1/2', app__list={'id': 7}), self.shard('two', '2/2', app__detail={'id': 9}))
        self.assertEqual(code, 1)
        self.assertIn('other/list.json: the Odoo tests did not record this route', err)

    def test_the_richest_response_across_shards_is_compared(self):
        for name in ('app/list', 'app/detail', 'other/list'):
            self.write(self.committed, name, {'id': 1, 'items': [{'a': 1}]})
        poor = {'id': 1, 'items': []}
        rich = {'id': 1, 'items': [{'a': 1}]}
        code, err = self.run_compare(self.shard('one', '1/2', **self.three_routes(poor)), self.shard('two', '2/2', **self.three_routes(rich)))
        self.assertEqual((code, err), (0, ''))
        code, err = self.run_compare(self.shard('three', '1/1', **self.three_routes(poor)))
        self.assertEqual(code, 1)
        self.assertIn('structure differs', err)

    def test_an_incomplete_or_inconsistent_set_of_shards_fails_before_comparing(self):
        routes = self.three_routes({'id': 1})
        for name in ('app/list', 'app/detail', 'other/list'):
            self.write(self.committed, name, {'id': 1})
        cases = {
            'a missing shard': ([self.shard('a1', '1/2', **routes)], 'shard 2/2 is missing'),
            'a missing middle shard': ([self.shard('b1', '1/3', **routes), self.shard('b3', '3/3', **routes)], 'shard 2/3 is missing'),
            'a duplicated shard': ([self.shard('c1', '1/2', **routes), self.shard('c1b', '1/2', **routes)], 'shard 1/2 is recorded in 2 directories'),
            'one directory twice': ([self.shard('d1', '1/1', **routes)] * 2, 'shard 1/1 is recorded in 2 directories'),
            'a wrong count': ([self.shard('e1', '1/2', **routes), self.shard('e2', '2/3', **routes)], 'disagree on the shard count'),
            'a surplus shard': ([self.shard('f1', '1/1', **routes), self.shard('f2', '2/2', **routes)], 'disagree on the shard count'),
            'an empty directory': ([self.shard('g1', '1/2', **routes), self.root / 'g2'], 'no shard.txt'),
            'an absent directory': ([self.shard('h1', '1/2', **routes), self.root / 'absent'], 'not a directory'),
        }
        (self.root / 'g2').mkdir()
        for label, (directories, problem) in cases.items():
            with self.subTest(label):
                code, err = self.run_compare(*directories)
                self.assertEqual(code, 1)
                self.assertIn(problem, err)
                self.assertNotIn('structure differs', err)
                self.assertNotIn('did not record', err)

    def test_an_unreadable_marker_fails(self):
        directory = self.shard('bad', '1/1', **self.three_routes({'id': 1}))
        for text in ('', 'one', '0/1', '2/1', '1/0'):
            with self.subTest(text=text):
                (directory / contract_fixtures.MARKER).write_text(text)
                code, err = self.run_compare(directory)
                self.assertEqual(code, 1)
                self.assertIn('shard selector must look like k/N', err)

    def test_the_marker_is_written_by_the_tool_and_refuses_a_bad_selector(self):
        target = self.root / 'marked' / 'deeper'
        self.assertEqual(contract_fixtures.main(['--mark', '3/4', str(target)]), 0)
        self.assertEqual((target / contract_fixtures.MARKER).read_text(), '3/4\n')
        with self.assertRaises(contract_fixtures.odoo_shards.ShardError):
            contract_fixtures.mark(target, '5/4')


class MergeRuleTest(unittest.TestCase):
    """The rule the recorder applies, and that any split into shards merges to the single-process result."""

    # (fixture, response); the first two and the next-to-last two tie on size but differ in content.
    RECORDS = [('app/list', {'items': [{'n': 'a'}], 'total': 1}), ('app/list', {'items': [{'n': 'b'}], 'total': 1}),
               ('app/list', {'items': [], 'total': 0}), ('app/detail', {'id': 1, 'name': 'y'}),
               ('app/detail', {'id': 1, 'name': 'x'}), ('other/list', {'items': []})]

    def recorder(self, records):
        """What one Odoo process leaves for ``records``: per fixture the largest rank, a tie keeping the first seen."""
        kept = {}
        for name, body in records:
            rank = contract_fixtures.fixture_rank(body)
            if rank > kept.get(name, (0, '')):
                kept[name] = rank
        return {name: rank[1] for name, rank in kept.items()}

    def test_the_rank_is_size_then_the_text_the_recorder_writes(self):
        body = {'b': ['é'], 'a': None}
        size, text = contract_fixtures.fixture_rank(body)
        self.assertEqual(size, len(json.dumps(body)))
        self.assertEqual(text, json.dumps(body, indent=2, sort_keys=True, ensure_ascii=False) + '\n')
        self.assertLess(contract_fixtures.fixture_rank({'a': 'x'}), contract_fixtures.fixture_rank({'a': 'y'}))
        self.assertLess(contract_fixtures.fixture_rank({'a': 'z'}), contract_fixtures.fixture_rank({'a': 'xy'}))

    def test_the_recorder_writes_through_that_function(self):
        tree = ast.parse(contract_fixtures.RECORDER.read_text(encoding='utf-8'))
        recorder = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'record_contract_fixture')
        self.assertIn('fixture_rank', {node.id for node in ast.walk(recorder) if isinstance(node, ast.Name)})

    def merged(self, shards):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directories = []
            for number, texts in enumerate(shards, 1):
                directory = root / ('shard%d' % number)
                directory.mkdir()
                for name, text in texts.items():
                    (directory / (name + '.json')).parent.mkdir(parents=True, exist_ok=True)
                    (directory / (name + '.json')).write_text(text)
                contract_fixtures.mark(directory, '%d/%d' % (number, len(shards)))
                directories.append(directory)
            contract_fixtures.merge(directories, root / 'merged')
            return {path.relative_to(root / 'merged').as_posix()[:-5]: path.read_text()
                    for path in (root / 'merged').rglob('*.json')}

    def test_any_split_into_shards_in_any_order_merges_to_the_single_process_result(self):
        single = self.recorder(self.RECORDS)
        self.assertEqual(single['app/list'], contract_fixtures.fixture_rank({'items': [{'n': 'b'}], 'total': 1})[1])
        generator = random.Random(7)
        for shard_count in (1, 2, 3):
            for assignment in itertools.product(range(shard_count), repeat=len(self.RECORDS)):
                if len(set(assignment)) != shard_count:
                    continue
                parts = [[] for _ in range(shard_count)]
                for record, shard in zip(self.RECORDS, assignment):
                    parts[shard].append(record)
                for part in parts:
                    generator.shuffle(part)
                self.assertEqual(self.merged([self.recorder(part) for part in parts]), single, assignment)

    def test_a_shard_that_recorded_nothing_merges_like_the_rest(self):
        single = self.recorder(self.RECORDS)
        self.assertEqual(self.merged([single, {}]), single)
        self.assertEqual(self.merged([{}, single]), single)


class CliTest(unittest.TestCase):
    """The shard split and the shard count against the committed manifest."""

    def test_every_fixture_addon_is_covered_once_and_finance_is_split(self):
        addons = contract_fixtures.fixture_addons()
        self.assertTrue(addons)
        count = contract_fixtures.SHARD_COUNT
        shards = [contract_fixtures.shard_tags('%d/%d' % (index, count)) for index in range(1, count + 1)]
        self.assertTrue(all(shards))
        tags = list(itertools.chain(*shards))
        self.assertTrue(all(tag.startswith('/') for tag in tags))
        units = [tag[1:] for tag in tags]
        split_addons = {unit.partition('/')[0] for unit in units if '/' in unit}
        self.assertLessEqual(split_addons, set(addons))
        expected = [addon for addon in addons if addon not in split_addons]
        expected += ['%s/tests/%s' % (addon, path.name)
                     for addon in split_addons
                     for path in contract_fixtures.odoo_shards.test_files(addon)]
        self.assertEqual(sorted(units), sorted(expected))
        self.assertNotIn(['/liwan_finance'], shards)
        finance_shards = [shard for shard in shards
                          if any(tag == '/liwan_finance' or tag.startswith('/liwan_finance/') for tag in shard)]
        self.assertGreater(len(finance_shards), 1)

    def test_a_single_shard_tags_whole_fixture_addons(self):
        self.assertEqual(contract_fixtures.shard_tags('1/1'), ['/' + addon for addon in contract_fixtures.fixture_addons()])

    def test_the_split_is_deterministic_and_printed_by_the_tool(self):
        for index in range(1, contract_fixtures.SHARD_COUNT + 1):
            selector = '%d/%d' % (index, contract_fixtures.SHARD_COUNT)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(contract_fixtures.main(['--tags', '--shard', selector]), 0)
            self.assertEqual(out.getvalue(), ','.join(contract_fixtures.shard_tags(selector)) + '\n')

    def test_a_bad_or_empty_shard_is_refused(self):
        count = sum(max(1, len(contract_fixtures.odoo_shards.test_files(addon)))
                    for addon in contract_fixtures.fixture_addons()) + 1
        for selector in ('0/4', '5/4', 'x', '1/%d' % 0, '%d/%d' % (count, count)):
            with self.subTest(selector=selector):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertEqual(contract_fixtures.main(['--tags', '--shard', selector]), 1)
                self.assertIn('contract_fixtures:', err.getvalue())

    def test_tags_and_shard_go_together(self):
        for argv in (['--tags'], ['--shard', '1/4']):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                contract_fixtures.main(argv)


if __name__ == '__main__':
    unittest.main()
