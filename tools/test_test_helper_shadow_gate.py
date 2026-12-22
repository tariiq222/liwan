# Part of Odoo. See LICENSE file for full copyright and licensing details.
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import test_helper_shadow_gate as gate
from test_helper_shadow_gate import ROOT, collect, compare, counts, load_baseline, main

COMMON = '''
from odoo.tests import HttpCase


class LiwanApiCase(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employee = 1

    def api(self, method, path):
        return None


class LiwanPmoCase(LiwanApiCase):
    project_tool_policies = {}

    def freeze_today(self, day):
        return day
'''


def write(root, relative, text):
    path = Path(root) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def names(findings):
    return sorted((f['class'], f['name']) for f in findings)


class TreeCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        write(self.root, 'odoo-addons/liwan_api/tests/common.py', COMMON)

    def scan(self, text, relative='odoo-addons/liwan_demo/tests/test_demo.py'):
        write(self.root, relative, text)
        return collect(self.root)

    def run_main(self, *argv, baseline=None):
        baseline_file = self.root / 'baseline.json'
        if baseline is not None:
            baseline_file.write_text(json.dumps(baseline), encoding='utf-8')
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv), root=self.root, baseline_file=baseline_file)
        return code, out.getvalue(), err.getvalue(), baseline_file


class ShadowGateTest(TreeCase):
    def test_method_hiding_testcase_run_is_reported(self):
        findings = self.scan('from odoo.tests import TransactionCase\n\nclass TestA(TransactionCase):\n    def run(self):\n        return 1\n')
        self.assertEqual(names(findings), [('TestA', 'run')])
        self.assertEqual(findings[0]['line'], 4)
        self.assertEqual(findings[0]['path'], 'odoo-addons/liwan_demo/tests/test_demo.py')
        self.assertIn('odoo.tests.case.TestCase.run', findings[0]['shadows'])

    def test_message_format(self):
        findings = self.scan('class TestA(TransactionCase):\n    def patch(self):\n        pass\n')
        self.assertEqual(
            gate.format_finding(findings[0]),
            "odoo-addons/liwan_demo/tests/test_demo.py:2: class TestA defines 'patch' which shadows BaseCase.patch",
        )

    def test_instance_attribute_in_setup_is_reported(self):
        findings = self.scan('class TestA(HttpCase):\n    def setUp(self):\n        super().setUp()\n        self.session = 1\n')
        self.assertEqual(names(findings), [('TestA', 'session')])
        self.assertEqual(findings[0]['shadows'], 'HttpCase.session')

    def test_class_attribute_in_setupclass_is_reported(self):
        findings = self.scan('class TestA(TransactionCase):\n    @classmethod\n    def setUpClass(cls):\n        super().setUpClass()\n        cls.registry = 1\n')
        self.assertEqual(names(findings), [('TestA', 'registry')])

    def test_http_names_do_not_apply_to_transaction_case(self):
        self.assertEqual(self.scan('class TestA(TransactionCase):\n    def session(self):\n        pass\n'), [])

    def test_assignment_over_a_helper_method_is_reported(self):
        findings = self.scan('class TestA(LiwanApiCase):\n    api = 3\n')
        self.assertEqual(names(findings), [('TestA', 'api')])
        self.assertEqual(findings[0]['shadows'], 'LiwanApiCase.api')

    def test_rebinding_a_helper_data_attribute_is_allowed(self):
        self.assertEqual(self.scan(
            'class TestA(LiwanApiCase):\n    employee = 3\n\n'
            '    @classmethod\n    def setUpClass(cls):\n        super().setUpClass()\n        cls.employee = 4\n\n'
            '    def setUp(self):\n        self.employee = 5\n\n\n'
            'class TestB(LiwanPmoCase):\n    project_tool_policies = {}\n    employee = 1\n',
        ), [])

    def test_def_over_a_helper_data_attribute_is_reported(self):
        findings = self.scan('class TestA(LiwanApiCase):\n    def employee(self):\n        pass\n')
        self.assertEqual(names(findings), [('TestA', 'employee')])
        self.assertEqual(findings[0]['shadows'], 'LiwanApiCase.employee')

    def test_helper_data_rebinding_is_limited_to_helper_bases(self):
        # `profile` is data on no Liwan helper; it belongs to the Odoo base class and still reports.
        findings = self.scan('class TestA(LiwanApiCase):\n    profile = 3\n')
        self.assertEqual(names(findings), [('TestA', 'profile')])

    def test_env_rebinding_from_the_same_env_is_allowed(self):
        self.assertEqual(self.scan(
            'class TestA(TransactionCase):\n    @classmethod\n    def setUpClass(cls):\n        super().setUpClass()\n'
            "        cls.env = cls.env(context={**cls.env.context, 'tz': 'UTC'})\n        cls.env = cls.env.with_user(1)\n\n"
            '    def setUp(self):\n        self.env = self.env(user=2)\n',
        ), [])

    def test_other_env_registry_cr_uid_assignments_are_reported(self):
        findings = self.scan(
            'class TestA(TransactionCase):\n    @classmethod\n    def setUpClass(cls):\n        super().setUpClass()\n'
            '        cls.env = 5\n        cls.registry = cls.env(user=1)\n\n'
            '    def setUp(self):\n        self.cr = 1\n        self.uid = 2\n',
        )
        self.assertEqual(names(findings), [('TestA', 'cr'), ('TestA', 'env'), ('TestA', 'registry'), ('TestA', 'uid')])

    def test_env_call_on_another_object_is_reported(self):
        findings = self.scan('class TestA(TransactionCase):\n    def setUp(self):\n        self.env = other.env(user=1)\n')
        self.assertEqual(names(findings), [('TestA', 'env')])

    def test_class_level_env_assignment_is_reported(self):
        findings = self.scan('class TestA(TransactionCase):\n    env = env(user=1)\n')
        self.assertEqual(names(findings), [('TestA', 'env')])

    def test_helper_collision_through_intermediate_class_and_pmo(self):
        findings = self.scan(
            'class Mid(LiwanPmoCase):\n    pass\n\n\nclass TestA(Mid):\n    def api(self):\n        pass\n\n    def freeze_today(self, day):\n        pass\n',
        )
        self.assertEqual(names(findings), [('TestA', 'api'), ('TestA', 'freeze_today')])
        self.assertEqual(sorted(f['shadows'] for f in findings), ['LiwanApiCase.api', 'LiwanPmoCase.freeze_today'])

    def test_override_calling_super_is_allowed(self):
        self.assertEqual(self.scan(
            'class TestA(HttpCase):\n    def authenticate(self, *args):\n        return super().authenticate(*args)\n\n'
            '    def patch(self, *args):\n        return super(TestA, self).patch(*args)\n',
        ), [])

    def test_lifecycle_hooks_are_allowed_even_without_super(self):
        self.assertEqual(self.scan(
            'class TestA(TransactionCase):\n    def setUp(self):\n        pass\n\n    def tearDown(self):\n        pass\n\n'
            '    @classmethod\n    def setUpClass(cls):\n        pass\n',
        ), [])

    def test_non_test_class_is_ignored(self):
        self.assertEqual(self.scan('class Helper:\n    def run(self):\n        pass\n\n    session = 1\n'), [])

    def test_test_methods_are_ignored(self):
        self.assertEqual(self.scan('class TestA(TransactionCase):\n    def test_run(self):\n        pass\n'), [])

    def test_configuration_attribute_at_class_level_is_allowed_but_not_as_a_method(self):
        self.assertEqual(self.scan("class TestA(HttpCase):\n    test_tags = {'x'}\n    registry_test_mode = False\n    maxDiff = None\n"), [])
        findings = self.scan('class TestA(HttpCase):\n    def browser_size(self):\n        pass\n')
        self.assertEqual(names(findings), [('TestA', 'browser_size')])

    def test_dunder_and_unique_names_are_not_reported(self):
        self.assertEqual(self.scan('class TestA(TransactionCase):\n    __slots__ = ()\n    invoice = 1\n\n    def make_invoice(self):\n        pass\n'), [])

    def test_class_attribute_in_if_block_and_nested_class_count(self):
        findings = self.scan('class TestA(TransactionCase):\n    if True:\n        patch = 1\n\n    class cursor:\n        pass\n')
        self.assertEqual(names(findings), [('TestA', 'cursor'), ('TestA', 'patch')])

    def test_name_is_reported_once_per_class(self):
        findings = self.scan('class TestA(TransactionCase):\n    def setUp(self):\n        self.env = 1\n\n    def env(self):\n        pass\n')
        self.assertEqual(names(findings), [('TestA', 'env')])

    def test_non_tests_folder_is_not_scanned(self):
        write(self.root, 'odoo-addons/liwan_demo/models/m.py', 'class TestA(TransactionCase):\n    def run(self):\n        pass\n')
        self.assertEqual(collect(self.root), [])

    def test_vendor_addons_are_scanned(self):
        write(self.root, 'vendor/odoo-addons/oca_x/tests/test_x.py', 'class TestA(TransactionCase):\n    def run(self):\n        pass\n')
        self.assertEqual(names(collect(self.root)), [('TestA', 'run')])


