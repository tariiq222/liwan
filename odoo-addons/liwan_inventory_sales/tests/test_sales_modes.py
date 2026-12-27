# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every test of the Sales and Sales-finance suites runs under every delivery mode (see ``sales_modes.py``)."""
import inspect
import unittest

from odoo.tests import TransactionCase, tagged

from . import (
    test_sales_modes_none_ordered,
    test_sales_modes_picking_delivered,
    test_sales_modes_picking_ordered,
)
from .sales_modes import EXCLUDED, MODES, SUITES, case_name, own_tests, source_classes

# The test file of each mode.
MODE_FILES = {
    ('none', 'ordered'): test_sales_modes_none_ordered,
    ('picking', 'ordered'): test_sales_modes_picking_ordered,
    ('picking', 'delivered'): test_sales_modes_picking_delivered,
}
GENERATED = {name: entry for file in MODE_FILES.values() for name, entry in file.GENERATED.items()}


@tagged('post_install', '-at_install', 'liwan')
class TestEverySuiteTestRunsUnderEveryMode(TransactionCase):
    """The harness must not skip silently: each source class is generated under each mode and carries its tests."""

    def test_each_suite_has_test_classes_and_each_is_generated_once_per_mode(self):
        self.assertEqual(sorted(MODE_FILES), sorted(MODES), 'each mode needs a test file')
        self.assertEqual(sum(len(file.GENERATED) for file in MODE_FILES.values()), len(GENERATED))
        for addon in SUITES:
            with self.subTest(addon=addon):
                sources = [source for source in source_classes(addon) if source.__name__ not in EXCLUDED]
                self.assertTrue(sources, f'{addon} has no test class to run under the modes')
                for source in sources:
                    for mode, policy in MODES:
                        case = MODE_FILES[mode, policy].GENERATED[case_name(addon, source, mode, policy)].case
                        self.assertEqual((case.delivery_mode, case.goods_policy), (mode, policy))

    def test_the_two_concurrency_races_are_the_only_classes_left_out(self):
        self.assertEqual(sorted(EXCLUDED), ['TestDeliveryHoldRaces', 'TestInvoiceConcurrency'])
        left_out = [source.__name__ for addon in SUITES for source in source_classes(addon) if source.__name__ in EXCLUDED]
        self.assertEqual(sorted(left_out), sorted(EXCLUDED))
        self.assertFalse([name for name, entry in GENERATED.items() if entry.source.__name__ in EXCLUDED])

    def test_each_generated_class_inherits_every_test_of_its_source(self):
        total = 0
        for name, (_addon, source, case) in GENERATED.items():
            with self.subTest(case=name):
                inherited = sorted(own_tests(source))
                self.assertTrue(inherited, 'a class without a test runs nothing')
                self.assertEqual(sorted(own_tests(case)), inherited)
                self.assertEqual(sorted(unittest.TestLoader().getTestCaseNames(case)), sorted(set(inherited) | set(unittest.TestLoader().getTestCaseNames(source))))
                total += len(inherited)
        self.assertGreater(total, 0)
        self.assertEqual(total % len(MODES), 0)

    def test_no_class_is_collected_twice(self):
        """Odoo collects every module attribute that is a test class, so a second name for one class runs it again."""
        for file in MODE_FILES.values():
            with self.subTest(file=file.__name__):
                cases = [
                    member for member in vars(file).values()
                    if inspect.isclass(member) and issubclass(member, unittest.TestCase) and member.__module__ == file.__name__
                ]
                self.assertEqual(len(cases), len(set(cases)))
                self.assertLessEqual({entry.case for entry in file.GENERATED.values()}, set(cases))
