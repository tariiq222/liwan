# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The one decision of the restore: what a backup, or the copy made from it, needs to be at the served release.

One test for each state the decision names, on made-up facts: nothing is started here. That the facts are read as they are, from a dump
and from a database, is shown by the tests of ``prepare`` and ``upgrade``, which use a real server.
"""
from __future__ import annotations

import ast
import base64
import re
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from deploy.backup import errors, tenant_restore
from deploy.restore import (
    cli,  # noqa: F401 - imports every module that can refuse
    release_difference,
    release_state,
    sealed_keys,
    upgrade,
)
from deploy.restore.release_difference import (
    AI_TABLES,
    ARTIFACT,
    COPY,
    FIRST_AI_SCHEMA,
    AiState,
    AiVersions,
    CopyFacts,
    Decision,
    ReleaseFacts,
    decide,
)
from deploy.restore.stack import CodedRefusalError

if TYPE_CHECKING:
    from types import ModuleType

REPO = Path(__file__).resolve().parents[1]
SERVED = ('c' * 40, 'd' * 40)
SHIPPED = {'base': '19.0.1.3', 'liwan_api': '19.0.1.10.0', 'liwan_core': '19.0.1.24.0', 'liwan_platform': '19.0.1.46.0'}
REQUIRED = ('liwan_api', 'liwan_core', 'liwan_platform')
REMOVED = {'liwan_hr_ai': '19.0.1.5.0', 'liwan_sales_payments': '19.0.1.8.0'}
AI = AiVersions('1', 9, 3)


class DecisionCase(unittest.TestCase):
    """A copy that has every module at the version of the release, which upgraded it; each test changes one thing."""

    def copy(self, *, loaded_by: tuple[str, str] | None = SERVED, ai: AiState | None = None, profile: bool = True, without: tuple[str, ...] = (),
             **modules: str | tuple[str | None, str | None] | None) -> CopyFacts:
        """``liwan_x='19.0.1.0.0'`` is an installed module, a pair is its state and version."""
        rows = {name: value if isinstance(value, tuple) else ('installed', value) for name, value in {**SHIPPED, **modules}.items() if name not in without}
        return CopyFacts(rows, loaded_by, ai, profile)

    def release(self, *, required: tuple[str, ...] = (), removed: dict[str, str] | None = REMOVED, ai: AiVersions | None = None,
                **shipped: str | tuple[str, bool] | None) -> ReleaseFacts:
        """``liwan_x=None`` is a module without a manifest, a pair is a version and whether it is installable."""
        manifests = {name: (value, True) if isinstance(value, str) else value for name, value in {**dict.fromkeys(removed or ()), **SHIPPED, **shipped}.items()}
        return ReleaseFacts(*SERVED, manifests, (*REQUIRED, *required), removed, ai)

    def assert_upgrade(self, copy: CopyFacts, release: ReleaseFacts, **changes: object) -> None:
        for subject in (ARTIFACT, COPY):
            self.assertEqual(decide(copy, release, subject), Decision(**{
                'action': 'upgrade', 'older': [], 'missing': [], 'forgotten': [], 'reload': False, 'ai': 'not_served', **changes}))

    def assert_accepted(self, copy: CopyFacts, release: ReleaseFacts) -> None:
        self.assertEqual(decide(copy, release, COPY).action, 'accept')

    def assert_refused(self, code: str, copy: CopyFacts, release: ReleaseFacts, said: str = '') -> None:
        """``code`` with a leading underscore follows the word for what is decided on."""
        for subject in (ARTIFACT, COPY):
            with self.subTest(subject=subject), self.assertRaises(CodedRefusalError) as raised:
                decide(copy, release, subject)
            self.assertEqual(raised.exception.CODE, f'{subject}{code}' if code.startswith('_') else code)
            self.assertIn(said, str(raised.exception))


class TestModules(DecisionCase):
    def test_same_version_loaded_by_served_release_is_accepted(self):
        self.assertEqual(decide(self.copy(), self.release(), COPY), Decision('accept', [], [], [], False, 'not_served'))

    def test_same_version_fresh_copy_is_reloaded(self):
        for loaded_by in (None, ('e' * 40, SERVED[1]), (SERVED[0], 'e' * 40)):
            with self.subTest(loaded_by=loaded_by):
                self.assert_upgrade(self.copy(loaded_by=loaded_by), self.release(), reload=True)

    def test_older_module_is_upgraded(self):
        self.assert_upgrade(self.copy(liwan_core='19.0.1.9.0'), self.release(), older=['liwan_core'])
        self.assert_upgrade(self.copy(liwan_core='1.24.0'), self.release(), older=['liwan_core'])  # Odoo reads a stored version as it is

    def test_newer_module_is_refused_as_newer(self):
        self.assert_refused('_newer', self.copy(liwan_core='19.0.1.25.0'), self.release(), 'liwan_core 19.0.1.25.0 (running 19.0.1.24.0)')

    def test_removed_addon_behind_forget_version_is_upgraded(self):
        copy = self.copy(liwan_api='19.0.1.7.0', liwan_sales_payments='19.0.1.0.0')
        self.assert_upgrade(copy, self.release(), older=['liwan_api'], forgotten=['liwan_sales_payments'])

    def test_removed_addon_past_forget_version_is_refused(self):
        for version in ('19.0.1.8.0', '19.0.1.9.0'):
            self.assert_refused('_removed_not_forgettable', self.copy(liwan_api=version, liwan_sales_payments='19.0.1.0.0'), self.release(), 'liwan_sales_payments')
        self.assert_refused('_removed_not_forgettable', self.copy(without=('liwan_api',), liwan_hr_ai='19.0.1.0.0'), self.release(), 'liwan_hr_ai')

    def test_unshipped_unnamed_module_is_refused_as_unknown(self):
        self.assert_refused('_module_unknown', self.copy(customer_x_base='19.0.1.0.0'), self.release(customer_x_base=None), 'customer_x_base 19.0.1.0.0 (running none)')

    def test_installed_module_no_longer_installable_is_refused(self):
        self.assert_refused('_module_unknown', self.copy(website='19.0.1.0'), self.release(website=('19.0.1.0', False)), 'website')
        removed = self.release(liwan_hr_ai=('19.0.1.0.0', False))
        self.assert_refused('_removed_not_forgettable', self.copy(liwan_hr_ai='19.0.1.0.0'), removed)
        self.assert_upgrade(self.copy(liwan_api='19.0.1.4.0', liwan_hr_ai='19.0.1.0.0'), removed, older=['liwan_api'], forgotten=['liwan_hr_ai'])

    def test_required_module_absent_is_installed(self):
        release = self.release(required=('liwan_hr',), liwan_hr='19.0.1.0.0')
        self.assert_upgrade(self.copy(), release, missing=['liwan_hr'])
        for state in ('uninstalled', 'uninstallable'):
            self.assert_upgrade(self.copy(liwan_hr=(state, None)), release, missing=['liwan_hr'])

    def test_test_only_addon_absent_is_not_missing(self):
        release = self.release(liwan_registry_probe='19.0.1.0.0')
        self.assert_accepted(self.copy(), release)
        self.assert_accepted(self.copy(liwan_registry_probe=('uninstalled', None)), release)

    def test_non_catalog_installed_module_is_compared_by_version(self):
        for version, code in (('19.0.1.0.0', 'older'), ('19.0.1.2.0', 'accept'), ('19.0.1.3.0', '_newer')):
            with self.subTest(version=version):
                copy, release = self.copy(customer_x_base=version), self.release(customer_x_base='19.0.1.2.0')
                if code == 'older':
                    self.assert_upgrade(copy, release, older=['customer_x_base'])
                elif code == 'accept':
                    self.assert_accepted(copy, release)
                else:
                    self.assert_refused(code, copy, release)

    def test_workspace_provisioned_by_served_release_has_nothing_missing(self):
        """Such a workspace has the closure of the catalog, and the server-wide and the test-only addon of the release stay out of it."""
        copy = self.copy(loaded_by=None, liwan_registry_probe=('uninstalled', None), liwan_shared_dbselect=('uninstallable', None))
        self.assert_upgrade(copy, self.release(liwan_registry_probe='19.0.1.0.0', liwan_shared_dbselect=('19.0.1.0.0', False)), reload=True)

    def test_half_changed_module_is_refused_at_prepare_and_upgrade(self):
        for state in ('to upgrade', 'to install', 'to remove'):
            with self.subTest(state=state):
                self.assert_refused('_unsettled', self.copy(liwan_core=(state, '19.0.1.9.0')), self.release(), 'liwan_core')

    def test_uninstalled_rows_are_not_compared(self):
        copy = self.copy(website=('uninstalled', '19.0.9.0'), sale=('uninstallable', None), liwan_hr_ai=('uninstalled', 'nonsense'))
        self.assert_accepted(copy, self.release())

    def test_unknown_module_state_is_refused(self):
        for state in ('a new state', '', None):
            with self.subTest(state=state):
                self.assert_refused('_state_unknown', self.copy(website=(state, None)), self.release(website='19.0.1.0'), 'website')

    def test_unreadable_installed_version_is_refused(self):
        for version in (None, '', '19', '19.0.x', '19.0.1.0.0.0', '18.0.1.0.0', '20.0.1.0.0', '19.0.1.0.0 ', '19.0.1.٣.0'):
            with self.subTest(version=version):
                self.assert_refused('_version_unreadable', self.copy(liwan_core=version), self.release(), 'liwan_core')
        self.assert_refused('_version_unreadable', self.copy(liwan_api='19.0.1.4.0', liwan_hr_ai=None), self.release(), 'liwan_hr_ai none')

    def test_inconsistent_release_lists_are_refused(self):
        for said, release in (
            ('no version can be read of liwan_core', self.release(liwan_core='latest')), ('base has no version', self.release(base='')),
            ('requires and does not ship liwan_hr', self.release(required=('liwan_hr',), liwan_hr=None)),
            ('requires and does not ship liwan_hr', self.release(required=('liwan_hr',), liwan_hr=('19.0.1.0.0', False))),
            ('requires and does not ship base', self.release(base=None)), ('requires and does not ship liwan_platform', self.release(liwan_platform=None)),
            ('nobody asked whether it ships liwan_hr', self.release(required=('liwan_hr',))),
            ('removed and still ships liwan_hr_ai', self.release(liwan_hr_ai='19.0.1.0.0')), ('list of removed addons cannot be read', self.release(removed=None)),
            ('no migration of its liwan_api forgets liwan_hr_ai', self.release(removed={'liwan_hr_ai': 'soon'})),
            ('no migration of its liwan_api forgets liwan_hr_ai', self.release(removed={'liwan_hr_ai': '19.0.1.11.0'})),
        ):
            with self.subTest(said=said):
                self.assert_refused('release_modules_inconsistent', self.copy(), release, said)
        self.assert_refused('release_modules_inconsistent', self.copy(website='19.0.1.0'), self.release(), 'nobody asked whether it ships website')

    def test_copy_versions_are_compared_as_odoo_compares_them(self):
        """Odoo compares ``parse_version`` of the version the database holds, as it is, with that of the manifest's full one."""
        for installed, shipped, expected in (
            ('19.0.1.0.0', '19.0.1.0', 'accept'), ('19.0.1.0', '19.0.1.0.0', 'accept'), ('19.0.01.0', '19.0.1.0', 'accept'),
            ('19.0.0.0', '19.0', 'accept'), ('19.0.1.10', '19.0.1.9', '_newer'), ('19.0.1.9', '19.0.1.10', 'older'),
            ('1.0', '19.0.1.0', 'older'), ('9.0', '19.0.1.0', 'older'), ('24.0', '19.0.1.0', '_newer'),
        ):
            with self.subTest(installed=installed, shipped=shipped):
                copy, release = self.copy(customer_x_base=installed), self.release(customer_x_base=shipped)
                if expected == 'older':
                    self.assert_upgrade(copy, release, older=['customer_x_base'])
                elif expected == 'accept':
                    self.assert_accepted(copy, release)
                else:
                    self.assert_refused(expected, copy, release)

    def test_table_without_base_or_platform_is_refused(self):
        for name in ('base', 'liwan_platform'):
            self.assert_refused('_not_a_workspace', self.copy(without=(name,)), self.release(), name)
            self.assert_refused('_not_a_workspace', self.copy(**{name: ('uninstalled', None)}), self.release(), name)
        self.assert_refused('_not_a_workspace', CopyFacts({}, None, None, True), self.release())

    def test_auto_install_bridge_is_an_ordinary_required_module(self):
        release = self.release(required=('liwan_crm_sales',), liwan_crm_sales='19.0.1.1.0', sale_crm='19.0.1.0')
        self.assert_upgrade(self.copy(sale_crm=('uninstalled', None)), release, missing=['liwan_crm_sales'])
        self.assert_upgrade(self.copy(liwan_crm_sales='19.0.1.0.0', sale_crm='19.0.1.0'), release, older=['liwan_crm_sales'])

    def test_copy_without_tenant_profile_is_refused(self):
        self.assert_refused('_no_tenant_profile', self.copy(profile=False), self.release())

    def test_a_refusal_names_a_few_modules_and_counts_all(self):
        unknown = {f'gone_{number}': '19.0.1.0.0' for number in range(7)}
        self.assert_refused('_module_unknown', self.copy(**unknown), self.release(**dict.fromkeys(unknown)), '7 installed module(s)')

    def test_a_plan_that_says_anything_else_is_no_plan(self):
        plan = decide(self.copy(), self.release(), COPY)
        for change in ({'action': 'x'}, {'ai': 'x'}, {'older': 'liwan_core'}, {'missing': [1]}, {'reload': None}):
            with self.subTest(change=change), self.assertRaisesRegex(Exception, 'the plan of the upgrade is malformed'):
                replace(plan, **change)


