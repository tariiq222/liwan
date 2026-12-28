"""The path-to-stage map, the diff reader and the preview command."""
import contextlib
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import ci_scope

ALL = ci_scope.STAGES
REPO = Path(ci_scope.__file__).resolve().parents[1]
SHARED = ('static', 'control-plane', 'vendor-admin', 'image', 'e2e-mock', 'e2e-odoo', 'rtl-stories')
WEB = ('static', 'control-plane', 'image', 'e2e-mock', 'e2e-odoo', 'rtl-stories')


class StagesForTest(unittest.TestCase):
    def assert_stages(self, path, expected):
        with self.subTest(path=path):
            self.assertEqual(ci_scope.stages_for([path]), tuple(expected))

    def test_every_rule_selects_its_stages(self):
        for path in ('.github/workflows/ci.yml', '.github/actions/setup/action.yml', 'tools/ci_scope.py',
                     'tools/catalog_check.py', 'tools/upgrade_baseline.py', 'tools/upgrade_log_guard.py',
                     'deploy/ci/odoo.sh',
                     'deploy/odoo/Dockerfile', 'odoo-addons/liwan_pmo/models/project.py',
                     'odoo-addons/liwan_pmo/README.md', 'packages/contracts/src/task.ts', 'package.json',
                     'package-lock.json', '.npmrc', '.nvmrc', '.dockerignore'):
            self.assert_stages(path, ALL)
        self.assert_stages('tools/odoo_shards.py', ('static', *ci_scope.ODOO_STAGES))
        for path in ci_scope.ODOO_SIGNATURE_FILES:
            self.assert_stages(path, ('static', 'odoo'))
        self.assertEqual(len(ci_scope.ODOO_SIGNATURE_FILES), 3)
        self.assert_stages('tools/arch_policy.py', ('static',))
        for path in ('tools/app_isolation.py', 'tools/arch_layers.json'):
            self.assert_stages(path, ('static', 'odoo-app-standalone', 'odoo-bridge'))
        for path in ('README.md', 'apps/web/PRODUCT.md', 'docs/testing.md', 'docs/reports/x.png',
                     'e2e/tests/smoke.e2e.ts', 'e2e.config.ts', '.gitignore',
                     '.claude/settings.json', '.claude/agents/odoo-reviewer.md',
                     '.claude/scripts/session-start.sh'):
            self.assert_stages(path, ('static',))
        self.assert_stages('ruff.toml', ('static', 'ai-service'))
        for path in ('deploy/ci/static.sh', 'deploy/ci/lib/docs-static.sh'):
            self.assert_stages(path, ('static',))
        self.assert_stages('apps/web/app/composables/useX.ts', WEB)
        for path in ('apps/web/app/pages/index.vue', 'apps/web/app/components/a/B.vue', 'apps/web/app/layouts/default.vue',
                     'apps/web/app/assets/css/a.css', 'apps/web/i18n/locales/ar/a.json', 'apps/web/public/a.svg'):
            self.assert_stages(path, ('static', 'image', 'e2e-mock', 'rtl-stories'))
        for path in ('apps/web/stories/a.stories.ts', 'apps/web/e2e-rtl/stories-rtl.rtl.ts'):
            self.assert_stages(path, ('static', 'rtl-stories'))
        self.assert_stages('apps/web/e2e/a.spec.ts', ('static', 'e2e-mock', 'e2e-odoo', 'rtl-stories'))
        self.assert_stages('apps/web/e2e/support/a.ts', ('static', 'e2e-mock', 'e2e-odoo', 'rtl-stories'))
        for path in ('apps/web/tests/a.test.ts', 'apps/web/app/composables/__tests__/a.test.ts',
                     'apps/web/app/components/a/__tests__/B.test.ts', 'apps/web/i18n/__tests__/a.test.ts',
                     'apps/web/server/utils/__tests__/x.test.ts', 'apps/web/app/components/access/__tests__/sfcSetup.ts'):
            self.assert_stages(path, ('static',))
        for path in ('apps/web/app/components/finance/reports/reportConfig.ts', 'apps/web/app/pages/a.ts',
                     'apps/web/i18n/pluralRules.ts'):
            self.assert_stages(path, WEB)
        self.assert_stages('apps/web/server/api/auth/login.post.ts', tuple(s for s in WEB if s != 'rtl-stories'))
        self.assert_stages('apps/vendor-admin/pages/index.vue', ('static', 'vendor-admin', 'image'))
        self.assert_stages('apps/control-plane/src/http.ts', ('static', 'control-plane'))
        self.assert_stages('apps/ai-service/src/app.py', ('static', 'ai-service', 'image'))
        for path in ('packages/ui/app/a.vue', 'packages/commercial-ui/app/a.vue',
                     'packages/commercial-contracts/src/a.ts'):
            self.assert_stages(path, SHARED)

    def test_listed_static_only_tools_select_static(self):
        for pattern in ci_scope.STATIC_ONLY_TOOLS:
            self.assert_stages(pattern.replace('*', 'x'), ('static',))
        self.assert_stages('tools/test_ci_scope.py', ('static',))

    def test_inventory_register_and_scenario_coverage_select_static(self):
        # Read by tools/test_test_inventory.py and by e2e/scenarios; no image, stage script or application opens them.
        for path in ('tools/ci_not_run.json', 'tools/e2e_scenario_coverage.py', 'tools/test_test_inventory.py',
                     'tools/test_e2e_scenario_coverage.py'):
            self.assert_stages(path, ('static',))

    def test_deploy_alerts_and_top_level_deploy_tests_select_static(self):
        for path in ('deploy/alerts.py', 'deploy/test_alerts.py', 'deploy/test_ci_stages.py'):
            self.assert_stages(path, ('static',))
        # Only these two files are static-only; the rest of deploy/ still feeds the images and the stages.
        for path in ('deploy/backup/cli.py', 'deploy/alerts_helper.py', 'deploy/ci/odoo.sh', 'deploy/shared/guard.mjs',
                     'deploy/shared/guard.test.mjs', 'deploy/control-plane/test_resource_guard.py', 'deploy/environments/test_x.py'):
            self.assert_stages(path, ALL)

    def test_tools_that_steps_or_apps_run_select_all_thirteen(self):
        for path in ('tools/liwan_cli/module_closure.py', 'tools/liwan_cli/managed_policy.py',
                     'tools/shared_saas_lifecycle/run.py', 'tools/shared_saas_lifecycle/test_run.py',
                     'tools/brand_new_tool.py', 'tools/vendor_admin_local_check.mjs'):
            self.assert_stages(path, ALL)
            self.assertEqual(ci_scope.matching_rule(path)[0], ci_scope.UNMAPPED)

    def test_telephony_changes_run_only_the_python_unit_tests(self):
        # apps/pbx-agent and deploy/telephony are covered by `python3 -m unittest` (the `policies` part of deploy/ci/static.sh and
        # its `tests` part running `npm test`, whose tools discovery is set in package.json), so `static` is the unit-test stage for them.
        for path in ('apps/pbx-agent/src/pbx_agent/app.py', 'apps/pbx-agent/tests/test_events.py',
                     'apps/pbx-agent/Dockerfile', 'deploy/telephony/render.py', 'deploy/telephony/tests/test_render.py',
                     'deploy/telephony/compose.yml', 'tools/shared_saas_lifecycle/tenant_telephony_effect.py'):
            with self.subTest(path=path):
                self.assert_stages(path, ('static',))
                stages = ci_scope.stages_for([path])
                self.assertFalse(set(stages) & set(ci_scope.ODOO_STAGES), stages)
                self.assertFalse({'control-plane', 'vendor-admin', 'image', 'e2e-mock', 'e2e-odoo',
                                  'rtl-stories', 'ai-service', 'upgrade', 'restore-drill'} & set(stages), stages)

    def test_telephony_deploy_change_selects_no_browser_stage_before_merge(self):
        stages = ci_scope.pull_request_stages(['deploy/telephony/compose.yml'], None)
        self.assertEqual(stages, ('static',))
        pbx = ci_scope.pull_request_stages(['apps/pbx-agent/src/pbx_agent/app.py'], None)
        self.assertEqual(pbx, ('static',))

    def test_the_telephony_rules_do_not_widen_their_neighbours(self):
        self.assert_stages('deploy/backup/cli.py', ALL)
        self.assert_stages('deploy/telephony_like.py', ALL)   # only the tree and the one effect file are mapped
        self.assert_stages('tools/shared_saas_lifecycle/tenant_storage_effect.py', ALL)

    def test_root_only_patterns_do_not_match_nested_files(self):
        self.assert_stages('apps/web/package.json', WEB)
        self.assert_stages('apps/web/.npmrc', WEB)
        self.assert_stages('apps/web/.gitignore', WEB)

    def test_unmapped_path_runs_all_thirteen(self):
        for path in ('plans/roadmap.txt', 'scripts/verify.py', 'packages/new-pkg/a.ts',
                     'something-new.cfg'):
            self.assert_stages(path, ALL)
            self.assertEqual(ci_scope.matching_rule(path)[0], ci_scope.UNMAPPED)

    def test_mixed_paths_take_the_union_in_pipeline_order(self):
        self.assertEqual(ci_scope.stages_for(['apps/vendor-admin/a.ts', 'apps/ai-service/a.py', 'docs/a.md']),
                         ('static', 'ai-service', 'vendor-admin', 'image'))

    def test_one_full_path_makes_the_whole_change_full(self):
        self.assertEqual(ci_scope.stages_for(['docs/a.md', 'odoo-addons/x/a.py']), ALL)

    def test_empty_change_still_runs_static(self):
        self.assertEqual(ci_scope.stages_for([]), ('static',))

    def test_every_stage_has_a_script_and_a_workflow_job(self):
        root = Path(ci_scope.__file__).resolve().parents[1]
        # main-alert, the full CI contract-fixtures job and the publish workflow's script are outside the scope stages.
        scripts = sorted(path.stem for path in (root / 'deploy/ci').glob('*.sh') if path.stem not in ('main-alert', 'contract-fixtures', 'publish'))
        self.assertEqual(scripts, sorted(ALL))
        workflow = (root / '.github/workflows/ci.yml').read_text()
        for stage in ALL:
            with self.subTest(stage=stage):
                self.assertIn("contains(fromJSON(needs.scope.outputs.stages), '" + stage + "')", workflow)

    def test_every_rule_names_only_real_stages(self):
        for pattern, stages in ci_scope.RULES:
            with self.subTest(pattern=pattern):
                self.assertLessEqual(set(stages), set(ALL))


