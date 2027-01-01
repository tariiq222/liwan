"""The path-to-stage map, the diff reader and the preview command."""
import ast
import contextlib
import io
import json
import os
import posixpath
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import app_isolation
import ci_scope
import ci_stage_cache
import odoo_shards

ALL = ci_scope.STAGES
REPO = Path(ci_scope.__file__).resolve().parents[1]
SHARED = ('static', 'control-plane', 'vendor-admin', 'image', 'e2e-mock', 'e2e-odoo', 'rtl-stories')
WEB = ('static', 'image', 'e2e-mock', 'e2e-odoo', 'rtl-stories')
WEB_CONFIG = ('static', 'control-plane', 'image', 'e2e-mock', 'e2e-odoo', 'rtl-stories')
RELEASE_INSTALL = ('static', 'odoo', 'odoo-app-standalone', 'odoo-bridge', 'upgrade', 'restore-drill', 'image', 'e2e-odoo')


def tracked_files():
    listing = subprocess.check_output(['git', '-C', str(REPO), 'ls-files', '-z'], text=True)
    return sorted(filter(None, listing.split('\0')))


def files_at(path, tracked):
    """The tracked files a path names: the file itself, or everything in the folder."""
    return [name for name in tracked if name == path or name.startswith(path + '/')]


class StagesForTest(unittest.TestCase):
    def assert_stages(self, path, expected):
        with self.subTest(path=path):
            self.assertEqual(ci_scope.stages_for([path]), tuple(expected))

    def test_every_rule_selects_its_stages(self):
        for path in ('.github/workflows/ci.yml', '.github/actions/setup/action.yml', 'tools/ci_scope.py',
                     'tools/ci_stage_cache.py', 'tools/ci_static_profile.py',
                     'tools/catalog_check.py', 'tools/upgrade_baseline.py', 'tools/upgrade_log_guard.py',
                     'odoo-addons/liwan_pmo/models/project.py',
                     'odoo-addons/liwan_pmo/README.md', 'package.json',
                     'package-lock.json', '.npmrc', '.nvmrc', '.dockerignore'):
            self.assert_stages(path, ALL)
        self.assert_stages('tools/odoo_shards.py', ('static', *ci_scope.ODOO_STAGES))
        for path in ci_scope.ODOO_SIGNATURE_FILES:
            self.assert_stages(path, ('static', 'odoo'))
        self.assertEqual(len(ci_scope.ODOO_SIGNATURE_FILES), 3)
        self.assert_stages('tools/arch_policy.py', ('static',))
        self.assert_stages('tools/app_isolation.py', ('static', 'odoo-app-standalone', 'odoo-bridge'))
        self.assert_stages('tools/arch_layers.json', ('static', *ci_scope.ODOO_STAGES))
        self.assert_stages('tools/test_odoo_shards.py', ('static', 'odoo'))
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
        self.assert_stages('apps/web/server/api/auth/login.post.ts', tuple(s for s in WEB_CONFIG if s != 'rtl-stories'))
        self.assert_stages('apps/vendor-admin/nuxt.config.ts', ('static', 'vendor-admin', 'image'))
        for path in ('apps/vendor-admin/app/pages/index.vue', 'apps/vendor-admin/server/utils/control.ts'):
            self.assert_stages(path, ('static', 'control-plane', 'vendor-admin', 'image'))
        self.assert_stages('apps/control-plane/src/http.ts', ('static', 'control-plane'))
        self.assert_stages('apps/ai-service/src/app.py', ('static', 'ai-service', 'image'))
        for path in ('packages/ui/app/a.vue', 'packages/commercial-ui/app/a.vue',
                     'packages/commercial-contracts/src/a.ts'):
            self.assert_stages(path, SHARED)

    def test_support_entry_fixture_preserves_shared_stages_and_selects_its_odoo_reader(self):
        path = 'packages/commercial-contracts/fixtures/support-entry.json'
        self.assert_stages(path, ('static', 'control-plane', 'vendor-admin', 'odoo',
                                  'odoo-app-standalone', 'odoo-bridge', 'image',
                                  'e2e-mock', 'e2e-odoo', 'rtl-stories'))
        self.assertEqual(ci_scope.odoo_test_readers(path), ('liwan_platform',))
        self.assertEqual(ci_scope.affected_modules([path], odoo_shards.tested_modules()), ['liwan_platform'])
        self.assert_stages('packages/commercial-contracts/src/support-entry.ts', SHARED)

    def test_listed_static_only_tools_select_static(self):
        for pattern in ci_scope.STATIC_ONLY_TOOLS:
            self.assert_stages(pattern.replace('*', 'x'), ('static',))
        self.assert_stages('tools/test_ci_scope.py', ('static',))

    def test_web_qualification_helpers_select_static_by_exact_path(self):
        for path in ('deploy/ci/lib/web_candidate.py', 'deploy/ci/lib/web_qualification.py'):
            self.assert_stages(path, ('static',))
        for path in ('deploy/ci/lib/web_candidate_extra.py', 'deploy/ci/lib/web_qualification_extra.py'):
            with self.subTest(path=path), self.assertRaises(ci_scope.ScopeError):
                ci_scope.require_rules([path])

    def test_staging_web_controllers_select_static_by_exact_path(self):
        # Ordinary PR/queue jobs run only their unit tests; staging_web is full and never reuses passes.
        for path in ('deploy/ci/lib/web_checkout.py', 'deploy/ci/lib/web_evidence.py',
                     'deploy/ci/staging-web-source.json'):
            ci_scope.require_rules([path])
            self.assert_stages(path, ('static',))
            self.assertEqual(ci_scope.pull_request_stages([path], None), ('static',))
        for path in ('deploy/ci/lib/web_checkout_extra.py', 'deploy/ci/lib/web_evidence_extra.py',
                     'deploy/ci/staging-web-source-extra.json', 'deploy/ci/unknown.json'):
            with self.subTest(path=path), self.assertRaisesRegex(ci_scope.ScopeError, re.escape(path)):
                ci_scope.require_rules([path])

    def test_staging_web_publisher_selects_static_by_exact_path(self):
        path = 'deploy/ci/lib/web_publish.py'
        ci_scope.require_rules([path])
        self.assert_stages(path, ('static',))
        self.assertEqual(ci_scope.pull_request_stages([path], None), ('static',))
        for unknown in ('deploy/ci/lib/web_publish_extra.py', 'deploy/ci/lib/web_publish/extra.py'):
            with self.subTest(path=unknown), self.assertRaisesRegex(ci_scope.ScopeError, re.escape(unknown)):
                ci_scope.require_rules([unknown])

    def test_staging_web_controller_changes_invalidate_the_selected_stage_fingerprint(self):
        for path in ('deploy/ci/lib/web_checkout.py', 'deploy/ci/lib/web_evidence.py',
                     'deploy/ci/staging-web-source.json'):
            before = [('100644', 'a' * 40, path)]
            after = [('100644', 'b' * 40, path)]
            for stage in ALL:
                with self.subTest(path=path, stage=stage):
                    changed = ci_stage_cache.digest(before, stage) != ci_stage_cache.digest(after, stage)
                    self.assertEqual(changed, stage == 'static')
            self.assertIn('static', ci_stage_cache.NEVER_CACHED)

    def test_inventory_register_and_scenario_coverage_select_static(self):
        # Read by tools/test_test_inventory.py and by e2e/scenarios; no image, stage script or application opens them.
        for path in ('tools/ci_not_run.json', 'tools/e2e_scenario_coverage.py', 'tools/test_test_inventory.py',
                     'tools/test_e2e_scenario_coverage.py'):
            self.assert_stages(path, ('static',))

    def test_contracts_select_the_control_plane_and_the_web_stages(self):
        for path in ('packages/contracts/src/task.ts', 'packages/contracts/package.json', 'packages/contracts/fixtures/manifest.json',
                     'packages/contracts/fixtures/pmo/project-detail.json'):
            self.assert_stages(path, WEB_CONFIG)
        for path in ('packages/contracts/fixtures/events/subscription.created.json',
                     'packages/contracts/fixtures/events/redacted/finance.invoice.paid.json',
                     'packages/contracts/src/tasks/__tests__/personal-task.golden.json'):
            self.assert_stages(path, ('static', 'control-plane', *ci_scope.ODOO_STAGES, 'image', 'e2e-mock', 'e2e-odoo', 'rtl-stories'))

    def test_deploy_files_select_the_stages_that_read_them(self):
        control_plane = ('static', 'control-plane')
        for paths, expected in (
            (('deploy/OPERATIONS.md', 'deploy/security/README.md', 'deploy/shared/README.md', 'deploy/release/README.md'), ('static',)),
            # Control-plane tests quote these two runbooks, and the stack they render reads the rate limits of the snippet.
            (('deploy/control-plane/OPERATIONS.md', 'docs/operations/saas-commercial-runbook.md', 'deploy/vendor-admin/Caddyfile.snippet'),
             control_plane),
            (('deploy/control-plane/compose.yml', 'deploy/control-plane/liwan-effect@.service'), (*control_plane, 'image')),
            # The release list of every install comes from the newest solution; the vendor admin tests read it too.
            (('deploy/catalog/solutions/platform_v5.json',),
             ('static', 'control-plane', 'vendor-admin', *RELEASE_INSTALL[1:])),
            (('deploy/catalog/fixtures/release_features.json', 'deploy/catalog/schema/x.json'), (*control_plane, 'image')),
            (('deploy/release/tenant_postgres.py',), ('static', 'ai-service', 'control-plane', 'restore-drill')),
            (('deploy/release/release.py', 'deploy/backup/cli.py', 'deploy/restore/stack.py', 'deploy/alerts.py', 'deploy/s3_client.py',
              'deploy/__init__.py'), (*control_plane, 'restore-drill')),
            (('deploy/environments/local.env.example', 'deploy/stack/compose.yml', 'deploy/stack/render.py', 'deploy/shared/start.mjs'),
             (*control_plane, 'image')),
            (('deploy/shared/guard.mjs', 'deploy/shared/securityHeaders.mjs'), (*control_plane, 'image', 'e2e-mock')),
            (('deploy/shared/backup-binding.mjs',), (*control_plane, 'restore-drill', 'image')),
            (('deploy/odoo_sizing.py',), control_plane),
            (('deploy/stack/odoo.conf.template',), ('static', 'control-plane', *ci_scope.ODOO_STAGES, 'image')),
            (('deploy/ci/odoo.sh', 'deploy/ci/odoo-app-standalone.sh', 'deploy/ci/odoo-bridge.sh', 'deploy/ci/odoo_route_probe.py',
              'deploy/ci/lib/odoo-isolation.sh', 'deploy/ci/lib/isolation-group.sh', 'deploy/shared/test_dbselect.py'),
             ('static', *ci_scope.ODOO_STAGES)),
            (('deploy/security/odoo_secure.py', 'deploy/security/test_odoo_secure.py'), ('static', *ci_scope.ODOO_STAGES, 'image')),
            (('deploy/classification.py', 'deploy/oca-addons.json', 'deploy/odoo/ODOO_COMMIT',
              'deploy/odoo/requirements-python312-linux.txt'), RELEASE_INSTALL),
            (('deploy/odoo/Dockerfile', 'deploy/odoo/upgrade_smoke.py'), ('static', 'upgrade', 'image')),
            (('deploy/ci/upgrade_secret_box_fixture.py',), ('static', 'upgrade')),
            (('deploy/ai/tenant_schema.sql', 'deploy/ci/lib/ai-service-audit.sh'), ('static', 'ai-service')),
            (('deploy/ai-egress/render.sh',), ('static', 'ai-service', 'image')),
            (('deploy/ci/lib/tenancy-isolation.sh',), ('static', 'e2e-mock')),
            (('deploy/proxy/Dockerfile', 'deploy/odoo-mail/relay.py', 'deploy/image_pins.py', 'deploy/production-images.json'),
             ('static', 'image')),
            (('deploy/ci/publish.sh', 'deploy/ci/main-alert.sh', 'deploy/ci/contract-fixtures.sh', 'deploy/ci/lib/ci_gate.py',
              'deploy/test_alerts.py', 'deploy/test_ci_stages.py', 'deploy/host_checks.py', 'deploy/demo/seed_demo.py',
              'deploy/loadtest/k6/x.js', 'deploy/db/init-runtime-role.sh', 'deploy/vendor-admin/env.example',
              'deploy/control-plane-outage/compose.yml'), ('static',)),
        ):
            for path in paths:
                self.assert_stages(path, expected)
        for stage in ALL:
            if stage not in ci_scope.ODOO_STAGES:
                self.assert_stages(f'deploy/ci/{stage}.sh', [name for name in ALL if name in ('static', stage)])

    def test_a_new_deploy_path_is_refused(self):
        for path in ('deploy/new-folder/a.py', 'deploy/new_command.py', 'deploy/telephony_like.py', 'deploy/ci/new-stage.sh'):
            with self.subTest(path=path), self.assertRaisesRegex(ci_scope.ScopeError, re.escape(path)):
                ci_scope.require_rules([path])

    def test_tools_select_the_stages_that_run_them(self):
        control_plane = ('static', 'control-plane')
        for paths, expected in (
            (('tools/oca_addons.py',), RELEASE_INSTALL),
            # `catalog_check.py --release-modules` imports these three.
            (('tools/liwan_cli/module_closure.py', 'tools/liwan_cli/cli.py', 'tools/liwan_cli/__init__.py'),
             ('static', 'control-plane', *RELEASE_INSTALL[1:])),
            (('tools/liwan_cli/managed_policy.py',), (*control_plane, 'image')),
            (('tools/shared_saas_lifecycle/subscription_effect.py', 'tools/shared_saas_lifecycle/test_subscription_effect.py'),
             control_plane),
            # deploy/shared/test_dbselect.py takes its scratch PostgreSQL server from this test in the odoo stage.
            (('tools/shared_saas_lifecycle/test_tenant_drop_effect.py',), (*control_plane, 'odoo')),
            (('tools/shared_isolation_acceptance/isolation-matrix.test.mjs',), ('static', 'e2e-mock')),
            (('tools/audit/audit.py', 'tools/perf/measure.py', 'tools/documents_acceptance/acceptance.py', 'tools/e2e_cron.py',
              'tools/route_gate_policy.py', 'tools/retired_terms.txt', 'tools/npm_audit_gate.py', 'tools/contract_fixtures.py',
              'tools/vendor_admin_local_check.mjs'), ('static',)),
            (('vendor/odoo-addons/liwan_platform_center/models/access_service.py',), ('static', *ci_scope.ODOO_STAGES, 'image')),
            (('vendor/web-layer/package.json',), ('static', 'image')),
        ):
            for path in paths:
                self.assert_stages(path, expected)

    def test_web_configuration_selects_the_stages_that_load_it(self):
        for path in ('apps/web/nuxt.config.ts', 'apps/web/package.json', 'apps/web/tsconfig.json'):
            self.assert_stages(path, WEB_CONFIG)
        self.assert_stages('apps/web/vitest.config.ts', ('static',))
        # rtl-stories also runs the Storybook specs of apps/web/e2e on the default configuration.
        self.assert_stages('apps/web/playwright.config.ts', ('static', 'e2e-mock', 'e2e-odoo', 'rtl-stories'))
        self.assert_stages('apps/web/playwright.rtl.config.ts', ('static', 'rtl-stories'))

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
        # Only the tree and the one effect file are mapped.
        self.assert_stages('tools/shared_saas_lifecycle/tenant_storage_effect.py', ('static', 'control-plane'))

    def test_root_only_patterns_do_not_match_nested_files(self):
        self.assert_stages('apps/web/package.json', WEB_CONFIG)
        self.assert_stages('apps/web/.npmrc', WEB)
        self.assert_stages('apps/web/.gitignore', WEB)

    def test_an_unmapped_path_is_refused_with_its_name(self):
        ci_scope.require_rules(['docs/a.md', 'odoo-addons/x/a.py'])
        with self.assertRaisesRegex(ci_scope.ScopeError, r'plans/roadmap\.txt, tools/brand_new_tool\.py.*add a rule to RULES') as caught:
            ci_scope.require_rules(['docs/a.md', 'plans/roadmap.txt', 'tools/brand_new_tool.py'])
        self.assertNotIn('docs/a.md', str(caught.exception))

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
                      ['apps/web/app/a.vue'], ['apps/ai-service/a.py'], ['deploy/catalog/solutions/platform_v5.json']):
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
        self.assertEqual(stages, ('static', 'e2e-mock', 'e2e-odoo', 'rtl-stories'))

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
        for path in ('.github/workflows/ci.yml', 'deploy/ci/odoo.sh', 'deploy/classification.py', 'deploy/catalog/solutions/platform_v5.json',
                     'tools/catalog_check.py', 'tools/odoo_shards.py', *ci_scope.ODOO_SIGNATURE_FILES, 'tools/app_isolation.py',
                     'tools/arch_layers.json', 'vendor/odoo-addons/liwan_platform_center/a.py', 'package.json', 'odoo-addons/README.txt'):
            with self.subTest(path=path):
                self.assertIsNone(self.affected('odoo-addons/app_a/a.py', path))

    def test_a_path_no_odoo_stage_reads_does_not_widen_the_set(self):
        self.assertEqual(self.affected('odoo-addons/app_a/a.py', 'apps/web/app/a.vue', 'docs/a.md'), ['a_b', 'app_a'])
        self.assertEqual(self.affected('docs/a.md', 'apps/web/app/a.vue'), [])
        self.assertEqual(self.affected('packages/contracts/src/a.ts', 'deploy/backup/cli.py', 'tools/liwan_cli/operator.py'), [])

    def test_a_file_an_addon_test_reads_affects_that_addon_alone(self):
        release = odoo_shards.tested_modules()
        for path, modules in (
            ('packages/contracts/fixtures/events/subscription.created.json', ['liwan_finance', 'liwan_integrations_sa', 'liwan_subscriptions']),
            ('packages/contracts/fixtures/events/cases/workspace-slugs.json', ['liwan_finance', 'liwan_integrations_sa', 'liwan_subscriptions']),
            ('packages/contracts/src/tasks/__tests__/personal-task.golden.json', ['liwan_tasks']),
            ('packages/contracts/src/pmo/__tests__/task-summary.golden.json', ['liwan_pmo']),
            ('packages/contracts/src/hr/__tests__/payroll-audit-actions.golden.json', ['liwan_hr']),
            ('deploy/stack/odoo.conf.template', ['liwan_platform']),
            ('docs/migrations.md', ['liwan_finance']),
        ):
            with self.subTest(path=path):
                self.assertTrue((REPO / path).is_file())
                self.assertEqual(ci_scope.affected_modules([path], release), modules)
                self.assertIn('odoo', ci_scope.pull_request_stages([path], modules))
        both = ci_scope.affected_modules(['packages/contracts/src/tasks/__tests__/personal-task.golden.json',
                                          'odoo-addons/liwan_healthcare/models/a.py'], release)
        self.assertEqual(both, sorted({'liwan_tasks', *app_isolation.affected({'liwan_healthcare'}, release)}))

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