class RefinementTest(TreeCase):
    def test_mixin_definitions_are_folded_into_the_test_class_and_named_at_the_mixin(self):
        findings = self.scan(
            'class ExportFixture:\n    def run(self):\n        pass\n\n    session = 1\n\n\n'
            'class TestA(ExportFixture, HttpCase):\n    pass\n\n\nclass TestB(ExportFixture, TransactionCase):\n    pass\n',
        )
        # `session` only collides for the HttpCase user; `run` for both, but it is one site.
        self.assertEqual(names(findings), [('ExportFixture', 'run'), ('ExportFixture', 'session')])
        run = next(f for f in findings if f['name'] == 'run')
        self.assertEqual((run['path'], run['line']), ('odoo-addons/liwan_demo/tests/test_demo.py', 2))
        self.assertEqual(run['mixin_of'], ['TestA', 'TestB'])
        self.assertIn('class ExportFixture (mixin of TestA, TestB) defines', gate.format_finding(run))
        session = next(f for f in findings if f['name'] == 'session')
        self.assertEqual(session['mixin_of'], ['TestA'])

    def test_mixin_assignment_in_a_method_and_nested_mixin_are_found(self):
        findings = self.scan(
            'class Inner:\n    def helper(self):\n        self.registry = 1\n\n\n'
            'class Outer(Inner):\n    pass\n\n\nclass TestA(Outer, TransactionCase):\n    pass\n',
        )
        self.assertEqual(names(findings), [('Inner', 'registry')])

    def test_mixin_that_no_test_class_uses_is_ignored(self):
        self.assertEqual(self.scan('class ExportFixture:\n    def run(self):\n        pass\n'), [])

    def test_mixin_behind_a_test_class_is_reported_once(self):
        findings = self.scan(
            'class Fixture:\n    def run(self):\n        pass\n\n\n'
            'class Mid(Fixture, TransactionCase):\n    pass\n\n\nclass TestA(Mid):\n    pass\n',
        )
        self.assertEqual([f['mixin_of'] for f in findings], [['Mid']])

    def test_unresolved_common_base_is_a_test_base_compared_with_every_owner(self):
        findings = self.scan('class TestA(ReportsCommon):\n    def session(self):\n        pass\n\n    def patch(self):\n        pass\n')
        self.assertEqual(names(findings), [('TestA', 'patch'), ('TestA', 'session')])

    def test_common_base_beside_transaction_case_still_gets_http_names(self):
        findings = self.scan('class TestA(ReportsCommon, TransactionCase):\n    def session(self):\n        pass\n')
        self.assertEqual(names(findings), [('TestA', 'session')])

    def test_scanned_common_class_without_a_case_base_is_a_mixin(self):
        write(self.root, 'odoo-addons/liwan_demo/tests/common.py', 'class ReportsCommon:\n    def run(self):\n        pass\n')
        findings = self.scan('class TestA(ReportsCommon):\n    pass\n')
        self.assertEqual(findings, [])

    def test_assignment_in_any_method_is_collected(self):
        findings = self.scan(
            'class TestA(HttpCase):\n    def helper(self):\n        self.opener = 1\n\n'
            '    def test_x(self):\n        self.session = 2\n\n'
            '    @classmethod\n    def prepare(cls):\n        cls.cr = 3\n',
        )
        self.assertEqual(names(findings), [('TestA', 'cr'), ('TestA', 'opener'), ('TestA', 'session')])

    def test_static_method_first_argument_is_not_an_owner(self):
        self.assertEqual(self.scan('class TestA(HttpCase):\n    @staticmethod\n    def make(self):\n        self.session = 1\n'), [])

    def test_helper_data_rebinding_is_allowed_in_any_method(self):
        self.assertEqual(self.scan('class TestA(LiwanApiCase):\n    def switch(self):\n        self.employee = 1\n'), [])

    def test_super_to_another_method_does_not_count(self):
        findings = self.scan('class TestA(TransactionCase):\n    def run(self):\n        super().assertTrue(1)\n')
        self.assertEqual(names(findings), [('TestA', 'run')])

    def test_super_in_a_nested_function_does_not_count(self):
        findings = self.scan(
            'class TestA(TransactionCase):\n    def run(self):\n        def inner():\n            return super().run()\n'
            '        return inner\n\n    def patch(self):\n        return lambda: super().patch()\n',
        )
        self.assertEqual(names(findings), [('TestA', 'patch'), ('TestA', 'run')])

    def test_super_with_arguments_and_property_access_count(self):
        self.assertEqual(self.scan(
            'class TestA(TransactionCase):\n    def patch(self, *a):\n        return super(TestA, self).patch(*a)\n\n'
            '    @property\n    def env(self):\n        return super().env\n',
        ), [])

    def test_env_ref_is_not_an_environment_rebinding(self):
        findings = self.scan(
            "class TestA(TransactionCase):\n    @classmethod\n    def setUpClass(cls):\n        super().setUpClass()\n        cls.env = cls.env.ref('base.user_admin')\n",
        )
        self.assertEqual(names(findings), [('TestA', 'env')])

    def test_class_with_test_methods_and_no_static_test_subclass_is_checked_against_every_owner(self):
        findings = self.scan('class Dynamic:\n    def test_x(self):\n        pass\n\n    def session(self):\n        pass\n\n    def run(self):\n        pass\n')
        self.assertEqual(names(findings), [('Dynamic', 'run'), ('Dynamic', 'session')])

    def test_class_with_a_lifecycle_hook_and_no_subclass_is_checked(self):
        findings = self.scan('class Dynamic:\n    def setUp(self):\n        self.session = 1\n')
        self.assertEqual(names(findings), [('Dynamic', 'session')])

    def test_plain_class_without_test_methods_or_hooks_is_ignored(self):
        self.assertEqual(self.scan('class Helper:\n    def run(self):\n        pass\n'), [])

    def test_mixin_with_test_methods_that_a_test_class_inherits_is_not_checked_twice(self):
        findings = self.scan('class Fixture:\n    def test_x(self):\n        pass\n\n    def run(self):\n        pass\n\n\nclass TestA(Fixture, TransactionCase):\n    pass\n')
        self.assertEqual([f['mixin_of'] for f in findings], [['TestA']])

    def test_posonly_first_argument_is_the_owner(self):
        findings = self.scan('class TestA(HttpCase):\n    def helper(this, /):\n        this.session = 1\n')
        self.assertEqual(names(findings), [('TestA', 'session')])

    def test_with_and_for_targets_on_the_owner_are_collected(self):
        findings = self.scan(
            'class TestA(HttpCase):\n    def helper(self):\n        with open("f") as self.opener:\n            pass\n'
            '        for self.session in range(2):\n            pass\n        for (self.cr, x) in []:\n            pass\n',
        )
        self.assertEqual(names(findings), [('TestA', 'cr'), ('TestA', 'opener'), ('TestA', 'session')])

    def test_test_method_named_like_a_base_attribute_is_reported(self):
        findings = self.scan('class TestA(TransactionCase):\n    def test_tags(self):\n        pass\n')
        self.assertEqual(names(findings), [('TestA', 'test_tags')])

    def test_opener_idiom_is_allowed(self):
        self.assertEqual(self.scan(
            'class TestA(HttpCase):\n    def use_session(self):\n        self.opener = Opener(self)\n\n'
            '    @classmethod\n    def prepare(cls):\n        cls.opener = Opener(cls)\n',
        ), [])

    def test_other_opener_assignments_are_reported(self):
        for value in ('5', 'Opener(other)', 'Opener(self, 1)', 'Opener()', 'make(self)', 'Opener(self.env)'):
            findings = self.scan(f'class TestA(HttpCase):\n    def use_session(self):\n        self.opener = {value}\n')
            self.assertEqual(names(findings), [('TestA', 'opener')], value)
        findings = self.scan('class TestA(HttpCase):\n    def use_session(self):\n        self.env = Opener(self)\n')
        self.assertEqual(names(findings), [('TestA', 'env')])

    def test_env_method_chains_are_rebindings(self):
        self.assertEqual(self.scan(
            'class TestA(TransactionCase):\n    @classmethod\n    def setUpClass(cls):\n        super().setUpClass()\n'
            '        cls.env = cls.env.with_company(1).with_context(a=1)\n        cls.env = cls.env(user=1).sudo()\n',
        ), [])