class TestAiState(DecisionCase):
    def ai(self, found: AiVersions | str | None) -> CopyFacts:
        return self.copy(ai=found and AiState(found))

    def test_ai_state_at_the_running_versions_needs_nothing(self):
        self.assertEqual(decide(self.ai(AI), self.release(ai=AI), COPY), Decision('accept', [], [], [], False, 'none'))

    def test_ai_schema_behind_is_upgraded(self):
        for schema in (2, 1, None):
            with self.subTest(schema=schema):
                self.assert_upgrade(self.ai(replace(AI, schema=schema)), self.release(ai=AI), ai='upgrade')
        self.assert_upgrade(self.ai(replace(AI, schema=None)), self.release(ai=replace(AI, schema=FIRST_AI_SCHEMA)), ai='upgrade')

    def test_ai_schema_newer_is_refused(self):
        for change in ({'schema': 4}, {'checkpoint': 10}, {'state': '2'}, {'schema': 4, 'checkpoint': 8}):
            with self.subTest(change=change):
                self.assert_refused('ai_state_newer', self.ai(replace(AI, **change)), self.release(ai=AI))

    def test_ai_partial_state_is_refused(self):
        self.assert_refused('ai_state_partial', self.ai('partial'), self.release(ai=AI))

    def test_ai_older_checkpoint_version_is_refused(self):
        for change in ({'checkpoint': 8}, {'state': '0'}, {'state': 'a'}, {'schema': 0}, {'checkpoint': 8, 'schema': 2}):
            with self.subTest(change=change):
                self.assert_refused('ai_state_unsupported', self.ai(replace(AI, **change)), self.release(ai=AI))

    def test_ai_absent_is_created_on_an_ai_host(self):
        self.assert_upgrade(self.ai('absent'), self.release(ai=AI), ai='create')

    def test_host_without_ai_leaves_ai_state(self):
        for found in (None, 'absent', 'partial', AI, replace(AI, schema=9)):
            with self.subTest(found=found):
                self.assertEqual(decide(self.ai(found), self.release(), COPY), Decision('accept', [], [], [], False, 'not_served'))

    def test_ai_state_nobody_read_on_an_ai_host_is_refused(self):
        self.assert_refused('_state_unknown', self.ai(None), self.release(ai=AI))
        self.assert_refused('_state_unknown', self.ai('another word'), self.release(ai=AI))