class ReplayTest(unittest.TestCase):
    """What merged pull requests select, from their real file lists: the addons they changed and the stages that remain.

    The isolation stages are left out: they follow the applications and bridges among the modules, which change with the tree.
    """
    PULL_REQUESTS = {
        1489: ([], ('static', 'control-plane', 'e2e-mock', 'e2e-odoo', 'rtl-stories'), (
            'apps/web/nuxt.config.ts',
            'apps/web/tests/resource-demand.test.ts',
        )),
        1505: (['liwan_healthcare'], ('static', 'control-plane', 'odoo', 'upgrade', 'e2e-mock', 'e2e-odoo', 'rtl-stories'), (
            'docs/agents/repository-layout.md',
            'docs/api/openapi.json',
            'docs/api/route-capabilities.json',
            'odoo-addons/liwan_healthcare/__init__.py',
            'odoo-addons/liwan_healthcare/__manifest__.py',
            'odoo-addons/liwan_healthcare/controllers/__init__.py',
            'odoo-addons/liwan_healthcare/controllers/branch_strictness.py',
            'odoo-addons/liwan_healthcare/controllers/settings.py',
            'odoo-addons/liwan_healthcare/data/healthcare_settings.xml',
            'odoo-addons/liwan_healthcare/migrations/19.0.1.1.0/README.md',
            'odoo-addons/liwan_healthcare/models/__init__.py',
            'odoo-addons/liwan_healthcare/models/healthcare_settings.py',
            'odoo-addons/liwan_healthcare/models/tenant_export.py',
            'odoo-addons/liwan_healthcare/security/healthcare_rules.xml',
            'odoo-addons/liwan_healthcare/security/ir.model.access.csv',
            'odoo-addons/liwan_healthcare/serializers/__init__.py',
            'odoo-addons/liwan_healthcare/serializers/settings.py',
            'odoo-addons/liwan_healthcare/tests/test_branch_strictness_routes.py',
            'odoo-addons/liwan_healthcare/tests/test_healthcare_settings.py',
            'odoo-addons/liwan_healthcare/tests/test_tenant_export.py',
            'packages/contracts/src/healthcare/__tests__/settings.test.ts',
            'packages/contracts/src/healthcare/index.ts',
            'packages/contracts/src/healthcare/settings.ts',
            'packages/contracts/src/index.ts',
        )),
        1511: ([], ('static', 'control-plane'), (
            'apps/control-plane/src/__tests__/admin-cli-manual-reconfigure.live.test.ts',
            'apps/control-plane/src/__tests__/entitlement-manual.live.test.ts',
            'apps/control-plane/src/admin-cli/entitlement-reconfigure-retry.ts',
            'apps/control-plane/src/admin-cli/index.ts',
            'apps/control-plane/src/admin.ts',
            'apps/control-plane/src/entitlements/manual-sink.ts',
            'apps/control-plane/src/entitlements/manual.ts',
            'apps/control-plane/src/shared/job-store.ts',
            'apps/control-plane/src/shared/manual-reconfigure-retry.ts',
            'apps/control-plane/src/shared/subscription-reconfigure.ts',
            'deploy/control-plane/OPERATIONS.md',
        )),
        1512: (['liwan_api', 'liwan_customers', 'liwan_document_service', 'liwan_documents', 'liwan_notify', 'liwan_platform'], ('static', 'control-plane', 'odoo', 'upgrade', 'e2e-odoo'), (
            'deploy/odoo_sizing.py',
            'deploy/stack/golden/deltas.json',
            'deploy/test_odoo_sizing.py',
            'docs/agents/odoo-rules.md',
            'docs/operations/odoo-sizing.md',
            'docs/superpowers/specs/2026-11-08-tenant-object-storage-design.md',
            'odoo-addons/liwan_api/controllers/storage.py',
            'odoo-addons/liwan_api/models/tenant_export.py',
            'odoo-addons/liwan_api/tests/test_tenant_export.py',
            'odoo-addons/liwan_customers/tests/test_customers_privacy.py',
            'odoo-addons/liwan_document_service/models/document.py',
            'odoo-addons/liwan_document_service/models/document_file.py',
            'odoo-addons/liwan_documents/tests/test_file_concurrency.py',
            'odoo-addons/liwan_notify/tests/test_storage_limit_notification.py',
            'odoo-addons/liwan_platform/__manifest__.py',
            'odoo-addons/liwan_platform/migrations/19.0.1.18.0/post-storage_ledger.py',
            'odoo-addons/liwan_platform/models/__init__.py',
            'odoo-addons/liwan_platform/models/entitlement_service.py',
            'odoo-addons/liwan_platform/models/entitlement_service_seats.py',
            'odoo-addons/liwan_platform/models/entitlement_service_storage.py',
            'odoo-addons/liwan_platform/models/ir_attachment.py',
            'odoo-addons/liwan_platform/models/storage_ledger.py',
            'odoo-addons/liwan_platform/models/tenant_profile.py',
            'odoo-addons/liwan_platform/security/ir.model.access.csv',
            'odoo-addons/liwan_platform/tests/test_quotas.py',
            'odoo-addons/liwan_platform/tests/test_storage_counter.py',
            'odoo-addons/liwan_platform/tests/test_storage_lock_contention.py',
            'odoo-addons/liwan_platform/tests/test_trial_storage.py',
            'tools/arch_baseline.json',
            'tools/arch_documented_sudo.json',
        )),
        1488: ([], ('static', 'control-plane'), (
            'apps/control-plane/src/billing-source/__tests__/catalog-fixture.ts',
            'apps/control-plane/src/billing-source/__tests__/example-mapping.test.ts',
            'apps/control-plane/src/billing-source/__tests__/release-compiler.test.ts',
            'deploy/control-plane/billing-source-mapping.example.json',
        )),
        1495: ([], ('static', 'control-plane'), (
            'deploy/OPERATIONS.md',
            'deploy/backup/schedule.py',
            'deploy/test_backup_schedule_readiness.py',
        )),
        1499: ([], ('static', 'control-plane'), (
            'apps/control-plane/src/__tests__/shared-restore-waiting.test.ts',
            'apps/control-plane/src/billing-source/README.md',
            'apps/control-plane/src/billing-source/__tests__/source-seam.live.test.ts',
            'apps/control-plane/src/billing-source/release-sink.ts',
            'apps/control-plane/src/entitlements/authority.ts',
            'apps/control-plane/src/entitlements/manual-sink.ts',
            'apps/control-plane/src/shared/job-quarantine.test.ts',
            'apps/control-plane/src/shared/job-quarantine.ts',
            'apps/control-plane/src/shared/job-worker.ts',
            'apps/control-plane/src/shared/shared-backup.ts',
            'apps/control-plane/src/shared/subscription-reconcile.ts',
            'tools/shared_saas_lifecycle/subscription_effect.py',
            'tools/shared_saas_lifecycle/test_subscription_effect.py',
        )),
    }

    def test_each_pull_request_selects_what_reads_its_files(self):
        release = odoo_shards.tested_modules()
        for number, (addons, stages, paths) in self.PULL_REQUESTS.items():
            with self.subTest(pull_request=number):
                modules = ci_scope.affected_modules(list(paths), release)
                self.assertEqual(modules, app_isolation.affected(set(addons), release))
                selected = ci_scope.pull_request_stages(list(paths), modules)
                self.assertEqual(tuple(stage for stage in selected if stage not in ci_scope.ISOLATION_STAGES), stages)