class BaselineTest(TreeCase):
    PLANTED = 'class TestA(TransactionCase):\n    def run(self):\n        pass\n'
    PATH = 'odoo-addons/liwan_demo/tests/test_demo.py'

    def test_findings_beyond_baseline_fail_with_location(self):
        write(self.root, self.PATH, self.PLANTED)
        code, _out, err, _file = self.run_main(baseline={})
        self.assertEqual(code, 1)
        self.assertIn(f"{self.PATH}:2: class TestA defines 'run' which shadows", err)

    def test_baseline_tolerates_the_finding(self):
        write(self.root, self.PATH, self.PLANTED)
        code, _out, err, _file = self.run_main(baseline={self.PATH: ['run']})
        self.assertEqual((code, err), (0, ''))

    def test_second_class_with_same_name_exceeds_the_allowance(self):
        write(self.root, self.PATH, self.PLANTED + '\n\nclass TestB(TransactionCase):\n    def run(self):\n        pass\n')
        code, _out, err, _file = self.run_main(baseline={self.PATH: ['run']})
        self.assertEqual(code, 1)
        self.assertIn('class TestB defines', err)
        self.assertNotIn('class TestA defines', err)

    def test_stale_baseline_entry_fails(self):
        write(self.root, self.PATH, 'class TestA(TransactionCase):\n    pass\n')
        code, _out, err, _file = self.run_main(baseline={self.PATH: ['run']})
        self.assertEqual(code, 1)
        self.assertIn("baseline entry 'run' no longer occurs: stale, remove it", err)

    def test_baseline_entry_of_a_deleted_file_is_stale(self):
        code, _out, err, _file = self.run_main(baseline={'odoo-addons/gone/tests/test_gone.py': ['patch']})
        self.assertEqual(code, 1)
        self.assertIn('stale', err)

    def test_list_ignores_the_baseline(self):
        write(self.root, self.PATH, self.PLANTED)
        code, out, _err, _file = self.run_main('--list', baseline={self.PATH: ['run']})
        self.assertEqual(code, 0)
        self.assertIn(f"{self.PATH}:2: class TestA defines 'run' which shadows", out)

    def test_json_lists_new_and_stale(self):
        write(self.root, self.PATH, self.PLANTED)
        code, out, _err, _file = self.run_main('--json', baseline={'odoo-addons/gone/tests/test_gone.py': ['patch']})
        self.assertEqual(code, 1)
        items = json.loads(out)
        self.assertEqual(sorted(i['kind'] for i in items), ['shadow', 'stale'])
        self.assertEqual(next(i for i in items if i['kind'] == 'shadow')['name'], 'run')

    def test_write_baseline_refuses_growth_over_an_existing_empty_baseline(self):
        write(self.root, self.PATH, self.PLANTED)
        code, _out, err, baseline_file = self.run_main('--write-baseline', baseline={})
        self.assertEqual(code, 1)
        self.assertIn('refusing to write', err)
        self.assertEqual(json.loads(baseline_file.read_text()), {})

    def test_write_baseline_records_findings_and_the_gate_then_passes(self):
        write(self.root, self.PATH, self.PLANTED)
        code, _out, _err, baseline_file = self.run_main('--write-baseline')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(baseline_file.read_text()), {self.PATH: ['run']})
        self.assertEqual(self.run_main()[0], 0)

    def test_write_baseline_refuses_growth(self):
        write(self.root, self.PATH, self.PLANTED + '\n\nclass TestB(TransactionCase):\n    def patch(self):\n        pass\n')
        code, _out, err, baseline_file = self.run_main('--write-baseline', baseline={self.PATH: ['run']})
        self.assertEqual(code, 1)
        self.assertIn('refusing to write', err)
        self.assertEqual(json.loads(baseline_file.read_text()), {self.PATH: ['run']})

    def test_write_baseline_may_shrink(self):
        write(self.root, self.PATH, self.PLANTED)
        code, _out, _err, baseline_file = self.run_main('--write-baseline', baseline={self.PATH: ['run', 'patch']})
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(baseline_file.read_text()), {self.PATH: ['run']})

    def test_compare_counts_duplicates(self):
        findings = [
            {'path': 'a.py', 'line': 1, 'class': 'A', 'name': 'run', 'shadows': 'x.run'},
            {'path': 'a.py', 'line': 9, 'class': 'B', 'name': 'run', 'shadows': 'x.run'},
        ]
        new, stale = compare(findings, {'a.py': counts(findings)['a.py'] - counts(findings[:1])['a.py']})
        self.assertEqual([f['line'] for f in new], [9])
        self.assertEqual(stale, [])


class RepositoryTest(unittest.TestCase):
    def test_repository_findings_are_all_in_the_baseline(self):
        new, stale = compare(collect(ROOT), load_baseline(gate.BASELINE_FILE))
        self.assertEqual([gate.format_finding(f) for f in new], [])
        self.assertEqual(stale, [])


if __name__ == '__main__':
    unittest.main()
