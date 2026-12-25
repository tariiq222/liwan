# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Catalog checks run offline against a synthetic repository root.

Every negative case builds the smallest repository that must fail, so a passing run
proves the rule fires instead of merely proving the committed catalog is accepted.
"""
from __future__ import annotations

import ast
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import catalog_check

ROOT = Path(__file__).resolve().parents[1]
REAL_CATALOG = ROOT / catalog_check.CATALOG_DIR
CONTROL_PLANE_DOCKERFILE = ROOT / 'deploy' / 'control-plane' / 'Dockerfile'

MANIFEST = """# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': %(name)r,
    'summary': %(summary)r,
    'version': '19.0.1.0.0',
    'license': 'LGPL-3',
    'depends': %(depends)r,
}
"""

REGISTRY = """# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class Demo(models.AbstractModel):
    _inherit = 'liwan.feature.registry'

    @api.model
    def _liwan_feature_definitions(self):
        return super()._liwan_feature_definitions() + (
%(features)s
        )

    @api.model
    def _liwan_module_definitions(self):
        return super()._liwan_module_definitions() + (
            {'id': 'demo_pmo'},
        )
"""


def feature(key, kind, owner, module):
    return "            {'key': %r, 'type': %r, 'owner': %r, 'module': %r},\n" % (
        key, kind, owner, module,
    )


class CatalogFixture:
    """A minimal synthetic repository; subclasses add the tests."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        addons = self.root / 'odoo-addons'
        addons.mkdir()
        self.manifest(addons, 'demo_core', [], 'Demo core')
        self.manifest(addons, 'demo_pmo', ['demo_core'], 'Demo project pillar')
        self.manifest(
            addons, 'liwan_registry_probe', ['demo_core'], catalog_check.TEST_ONLY_MARKER,
        )
        (addons / 'demo_pmo' / 'models').mkdir()
        (addons / 'demo_pmo' / 'models' / 'feature_registry.py').write_text(
            REGISTRY % {'features': (
                feature('pmo.enabled', 'boolean', 'demo_pmo', 'demo_pmo')
                + feature('projects.max_projects', 'limit', 'demo_pmo', 'demo_pmo')
            )},
        )
        catalog = self.root / catalog_check.CATALOG_DIR
        (catalog / 'schema').mkdir(parents=True)
        for schema in sorted((REAL_CATALOG / 'schema').glob('*.json')):
            shutil.copy(schema, catalog / 'schema' / schema.name)
        (catalog / 'industries').mkdir()
        self.write('industries/none.json', {
            'schema_version': 1, 'id': 'none', 'name': 'No industry pack',
            'terminology': {}, 'stage_keys': [], 'project_types': [],
        })
        (catalog / 'solutions').mkdir()
        self.data = {
            'schema_version': 1,
            'id': 'demo',
            'name': 'Demo',
            'industry': 'none',
            'base_modules': ['demo_core'],
            'tiers': [{
                'id': 'projects',
                'name': 'Projects',
                'modules': ['demo_pmo'],
                'features': ['boolean:pmo.enabled', 'limit:projects.max_projects'],
            }],
        }
        self.write('solutions/demo.json', self.data)

    def manifest(self, addons, name, depends, summary):
        target = addons / name
        target.mkdir()
        (target / '__manifest__.py').write_text(
            MANIFEST % {'name': name, 'summary': summary, 'depends': depends},
        )

    def write(self, relative, data):
        path = self.root / catalog_check.CATALOG_DIR / relative
        path.write_text(json.dumps(data))
        return path

    def errors(self):
        return catalog_check.check_catalog(self.root)

    def assert_rejected(self, fragment, data=None):
        if data is not None:
            self.write('solutions/demo.json', data)
        errors = self.errors()
        self.assertTrue(
            any(fragment in error for error in errors),
            f'expected an error mentioning {fragment!r}, got {errors}',
        )


def image_copy_sources(dockerfile: Path = CONTROL_PLANE_DOCKERFILE) -> list[Path]:
    """The build-context paths the image copies: every COPY source, with the destination (the last word) dropped.

    A `--from` copy takes nothing from the build context, so it names no source a tree of this repository must hold.
    """
    sources = []
    for line in dockerfile.read_text(encoding='utf-8').splitlines():
        words = line.split()
        if not words or words[0] != 'COPY' or any(word.startswith('--from=') for word in words):
            continue
        sources.extend(ROOT / word for word in words[1:-1])
    return sources


def imported_files(module: Path, root: Path = ROOT) -> set[Path]:
    """Every repository-local file `module` imports, transitively: `arch_policy`, `liwan_cli.module_closure`, ..."""
    found: set[Path] = set()
    pending = [module]
    while pending:
        path = pending.pop()
        if path in found:
            continue
        found.add(path)
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                target = module_file(name, root)
                if target is not None and target not in found:
                    pending.append(target)
    return found