class AddonTestInputsTest(unittest.TestCase):
    """`ODOO_TEST_INPUTS` holds exactly the files outside `odoo-addons/` that the tests of each addon open."""
    # The path of the repository root from an addon's `tests/` folder, in the two spellings the tests use.
    CLIMB = re.compile(r"\bparents\[3\]|\['\.\.'\] \* 3")
    ROOTS = ('apps/', 'deploy/', 'docs/', 'e2e/', 'packages/', 'tools/', 'vendor/')
    # The recorder of liwan_api opens the manifest only in the contract-fixtures jobs, which run on main alone.
    MAIN_ONLY = {('packages/contracts/fixtures/manifest.json', 'liwan_api')}

    def outside_paths(self, source):
        """The repository paths a test file names, up to the first part known only at run time; '' for a climb to the root
        that names none, which no entry can cover."""
        if not self.CLIMB.search(source):
            return set()
        tree = ast.parse(source)
        inner = {id(node.left) for node in ast.walk(tree) if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)}
        prose = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
        paths = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith(self.ROOTS) and id(node) not in prose:
                paths.add(node.value)
            elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and id(node) not in inner:
                paths |= self.joined(node)
        return paths or {''}

    def joined(self, node):
        """The path of a `parents[3] / 'a' / 'b'` chain, or nothing for a chain with another start."""
        parts = []
        while isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            parts.insert(0, node.right.value if isinstance(node.right, ast.Constant) else None)
            node = node.left
        if not self.CLIMB.search(ast.unparse(node)):
            return set()
        return {'/'.join(parts[:parts.index(None)] if None in parts else parts)}

    def test_the_paths_of_a_test_are_read_from_its_source(self):
        root = 'Path(__file__).resolve().parents[3]'
        for source, expected in (
            (f"A = {root} / 'docs' / 'migrations.md'", {'docs/migrations.md'}),
            (f"A = (\n    {root}\n    / 'packages/contracts/a.json'\n)", {'packages/contracts/a.json'}),
            (f"A = {root} / 'packages' / 'contracts' / name / 'x.json'", {'packages/contracts'}),
            (f"A = {root} / 'docs' / 'a.md'\nB = {root} / 'packages' / 'b.json'", {'docs/a.md', 'packages/b.json'}),
            ("DIR = 'packages/contracts/fixtures/events'\nroot = join(dirname(__file__), *['..'] * 3)", {'packages/contracts/fixtures/events'}),
            (f"ROOT = {root}", {''}),
            ("A = Path(__file__).parents[1] / 'migrations'", set()),
        ):
            with self.subTest(source=source):
                self.assertEqual(self.outside_paths(source), expected)

    def test_every_outside_file_is_mapped_to_the_addon_that_reads_it(self):
        tracked = tracked_files()
        read = set()
        for test in sorted(app_isolation.ADDONS.glob('*/tests/**/*.py')):
            module = test.relative_to(app_isolation.ADDONS).parts[0]
            for path in self.outside_paths(test.read_text(encoding='utf-8')):
                files = files_at(path, tracked)
                self.assertTrue(files, f'{test} names {path!r}, which is no tracked file or folder: write the whole path where it climbs')
                read |= {(name, module) for name in files}
        mapped = {(name, module) for name in tracked for module in ci_scope.odoo_test_readers(name)}
        self.assertEqual(read - self.MAIN_ONLY, mapped)

    def test_every_entry_selects_the_odoo_stages(self):
        for pattern, _modules in ci_scope.ODOO_TEST_INPUTS:
            with self.subTest(pattern=pattern):
                self.assertLessEqual(set(ci_scope.ODOO_STAGES), set(ci_scope.stages_for([pattern.replace('*', 'x')])))


