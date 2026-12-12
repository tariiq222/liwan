# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Offline tests of deploy/odoo/restored_version_check.py with a fake module model."""
import runpy
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

SCRIPT = Path(__file__).resolve().parent / 'odoo/restored_version_check.py'


class FakeModules:
    """``ir.module.module`` as the check uses it: the installed rows and the manifests of the checkout."""

    def __init__(self, installed, checkout):
        self.installed, self.checkout = installed, checkout

    def search(self, domain, order):
        assert (domain, order) == ([('state', '=', 'installed')], 'name')
        rows = [SimpleNamespace(name=name, latest_version=version) for name, version in sorted(self.installed.items())]
        return SimpleNamespace(filtered=lambda keep: [row for row in rows if keep(row)])

    def get_module_info(self, name):
        return {'version': self.checkout[name]} if name in self.checkout else {}


class TestRestoredVersionCheck(unittest.TestCase):
    def run_check(self, installed, checkout):
        script = runpy.run_path(str(SCRIPT), run_name='restored_version_check')
        stdout = StringIO()
        with redirect_stdout(stdout):
            code = script['main']({'ir.module.module': FakeModules(installed, checkout)})
        return code, stdout.getvalue()

    def test_the_contract_strings_are_fixed(self):
        script = runpy.run_path(str(SCRIPT), run_name='restored_version_check')
        self.assertEqual((script['OK_MARKER'], script['REFUSED_PREFIX']), ('RESTORED_VERSION_OK', 'RESTORED_VERSION_REFUSED '))

    def test_equal_versions_pass(self):
        self.assertEqual(self.run_check({'liwan_core': '19.0.1.23.0'}, {'liwan_core': '19.0.1.23.0'}),
                         (0, 'RESTORED_VERSION_OK\n'))

    def test_a_lower_installed_version_passes_and_the_overlay_is_checked_too(self):
        installed = {'liwan_core': '19.0.1.2.0', 'customer_x_base': '19.0.1.0.0'}
        checkout = {'liwan_core': '19.0.1.23.0', 'customer_x_base': '19.0.1.0.1'}
        self.assertEqual(self.run_check(installed, checkout), (0, 'RESTORED_VERSION_OK\n'))

    def test_a_higher_installed_version_is_refused_with_the_exact_line(self):
        self.assertEqual(self.run_check({'liwan_hr': '19.0.1.24.0'}, {'liwan_hr': '19.0.1.23.0'}),
                         (1, 'RESTORED_VERSION_REFUSED liwan_hr installed=19.0.1.24.0 checkout=19.0.1.23.0\n'))

    def test_a_higher_overlay_version_is_refused(self):
        code, output = self.run_check({'customer_x_base': '19.0.2.0.0'}, {'customer_x_base': '19.0.1.0.0'})
        self.assertEqual((code, output),
                         (1, 'RESTORED_VERSION_REFUSED customer_x_base installed=19.0.2.0.0 checkout=19.0.1.0.0\n'))

    def test_versions_compare_by_component_not_as_strings(self):
        code, output = self.run_check({'liwan_core': '19.0.1.10.0'}, {'liwan_core': '19.0.1.9.0'})
        self.assertEqual((code, output),
                         (1, 'RESTORED_VERSION_REFUSED liwan_core installed=19.0.1.10.0 checkout=19.0.1.9.0\n'))
        self.assertEqual(self.run_check({'liwan_core': '19.0.1.9.0'}, {'liwan_core': '19.0.1.10.0'}),
                         (0, 'RESTORED_VERSION_OK\n'))

    def test_a_module_missing_from_the_checkout_is_refused(self):
        self.assertEqual(self.run_check({'liwan_gone': '19.0.1.0.0'}, {}),
                         (1, 'RESTORED_VERSION_REFUSED liwan_gone installed=19.0.1.0.0 checkout=missing\n'))

    def test_a_malformed_version_is_refused_by_name(self):
        for installed, checkout in (('19.0.x', '19.0.1.0.0'), ('', '19.0.1.0.0'), ('19.0.1.0.0', 'latest')):
            with self.subTest(installed=installed, checkout=checkout):
                code, output = self.run_check({'liwan_core': installed}, {'liwan_core': checkout})
                self.assertEqual(code, 1)
                self.assertEqual(output, f'RESTORED_VERSION_REFUSED liwan_core installed={installed or "none"} checkout={checkout}\n')

    def test_stock_modules_are_ignored(self):
        self.assertEqual(self.run_check({'base': '19.0.9.9.9', 'mail': '99.0'}, {'base': '19.0.1.3', 'mail': '19.0.1.0'}),
                         (0, 'RESTORED_VERSION_OK\n'))

    def test_uninstalled_modules_are_ignored(self):
        # the model filters on state, so a newer module that is not installed never reaches the comparison
        self.assertEqual(self.run_check({}, {'liwan_core': '19.0.1.0.0'}), (0, 'RESTORED_VERSION_OK\n'))

    def test_every_offender_is_named_and_the_marker_is_not_printed(self):
        code, output = self.run_check({'liwan_a': '19.0.2.0.0', 'liwan_b': '19.0.1.0.0', 'liwan_c': '19.0.3.0.0'},
                                      {'liwan_a': '19.0.1.0.0', 'liwan_b': '19.0.1.0.0', 'liwan_c': '19.0.1.0.0'})
        self.assertEqual(code, 1)
        self.assertEqual(output.splitlines(),
                         ['RESTORED_VERSION_REFUSED liwan_a installed=19.0.2.0.0 checkout=19.0.1.0.0',
                          'RESTORED_VERSION_REFUSED liwan_c installed=19.0.3.0.0 checkout=19.0.1.0.0'])
        self.assertNotIn('RESTORED_VERSION_OK', output)

    def test_the_marker_is_printed_exactly_once_on_success(self):
        _, output = self.run_check({'liwan_a': '19.0.1.0.0', 'liwan_b': '19.0.1.0.0'},
                                   {'liwan_a': '19.0.1.0.0', 'liwan_b': '19.0.1.0.0'})
        self.assertEqual(output.count('RESTORED_VERSION_OK'), 1)
        self.assertEqual(output, 'RESTORED_VERSION_OK\n')


if __name__ == '__main__':
    unittest.main()