def module_file(name: str, root: Path = ROOT) -> Path | None:
    """The file a repository-local module name resolves to, or None for a standard-library or installed module."""
    for base in (root, root / 'tools'):
        relative = name.replace('.', '/')
        for candidate in (base / f'{relative}.py', base / relative / '__init__.py'):
            if candidate.is_file():
                return candidate
    return None


IMPORT_AUDIT = """
import json, sys
sys.path.insert(0, sys.argv[1])
opened = []
def audit(event, args):
    if event == 'open' and isinstance(args[0], str):
        opened.append(args[0])
sys.addaudithook(audit)
import catalog_check
print(json.dumps(sorted(set(opened))))
"""


def import_time_reads(root: Path = ROOT) -> set[Path]:
    """The files importing `catalog_check` opens, so a data file read while a module loads is copied too."""
    result = subprocess.run([sys.executable, '-B', '-c', IMPORT_AUDIT, str(root / 'tools')], cwd=root,
                            capture_output=True, check=False, text=True)
    if result.returncode:
        raise AssertionError(f'the import audit failed: {result.stderr.strip()[-2000:]}')
    reads = set()
    for opened in json.loads(result.stdout):
        path = (root / opened).resolve()
        if path.is_file() and root in path.parents:
            reads.add(path)
    return reads


def run_time_reads(root: Path = ROOT) -> set[Path]:
    """The repository files the check opens while it runs, taken from the constant that names them.

    `_check_release_apps` (`catalog_check.py:471-472`) returns silently when `tools/arch_layers.json` is absent, so a
    tree without it still exits 0 while the architecture check did nothing: the file is required by the image, not
    optional for it.
    """
    return {root / catalog_check.ARCH_LAYERS}


class ControlPlaneImage(unittest.TestCase):
    """The published image can run `python3 -B tools/catalog_check.py --root .`, which is what the release expects.

    The image is built from a COPY list, so a module or data file the check needs but the list leaves out fails only
    when a release syncs a catalog: `.12` rolled back with `catalog_sync_failed` because `catalog_check.py` imports
    `arch_policy` and the image copied only the check and `tools/liwan_cli`.
    """

    def test_the_image_copies_every_file_catalog_check_needs(self) -> None:
        sources = image_copy_sources()
        copied = {source.resolve() for source in sources}
        required = imported_files(ROOT / 'tools' / 'catalog_check.py') | import_time_reads() | run_time_reads()
        self.assertIn(ROOT / 'tools' / 'catalog_check.py', required)
        for path in sorted(required):
            with self.subTest(required=str(path.relative_to(ROOT))):
                self.assertTrue(any(path == source or source in path.parents for source in copied),
                                f'the image does not copy {path.relative_to(ROOT)}')

    def test_the_check_runs_on_exactly_what_the_image_copies(self) -> None:
        """Nothing else of the repository exists in this tree: a file the Dockerfile leaves out is missing here.

        The command is the image's own, from the tree's root, so a missing module fails with the same traceback the
        published image raised for release `.12`.
        """
        sources = image_copy_sources()
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / 'app'
            for source in sources:
                target = image / source.relative_to(ROOT)
                target.parent.mkdir(parents=True, exist_ok=True)
                if source.is_dir():
                    shutil.copytree(source, target, dirs_exist_ok=True)
                else:
                    shutil.copy2(source, target)
            for path in sorted(run_time_reads()):
                self.assertTrue((image / path.relative_to(ROOT)).is_file(), f'the image does not copy {path.relative_to(ROOT)}')
            result = subprocess.run([sys.executable, '-B', str(image / 'tools' / 'catalog_check.py'),
                                     '--root', str(image)], cwd=image, capture_output=True, check=False, text=True)
            self.assertEqual(result.returncode, 0, result.stderr.strip()[-2000:])
            self.assertIn('CATALOG_OK', result.stdout)