class NodeTestInputsTest(unittest.TestCase):
    """A repository file named by a string in the code or the tests of these packages selects the stage that runs them."""
    OWNERS = {'control-plane': ('apps/control-plane/', 'packages/commercial-contracts/'),
              'vendor-admin': ('apps/vendor-admin/',),
              'rtl-stories': ('apps/web/stories/', 'apps/web/.storybook/', 'apps/web/e2e-rtl/')}
    COMMENT = re.compile(r'(?m)^\s*(?://|/?\*).*$')
    LITERAL = re.compile(r"""['"`]([\w./@-]+/[\w./@-]*\w)/?['"`]""")

    def named(self, path, tracked):
        for literal in self.LITERAL.findall(self.COMMENT.sub('', (REPO / path).read_text(encoding='utf-8'))):
            relative = posixpath.normpath(posixpath.join(posixpath.dirname(path), literal))
            yield from files_at(relative if literal.startswith('.') else literal, tracked)

    def test_every_named_file_selects_the_stage(self):
        tracked = tracked_files()
        # The telephony effect sits in a folder the control-plane tests name, and none of them opens it.
        opened = [path for path in tracked if path not in ci_scope.TELEPHONY_STATIC]
        for stage, owners in self.OWNERS.items():
            sources = [path for path in tracked if path.startswith(owners) and path.endswith(('.ts', '.mjs'))]
            missing = {(name, source) for source in sources for name in self.named(source, opened)
                       if not name.startswith(owners) and stage not in ci_scope.stages_for([name])}
            # A document inside a named folder is not read; one named itself is.
            missing = {(name, source) for name, source in missing
                       if not name.endswith('.md') or posixpath.basename(name) in (REPO / source).read_text(encoding='utf-8')}
            with self.subTest(stage=stage):
                self.assertEqual(missing, set())


