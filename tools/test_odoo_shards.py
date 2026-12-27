"""The Odoo test shards: balanced, complete, disjoint and stable."""
import ast
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import odoo_shards

REQUIRED_VARIABLE = 'LIWAN_REQUIRE_ODOO_SELECTOR'
# Run in a process of its own: importing Odoo sets the time zone and patches the standard library.
SELECTOR_PROBE = '''
import json, sys
sys.path.insert(0, sys.argv[1])
try:
    from odoo.tests.tag_selector import TagsSelector
except (ImportError, SyntaxError, AssertionError) as error:  # missing requirements or a Python Odoo refuses
    print(json.dumps({'problem': 'cannot import the Odoo tag selector from %s: %r' % (sys.argv[1], error)}))
    sys.exit()

def fake_case(module):
    return type('FakeCase', (), {'__module__': module, 'test_tags': {'standard'}, 'test_module': module.split('.')[2],
                                 '_testMethodName': 'test_x'})()

query = json.load(sys.stdin)
print(json.dumps({'selected': {spec: [module for module in query['cases'] if TagsSelector(spec).check(fake_case(module))]
                               for spec in query['specs']}}))
'''


def modules_of(shard):
    """The modules a shard tests, whole or in part."""
    return {unit.partition('/')[0] for unit in shard}


def file_units(module):
    """The unit of every ``tests/test_*.py`` of a module on disk."""
    return ['%s/tests/%s' % (module, path.name) for path in (odoo_shards.ADDONS / module / 'tests').glob('test_*.py')]


def full_coverage(modules, units):
    """The sorted units that test ``modules`` once each, given which of them ``units`` splits by file."""
    split_modules = modules_of(unit for unit in units if '/' in unit)
    whole = [module for module in modules if module not in split_modules]
    return sorted(whole + [unit for module in split_modules for unit in file_units(module)])


class SplitTest(unittest.TestCase):
    WEIGHTS = {'a': 475, 'b': 372, 'c': 165, 'd': 137, 'e': 110, 'f': 97, 'g': 1}

    def test_every_module_lands_in_exactly_one_shard(self):
        shards = odoo_shards.split(self.WEIGHTS, 3)
        flat = [m for shard in shards for m in shard]
        self.assertEqual(sorted(flat), sorted(self.WEIGHTS))

    def test_shards_are_balanced_and_stable(self):
        shards = odoo_shards.split(self.WEIGHTS, 3)
        totals = [sum(self.WEIGHTS[m] for m in shard) for shard in shards]
        self.assertLessEqual(max(totals) - min(totals), 150)
        self.assertEqual(shards, odoo_shards.split(dict(reversed(list(self.WEIGHTS.items()))), 3))

    def test_selector_is_validated(self):
        self.assertEqual(odoo_shards.parse_selector('2/3'), (2, 3))
        for bad in ('0/3', '4/3', '2', 'a/b', '1/0'):
            with self.subTest(selector=bad), self.assertRaises(odoo_shards.ShardError):
                odoo_shards.parse_selector(bad)