class PullRequestTest(unittest.TestCase):
    """Deferred stages, the affected modules and the Odoo stages a pull request still runs."""
    DEFERRED = ('upgrade', 'restore-drill', 'image')
    ODOO = ('odoo', 'odoo-app-standalone', 'odoo-bridge')
    RELEASE = ['base_mod', 'app_a', 'app_b', 'a_b', 'solo']
    DEPENDS = {'base_mod': [], 'app_a': ['base_mod'], 'app_b': ['base_mod'], 'a_b': ['app_a', 'app_b'], 'solo': ['mail']}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addons = Path(tmp.name)
        for module, depends in self.DEPENDS.items():
            (self.addons / module).mkdir()
            (self.addons / module / '__manifest__.py').write_text(repr({'depends': depends}))

    def affected(self, *paths):
        return ci_scope.affected_modules(list(paths), self.RELEASE, self.addons)

    def test_push_selection_is_unchanged_and_keeps_the_deferred_stages(self):
        self.assertEqual(ci_scope.stages_for(['odoo-addons/liwan_hr/models/a.py']), ALL)

    def test_the_deferred_stages_never_run_on_a_pull_request(self):
        for paths in (['odoo-addons/liwan_crm/models/a.py'], ['.github/workflows/ci.yml'], ['deploy/ci/odoo.sh'],
                      ['apps/web/app/a.vue'], ['apps/ai-service/a.py'], ['plans/unmapped.txt']):
            with self.subTest(paths=paths):
                stages = ci_scope.pull_request_stages(paths, self.affected(*paths))
                self.assertFalse(set(stages) & set(self.DEFERRED))

    def test_a_pull_request_that_changes_an_image_build_input_runs_the_image_stage(self):
        for path in ('deploy/proxy/Dockerfile', 'apps/web/Dockerfile', 'apps/ai-service/Dockerfile', 'deploy/odoo/Dockerfile',
                     'deploy/Dockerfile.guard', 'deploy/stack/compose.yml',
                     'deploy/shared/compose.shared.yml', '.dockerignore', 'apps/web/.dockerignore', 'deploy/ci/image.sh',
                     'apps/ai-service/requirements.txt', 'apps/ai-service/requirements-build.txt',
                     'deploy/odoo/requirements-python312-linux.txt'):
            with self.subTest(path=path):
                stages = ci_scope.pull_request_stages([path], self.affected(path))
                self.assertIn('image', stages)
                self.assertFalse({'upgrade', 'restore-drill'} & set(stages))

    def test_other_deploy_files_do_not_pull_the_image_stage_into_a_pull_request(self):
        for path in ('deploy/ci/odoo.sh', 'deploy/check_isolated.py', 'deploy/security/odoo_secure.py', 'apps/ai-service/pyproject.toml',
                     'apps/web/app/a.vue', 'docs/DockerNotes.md', 'apps/ai-service/requirements-dev.txt',
                     'apps/ai-service/requirements-audit.txt', 'apps/ai-service/requirements-build.in'):
            with self.subTest(path=path):
                self.assertNotIn('image', ci_scope.pull_request_stages([path], self.affected(path)))

    def test_a_pull_request_that_changes_a_migration_runs_the_upgrade_stage(self):
        for path in ('odoo-addons/liwan_hr/migrations/19.0.1.20.0/post-payroll.py',
                     'odoo-addons/liwan_hr/migrations/19.0.1.20.0/README.md',
                     'odoo-addons/base_tier_validation/migrations/19.0.1.0.0/pre-x.py'):
            with self.subTest(path=path):
                stages = ci_scope.pull_request_stages([path], None)
                self.assertIn('upgrade', stages)
                self.assertFalse({'restore-drill', 'image'} & set(stages))

    def test_a_pull_request_that_changes_the_outbound_scan_runs_the_ai_service_stage(self):
        for path in ci_scope.AI_SERVICE_ADDON_INPUTS:
            with self.subTest(path=path):
                self.assertTrue((Path(__file__).resolve().parents[1] / path).is_file())
                self.assertIn('ai-service', ci_scope.pull_request_stages([path], None))
        other = ci_scope.pull_request_stages(['odoo-addons/liwan_platform/models/a.py'], None)
        self.assertNotIn('ai-service', other)

    def test_other_addon_and_control_plane_files_do_not_pull_the_upgrade_stage_into_a_pull_request(self):
        for path in ('odoo-addons/liwan_hr/models/a.py', 'odoo-addons/liwan_hr/__manifest__.py',
                     'odoo-addons/liwan_hr/tests/test_migrations.py', 'apps/control-plane/src/schema_a.sql',
                     'docs/migrations.md', 'tools/migration_guard.py'):
            with self.subTest(path=path):
                self.assertNotIn('upgrade', ci_scope.pull_request_stages([path], None))

    def test_ci_result_names_exactly_the_deferred_stages(self):
        workflow = (Path(ci_scope.__file__).resolve().parents[1] / '.github/workflows/ci.yml').read_text()
        listed = ', '.join('"%s"' % stage for stage in ci_scope.DEFERRED_STAGES)
        self.assertIn('| ["%s"]' % '", "'.join(ci_scope.DEFERRED_STAGES), workflow, listed)

    def test_a_dockerfile_change_in_a_mixed_pull_request_keeps_the_stage_order(self):
        paths = ['apps/web/app/a.vue', 'deploy/proxy/Dockerfile']
        stages = ci_scope.pull_request_stages(paths, self.affected(*paths))
        self.assertEqual(stages, tuple(stage for stage in ALL if stage in stages))
        self.assertIn('image', stages)

    def test_a_pull_request_keeps_the_other_stages_of_a_path(self):
        stages = ci_scope.pull_request_stages(['apps/web/app/a.vue'], None)
        self.assertEqual(stages, ('static', 'control-plane', 'e2e-mock', 'e2e-odoo', 'rtl-stories'))

    def test_a_ui_only_web_change_skips_real_odoo_and_control_plane_before_merge(self):
        for path in ('apps/web/app/pages/a.vue', 'apps/web/app/components/a/B.vue', 'apps/web/i18n/locales/ar/a.json'):
            with self.subTest(path=path):
                self.assertEqual(ci_scope.pull_request_stages([path], None), ('static', 'e2e-mock', 'rtl-stories'))

    def test_a_composable_change_still_runs_real_odoo_before_merge(self):
        stages = ci_scope.pull_request_stages(['apps/web/app/composables/useX.ts'], None)
        self.assertIn('e2e-odoo', stages)

    def test_a_typescript_module_in_a_ui_tree_still_runs_real_odoo_before_merge(self):
        stages = ci_scope.pull_request_stages(['apps/web/app/components/finance/reports/reportConfig.ts'], None)
        self.assertIn('e2e-odoo', stages)

    def test_web_unit_tests_docs_stories_and_specs_run_only_what_reads_them(self):
        for path, expected in (('apps/web/tests/a.test.ts', ('static',)),
                               ('apps/web/PRODUCT.md', ('static',)),
                               ('apps/web/stories/a.stories.ts', ('static', 'rtl-stories')),
                               ('apps/web/e2e/a.spec.ts', ('static', 'e2e-mock', 'e2e-odoo', 'rtl-stories'))):
            with self.subTest(path=path):
                self.assertEqual(ci_scope.pull_request_stages([path], None), expected)

    def test_web_addon_and_seed_changes_run_real_odoo_before_merge(self):
        for path in ('apps/web/server/api/v1/a.ts', 'apps/web/nuxt.config.ts', 'apps/web/app/composables/useX.ts',
                     'odoo-addons/liwan_crm/models/a.py', 'odoo-addons/liwan_finance/models/a.py',
                     'odoo-addons/README.txt', 'deploy/ci/e2e-odoo.sh', 'tools/e2e_seed.py'):
            with self.subTest(path=path):
                stages = ci_scope.pull_request_stages([path], self.affected(path))
                self.assertIn('e2e-odoo', stages)

    def test_docs_and_unrelated_application_changes_skip_real_odoo(self):
        for path in ('docs/testing.md', 'docs/verification/a.md', 'tools/test_ci_scope.py',
                     'tools/wt.py', 'apps/ai-service/a.py', 'apps/vendor-admin/app/a.vue'):
            with self.subTest(path=path):
                self.assertNotIn('e2e-odoo', ci_scope.pull_request_stages([path], self.affected(path)))

    def test_a_changed_addon_reaches_its_dependents_transitively(self):
        self.assertEqual(self.affected('odoo-addons/base_mod/models/a.py'), ['a_b', 'app_a', 'app_b', 'base_mod'])
        self.assertEqual(self.affected('odoo-addons/app_a/README.md'), ['a_b', 'app_a'])
        self.assertEqual(self.affected('odoo-addons/solo/a.py', 'odoo-addons/app_b/b.py'), ['a_b', 'app_b', 'solo'])

    def test_a_path_that_feeds_an_odoo_stage_outside_an_addon_affects_every_module(self):
        for path in ('.github/workflows/ci.yml', 'deploy/ci/odoo.sh', 'tools/catalog_check.py', 'tools/odoo_shards.py',
                     *ci_scope.ODOO_SIGNATURE_FILES, 'tools/app_isolation.py', 'tools/arch_layers.json', 'packages/contracts/src/a.ts', 'package.json',
                     'odoo-addons/README.txt', 'plans/unmapped.txt'):
            with self.subTest(path=path):
                self.assertIsNone(self.affected('odoo-addons/app_a/a.py', path))

    def test_a_path_no_odoo_stage_reads_does_not_widen_the_set(self):
        self.assertEqual(self.affected('odoo-addons/app_a/a.py', 'apps/web/app/a.vue', 'docs/a.md'), ['a_b', 'app_a'])
        self.assertEqual(self.affected('docs/a.md', 'apps/web/app/a.vue'), [])

    def test_every_odoo_stage_runs_when_every_module_is_affected(self):
        stages = ci_scope.pull_request_stages(['.github/workflows/ci.yml'], None)
        self.assertEqual(stages, tuple(s for s in ALL if s not in self.DEFERRED))

    def test_a_change_without_odoo_work_selects_no_odoo_stage(self):
        stages = ci_scope.pull_request_stages(['odoo-addons/m/old.py'], [])
        self.assertFalse(set(stages) & set(self.ODOO))
        self.assertEqual(ci_scope.pull_request_stages(['docs/a.md'], []), ('static',))

    def test_an_application_change_selects_the_application_and_its_bridges(self):
        stages = ci_scope.pull_request_stages(['odoo-addons/liwan_hr/a.py'], ['liwan_hr', 'liwan_hr_finance'])
        self.assertTrue(set(self.ODOO) <= set(stages))

    def test_an_addon_change_selects_only_static_odoo_and_real_odoo_e2e(self):
        stages = ci_scope.pull_request_stages(['odoo-addons/liwan_crm/a.py'], ['liwan_crm', 'liwan_crm_tasks'])
        self.assertEqual(set(stages), {'static', *self.ODOO, 'e2e-odoo'})
        web = ci_scope.pull_request_stages(['odoo-addons/liwan_crm/a.py', 'apps/web/app/a.vue'], ['liwan_crm'])
        self.assertIn('e2e-mock', web)

    def test_an_odoo_only_change_never_selects_a_ui_stage(self):
        ui = {'e2e-mock', 'rtl-stories', 'vendor-admin', 'control-plane', 'ai-service'}
        for paths in (['odoo-addons/liwan_crm/models/a.py'],
                      ['odoo-addons/liwan_crm/models/a.py', 'odoo-addons/liwan_crm/README.md', 'docs/a.md', 'tools/test_x.py'],
                      ['odoo-addons/liwan_hr/models/a.py', 'odoo-addons/liwan_hr_finance/views/a.xml']):
            with self.subTest(paths=paths):
                stages = ci_scope.pull_request_stages(paths, ['liwan_hr', 'liwan_hr_finance'])
                self.assertFalse(set(stages) & ui)

    def test_a_server_only_web_change_skips_the_storybook_stage(self):
        stages = ci_scope.pull_request_stages(['apps/web/server/api/v1/a.ts'], None)
        self.assertNotIn('rtl-stories', stages)
        self.assertIn('e2e-mock', stages)
        self.assertIn('rtl-stories', ci_scope.pull_request_stages(['apps/web/server/api/v1/a.ts', 'apps/web/app/a.vue'], None))

    def test_a_change_selection_without_pull_request_still_covers_every_stage_an_addon_reaches(self):
        self.assertEqual(ci_scope.stages_for(['apps/web/server/api/v1/a.ts', 'odoo-addons/liwan_hr/a.py', 'packages/contracts/a.ts']), ALL)

    def test_a_bridge_only_change_selects_no_application_run(self):
        stages = ci_scope.pull_request_stages(['odoo-addons/liwan_hr_finance/a.py'], ['liwan_hr_finance'])
        self.assertIn('odoo', stages)
        self.assertIn('odoo-bridge', stages)
        self.assertNotIn('odoo-app-standalone', stages)

    def test_a_shared_service_change_selects_no_isolation_run_without_dependents(self):
        stages = ci_scope.pull_request_stages(['odoo-addons/x/a.py'], ['liwan_notify'])
        self.assertIn('odoo', stages)
        self.assertNotIn('odoo-app-standalone', stages)
        self.assertNotIn('odoo-bridge', stages)


class ChangedPathsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Scope test')
        self.git('config', 'user.email', 'scope@example.invalid')
        self.write('docs/keep.md', 'a\n' * 20)
        self.write('odoo-addons/m/old.py', 'b\n' * 20)
        self.write('gone.txt', 'c\n')
        self.commit()
        self.base = self.git('rev-parse', 'HEAD')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], text=True).strip()

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self):
        self.git('add', '-A')
        self.git('commit', '-qm', 'change')
        return self.git('rev-parse', 'HEAD')

    def test_lists_adds_edits_and_deletions(self):
        self.write('docs/keep.md', 'changed\n')
        self.write('new.txt', 'x\n')
        (self.repo / 'gone.txt').unlink()
        head = self.commit()
        self.assertEqual(ci_scope.changed_paths(self.repo, self.base, head), ['docs/keep.md', 'gone.txt', 'new.txt'])

    def test_rename_across_areas_lists_both_sides(self):
        (self.repo / 'odoo-addons/m/old.py').rename(self.repo / 'docs/moved.py')
        head = self.commit()
        paths = ci_scope.changed_paths(self.repo, self.base, head)
        self.assertEqual(paths, ['docs/moved.py', 'odoo-addons/m/old.py'])
        self.assertEqual(ci_scope.stages_for(paths), ALL)

    def test_empty_diff(self):
        self.assertEqual(ci_scope.changed_paths(self.repo, self.base, self.base), [])

    def test_unknown_ref_is_an_explicit_error(self):
        with self.assertRaisesRegex(ci_scope.ScopeError, 'cannot list'):
            ci_scope.changed_paths(self.repo, 'no-such-ref', self.base)

    def test_preview_prints_the_matched_rule_and_the_selection(self):
        self.write('docs/keep.md', 'changed\n')
        self.write('apps/ai-service/a.py', 'x\n')
        head = self.commit()
        out = io.StringIO()
        previous = Path.cwd()
        try:
            os.chdir(self.repo)
            with contextlib.redirect_stdout(out):
                self.assertEqual(ci_scope.main(['--base', self.base, '--commit', head]), 0)
        finally:
            os.chdir(previous)
        text = out.getvalue()
        self.assertIn('docs/keep.md  <-  *.md', text)
        self.assertIn('apps/ai-service/a.py  <-  apps/ai-service/*', text)
        self.assertIn('3 of 13 stages: static, ai-service, image', text)

    def test_preview_ignores_changes_base_made_after_the_branch_left_it(self):
        self.git('switch', '-qc', 'task')
        self.write('docs/keep.md', 'task\n')
        task = self.commit()
        self.git('switch', '-q', 'main')
        self.write('odoo-addons/m/old.py', 'main moved on\n')
        main = self.commit()
        out = io.StringIO()
        previous = Path.cwd()
        try:
            os.chdir(self.repo)
            with contextlib.redirect_stdout(out):
                self.assertEqual(ci_scope.main(['--base', main, '--commit', task]), 0)
        finally:
            os.chdir(previous)
        self.assertIn('1 of 13 stages: static', out.getvalue())
        self.assertNotIn('odoo-addons', out.getvalue())

    def test_stages_mode_prints_only_the_json_array(self):
        self.write('apps/ai-service/a.py', 'x\n')
        head = self.commit()
        self.assertEqual(self.run_main('--base', self.base, '--commit', head, '--stages'),
                         '["static", "ai-service", "image"]\n')

    def test_full_selects_every_stage_without_a_base(self):
        self.assertEqual(json.loads(self.run_main('--full', '--stages')), list(ALL))
        self.assertIn('13 of 13 stages', self.run_main('--full'))

    def test_pull_request_defers_stages_and_narrows_the_odoo_stages(self):
        self.write('odoo-addons/liwan_hr/a.py', 'x\n')
        head = self.commit()
        stages = json.loads(self.run_main('--base', self.base, '--commit', head, '--pull-request', '--stages'))
        self.assertNotIn('upgrade', stages)
        self.assertNotIn('image', stages)
        self.assertIn('odoo-app-standalone', stages)
        modules = self.run_main('--base', self.base, '--commit', head, '--pull-request', '--modules').strip().split(',')
        self.assertIn('liwan_hr', modules)
        self.assertIn('liwan_hr_finance', modules)
        self.assertNotIn('liwan_pmo', modules)
        self.assertIn('affected modules: ', self.run_main('--base', self.base, '--commit', head, '--pull-request'))

    def test_pull_request_modules_are_empty_when_every_module_is_affected(self):
        self.write('.github/workflows/ci.yml', 'x\n')
        head = self.commit()
        self.assertEqual(self.run_main('--base', self.base, '--commit', head, '--pull-request', '--modules'), '\n')
        self.assertIn('affected modules: all', self.run_main('--base', self.base, '--commit', head, '--pull-request'))

    def test_without_pull_request_the_push_selection_stays_full(self):
        self.write('odoo-addons/liwan_hr/a.py', 'x\n')
        head = self.commit()
        self.assertEqual(json.loads(self.run_main('--base', self.base, '--commit', head, '--stages')), list(ALL))

    def test_pull_request_flag_conflicts_are_refused(self):
        for argv in (['--full', '--pull-request'], ['--base', 'main', '--modules']):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                ci_scope.main(argv)

    def test_base_is_required_without_full(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            ci_scope.main([])

    def run_main(self, *argv):
        out = io.StringIO()
        previous = Path.cwd()
        try:
            os.chdir(self.repo)
            with contextlib.redirect_stdout(out):
                self.assertEqual(ci_scope.main(list(argv)), 0)
        finally:
            os.chdir(previous)
        return out.getvalue()


    def test_every_real_odoo_spec_is_either_run_or_named_as_excluded(self):
        """A new `E2E_REAL_ODOO` spec cannot be silently skipped.

        The stage runs `REAL_ODOO_SPECS` and records the ones it cannot yet run in `EXCLUDED_REAL_ODOO_SPECS`. Both are
        read from the script itself, so the two lists cannot drift from it, and a spec guarded by the flag but present in
        neither list fails here instead of never running anywhere.
        """
        script = (REPO / 'deploy' / 'ci' / 'e2e-odoo.sh').read_text(encoding='utf-8')

        def listed(name):
            block = re.search(rf'^{name}=\((.*?)^\)', script, re.S | re.M)
            self.assertIsNotNone(block, f'{name} is missing from deploy/ci/e2e-odoo.sh')
            return set(re.findall(r'^\s*(e2e/\S+\.spec\.ts)\s*$', block.group(1), re.M))

        run, excluded = listed('REAL_ODOO_SPECS'), listed('EXCLUDED_REAL_ODOO_SPECS')
        self.assertTrue(run, 'REAL_ODOO_SPECS must run at least one journey')
        self.assertEqual(run & excluded, set(), 'a spec cannot be both run and excluded')
        guarded = {
            path.name for path in (REPO / 'apps' / 'web' / 'e2e').glob('*.spec.ts')
            if 'E2E_REAL_ODOO' in path.read_text(encoding='utf-8')
        }
        self.assertEqual(guarded - {Path(p).name for p in run | excluded}, set(),
                         'every spec guarded by E2E_REAL_ODOO must be run or named as excluded in the stage')


if __name__ == '__main__':
    unittest.main()