class TreeTest(unittest.TestCase):
    """Every tracked file has a rule of its own, so a pull request never selects a stage by accident."""

    def test_every_tracked_file_matches_a_rule(self):
        unmapped = [path for path in tracked_files() if ci_scope.matching_rule(path)[0] == ci_scope.UNMAPPED]
        self.assertEqual(unmapped, [], 'add a rule to RULES in tools/ci_scope.py')


class ScriptChainTest(unittest.TestCase):
    """A repository file that a stage's scripts name must select that stage."""
    LITERAL = re.compile(r'(?:deploy|tools|packages)/[\w./*-]*\w')
    SETUP = '.github/actions/setup/action.yml'

    @staticmethod
    def code(text):
        """The text without its comments, which name files a script does not open."""
        return re.sub(r'(?m)(^|\s)#.*$', '', text)

    def job(self, stage):
        workflow = (REPO / '.github/workflows/ci.yml').read_text(encoding='utf-8')
        return self.code(re.search(rf'(?ms)^  {stage}:\n(.*?)(?=^  \S|\Z)', workflow).group(1))

    def literals(self, stage):
        """The files named by the stage's job, by the scripts it runs and, for a job that builds Odoo, by the setup action."""
        job = self.job(stage)
        texts = [job]
        if "odoo: 'true'" in job:
            texts.append(self.code((REPO / self.SETUP).read_text(encoding='utf-8')))
        found = set()
        while texts:
            named = set(self.LITERAL.findall(texts.pop())) - found
            found |= named
            texts += [self.code((REPO / name).read_text(encoding='utf-8')) for name in named
                      if name.endswith('.sh') and (REPO / name).is_file()]
        return found

    def test_the_chain_follows_the_scripts_and_the_setup_action(self):
        self.assertLessEqual({'deploy/ci/control-plane.sh', 'deploy/control-plane/ci-test.sh', 'deploy/control-plane/vitest_skip_gate.py',
                              'packages/commercial-contracts'}, self.literals('control-plane'))
        self.assertLessEqual({'deploy/ci/lib/isolation-group.sh', 'deploy/ci/lib/odoo-isolation.sh', 'deploy/odoo/ODOO_COMMIT',
                              'tools/app_isolation.py'}, self.literals('odoo-bridge'))
        self.assertIn('deploy/ci/lib/tenancy-isolation.sh', self.literals('e2e-mock'))
        self.assertNotIn('deploy/odoo/ODOO_COMMIT', self.literals('e2e-mock'))

    def test_every_file_a_stage_names_selects_the_stage(self):
        tracked = [path for path in tracked_files() if not path.endswith('.md')]
        for stage in ALL:
            if stage == 'static':
                continue
            for literal in sorted(self.literals(stage)):
                for path in tracked:
                    if path == literal or path.startswith(literal + '/'):
                        with self.subTest(stage=stage, path=path):
                            self.assertIn(stage, ci_scope.stages_for([path]))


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

    def test_a_changed_path_without_a_rule_fails_and_full_does_not(self):
        self.write('docs/keep.md', 'changed\n')
        self.write('plans/roadmap.txt', 'x\n')
        head = self.commit()
        base = ('--base', self.base, '--commit', head)
        for argv in (base, (*base, '--stages'), (*base, '--pull-request', '--stages'), (*base, '--pull-request', '--modules')):
            with self.subTest(argv=argv):
                error = io.StringIO()
                with contextlib.redirect_stderr(error):
                    self.assertEqual(self.run_main(*argv, exit_code=1), '')
                self.assertRegex(error.getvalue(), r'^ci_scope: .*plans/roadmap\.txt.*add a rule to RULES')
        self.assertEqual(json.loads(self.run_main('--full', '--stages')), list(ALL))

    def test_a_deleted_path_without_a_rule_selects_every_stage(self):
        (self.repo / 'gone.txt').unlink()
        self.assertEqual(ci_scope.matching_rule('gone.txt')[0], ci_scope.UNMAPPED)
        head = self.commit()
        base = ('--base', self.base, '--commit', head)
        self.assertEqual(json.loads(self.run_main(*base, '--stages')), list(ALL))
        self.assertIn('gone.txt  <-  (no rule)  ->  all', self.run_main(*base))
        self.assertEqual(json.loads(self.run_main(*base, '--pull-request', '--stages')),
                         [stage for stage in ALL if stage not in ci_scope.DEFERRED_STAGES])
        self.assertEqual(self.run_main(*base, '--pull-request', '--modules'), '\n')

    def test_a_deletion_does_not_hide_an_added_path_without_a_rule(self):
        (self.repo / 'gone.txt').rename(self.repo / 'moved.txt')
        head = self.commit()
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            self.run_main('--base', self.base, '--commit', head, '--stages', exit_code=1)
        self.assertIn('no rule matches moved.txt;', error.getvalue())

    def test_pull_request_flag_conflicts_are_refused(self):
        for argv in (['--full', '--pull-request'], ['--base', 'main', '--modules']):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                ci_scope.main(argv)

    def test_base_is_required_without_full(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            ci_scope.main([])

    def run_main(self, *argv, exit_code=0):
        out = io.StringIO()
        previous = Path.cwd()
        try:
            os.chdir(self.repo)
            with contextlib.redirect_stdout(out):
                self.assertEqual(ci_scope.main(list(argv)), exit_code)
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