class CatalogCase(CatalogFixture, unittest.TestCase):
    # ---------------------------------------------------------------- positive

    def test_synthetic_catalog_is_valid(self):
        self.assertEqual(self.errors(), [])
        self.assertEqual(catalog_check.main(['--root', str(self.root)]), 0)

    def test_committed_catalog_is_valid(self):
        self.assertEqual(catalog_check.check_catalog(ROOT), [])
        self.assertEqual(catalog_check.main([]), 0)

    def test_bad_usage_is_rejected(self):
        self.assertEqual(catalog_check.main(['--root']), 2)
        self.assertEqual(catalog_check.main(['--nope', 'x']), 2)

    # ------------------------------------------------------------------ schema

    def test_schema_rejects_a_price_field(self):
        self.data['tiers'][0]['price'] = 199
        self.assert_rejected('unexpected property', self.data)

    def test_schema_rejects_missing_required_property(self):
        del self.data['base_modules']
        self.assert_rejected('missing required property', self.data)

    def test_schema_rejects_a_null_limit_and_a_negative_limit(self):
        for bad in (None, -1, '5', True):
            with self.subTest(limit=bad):
                data = json.loads(json.dumps(self.data))
                data['tiers'][0]['limits'] = {'projects.max_projects': bad}
                data['tiers'][0]['limits']['pmo.enabled'] = 1
                self.assert_rejected('limits', data)

    def test_schema_rejects_duplicate_entries_and_bad_ids(self):
        data = json.loads(json.dumps(self.data))
        data['base_modules'] = ['demo_core', 'demo_core']
        self.assert_rejected('unique', data)

    def test_schema_rejects_unknown_type_and_wrong_prefix(self):
        data = json.loads(json.dumps(self.data))
        data['tiers'][0]['features'] = ['boolean:pmo.enabled', 'limit:pmo.enabled']
        self.assert_rejected('not \'limit\'', data)

    def test_unsupported_schema_keyword_is_refused(self):
        schema = json.loads((REAL_CATALOG / 'schema' / 'solution.schema.json').read_text(encoding='utf-8'))
        schema['properties']['id']['maxLength'] = 10
        with self.assertRaises(catalog_check.SchemaError):
            catalog_check._assert_supported(schema)

    def test_invalid_json_is_reported_as_a_schema_error(self):
        path = self.root / catalog_check.CATALOG_DIR / 'solutions' / 'demo.json'
        path.write_text('{')
        with self.assertRaises(catalog_check.SchemaError):
            self.errors()

    # ---------------------------------------------------------------- semantic

    def test_unknown_module_is_rejected(self):
        self.data['base_modules'] = ['demo_core', 'ghost_module']
        self.assert_rejected('ghost_module', self.data)

    def test_module_file_name_must_match_its_id(self):
        path = self.write('solutions/other.json', self.data)
        self.assert_rejected('must match the file name')
        self.assertTrue(path.exists())

    def test_duplicate_tier_id_is_rejected(self):
        self.data['tiers'].append(dict(self.data['tiers'][0]))
        self.assert_rejected('duplicate tier id', self.data)

    def test_base_and_optional_overlap_is_rejected(self):
        self.data['tiers'][0]['modules'] = ['demo_pmo', 'demo_core']
        self.assert_rejected('both a base module and an optional module', self.data)

    def test_unknown_feature_is_rejected(self):
        self.data['tiers'][0]['features'] = ['boolean:pmo.enabled', 'boolean:pmo.ghost']
        self.assert_rejected('not declared in the registry', self.data)

    def test_feature_of_an_uninstalled_owner_is_rejected(self):
        self.data['tiers'][0]['modules'] = []
        self.assert_rejected('which this tier does not install', self.data)

    def test_unknown_industry_is_rejected(self):
        self.data['industry'] = 'health'
        self.assert_rejected('health', self.data)

    def test_tier_addon_reference_must_be_declared(self):
        self.data['tiers'][0]['addons'] = ['ghost_addon']
        self.assert_rejected('is not a declared addon', self.data)

    def test_declared_addon_is_accepted_and_its_modules_are_checked(self):
        self.data['addons'] = [{'id': 'extra', 'name': 'Extra', 'modules': ['demo_pmo']}]
        self.data['tiers'][0]['addons'] = ['extra']
        self.assertEqual(self.errors(), [])

    def test_addon_feature_must_be_declared_in_the_registry(self):
        self.data['addons'] = [{
            'id': 'extra', 'name': 'Extra', 'modules': ['demo_pmo'],
            'features': ['boolean:pmo.ghost'],
        }]
        self.assert_rejected('not declared in the registry', self.data)

    def test_addon_feature_prefix_must_match_the_registry_type(self):
        self.data['addons'] = [{
            'id': 'extra', 'name': 'Extra', 'modules': ['demo_pmo'],
            'features': ['limit:pmo.enabled'],
        }]
        self.assert_rejected("not 'limit'", self.data)

    def test_addon_feature_owner_must_be_installed_by_the_addon(self):
        self.data['addons'] = [{
            'id': 'extra', 'name': 'Extra', 'modules': ['demo_core'],
            'features': ['boolean:pmo.enabled'],
        }]
        self.assert_rejected('this addon does not install', self.data)

    def test_base_module_declared_as_an_addon_module_is_rejected(self):
        self.data['addons'] = [{'id': 'extra', 'name': 'Extra', 'modules': ['demo_core']}]
        self.assert_rejected('both a base module and an optional module', self.data)

    def test_module_declared_by_two_addons_is_rejected(self):
        self.data['addons'] = [
            {'id': 'extra', 'name': 'Extra', 'modules': ['demo_pmo']},
            {'id': 'more', 'name': 'More', 'modules': ['demo_pmo']},
        ]
        self.assert_rejected('is declared by both', self.data)

    def test_tier_cannot_borrow_an_unreferenced_addons_modules(self):
        """A sibling addon's modules are not installed by a tier that ignores it."""
        self.data['addons'] = [{'id': 'extra', 'name': 'Extra', 'modules': ['demo_pmo']}]
        self.data['tiers'][0]['modules'] = []
        self.assert_rejected('this tier does not install', self.data)

    def test_tier_may_use_the_modules_of_the_addon_it_references(self):
        self.data['addons'] = [{'id': 'extra', 'name': 'Extra', 'modules': ['demo_pmo']}]
        self.data['tiers'][0]['modules'] = []
        self.data['tiers'][0]['addons'] = ['extra']
        self.assertEqual(self.errors(), [])

    def test_missing_liwan_dependency_is_rejected(self):
        addons = self.root / 'odoo-addons'
        (addons / 'demo_pmo' / '__manifest__.py').write_text(MANIFEST % {
            'name': 'demo_pmo', 'summary': 'Demo', 'depends': ['demo_core', 'liwan_ghost'],
        })
        self.assert_rejected('liwan_ghost')

    def test_registry_declared_dependency_without_a_manifest_is_rejected(self):
        """A module the registry owns must also ship a manifest."""
        addons = self.root / 'odoo-addons'
        (addons / 'demo_pmo' / '__manifest__.py').write_text(MANIFEST % {
            'name': 'demo_pmo', 'summary': 'Demo', 'depends': ['demo_core', 'liwan_shadow'],
        })
        (addons / 'demo_pmo' / 'models' / 'module_registry.py').write_text(
            "# Part of Odoo. See LICENSE file for full copyright and licensing details.\n"
            "from odoo import api, models\n\n\n"
            "class Shadow(models.AbstractModel):\n"
            "    _inherit = 'liwan.feature.registry'\n\n"
            "    @api.model\n"
            "    def _liwan_module_definitions(self):\n"
            "        return ({'id': 'liwan_shadow'},)\n",
        )
        self.assert_rejected("liwan_shadow' is missing")

    def test_schema_type_value_must_be_implemented(self):
        path = REAL_CATALOG / 'schema' / 'solution.schema.json'
        schema = json.loads(path.read_text(encoding='utf-8'))
        schema['properties']['id']['type'] = 'number'
        with self.assertRaises(catalog_check.SchemaError):
            catalog_check._assert_supported(schema)

    def test_unimplemented_type_in_a_nested_node_is_refused(self):
        schema = {
            'type': 'object',
            'properties': {'entries': {'type': 'array', 'items': {'type': 'weird'}}},
        }
        with self.assertRaises(catalog_check.SchemaError):
            catalog_check._assert_supported(schema)

    def test_addon_features_are_validated_against_the_registry(self):
        """The shared helper is what makes an addon feature checkable at all."""
        declared = catalog_check._check_features(
            ['boolean:pmo.enabled'], 'where', {'demo_pmo'}, 'this addon',
            {'pmo.enabled': {'type': 'boolean', 'module': 'demo_pmo'}}, set(), [],
        )
        self.assertEqual(declared, set())

    def test_limit_ceiling_for_an_undeclared_feature_is_rejected(self):
        self.data['tiers'][0]['features'] = ['boolean:pmo.enabled']
        self.data['tiers'][0]['limits'] = {'projects.max_projects': 5}
        self.assert_rejected('the tier does not declare', self.data)

    def test_declared_limit_ceiling_is_accepted(self):
        self.data['tiers'][0]['limits'] = {'projects.max_projects': 5}
        self.assertEqual(self.errors(), [])

    def test_limit_entry_must_be_a_limit_feature(self):
        self.data['tiers'][0]['limits'] = {'pmo.enabled': 5}
        self.assert_rejected('is not a limit feature', self.data)

    def test_test_only_module_cannot_be_sold(self):
        self.data['base_modules'] = ['demo_core', 'liwan_registry_probe']
        self.assert_rejected('test-only', self.data)

    def test_test_only_marker_is_verified(self):
        manifest = self.root / 'odoo-addons' / 'liwan_registry_probe' / '__manifest__.py'
        manifest.write_text(MANIFEST % {
            'name': 'probe', 'summary': 'something else', 'depends': ['demo_core'],
        })
        self.assert_rejected('no longer says')

    def test_dependency_cycle_is_rejected(self):
        addons = self.root / 'odoo-addons'
        manifest = addons / 'demo_core' / '__manifest__.py'
        manifest.write_text(MANIFEST % {
            'name': 'demo_core', 'summary': 'Demo core', 'depends': ['demo_pmo'],
        })
        self.assert_rejected('dependency cycle')

    def test_dependency_outside_odoo_addons_is_treated_as_external(self):
        """Odoo core dependencies are not resolvable here and must not fail the check."""
        addons = self.root / 'odoo-addons'
        (addons / 'demo_pmo' / '__manifest__.py').write_text(MANIFEST % {
            'name': 'demo_pmo', 'summary': 'Demo', 'depends': ['project', 'ghost_core'],
        })
        self.assertEqual(self.errors(), [])

    def test_duplicate_registry_key_is_refused(self):
        path = self.root / 'odoo-addons' / 'demo_pmo' / 'models' / 'feature_registry.py'
        path.write_text(REGISTRY % {'features': (
            feature('pmo.enabled', 'boolean', 'demo_pmo', 'demo_pmo')
            + feature('pmo.enabled', 'boolean', 'demo_pmo', 'demo_pmo')
        )})
        with self.assertRaises(catalog_check.SchemaError):
            self.errors()

    def vendor_addon(self, depends=()):
        vendor = self.root / 'vendor' / 'odoo-addons'
        vendor.mkdir(parents=True)
        self.manifest(vendor, 'liwan_platform_center', list(depends), 'Platform center')
        (vendor / 'liwan_platform_center' / 'models').mkdir()
        return vendor / 'liwan_platform_center' / 'models' / 'feature_registry.py'

    def test_vendor_addon_features_are_read_and_may_not_repeat_a_release_key(self):
        registry = self.vendor_addon(['demo_core'])
        registry.write_text(REGISTRY % {'features': feature('platform_center.enabled', 'boolean', 'liwan_platform_center', 'liwan_platform_center')})
        features, _ = catalog_check.read_registry(self.root)
        self.assertEqual(features['platform_center.enabled']['module'], 'liwan_platform_center')
        self.assertEqual(self.errors(), [])
        registry.write_text(REGISTRY % {'features': feature('pmo.enabled', 'boolean', 'liwan_platform_center', 'liwan_platform_center')})
        with self.assertRaises(catalog_check.SchemaError):
            catalog_check.read_registry(self.root)

    def test_a_catalog_module_may_not_depend_on_a_vendor_addon(self):
        self.vendor_addon(['demo_core'])
        (self.root / 'odoo-addons' / 'demo_pmo' / '__manifest__.py').write_text(
            MANIFEST % {'name': 'demo_pmo', 'summary': 'Demo project pillar', 'depends': ['demo_core', 'liwan_platform_center']},
        )
        self.assert_rejected("demo_pmo: depends on the vendor addon 'liwan_platform_center', which never ships in a customer image")

    def test_a_vendor_addon_is_no_catalog_module(self):
        self.vendor_addon(['demo_core'])
        self.assert_rejected("module 'liwan_platform_center' has no odoo-addons/liwan_platform_center/__manifest__.py",
                             {**self.data, 'base_modules': ['demo_core', 'liwan_platform_center']})

    def test_registry_is_read_from_source(self):
        features, modules = catalog_check.read_registry(self.root)
        self.assertEqual(features['pmo.enabled']['type'], 'boolean')
        self.assertEqual(features['projects.max_projects']['type'], 'limit')
        self.assertIn('demo_pmo', modules)

    def test_committed_registry_matches_the_committed_catalog(self):
        features, _ = catalog_check.read_registry(ROOT)
        solution = json.loads(
            (REAL_CATALOG / 'solutions' / 'platform_v5.json').read_text(encoding='utf-8'),
        )
        named = {
            entry.split(':')[1]
            for tier in solution['tiers']
            for entry in tier['features']
        }
        self.assertTrue(named.issubset(set(features)), sorted(named - set(features)))

    def write_modules(self, feature_modules):
        (self.root / 'odoo-addons' / 'demo_pmo' / 'models' / 'feature_registry.py').write_text(REGISTRY % {'features': (
            """            {'key': 'pmo.enabled', 'type': 'boolean', 'owner': 'demo_pmo', 'module': 'demo_pmo',
             'presets': ({'id': 'small', 'label_ar': 'a', 'label_en': 'b', 'features': ('pmo.evm',)},)},
            {'key': 'pmo.baselines', 'type': 'boolean', 'owner': 'demo_pmo', 'module': 'demo_pmo',
             'parent': 'pmo.enabled'},
            {'key': 'pmo.evm', 'type': 'boolean', 'owner': 'demo_pmo', 'module': 'demo_pmo',
             'parent': 'pmo.enabled', 'requires': ('pmo.baselines',)},
"""
        )})
        self.data['tiers'][0]['features'] = ['boolean:pmo.enabled', 'boolean:pmo.baselines', 'boolean:pmo.evm']
        self.data['tiers'][0]['feature_modules'] = feature_modules
        self.write('solutions/demo.json', self.data)
        return catalog_check.check_catalog(self.root)

    def test_nested_preset_dicts_are_not_read_as_definitions(self):
        errors = self.write_modules({
            'pmo.baselines': {'parent': 'pmo.enabled'},
            'pmo.evm': {'parent': 'pmo.enabled', 'requires': ['pmo.baselines']},
        })
        self.assertEqual(errors, [])
        features, _ = catalog_check.read_registry(self.root)
        self.assertEqual(features['pmo.enabled']['presets'][0]['features'], ('pmo.evm',))

    def test_a_parent_or_requires_mismatch_is_rejected(self):
        errors = self.write_modules({
            'pmo.baselines': {'parent': 'pmo.evm'},
            'pmo.evm': {'parent': 'pmo.enabled'},
        })
        self.assertEqual(len(errors), 2, errors)
        self.assertIn("parent must be 'pmo.enabled'", errors[0])
        self.assertIn("requires must be ['pmo.baselines']", errors[1])

    def test_a_missing_or_stray_module_entry_is_rejected(self):
        errors = self.write_modules({
            'pmo.baselines': {'parent': 'pmo.enabled'},
            'pmo.enabled': {'parent': 'pmo.baselines'},
        })
        self.assertEqual(len(errors), 2, errors)
        self.assertIn('is not a module feature', errors[0])
        self.assertIn('is missing', errors[1])

    def test_solution_files_exist(self):
        self.assertTrue((REAL_CATALOG / 'solutions' / 'platform_v5.json').is_file())
        self.assertTrue((REAL_CATALOG / 'industries' / 'none.json').is_file())

    def test_no_solution_file_is_an_error(self):
        for path in (self.root / catalog_check.CATALOG_DIR / 'solutions').glob('*.json'):
            path.unlink()
        self.assert_rejected('no solution file')

    # ------------------------------------------------------------- boundaries

    def test_checker_never_imports_network_odoo_or_subprocess(self):
        source = Path(catalog_check.__file__).read_text(encoding='utf-8')
        imported = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        forbidden = imported & {'socket', 'urllib', 'http', 'requests', 'subprocess', 'odoo'}
        self.assertEqual(forbidden, set(), f'catalog_check.py imports {sorted(forbidden)}')

    def test_committed_catalog_declares_no_commercial_field(self):
        """Prices are a later decision (D16/D09); the catalog must not carry a field for them."""
        catalog = json.loads((REAL_CATALOG / 'solutions' / 'platform_v5.json').read_text(encoding='utf-8'))
        commercial = ('price', 'amount', 'currency', 'sar', 'usd', 'discount', 'invoice')
        keys = set(catalog)
        for tier in catalog['tiers']:
            keys.update(tier)
        for addon in catalog.get('addons') or []:
            keys.update(addon)
        offending = sorted(k for k in keys if any(word in k.lower() for word in commercial))
        self.assertEqual(offending, [], f'the catalog names a commercial field: {offending}')


