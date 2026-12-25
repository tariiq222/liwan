# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every addon the tree removed names the liwan_api version whose end migration really forgets it (docs/migrations.md).

The restore of an older backup decides from that version whether the migration will still run on it.
"""
import ast
import unittest
from pathlib import Path

ADDONS = Path(__file__).resolve().parents[1] / 'odoo-addons'
API = ADDONS / 'liwan_api'
FORGET = 'forget_removed_addons'


def version_key(version):
    return tuple(int(part) for part in version.split('.'))


def removed_addons():
    tree = ast.parse((API / 'models/removed_addons.py').read_text(encoding='utf-8'))
    (value,) = [node.value for node in tree.body if isinstance(node, ast.Assign) and node.targets[0].id == 'REMOVED_ADDONS']
    return ast.literal_eval(value)


def forgotten_by(migration, removed):
    """The addons the script forgets: those it names, or every removed one when it names none."""
    (call,) = [node for node in ast.walk(ast.parse(migration.read_text(encoding='utf-8')))
               if isinstance(node, ast.Call) and getattr(node.func, 'id', None) == FORGET]
    names = [ast.literal_eval(keyword.value) for keyword in call.keywords if keyword.arg == 'names']
    return set(names[0]) if names else set(removed)


class TestRemovedAddons(unittest.TestCase):
    def setUp(self):
        self.removed = removed_addons()

    def test_each_version_has_the_migration_that_forgets_its_addon(self):
        for name, version in self.removed.items():
            with self.subTest(addon=name):
                migration = API / 'migrations' / version / f'end-{FORGET}.py'
                self.assertTrue(migration.is_file(), migration)
                self.assertIn(name, forgotten_by(migration, self.removed))

    def test_no_later_migration_forgets_the_addon_again(self):
        """The version is the last one that forgets it: a database below it is still helped, one at it is not."""
        for migration in API.glob(f'migrations/*/end-{FORGET}.py'):
            for name in forgotten_by(migration, self.removed):
                with self.subTest(migration=migration.parent.name, addon=name):
                    self.assertLessEqual(version_key(migration.parent.name), version_key(self.removed[name]))

    def test_a_removed_addon_is_gone_from_the_tree_and_its_version_is_reached(self):
        current = ast.literal_eval((API / '__manifest__.py').read_text(encoding='utf-8'))['version']
        for name, version in self.removed.items():
            with self.subTest(addon=name):
                self.assertFalse((ADDONS / name).exists())
                self.assertLessEqual(version_key(version), version_key(current))


if __name__ == '__main__':
    unittest.main()