class ShardCountTest(unittest.TestCase):
    def test_count_follows_the_share_of_the_total_weight(self):
        share = 100  # the weight one shard carries
        total = share * odoo_shards.SHARD_COUNT
        cases = {0: 1, 1: 1, share: 1, share + 1: 2, 2 * share: 2, 2 * share + 1: 3,
                 (odoo_shards.SHARD_COUNT - 1) * share + 1: odoo_shards.SHARD_COUNT, total: odoo_shards.SHARD_COUNT,
                 10 * total: odoo_shards.SHARD_COUNT}
        for weight, count in cases.items():
            with self.subTest(weight=weight):
                self.assertEqual(odoo_shards.shard_count_for(weight, total, odoo_shards.SHARD_COUNT), count)

    def test_a_small_change_gets_few_shards(self):
        total = sum(odoo_shards.weight(m) for m in odoo_shards.release_modules())
        self.assertEqual(odoo_shards.shard_count_for(total // 12, total, odoo_shards.SHARD_COUNT), 1)
        self.assertLessEqual(odoo_shards.shard_count_for(total // 4, total, odoo_shards.SHARD_COUNT), 3)

    def test_a_module_that_is_split_gets_more_than_one_shard(self):
        self.assertGreater(len(odoo_shards.shard_numbers(['liwan_finance'])), 1)

    def test_shards_never_outnumber_the_units(self):
        with mock.patch.object(odoo_shards, 'shard_count_for', return_value=odoo_shards.SHARD_COUNT):
            for module in ('liwan_tasks_pmo', 'liwan_notify'):
                numbers = odoo_shards.shard_numbers([module])
                with self.subTest(module=module):
                    self.assertEqual(len(numbers), min(odoo_shards.SHARD_COUNT, len(file_units(module))))
                    self.assertTrue(all(odoo_shards.plan(len(numbers), [module])))

    def test_no_modules_means_every_shard(self):
        self.assertEqual(odoo_shards.shard_numbers(), list(range(1, odoo_shards.SHARD_COUNT + 1)))

    def test_all_release_modules_need_every_shard(self):
        self.assertEqual(odoo_shards.shard_numbers(odoo_shards.release_modules()), list(range(1, odoo_shards.SHARD_COUNT + 1)))


class AffectedTagsTest(unittest.TestCase):
    def test_only_the_affected_modules_are_planned_and_tagged(self):
        modules = ['liwan_finance', 'liwan_hr_finance', 'liwan_pmo']
        count = len(odoo_shards.shard_numbers(modules))
        shards = [odoo_shards.tags('%d/%d' % (k, count), modules).split(',') for k in range(1, count + 1)]
        self.assertTrue(all(tag.startswith('/') for shard in shards for tag in shard))
        units = [tag[1:] for shard in shards for tag in shard]
        self.assertIn('liwan_finance', modules_of(unit for unit in units if '/' in unit))
        self.assertEqual(sorted(units), full_coverage(modules, units))
        self.assertTrue(all(odoo_shards.plan(count, modules)))

    def test_a_non_release_module_is_refused(self):
        with self.assertRaisesRegex(odoo_shards.ShardError, 'not_a_module'):
            odoo_shards.tags('1/1', ['liwan_hr', 'not_a_module'])

    def test_an_empty_shard_is_refused(self):
        count = len(file_units('liwan_tasks_pmo')) + 1
        with self.assertRaisesRegex(odoo_shards.ShardError, 'no module'):
            odoo_shards.tags('%d/%d' % (count, count), ['liwan_tasks_pmo'])

    def test_the_module_list_is_parsed_and_must_not_be_empty(self):
        self.assertEqual(odoo_shards.parse_modules('a,b'), ['a', 'b'])
        with self.assertRaises(odoo_shards.ShardError):
            odoo_shards.parse_modules('')


class WeightTest(unittest.TestCase):
    def test_counts_test_methods_and_floors_at_one(self):
        with tempfile.TemporaryDirectory() as root:
            tests = Path(root) / 'm' / 'tests'
            tests.mkdir(parents=True)
            (tests / 'test_a.py').write_text('class T(Case):\n    def test_x(self): pass\n    def test_y(self): pass\n    def helper(self): pass\n')
            (tests / 'common.py').write_text('def test_not_counted(): pass\n')
            (Path(root) / 'empty' / 'tests').mkdir(parents=True)
            self.assertEqual(odoo_shards.weight('m', Path(root)), 2)
            self.assertEqual(odoo_shards.weight('empty', Path(root)), 1)

    def test_the_cost_factor_scales_a_module_and_rounds_to_whole_weight(self):
        with tempfile.TemporaryDirectory() as root:
            tests = Path(root) / 'm' / 'tests'
            tests.mkdir(parents=True)
            (tests / 'test_a.py').write_text('class T(Case):\n' + ''.join('    def test_%d(self): pass\n' % n for n in range(3)))
            with mock.patch.dict(odoo_shards.COST_FACTOR, {'m': 2.4}):
                self.assertEqual(odoo_shards.weight('m', Path(root)), 7)

    def test_without_the_flag_only_own_test_methods_are_counted(self):
        with tempfile.TemporaryDirectory() as root:
            tests = Path(root) / 'm' / 'tests'
            tests.mkdir(parents=True)
            test_a = tests / 'test_a.py'
            test_b = tests / 'test_b.py'
            test_c = tests / 'test_c.py'
            test_a.write_text('class A(Case):\n    def test_one(self): pass\n    def test_two(self): pass\n')
            test_b.write_text('from .test_a import A\nclass B(A):\n    def test_three(self): pass\n')
            test_c.write_text('from . import test_b\nclass C(test_b.B):\n    def test_four(self): pass\n')
            self.assertEqual(odoo_shards.files_weight('m', [test_a]), 2)
            self.assertEqual(odoo_shards.files_weight('m', [test_b]), 1)
            self.assertEqual(odoo_shards.files_weight('m', [test_c]), 1)
            self.assertEqual(odoo_shards.weight('m', Path(root)), 4)

    def test_flag_on_class_counts_same_addon_inherited_methods_once_each(self):
        with tempfile.TemporaryDirectory() as root:
            tests = Path(root) / 'm' / 'tests'
            tests.mkdir(parents=True)
            test_a = tests / 'test_a.py'
            test_b = tests / 'test_b.py'
            test_c = tests / 'test_c.py'
            test_a.write_text('class A(Case):\n    def test_shared(self): pass\n    def test_only_a(self): pass\n')
            test_b.write_text('from .test_a import A\nclass B(A):\n    def test_only_b(self): pass\n')
            test_c.write_text(
                'from odoo.addons.m.tests.test_b import B\n'
                'class C(B):\n'
                '    allow_inherited_tests_method = True\n'
                '    def test_shared(self): pass\n'
                '    def test_only_c(self): pass\n',
            )
            self.assertEqual(odoo_shards.files_weight('m', [test_a]), 2)
            self.assertEqual(odoo_shards.files_weight('m', [test_b]), 1)
            self.assertEqual(odoo_shards.files_weight('m', [test_c]), 4)
            self.assertEqual(odoo_shards.weight('m', Path(root)), 7)

    def test_flag_on_same_addon_base_is_inherited_by_subclasses(self):
        with tempfile.TemporaryDirectory() as root:
            tests = Path(root) / 'm' / 'tests'
            tests.mkdir(parents=True)
            test_a = tests / 'test_a.py'
            test_b = tests / 'test_b.py'
            test_c = tests / 'test_c.py'
            test_a.write_text(
                'class A(Case):\n'
                '    allow_inherited_tests_method = True\n'
                '    def test_one(self): pass\n'
                '    def test_two(self): pass\n',
            )
            test_b.write_text('from .test_a import A\nclass B(A):\n    def test_three(self): pass\n')
            test_c.write_text('from . import test_b\nclass C(test_b.B):\n    def test_four(self): pass\n')
            self.assertEqual(odoo_shards.files_weight('m', [test_a]), 2)
            self.assertEqual(odoo_shards.files_weight('m', [test_b]), 3)
            self.assertEqual(odoo_shards.files_weight('m', [test_c]), 4)
            self.assertEqual(odoo_shards.weight('m', Path(root)), 9)

    def test_baseless_mixin_counts_zero_on_its_own_and_counts_through_flagged_subclass(self):
        with tempfile.TemporaryDirectory() as root:
            tests = Path(root) / 'm' / 'tests'
            tests.mkdir(parents=True)
            test_mix = tests / 'test_mix.py'
            test_sub = tests / 'test_sub.py'
            test_mix.write_text(
                'class FlaggedMixin:\n'
                '    allow_inherited_tests_method = True\n'
                '    def test_m1(self): pass\n'
                '    def test_m2(self): pass\n'
                'class PlainMixin:\n'
                '    def test_p1(self): pass\n',
            )
            test_sub.write_text(
                'from .test_mix import FlaggedMixin, PlainMixin\n'
                'class FlaggedSub(FlaggedMixin, Case):\n'
                '    def test_s1(self): pass\n'
                'class PlainSub(PlainMixin, Case):\n'
                '    def test_s2(self): pass\n',
            )
            self.assertEqual(odoo_shards._file_test_count('m', test_mix), 0)
            self.assertEqual(odoo_shards.files_weight('m', [test_mix]), 1)
            self.assertEqual(odoo_shards.files_weight('m', [test_sub]), 4)
            self.assertEqual(odoo_shards.weight('m', Path(root)), 4)

    def counts(self, sources):
        """The static count of each test file of an addon holding ``sources`` (file name -> text)."""
        with tempfile.TemporaryDirectory() as root:
            tests = Path(root) / 'm' / 'tests'
            tests.mkdir(parents=True)
            for name, text in sources.items():
                (tests / name).write_text(text)
            return {path.name: odoo_shards._file_test_count('m', path) for path in odoo_shards.test_files('m', Path(root))}

    def test_the_nearest_flag_assignment_decides(self):
        base = 'class A(Case):\n    allow_inherited_tests_method = True\n    def test_a(self): pass\n'
        for value, count in {'False': 1, 'compute()': 1, 'True': 2}.items():
            with self.subTest(value=value):
                sub = 'class B(A):\n    allow_inherited_tests_method = %s\n    def test_b(self): pass\n' % value
                leaf = 'from .test_sub import B\nclass C(B):\n    def test_c(self): pass\n'
                self.assertEqual(self.counts({'test_sub.py': base + sub, 'test_leaf.py': leaf}),
                                 {'test_sub.py': 1 + count, 'test_leaf.py': 1 if count == 1 else 3})

    def test_the_first_base_that_has_the_flag_decides(self):
        mixins = ('class Bare:\n    def test_bare(self): pass\n'
                  'class Off:\n    allow_inherited_tests_method = False\n'
                  'class On:\n    allow_inherited_tests_method = True\n')
        for bases, count in {'Bare, Off, On, Case': 1, 'Bare, On, Off, Case': 2}.items():
            with self.subTest(bases=bases):
                self.assertEqual(self.counts({'test_a.py': mixins + 'class T(%s):\n    def test_t(self): pass\n' % bases}),
                                 {'test_a.py': count})

    def test_a_class_that_never_leaves_the_test_files_counts_zero(self):
        plain = ('class M1:\n    def test_1(self): pass\n'
                 'class M2(M1):\n    allow_inherited_tests_method = True\n    def test_2(self): pass\n'
                 'class M3(object):\n    def test_3(self): pass\n')
        self.assertEqual(self.counts({
            'test_plain.py': plain,
            'test_sub.py': 'from .test_plain import M2, M3\nclass M4(M3):\n    def test_4(self): pass\n'
                           'class T(M2, M3, Case):\n    def test_t(self): pass\n',
        }), {'test_plain.py': 0, 'test_sub.py': 4})

    def test_an_import_cycle_between_test_files_terminates(self):
        self.assertEqual(self.counts({
            'test_a.py': 'from . import test_b\nclass A(Case):\n    allow_inherited_tests_method = True\n'
                         '    def test_a(self): pass\nclass A2(test_b.B):\n    def test_a2(self): pass\n',
            'test_b.py': 'from . import test_a\nclass B(test_a.A):\n    def test_b(self): pass\n',
        }), {'test_a.py': 4, 'test_b.py': 2})

    def test_names_that_import_each_other_terminate_without_a_test_case(self):
        self.assertEqual(self.counts({
            'test_a.py': 'from .test_b import X\nclass A(X):\n    def test_a(self): pass\n',
            'test_b.py': 'from .test_a import X\n',
        }), {'test_a.py': 0, 'test_b.py': 0})

    def test_a_base_is_found_through_a_file_that_only_reimports_it(self):
        self.assertEqual(self.counts({
            'test_base.py': 'class Base(Case):\n    allow_inherited_tests_method = True\n    def test_base(self): pass\n'
                            'class Mixin:\n    def test_mixin(self): pass\n',
            'common.py': 'from odoo.tests import TransactionCase\nfrom .test_base import Base as Shared, Mixin\n',
            'test_sub.py': 'from .common import Mixin, Shared, TransactionCase\nclass Sub(Shared):\n    def test_sub(self): pass\n'
                           'class Plain(Mixin):\n    def test_plain(self): pass\n'
                           'class Direct(TransactionCase):\n    def test_direct(self): pass\n',
        }), {'test_base.py': 1, 'test_sub.py': 3})

    def test_a_nul_byte_raises_shard_error(self):
        with self.assertRaisesRegex(odoo_shards.ShardError, r'cannot parse .*test_nul\.py'):
            self.counts({'test_nul.py': 'class T(Case):\n    pass\n\0'})

    def test_unparsable_test_file_raises_shard_error(self):
        with tempfile.TemporaryDirectory() as root:
            tests = Path(root) / 'm' / 'tests'
            tests.mkdir(parents=True)
            broken = tests / 'test_broken.py'
            broken.write_text('class Broken(Case):\n    def test_x(:\n')
            with self.assertRaises(odoo_shards.ShardError) as ctx:
                odoo_shards.weight('m', Path(root))
            message = str(ctx.exception)
            self.assertIn(str(broken), message)
            self.assertIn('%d.%d.%d' % sys.version_info[:3], message)

    def test_bases_outside_the_addon_are_ignored(self):
        with tempfile.TemporaryDirectory() as root:
            other = Path(root) / 'other' / 'tests'
            other.mkdir(parents=True)
            (other / 'test_ext.py').write_text('class ExtBase(Case):\n    def test_ext_a(self): pass\n    def test_ext_b(self): pass\n')
            tests = Path(root) / 'm' / 'tests'
            tests.mkdir(parents=True)
            test_sub = tests / 'test_sub.py'
            test_sub.write_text(
                'from odoo.tests import TransactionCase\n'
                'from odoo.addons.other.tests.test_ext import ExtBase\n'
                'from ...other.tests.test_ext import ExtBase as RelExt\n'
                'class Sub(ExtBase, RelExt, TransactionCase):\n'
                '    allow_inherited_tests_method = True\n'
                '    def test_local(self): pass\n',
            )
            self.assertEqual(odoo_shards.files_weight('m', [test_sub]), 1)
            self.assertEqual(odoo_shards.weight('m', Path(root)), 1)


class PlanningUnitsTest(unittest.TestCase):
    LOADER = 'from odoo.addons.liwan_core.testing import import_all_tests\n\nimport_all_tests(__name__)\n'

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addons = Path(directory.name)
        self.add_module('heavy', {'test_a.py': 6, 'test_b.py': 3, 'test_c.py': 3, 'test_empty.py': 0})
        self.add_module('light', {'test_a.py': 2})

    def add_module(self, module, files):
        tests = self.addons / module / 'tests'
        tests.mkdir(parents=True)
        (tests / '__init__.py').write_text(self.LOADER)
        for name, count in files.items():
            body = ''.join('    def test_%d(self): pass\n' % n for n in range(count)) or '    pass\n'
            (tests / name).write_text('class T(Case):\n' + body)

    def units(self, count):
        return odoo_shards.planning_units(['heavy', 'light'], count, self.addons)

    def test_a_module_above_the_mean_shard_is_cut_into_balanced_groups_of_files(self):
        self.assertEqual(self.units(2), {
            ('heavy/tests/test_a.py', 'heavy/tests/test_empty.py'): 7,
            ('heavy/tests/test_b.py', 'heavy/tests/test_c.py'): 6,
            ('light',): 2,
        })

    def test_one_shard_splits_nothing(self):
        self.assertEqual(self.units(1), {('heavy',): 12, ('light',): 2})

    def test_a_module_with_one_test_file_stays_whole(self):
        self.assertEqual(odoo_shards.planning_units(['light'], 3, self.addons), {('light',): 2})

    def test_a_module_is_cut_further_while_a_group_of_files_is_above_the_target(self):
        self.add_module('even', {'test_a.py': 5, 'test_b.py': 5, 'test_c.py': 5})
        self.assertEqual(odoo_shards.module_units('even', 8, self.addons), {
            ('even/tests/test_a.py',): 5, ('even/tests/test_b.py',): 5, ('even/tests/test_c.py',): 5})

    def test_a_file_heavier_than_the_target_is_a_group_of_its_own(self):
        self.assertEqual(odoo_shards.module_units('heavy', 5, self.addons), {
            ('heavy/tests/test_a.py',): 6, ('heavy/tests/test_b.py', 'heavy/tests/test_empty.py'): 4,
            ('heavy/tests/test_c.py',): 3})

    def test_a_new_test_file_joins_a_shard_without_being_listed(self):
        def planned():
            return sorted(unit for group in self.units(2) for unit in group)
        before = planned()
        (self.addons / 'heavy/tests/test_new.py').write_text('class T(Case):\n    def test_new(self): pass\n')
        self.assertEqual(planned(), sorted([*before, 'heavy/tests/test_new.py']))

    def test_a_split_module_that_does_not_import_all_tests_is_refused(self):
        for text in ('from . import test_a\n', '# import_all_tests(__name__)\n'):
            (self.addons / 'heavy/tests/__init__.py').write_text(text)
            with self.subTest(text=text), self.assertRaisesRegex(odoo_shards.ShardError, 'heavy .* import_all_tests'):
                self.units(2)
        self.assertIn(('heavy',), self.units(1))

    def test_a_split_module_without_a_tests_init_is_refused(self):
        (self.addons / 'heavy/tests/__init__.py').unlink()
        with self.assertRaisesRegex(odoo_shards.ShardError, 'heavy .* import_all_tests'):
            self.units(2)

    def test_a_split_module_with_a_test_subpackage_is_refused(self):
        (self.addons / 'heavy/tests/test_more').mkdir()
        (self.addons / 'heavy/tests/test_more/__init__.py').touch()
        with self.assertRaisesRegex(odoo_shards.ShardError, 'heavy .* outside'):
            self.units(2)

    def test_a_split_module_with_migration_tests_is_refused(self):
        (self.addons / 'heavy/migrations/19.0.1.0.1/tests').mkdir(parents=True)
        with self.assertRaisesRegex(odoo_shards.ShardError, 'heavy .* outside'):
            self.units(2)

    def test_a_split_module_with_upgrade_tests_is_refused(self):
        (self.addons / 'heavy/upgrades/tests').mkdir(parents=True)
        with self.assertRaisesRegex(odoo_shards.ShardError, 'heavy .* outside'):
            self.units(2)


class TestedModulesTest(unittest.TestCase):
    SEPARATE_DATABASE = {'liwan_registry_probe'}  # test-only registry contribution, run by deploy/ci/odoo.sh on its own database

    def test_every_addon_with_tests_is_in_a_shard_or_has_its_own_run(self):
        with_tests = {path.parent.parent.name for path in odoo_shards.ADDONS.glob('*/tests/test_*.py')}
        planned = {module for shard in odoo_shards.plan(odoo_shards.SHARD_COUNT) for module in modules_of(shard)}
        self.assertEqual(sorted(with_tests - planned - self.SEPARATE_DATABASE), [])

    def test_the_separate_database_modules_are_run_by_the_odoo_stage_and_stay_out_of_the_shards(self):
        script = (Path(odoo_shards.__file__).resolve().parent.parent / 'deploy/ci/odoo.sh').read_text(encoding='utf-8')
        planned = {module for shard in odoo_shards.plan(odoo_shards.SHARD_COUNT) for module in modules_of(shard)}
        for module in self.SEPARATE_DATABASE:
            with self.subTest(module=module):
                self.assertIn('-i "$install"', script)
                self.assertIn('run_tests "registry-probe" "$PROBE_DB" %s /%s' % (module, module), script)
                self.assertNotIn(module, planned)
                self.assertNotIn(module, odoo_shards.release_modules())

    def test_a_tested_dependency_is_planned_but_is_not_a_release_module(self):
        planned = {module for shard in odoo_shards.plan(odoo_shards.SHARD_COUNT) for module in modules_of(shard)}
        for module in odoo_shards.TESTED_DEPENDENCIES:
            with self.subTest(module=module):
                self.assertIn(module, planned)
                self.assertNotIn(module, odoo_shards.release_modules())
                self.assertIn('/' + module, odoo_shards.tags('1/1').split(','))

    def test_the_tested_dependencies_are_installed_by_the_release(self):
        installed = set(odoo_shards.release_modules())
        for module in odoo_shards.TESTED_DEPENDENCIES:
            with self.subTest(module=module):
                self.assertTrue(any(module in ast.literal_eval((odoo_shards.ADDONS / m / '__manifest__.py').read_text()).get('depends', ())
                                    for m in installed))


class CostFactorTest(unittest.TestCase):
    def test_every_factor_names_a_tested_module(self):
        self.assertLessEqual(set(odoo_shards.COST_FACTOR), set(odoo_shards.tested_modules()))

    def test_no_shard_outweighs_the_mean_by_more_than_fifteen_percent(self):
        for count in (4, odoo_shards.SHARD_COUNT):
            with self.subTest(count=count):
                weights = [odoo_shards.shard_weight(shard) for shard in odoo_shards.plan(count)]
                self.assertLessEqual(max(weights), 1.15 * sum(weights) / count)

    def test_the_modules_that_dominate_the_release_are_not_in_one_shard(self):
        heaviest = {'liwan_finance', 'liwan_hr', 'liwan_pmo'}
        homes = [shard for shard in odoo_shards.plan(odoo_shards.SHARD_COUNT) if heaviest & modules_of(shard)]
        self.assertGreaterEqual(len(homes), 2)


class RerunSuitesTest(unittest.TestCase):
    """The files that generate their classes from other modules' suites, whose tests the static count cannot see."""

    def test_a_rerun_file_counts_the_tests_of_its_suites(self):
        with tempfile.TemporaryDirectory() as root:
            for name, count in {'again/tests/test_modes_a.py': 1, 'again/tests/test_other.py': 2,
                                'suite/tests/test_x.py': 3, 'suite/tests/test_y.py': 4}.items():
                path = Path(root) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('class T(Case):\n' + ''.join('    def test_%d(self): pass\n' % n for n in range(count)))
            with mock.patch.object(odoo_shards, 'RERUN_SUITES', {'again/tests/test_modes_*.py': ('suite',)}):
                tests = Path(root) / 'again/tests'
                self.assertEqual(odoo_shards.files_weight('again', [tests / 'test_modes_a.py']), 1 + 3 + 4)
                self.assertEqual(odoo_shards.files_weight('again', [tests / 'test_other.py']), 2)

    def test_the_patterns_name_exactly_the_files_that_generate_a_suite(self):
        generating = {'%s/tests/%s' % (path.parents[1].name, path.name) for path in odoo_shards.ADDONS.glob('*/tests/test_*.py')
                      if 'generate(globals(),' in path.read_text(encoding='utf-8')}
        named = {'%s/tests/%s' % (path.parents[1].name, path.name)
                 for pattern in odoo_shards.RERUN_SUITES for path in odoo_shards.ADDONS.glob(pattern)}
        self.assertTrue(named)
        self.assertEqual(generating, named)

    def test_the_suites_are_the_ones_the_files_run_again(self):
        source = (odoo_shards.ADDONS / 'liwan_inventory_sales/tests/sales_modes.py').read_text(encoding='utf-8')
        suites = next(ast.literal_eval(node.value) for node in ast.parse(source).body
                      if isinstance(node, ast.Assign) and node.targets[0].id == 'SUITES')
        self.assertEqual(list(odoo_shards.RERUN_SUITES.values()), [suites])


class CommandTest(unittest.TestCase):
    def output(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(odoo_shards.main(list(argv)), 0)
        return out.getvalue().strip()

    def test_matrix_lists_every_shard_number(self):
        self.assertEqual(json.loads(self.output('matrix')), list(range(1, odoo_shards.SHARD_COUNT + 1)))

    def test_selector_picks_that_shards_tags(self):
        count = odoo_shards.SHARD_COUNT
        planned = odoo_shards.plan(count)
        for k in range(1, count + 1):
            self.assertEqual(self.output('tags', '%d/%d' % (k, count)), ','.join('/' + unit for unit in planned[k - 1]))

    def test_modules_narrow_the_matrix_and_the_tags(self):
        self.assertEqual(json.loads(self.output('matrix', '--modules', 'liwan_notify,liwan_tasks_pmo')), [1])
        self.assertEqual(self.output('tags', '1/1', '--modules', 'liwan_notify,liwan_tasks_pmo'),
                         '/liwan_notify,/liwan_tasks_pmo')
        self.assertEqual(json.loads(self.output('matrix', '--modules', 'liwan_inventory_sales,liwan_hr')), [1, 2, 3])

    def test_extras_shard_is_the_lightest_shard_of_the_plan(self):
        for modules in (None, ['liwan_finance', 'liwan_hr', 'liwan_notify']):
            only = ['--modules', ','.join(modules)] if modules else []
            for count in (2, odoo_shards.SHARD_COUNT):
                with self.subTest(count=count, modules=modules):
                    weights = [odoo_shards.shard_weight(shard) for shard in odoo_shards.plan(count, modules)]
                    host = int(self.output('extras-shard', str(count), *only))
                    self.assertEqual(weights[host - 1], min(weights))

    def test_a_single_shard_hosts_the_extras(self):
        self.assertEqual(self.output('extras-shard', '1'), '1')

    def test_ci_script_is_valid_bash(self):
        script = Path(__file__).resolve().parents[1] / 'deploy' / 'ci' / 'odoo.sh'
        subprocess.run(['bash', '-n', str(script)], check=True)

    def test_invalid_count_and_missing_port_are_refused(self):
        with self.assertRaises(odoo_shards.ShardError):
            odoo_shards.plan(0)
        with self.assertRaises(odoo_shards.ShardError):
            odoo_shards.run_all(0)


class ReleaseTest(unittest.TestCase):
    def test_every_plan_covers_the_tested_modules_once(self):
        tested = odoo_shards.tested_modules()
        for count in range(1, odoo_shards.SHARD_COUNT + 3):
            with self.subTest(count=count):
                units = [unit for shard in odoo_shards.plan(count) for unit in shard]
                self.assertEqual(sorted(units), full_coverage(tested, units))

    def test_a_single_shard_tags_whole_modules_only(self):
        self.assertEqual(sorted(odoo_shards.tags('1/1').split(',')), sorted('/' + m for m in odoo_shards.tested_modules()))

    def test_file_tags_have_the_form_odoo_matches(self):
        count = odoo_shards.SHARD_COUNT
        tagged = [t for k in range(1, count + 1) for t in odoo_shards.tags('%d/%d' % (k, count)).split(',')]
        file_tags = [tag for tag in tagged if tag.count('/') > 1]
        self.assertTrue(file_tags)
        for tag in file_tags:
            self.assertRegex(tag, r'\A/\w+/tests/test_\w+\.py\Z')

    def test_no_module_name_reads_as_a_file_tag(self):
        """Odoo's file pattern ends in an unescaped ``.py``: ``/liwan_xpy`` would parse as a file and select nothing."""
        self.assertEqual([module for module in odoo_shards.tested_modules() if module.endswith('py')], [])


class RequiredSelectorTest(unittest.TestCase):
    """Where CI sets the flag, a checkout without the selector fails the test instead of skipping it."""

    def run_setup(self, flag):
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {'ODOO_ROOT': root, REQUIRED_VARIABLE: flag}):
            OdooSelectorTest.setUpClass()

    def test_the_flag_turns_the_skip_into_a_failure(self):
        with self.assertRaisesRegex(AssertionError, REQUIRED_VARIABLE + '=1 and .* has no odoo/tests/tag_selector.py'):
            self.run_setup('1')

    def test_without_the_flag_the_test_skips_with_the_reason(self):
        with self.assertRaisesRegex(unittest.SkipTest, 'has no odoo/tests/tag_selector.py'):
            self.run_setup('')


class OdooSelectorTest(unittest.TestCase):
    """Our tags against the ``TagsSelector`` of the Odoo checkout; skipped where there is none (CI's odoo stage has it)."""

    BANK = 'odoo.addons.liwan_finance.tests.test_finance_bank'
    BANK_RULES = 'odoo.addons.liwan_finance.tests.test_finance_bank_rules'
    NOTIFY = 'odoo.addons.liwan_notify.tests.test_notify'
    FILE_TAG = '/liwan_finance/tests/test_finance_bank.py'
    MIXED_TAGS = '/liwan_notify,' + FILE_TAG

    @classmethod
    def setUpClass(cls):
        cls.selected, problem = cls.probe(os.environ.get('ODOO_ROOT'))
        if problem:
            if os.environ.get(REQUIRED_VARIABLE) == '1':
                raise AssertionError('%s=1 and %s' % (REQUIRED_VARIABLE, problem))
            raise unittest.SkipTest(problem)

    @classmethod
    def probe(cls, root):
        """The test modules each spec selects, and why the selector of ``root`` cannot be used (None when it can)."""
        if not root:
            return None, '$ODOO_ROOT names no Odoo checkout'
        if not (Path(root) / 'odoo/tests/tag_selector.py').is_file():
            return None, '%s has no odoo/tests/tag_selector.py' % root
        query = {'specs': [cls.FILE_TAG, cls.MIXED_TAGS], 'cases': [cls.BANK, cls.BANK_RULES, cls.NOTIFY]}
        process = subprocess.run([sys.executable, '-B', '-c', SELECTOR_PROBE, root], input=json.dumps(query),
                                 capture_output=True, text=True, check=False)
        if process.returncode:
            raise AssertionError('the selector probe failed: ' + process.stderr)
        answer = json.loads(process.stdout)
        return answer.get('selected'), answer.get('problem')

    def test_a_file_tag_selects_that_file_only(self):
        self.assertEqual(self.selected[self.FILE_TAG], [self.BANK])

    def test_a_mixed_list_selects_the_module_and_the_file(self):
        self.assertEqual(self.selected[self.MIXED_TAGS], [self.BANK, self.NOTIFY])


if __name__ == '__main__':
    unittest.main()