PLATFORM_REGISTRY = """# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class DemoPlatform(models.AbstractModel):
    _inherit = 'liwan.feature.registry'

    @api.model
    def _liwan_feature_definitions(self):
        return super()._liwan_feature_definitions() + (
%(features)s
        )
"""


class ReleaseCatalogCase(CatalogFixture, unittest.TestCase):
    """Schema 3: every release feature in exactly one tier; one release module list."""

    def setUp(self):
        super().setUp()
        models = self.root / 'odoo-addons' / 'demo_core' / 'models'
        models.mkdir()
        (models / 'feature_registry.py').write_text(PLATFORM_REGISTRY % {'features': (
            feature('users.limit', 'limit', 'liwan_platform', 'liwan_platform')
            + feature('storage.limit_mb', 'limit', 'liwan_platform', 'liwan_platform')
            + feature('branches.extra_limit', 'limit', 'liwan_platform', 'liwan_platform')
        )})
        self.data = {
            'schema_version': 3,
            'descriptor_grammar': 'limit:key | limit:key:<int> | boolean:key',
            'id': 'demo', 'name': 'Demo', 'industry': 'none', 'base_modules': ['demo_core'],
            'tiers': [
                {'id': 'core', 'name': 'Core', 'modules': [],
                 'features': ['limit:users.limit', 'limit:storage.limit_mb', 'limit:branches.extra_limit:0']},
                {'id': 'projects', 'name': 'Projects', 'sellable': True, 'modules': ['demo_pmo'],
                 'features': ['boolean:pmo.enabled', 'limit:projects.max_projects']},
            ],
        }
        self.write('solutions/demo.json', self.data)

    def test_complete_release_is_valid_and_prints_its_modules(self):
        self.assertEqual(self.errors(), [])
        self.assertEqual(catalog_check.current_release(self.root), ('demo.json', ['demo_core', 'demo_pmo']))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(catalog_check.main(['--release-modules', '--root', str(self.root)]), 0)
        self.assertEqual(output.getvalue().strip(), 'demo_core,demo_pmo')

    def test_a_release_feature_in_no_tier_is_rejected(self):
        self.data['tiers'][1]['features'] = ['boolean:pmo.enabled']
        self.assert_rejected("feature 'projects.max_projects' of release module 'demo_pmo' is in no tier", self.data)

    def test_a_feature_in_two_tiers_is_rejected(self):
        self.data['tiers'].append({'id': 'twice', 'name': 'Twice', 'modules': [], 'features': ['boolean:pmo.enabled']})
        self.assert_rejected("feature 'pmo.enabled' is declared by more than one tier", self.data)

    def test_a_release_module_without_a_manifest_is_an_error_not_a_crash(self):
        # A broken closure must be reported like any other catalog error; it used to escape check_catalog as a traceback
        # and leave main() with no exit code at all.
        data = json.loads(json.dumps(self.data))
        data['base_modules'] = ['demo_core', 'liwan_does_not_exist']
        self.write('solutions/demo.json', data)
        errors = self.errors()
        self.assertTrue([e for e in errors if 'liwan_does_not_exist' in e], errors)
        self.assertEqual(catalog_check.main(['--root', str(self.root)]), 1)

    def test_the_current_release_rule_does_not_leak_between_checks(self):
        # The rule is about the newest schema-3 solution of ONE catalog root, not about whichever name a previous
        # check_catalog() left behind. Checking a catalog whose current release is demo.json (so its tiers must state
        # `sellable`) and then a historical catalog whose only solution is also called demo.json must not hold the second
        # one to that rule.
        self.assertEqual(self.errors(), [])
        with tempfile.TemporaryDirectory() as tmp:
            other = Path(tmp) / 'other'
            shutil.copytree(self.root, other)
            historical = {'schema_version': 1, 'id': 'demo', 'name': 'Old', 'industry': 'none', 'base_modules': ['demo_core'],
                          'tiers': [{'id': 'projects', 'name': 'Projects', 'modules': ['demo_pmo'],
                                     'features': ['boolean:pmo.enabled', 'limit:projects.max_projects']}]}
            (other / catalog_check.CATALOG_DIR / 'solutions' / 'demo.json').write_text(json.dumps(historical))
            collected = catalog_check.check_catalog(other)
        self.assertEqual([e for e in collected if 'sellable' in e], [], collected)

    def test_a_current_release_tier_must_state_whether_it_is_sold(self):
        # A6: an omitted `sellable` sells nothing, so the current release must say it on every non-core tier rather
        # than lock one by accident. A historical catalog file is not held to the newer rule.
        without = json.loads(json.dumps(self.data))
        del without['tiers'][1]['sellable']
        self.assert_rejected('the current release must state sellable on every non-core tier', without)

    def test_a_historical_catalog_keeps_omitting_sellable(self):
        # The OLDER file is demo.json; the newest (demo_v9.json, a higher numeric suffix) is the current release and
        # must state sellable. The historical one is not held to the newer rule.
        historical = json.loads(json.dumps(self.data))
        for tier in historical['tiers'][1:]:
            tier.pop('sellable', None)
        self.write('solutions/demo.json', historical)
        newest = json.loads(json.dumps(self.data))
        newest['id'] = 'demo_v9'
        self.write('solutions/demo_v9.json', newest)
        errors = self.errors()
        self.assertFalse([e for e in errors if 'demo.json' in e and 'sellable' in e], errors)
        self.assertEqual([e for e in errors if 'demo_v9.json' in e], [])

    def test_a_tier_with_modules_and_no_features_is_rejected(self):
        self.data['tiers'][1]['features'] = []
        self.assert_rejected("tier 'projects' lists modules but declares no feature", self.data)

    def test_a_feature_owned_outside_the_release_is_rejected(self):
        outside = self.root / 'odoo-addons' / 'demo_outside'
        self.manifest(self.root / 'odoo-addons', 'demo_outside', ['demo_core'], 'Outside the release')
        (outside / 'models').mkdir()
        (outside / 'models' / 'feature_registry.py').write_text(PLATFORM_REGISTRY % {'features': (
            feature('outside.enabled', 'boolean', 'demo_outside', 'demo_outside')
        )})
        self.data['tiers'][1]['features'].append('boolean:outside.enabled')
        self.assert_rejected("feature 'outside.enabled' belongs to module 'demo_outside', which is not in the release", self.data)

    def test_a_stale_copy_of_the_release_list_is_rejected(self):
        (self.root / 'deploy').mkdir(exist_ok=True)
        (self.root / 'deploy' / 'OPERATIONS.md').write_text('odoo -i demo_core,web_theme_shadcn --stop-after-init\n')
        self.assert_rejected("deploy/OPERATIONS.md: module list ['demo_core'] differs from the release modules")

    def test_the_newest_release_is_chosen_by_numeric_suffix(self):
        self.write('solutions/demo_v3.json', self.data)
        self.write('solutions/demo_v10.json', self.data)
        self.assertEqual(catalog_check.current_release(self.root)[0], 'demo_v10.json')

    def test_no_schema_3_catalog_means_no_release(self):
        self.data['schema_version'] = 2
        self.write('solutions/demo.json', self.data)
        self.assertIsNone(catalog_check.current_release(self.root))
        self.assertEqual(catalog_check.main(['--release-modules', '--root', str(self.root)]), 1)

    def test_the_committed_release_is_the_base_then_the_tier_closures(self):
        name, modules = catalog_check.current_release(ROOT)
        self.assertEqual(name, 'platform_v5.json')
        data = json.loads((ROOT / 'deploy/catalog/solutions' / name).read_text())
        self.assertEqual(data['base_modules'][:3], ['liwan_core', 'liwan_platform', 'liwan_api'])
        self.assertEqual(set(data['base_modules'][3:]), catalog_check.BASE_APPLICATIONS)
        order = catalog_check.release_install_order(ROOT, data)
        base = catalog_check.install_closure([ROOT / 'odoo-addons'], data['base_modules'])
        self.assertEqual(set(order[:len(base)]), base)
        self.assertEqual(sorted(order), modules)
        self.assertEqual(len(order), len(set(order)))
        position = {module: index for index, module in enumerate(order)}
        seen = set(base)
        selected = list(data['base_modules'])
        for tier in data['tiers']:
            selected += tier['modules']
            # Bridges join when the accumulated release prefix completes both
            # applications, rather than in the closure of one isolated tier.
            closure = catalog_check.install_closure([ROOT / 'odoo-addons'], selected)
            added = closure - seen
            # a tier's modules come before every module that only a later tier adds
            later = set(order) - seen - added
            for module in added:
                self.assertTrue(all(position[module] < position[other] for other in later))
            seen |= closure

    def test_the_committed_tree_has_no_catalog_errors(self):
        self.assertEqual(catalog_check.check_catalog(ROOT), [])

    def test_a_new_application_must_sit_in_exactly_one_tier(self):
        self.write_layers({'demo_core': 0, 'demo_pmo': 4, 'demo_sales': 4})
        self.assert_rejected("release_app_missing: application 'demo_sales' must be in exactly one tier (found 0)")
        self.data['tiers'][1]['modules'].append('demo_sales')
        self.manifest(self.root / 'odoo-addons', 'demo_sales', ['demo_core'], 'Sales')
        self.data['tiers'].append({'id': 'again', 'name': 'Again', 'modules': ['demo_sales'], 'features': ['boolean:x.enabled']})
        self.assert_rejected("application 'demo_sales' must be in exactly one tier (found 2)", self.data)

    def test_a_tier_module_must_be_registered_in_the_layers(self):
        self.write_layers({'demo_core': 0})
        self.assert_rejected("release_app_missing: tier module 'demo_pmo' is not registered in tools/arch_layers.json")

    def write_layers(self, ranks):
        (self.root / 'tools').mkdir(exist_ok=True)
        (self.root / 'tools' / 'arch_layers.json').write_text(json.dumps({'ranks': ranks}))


class SyncReleaseCopiesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        addons = self.root / 'odoo-addons'
        for name, depends in (('demo_core', []), ('demo_api', ['demo_core']), ('demo_pmo', ['demo_api']),
                              ('demo_hr', ['demo_api'])):
            (addons / name).mkdir(parents=True)
            (addons / name / '__manifest__.py').write_text(repr({'name': name, 'depends': depends}))
        solutions = self.root / 'deploy' / 'catalog' / 'solutions'
        solutions.mkdir(parents=True)
        (solutions / 'demo.json').write_text(json.dumps({
            'schema_version': 3, 'base_modules': ['demo_core', 'demo_api'],
            'tiers': [{'id': 'a', 'modules': ['demo_pmo']}, {'id': 'b', 'modules': ['demo_hr']}],
        }))
        (self.root / 'deploy').mkdir(exist_ok=True)
        self.operations = self.root / 'deploy' / 'OPERATIONS.md'
        self.operations.write_text('--modules demo_core,demo_api\n--test-tags /demo_core,/demo_api\nuntouched demo_hr,x\n')
        self.isolated = self.root / 'deploy' / 'check_isolated.py'
        self.isolated.write_text("X = 1\nLIWAN_ADDONS = (\n    'demo_core', 'demo_api',\n)\nY = 2\n")

    def test_rewrites_only_the_lists_and_keeps_foreign_modules(self):
        changed = catalog_check.sync_release_copies(self.root)
        self.assertEqual(sorted(changed), ['deploy/OPERATIONS.md', 'deploy/check_isolated.py'])
        self.assertEqual(
            self.operations.read_text(),
            '--modules demo_core,demo_api,demo_pmo,demo_hr\n'
            '--test-tags /demo_core,/demo_api,/demo_pmo,/demo_hr\nuntouched demo_hr,x\n',
        )
        self.assertEqual(
            self.isolated.read_text(),
            "X = 1\nLIWAN_ADDONS = (\n    'demo_core', 'demo_api', 'demo_pmo', 'demo_hr',\n)\nY = 2\n",
        )

    def test_is_idempotent(self):
        catalog_check.sync_release_copies(self.root)
        before = {path: path.read_text() for path in (self.operations, self.isolated)}
        self.assertEqual(catalog_check.sync_release_copies(self.root), [])
        self.assertEqual(before, {path: path.read_text() for path in before})

    def test_a_synced_tree_passes_the_copy_guard(self):
        catalog_check.sync_release_copies(self.root)
        errors = []
        catalog_check._check_release_copies(
            self.root, ['demo_core', 'demo_api'], catalog_check.current_release(self.root)[1], errors)
        self.assertEqual(errors, [])

    def test_the_command_reports_what_it_rewrote(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(catalog_check.main(['--sync-release-copies', '--root', str(self.root)]), 0)
        self.assertIn('SYNCED deploy/OPERATIONS.md', output.getvalue())


if __name__ == '__main__':
    unittest.main()