class TestRealRelease(unittest.TestCase):
    """What the decision knows of the release by heart is what this checkout says."""

    def test_the_removed_addons_of_the_checkout_are_read_without_odoo(self):
        removed = release_state._removed_addons(REPO)
        self.assertEqual((removed['liwan_hr_ai'], removed['liwan_sales_payments']), ('19.0.1.5.0', '19.0.1.8.0'))

    def test_every_malformed_list_of_removed_addons_is_one_nobody_can_read(self):
        with tempfile.TemporaryDirectory() as checkout:
            path = Path(checkout) / release_state.REMOVED_ADDONS_FILE
            path.parent.mkdir(parents=True)
            for value in ("{[1]: '1'}", "{{}: '1'}", "{{}}", "{**1}", "('a',)", "{1: '1'}", "{'a': 1}", 'dict(a=1)', '{', '-' * 100_000 + '1'):
                with self.subTest(value=value[:20]):
                    path.write_text(f'{release_state.REMOVED_ADDONS_NAME} = {value}\n', encoding='utf-8')
                    self.assertIsNone(release_state._removed_addons(Path(checkout)))

    def test_every_sealed_field_is_a_column_the_key_check_reads(self):
        found = set()
        for path in (path for root in ('odoo-addons', 'vendor/odoo-addons') for path in (REPO / root).rglob('*.py') if 'tests' not in path.parts):
            text = path.read_text(encoding='utf-8')
            if '_liwan_sealed_fields = ' in text:
                found |= sealed_fields(ast.parse(text), path)
        self.assertLessEqual({'value_enc', 'secret_current_enc', 'liwan_moyasar_webhook_secret_enc'}, found)
        self.assertEqual({name for name in found if not name.endswith(sealed_keys.SEALED_SUFFIX)}, set())

    def test_the_key_check_reads_a_secret_as_odoo_seals_it(self):
        secret_box = (REPO / 'odoo-addons/liwan_core/models/secret_box.py').read_text(encoding='utf-8')
        self.assertIn(f"KEY_ID = re.compile(r'{sealed_keys.KEY_ID_RE.pattern}')\n", secret_box)
        self.assertIn(f"KEYS_ENV = '{release_state.SECRET_KEYS}'\n", secret_box)
        self.assertIn(f"else f'{sealed_keys.UNLABELLED_KEY_ID}.{{token}}'\n", (REPO / 'odoo-addons/liwan_core/models/sealed_mixin.py').read_text(encoding='utf-8'))
        token = base64.urlsafe_b64encode(b'\x80' + int(datetime(2100, 1, 1, tzinfo=timezone.utc).timestamp()).to_bytes(8, 'big')).decode()
        self.assertTrue(token.startswith(sealed_keys.TOKEN_START))

    def test_the_ai_tables_are_those_of_the_first_schema_version(self):
        store = (REPO / 'apps/ai-service/src/liwan_ai_service/store.py').read_text(encoding='utf-8')
        query = store[store.index('TENANT_TABLES_QUERY = ('):]
        running = re.findall(r"to_regclass\('(\w+)'\)", query[:query.index('\n)')])
        self.assertLessEqual(set(AI_TABLES), set(running))  # a later version may have more of them
        self.assertEqual(running[-1], AI_TABLES[-1], 'the marker of the versions is the last one written')
        self.assertIn(f'BASELINE_SCHEMA_VERSION = {FIRST_AI_SCHEMA}\n', store)


def sealed_fields(module: ast.Module, path: Path) -> set[str]:
    """The names the models of a file declare as sealed; a way of writing them that is not read here fails the test."""
    maps = {target.id: node.value for node in module.body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name)}

    def names(node: ast.expr, read) -> set[str]:
        match node:
            case ast.Dict():
                return set().union(*(names(value, read) if key is None else {read(key, value)} for key, value in zip(node.keys, node.values, strict=True)))
            case ast.Name(id=name) if name in maps:
                return names(maps[name], read)
            case ast.Call(func=ast.Attribute(value=ast.Name(id='dict'), attr='fromkeys'), args=[ast.Call(func=ast.Attribute(value=fields, attr='values')), _]):
                return names(fields, lambda _key, value: ast.literal_eval(value))
        raise AssertionError(f'{path}:{node.lineno}: sealed fields this test cannot read')

    declared = [node.value for node in ast.walk(module) if isinstance(node, ast.Assign) and [getattr(target, 'id', None) for target in node.targets] == ['_liwan_sealed_fields']]
    return set().union(*(names(value, lambda key, _value: ast.literal_eval(key)) for value in declared))


# Named refusals of the backup that no command of a restore can answer: a capture's, and `restore-original`'s.
NOT_OF_A_RESTORE = {errors.BackupBusyError, errors.StageCeilingError, errors.CaptureLimitError, tenant_restore.KeptBucketUnprovenError}


def refusal_classes(parent: type) -> set[type]:
    found = {child for child in parent.__subclasses__() if child.__module__.startswith(('deploy.backup.', 'deploy.restore.'))}
    return found.union(*(refusal_classes(child) for child in found))


def coded_refusals(module: ModuleType) -> set[str]:
    """The codes ``module`` passes to :class:`CodedRefusalError`; a way of writing one that is not read here fails the test."""
    codes: set[str] = set()
    for node in ast.walk(ast.parse(Path(module.__file__).read_text(encoding='utf-8'))):
        if not (isinstance(node, ast.Call) and getattr(node.func, 'id', None) == 'CodedRefusalError'):
            continue
        match node.args[0]:
            case ast.Name(id=name):
                codes.add(getattr(module, name))
            case ast.JoinedStr(values=[ast.FormattedValue(value=ast.Name(id='subject')), ast.Constant(value='_'), ast.FormattedValue(value=ast.Name(id=name))]):
                reasons = module.REFUSALS if name == 'reason' else (getattr(module, name),)
                codes.update(f'*_{reason}' for reason in reasons)
            case unread:
                raise AssertionError(f'{module.__name__}:{unread.lineno}: a refusal code this test cannot read')
    return codes


class TestOperatorText(unittest.TestCase):
    def test_every_refusal_of_the_restore_commands_is_named(self):
        text = (REPO / 'deploy/OPERATIONS.md').read_text(encoding='utf-8')
        section = text.split('\n## Restore one workspace on a shared host')[1].split('\n## ')[0]
        restore = [sys.modules[name] for name in sorted(sys.modules) if name.startswith('deploy.restore.')]
        codes = {kind.CODE for kind in refusal_classes(errors.NamedRefusalError) - NOT_OF_A_RESTORE if 'CODE' in vars(kind)}
        codes = codes.union(*(coded_refusals(module) for module in (*restore, tenant_restore)))
        self.assertLessEqual({'no_copy', 'tenant_retiring', 'copy_exists', '*_newer', upgrade.STORAGE_ROUTED, release_difference.RELEASE_INCONSISTENT}, codes)
        self.assertEqual(sorted(code for code in codes if f'`{code}`' not in section), [])


if __name__ == '__main__':
    unittest.main()
