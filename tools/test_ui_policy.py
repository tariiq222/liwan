# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Policy regression checks: stdlib only; no app, database or Git mutations."""
import io
import json
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import ui_policy as policy
from ui_policy import check, main, story_errors, story_warnings

APP = "apps/web/app/"
UI = "packages/ui/app/"
VENDOR = "apps/vendor-admin/app/"
VENDOR_LOCALES = "apps/vendor-admin/i18n/locales/"
# Probe paths: PAGE_TEMPLATES names the real pages, so a synthetic page does not sit under a row.
PAGE = APP + "pages/probe.vue"
COMPONENT = APP + "components/shared/Example.vue"
MANIFEST = "apps/web/package.json"
CATALOG = "docs/design-system/components.md"
MAIN_CSS = UI + "assets/css/main.css"
LEGACY_CSS = UI + "assets/css/approved-shell.css"
LEGACY_CHART = APP + "components/ui/chart/ChartContainer.vue"
MIGRATED_CHART = APP + "components/charts/ChartContainer.vue"
PREVIEW_PAGE = "apps/web/design-preview/app/components/Example.vue"
ACCESS_EVENT = APP + "pages/settings/team/access-log/probe.vue"
REVIEWED_DATE = "@internationalized/date"
RETIRED_RENDERER = "@lucide/vue"
STORY = "apps/web/stories/shared/Example.stories.ts"
USAGE_PAGE = APP + "pages/example.vue"


class UiPolicyTest(unittest.TestCase):
    def setUp(self):
        # Task 11 filled the real STORYBOOK_COMPONENTS with the app's actual
        # component paths; these synthetic snapshots don't contain them, so
        # tests that aren't specifically exercising that list patch it back to
        # empty here and override it locally where needed.
        self._storybook_components_patch = patch("ui_policy.STORYBOOK_COMPONENTS", ())
        self._storybook_components_patch.start()
        self.addCleanup(self._storybook_components_patch.stop)
        self.base = {
            APP + "components/ui/button/Button.vue": "<template><button /></template>",
            APP + "components/ui/sonner/index.ts": 'export { default as Toaster } from "./Sonner.vue"',
            LEGACY_CHART: '<template><ChartStyle /></template>',
            APP + "components/ui/chart/ChartLegendContent.vue": '<template><ChartLegendContent /></template>',
            APP + "components/ui/chart/ChartTooltipContent.vue": '<template><ChartTooltipContent /></template>',
            PAGE: '<template><Button /></template>',
            MANIFEST: json.dumps({"dependencies": {"vue": "3", "reka-ui": "2", "vue-sonner": "2", RETIRED_RENDERER: "1"}}),
            "package.json": '{}',
            CATALOG: '',
        }
        self.current = {
            PAGE: '<template><h1>المهام</h1></template>',
            MANIFEST: json.dumps({"dependencies": {
                "vue": "3",
                "reka-ui": "2",
                "vue-sonner": "2",
                "@nuxt/ui": "4.11.1",
                "@iconify-json/lucide": "1.2.129",
            }}),
            "package.json": '{}',
            CATALOG: '',
        }

    def errors(self, changes, head=None, current=None):
        snapshot = self.current if current is None else current
        return check(snapshot | changes, self.base, self.current if head is None else head)

    def story(self, context="storyContext('apps/web/app/pages/example.vue:2')", target="../../app/components/shared/Example.vue"):
        return (
            "import Example from '" + target + "'\n"
            "import { storyContext } from '../support/context'\n"
            "export default { component: Example }\n"
            "export const InPage = { parameters: " + context + " }\n"
        )

    def story_snapshot(self, **changes):
        snapshot = {
            COMPONENT: "<template><p /></template>",
            USAGE_PAGE: "<template>\n  <SharedExample />\n</template>",
            STORY: self.story(),
        }
        snapshot.update(changes)
        return snapshot

    def test_app_identity_palette_is_allowed_only_in_its_owning_sheet(self):
        css = ":root { --liwan-app-projects: #4f5bd5; }"
        owner = UI + "assets/css/app-identity.css"
        local = APP + "assets/css/app-identity.css"
        self.assertEqual(self.errors({owner: css}), [])
        errors = self.errors({local: css})
        self.assertTrue(any(error.startswith(local + ": literal hex color") for error in errors))
        self.assertTrue(any(error.startswith(local + ": local root/font theme") for error in errors))

    def test_retired_unification_patterns_fail(self):
        for markup in (
            '<template><p class="text-muted-foreground" /></template>',
            '<template><div class="border border-border" /></template>',
            '<template><UButton class="data-[active=true]:shadow-[inset_0_-2px_0_0_red]" /></template>',
            '<template><UIcon class="size-[18px]" /></template>',
            '<template><span class="text-[11px]" /></template>',
            '<template><div class="prose prose-sm" /></template>',
            '<template><div v-html="html" /></template>',
            '<template><label class="flex items-center gap-2 text-sm font-medium leading-none" /></template>',
        ):
            with self.subTest(markup=markup):
                self.assertTrue(self.errors({PAGE: markup}))

    def test_retired_pattern_lookalikes_and_owners_pass(self):
        self.assertEqual(self.errors({PAGE: '<template><p class="max-w-prose text-muted size-4.5 text-xs" /><!-- v-html="x" --></template>'}), [])
        rich_text = UI + "components/shared/form/RichText.vue"
        self.assertNotIn(
            rich_text + ': raw v-html; render stored HTML with SharedRichText (+1)',
            self.errors({rich_text: '<template><div v-html="rendered" /></template>', CATALOG: '`' + rich_text + '`'}),
        )

    def test_baseline_and_unrelated_copy_edit_pass(self):
        self.assertEqual(self.errors({PAGE: '<template><h1>المهام</h1><button /></template>'}), [])

    def test_new_and_increased_legacy_consumers_fail(self):
        for change in (
            {PAGE: '<template><Button /><Button /></template>'},
            {APP + 'pages/new.vue': '<template><button /><Button /></template>'},
            {PAGE: '<template><Button/><lazy-ui-button/><ui-button/></template>'},
        ):
            with self.subTest(change=change):
                self.assertTrue(self.errors(change))

    def test_prohibited_legacy_consumer_is_not_grandfathered(self):
        current = self.current | {PAGE: '<template><Button /></template>'}
        self.assertTrue(self.errors({}, current=current, head=self.base))

    def test_no_new_files_in_legacy_tree(self):
        self.assertTrue(self.errors({APP + 'components/ui/New.vue': '<template><div/></template>'}))

    def test_imports_aliases_reexports_and_static_dynamic_usage_fail(self):
        cases = [
            "import { Button as Action } from '@/components/ui/button'",
            "export { default } from '../components/ui/button/Button.vue'",
            "const c = import('../components/ui/button')",
            "const c = require('vue-sonner')",
            "import 'vue-sonner/style.css'",
            "const c = import('reka-ui/namespaced')",
            "import { Button as Action } from '#components'",
            "const c = resolveComponent('Toaster')",
            '<template><component :is="\'Button\'" /></template>',
            "import { DialogRoot } from 'reka-ui'",
        ]
        for source in cases:
            with self.subTest(source=source):
                self.assertTrue(self.errors({APP + 'pages/new.vue': source}))

    def test_comments_and_native_controls_are_not_legacy_tags(self):
        self.assertEqual(self.errors({PAGE: '<!-- <Button/> --><template><button/><input type="file" class="hidden" /></template>'}), [])

    def test_vue_attributes_are_not_imports_but_scripts_and_styles_are_checked(self):
        source = '<script setup>const rows = computed<Button[]>(() => [])</script><template><div id="date-from" class="w-full" /></template>'
        self.assertEqual(self.errors({PAGE: source}), [])
        for extra in ('<script setup>import X from "unreviewed-library"</script>', '<style>@import "unreviewed-library";</style>'):
            self.assertTrue(self.errors({PAGE: source + extra}))

    def test_new_dependency_and_unknown_import_need_review(self):
        for name in ('vuetify', 'unreviewed-library'):
            with self.subTest(name=name):
                self.assertTrue(self.errors({MANIFEST: json.dumps({'dependencies': {name: '1'}})}))
                self.assertTrue(self.errors({PAGE: f"import X from '{name}'"}))

    def test_product_contracts_keep_their_internal_dependency_boundary_after_rename(self):
        manifest = json.loads(self.current[MANIFEST])
        manifest.setdefault('dependencies', {})['@liwan/contracts'] = '0.1.0'
        errors = self.errors({MANIFEST: json.dumps(manifest), PAGE: "import type { PersonRef } from '@liwan/contracts'"})
        self.assertEqual(errors, [])
        self.assertTrue(self.errors({MANIFEST: json.dumps({'dependencies': {'@liwan/unknown': '1'}})}))

    def test_nuxt_ui_requires_manifest_and_registered_component(self):
        source = '<template><UButton>حفظ</UButton></template>'
        self.assertTrue(self.errors({COMPONENT: source}))
        manifest = json.loads(self.base[MANIFEST])
        manifest['dependencies'].pop(RETIRED_RENDERER)
        manifest['dependencies']['@nuxt/ui'] = '4.11.1'
        changes = {COMPONENT: source, MANIFEST: json.dumps(manifest)}
        self.assertTrue(self.errors(changes))
        changes[CATALOG] = f'| `{COMPONENT}` | Shared action, form recipe, UButton |'
        self.assertEqual(self.errors(changes), [])

    def test_vendor_admin_app_is_scanned_like_the_other_sources(self):
        page = VENDOR + "pages/plans.vue"
        self.assertIn(VENDOR, policy.APP_SOURCES)
        self.assertIn("apps/vendor-admin/package.json", policy.MANIFESTS)
        self.assertTrue(self.errors({page: '<style>.x { color: #123456; }</style>'}))
        self.assertTrue(self.errors({page: '<div class="bg-red-500"/>'}))
        self.assertEqual(self.errors({page: '<div class="bg-primary text-start ps-2"/>'}), [])

    def test_vendor_admin_component_needs_a_catalog_entry(self):
        component = VENDOR + "components/StepUpPanel.vue"
        self.assertIn(VENDOR + "components/", policy.COMPONENT_ROOTS)
        self.assertTrue(self.errors({component: "<template><p /></template>"}))
        self.assertEqual(self.errors({component: "<template><p /></template>",
                                      CATALOG: f"`{component}` | Inline panel, UButton |"}), [])

    def test_vendor_admin_dependencies_are_reviewed_like_the_others(self):
        vendor = "apps/vendor-admin/package.json"
        reviewed = {"dependencies": {"@simplewebauthn/browser": "14.0.0", "qrcode-generator": "2.0.4"}, "devDependencies": {"jiti": "2.7.0"}}
        self.assertEqual(self.errors({vendor: json.dumps(reviewed)}), [])
        unknown = {"dependencies": {"left-pad": "1.0.0"}}
        self.assertIn("dependency needs review: left-pad", self.errors({vendor: json.dumps(unknown)}))

    def test_only_the_recorded_reviewed_version_change_passes(self):
        self.base[MANIFEST] = json.dumps({"dependencies": {"vue": "3", "nuxt": "^4.5.2", "reka-ui": "^2.9.0"}})
        manifest = lambda nuxt, reka: {MANIFEST: json.dumps({"dependencies": {"vue": "3", "@nuxt/ui": "4.11.1", "nuxt": nuxt, "reka-ui": reka}})}
        self.assertEqual(policy.REVIEWED_VERSIONS["nuxt"], "^4.7.1")
        self.assertEqual(policy.REVIEWED_VERSIONS["reka-ui"], "2.11.0")
        self.assertNotIn("dependency version needs review: nuxt", self.errors(manifest("^4.5.2", "^2.9.0")))
        self.assertNotIn("dependency version needs review: nuxt", self.errors(manifest("^4.7.1", "^2.9.0")))
        self.assertNotIn("dependency version needs review: reka-ui", self.errors(manifest("^4.5.2", "2.11.0")))
        self.assertIn("dependency version needs review: nuxt", self.errors(manifest("^4.6.5", "^2.9.0")))
        self.assertIn("dependency version needs review: reka-ui", self.errors(manifest("^4.5.2", "^2.12.0")))
        self.assertIn("dependency version needs review: reka-ui", self.errors(manifest("^4.5.2", "^2.11.0")))

    def test_only_the_recorded_playwright_pin_passes_review(self):
        self.base[MANIFEST] = json.dumps({"devDependencies": {"@playwright/test": "^1.64.0"}})
        manifest = lambda version: {MANIFEST: json.dumps({"devDependencies": {"@playwright/test": version}})}
        self.assertNotIn("dependency version needs review: @playwright/test", self.errors(manifest("1.65.1")))
        for version in ("^1.65.1", "^1.65.2", "1.66.0"):
            with self.subTest(version=version):
                self.assertIn("dependency version needs review: @playwright/test", self.errors(manifest(version)))

    def test_theme_literals_and_local_roots_fail_but_tokens_pass(self):
        for source in ('<style>.x { color: #123456; }</style>',
                       '<div class="bg-red-500"/>', '<div class="bg-[#abc]"/>',
                       '<style>:root { --color: red; }</style>',
                       '<style>@font-face { font-family: X; }</style>'):
            with self.subTest(source=source):
                self.assertTrue(self.errors({PAGE: source}))
        self.assertEqual(self.errors({PAGE: '<div class="bg-primary text-start ps-2"/>'}), [])

    def test_existing_literals_can_shrink_not_expand(self):
        self.base[PAGE] = '<style>.x { color: #abc; }</style>'
        self.assertEqual(self.errors({PAGE: '<template><div/></template>'}), [])
        self.assertTrue(self.errors({}, current=self.base))

    def test_catalog_does_not_excuse_bad_theme(self):
        self.assertTrue(self.errors({COMPONENT: '<div class="bg-red-500"/>',
                                     CATALOG: f'`{COMPONENT}`'}))

    def test_test_sources_excluded(self):
        self.assertEqual(self.errors({APP + 'utils/__tests__/ui.test.ts': "import 'vuetify'"}), [])

    def test_design_preview_is_a_retired_source_tree(self):
        self.assertTrue(self.errors({PREVIEW_PAGE: '<template><div class="bg-primary" /></template>'}))

    def test_retired_css_owner_and_import_are_rejected(self):
        self.assertTrue(self.errors({LEGACY_CSS: '<style>.legacy { color: var(--foreground); }</style>'}))
        self.assertTrue(self.errors({MAIN_CSS: '@import "./approved-shell.css";'}))
        self.assertTrue(self.errors({APP + "assets/css/approved-shell.css": "/* retired */"}))

    def test_current_theme_owners_can_define_theme_values(self):
        for path, source in (
            (MAIN_CSS, ':root { --brand: #123456; }'),
            (UI + 'assets/css/tokens.css', ':root { --brand: #123456; }'),
            (UI + 'assets/css/components.css', '.card { color: #123456; }'),
            (UI + 'assets/css/shell.css', '@font-face { font-family: LiwanOS; }'),
            (UI + 'app.config.ts', 'export default { ui: { colors: { primary: "#123456" } } }'),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.errors({path: source}), [])

    def test_retired_legacy_tree_is_rejected_even_when_it_matches_history(self):
        current = self.current | {
            LEGACY_CHART: '<template><div /></template>',
            PREVIEW_PAGE: '<template><div /></template>',
        }
        self.assertTrue(self.errors({}, current=current, head=self.base))

    def test_reka_is_limited_to_migrated_chart_adapters(self):
        chart = '<script setup lang="ts">import { Primitive } from "reka-ui"</script><template><Primitive /></template>'
        catalog = f'| `{MIGRATED_CHART}` | Chart adapter |'
        self.assertEqual(self.errors({MIGRATED_CHART: chart, CATALOG: catalog}), [])
        self.assertTrue(self.errors({COMPONENT: '<script setup>import { DialogRoot } from "reka-ui"</script>'}))

    def test_migrated_chart_import_is_allowed_but_stale_runtime_import_fails(self):
        catalog = '\n'.join((
            f'| `{MIGRATED_CHART}` | Chart adapter |',
            f'| `{APP}components/shared/data/DashboardChart.client.vue` | Dashboard chart owner |',
        ))
        self.assertEqual(self.errors({
            MIGRATED_CHART: '<template><div /></template>',
            APP + 'components/shared/data/DashboardChart.client.vue': '<script setup>import { ChartContainer, ChartLegendContent, ChartTooltipContent } from "@/components/charts"</script><template><ChartContainer><ChartLegendContent /><ChartTooltipContent /></ChartContainer></template>',
            CATALOG: catalog,
        }), [])
        self.assertTrue(self.errors({
            APP + 'components/shared/data/DashboardChart.client.vue': 'import { ChartContainer } from "@/components/ui/chart"',
        }))

    def test_dependency_version_changes_need_review(self):
        manifest = json.loads(self.current[MANIFEST])
        manifest['dependencies']['vue'] = '4'
        self.assertTrue(self.errors({MANIFEST: json.dumps(manifest)}))

    def test_reviewed_head_dependency_is_allowed_without_opening_dependency_gate(self):
        manifest = json.loads(self.current[MANIFEST])
        manifest['dependencies'][REVIEWED_DATE] = '3.0.0'
        source = '<script setup>import { CalendarDate } from "@internationalized/date"</script><template><div /></template>'
        catalog = f'| `{COMPONENT}` | Shared date field |'
        self.assertEqual(self.errors({COMPONENT: source, MANIFEST: json.dumps(manifest), CATALOG: catalog}), [])

    def test_error_reporting_sdks_are_reviewed_but_other_new_packages_are_not(self):
        manifest = json.loads(self.current[MANIFEST])
        manifest['dependencies']['@sentry/browser'] = '11.11.0'
        source = 'import * as Sentry from "@sentry/browser"\nexport default Sentry'
        self.assertEqual(self.errors({'apps/web/app/utils/errorReporting.ts': source, MANIFEST: json.dumps(manifest)}), [])
        manifest['dependencies']['left-pad'] = '1.0.0'
        self.assertTrue(self.errors({MANIFEST: json.dumps(manifest)}))

    def test_page_templates_are_reported_with_the_other_rules(self):
        tasks = APP + "pages/tasks.vue"
        self.assertIn(tasks + ": page template needs '<SharedListPage'", self.errors({tasks: "<template><div /></template>"}))

    def test_access_log_string_values_are_not_import_specifiers(self):
        source = "const returnTo = adminListQuery(route.query, ['from', 'to', 'actor_id'])"
        self.assertEqual(self.errors({ACCESS_EVENT: source}), [])

    def test_runtime_mock_and_fixture_imports_are_rejected_but_test_sources_are_excluded(self):
        for specifier in ('@/mocks/projects', '@/fixtures/projects', '../../e2e/fixtures/projects', '@/utils/__mocks__/api'):
            with self.subTest(specifier=specifier):
                self.assertTrue(self.errors({PAGE: f'import data from "{specifier}"'}))
        test_source = APP + 'pages/__tests__/fixtures.test.ts'
        self.assertEqual(self.errors({test_source: 'import data from "@/fixtures/projects"'}), [])

    def test_retired_lucide_renderer_cannot_return_as_dependency_or_runtime_import(self):
        manifest = json.loads(self.current[MANIFEST])
        manifest['dependencies'][RETIRED_RENDERER] = '1.41.0'
        self.assertTrue(self.errors({MANIFEST: json.dumps(manifest)}))
        self.assertTrue(self.errors({PAGE: f'import {{ Search }} from "{RETIRED_RENDERER}"'}))

    STORYBOOK_TOOLING = ("storybook", "@storybook/vue3-vite", "@storybook/addon-docs", "msw", "msw-storybook-addon", "@vitejs/plugin-vue", "vite")

    def with_dev_dependencies(self, names):
        manifest = json.loads(self.current[MANIFEST])
        manifest["devDependencies"] = {name: "1.0.0" for name in names}
        return {MANIFEST: json.dumps(manifest)}

    def test_reviewed_storybook_tooling_passes(self):
        self.assertEqual(self.errors(self.with_dev_dependencies(self.STORYBOOK_TOOLING)), [])

    def test_app_source_importing_storybook_tooling_is_still_reported(self):
        changes = self.with_dev_dependencies(self.STORYBOOK_TOOLING) | {PAGE: "import { http } from 'msw'"}
        self.assertIn(PAGE + ": unreviewed import: msw (+1)", self.errors(changes))

    def test_unreviewed_storybook_addon_still_needs_review(self):
        self.assertEqual(
            self.errors(self.with_dev_dependencies(["@storybook/addon-vitest"])),
            ["dependency needs review: @storybook/addon-vitest"],
        )

    def test_cli_exit_codes_and_missing_history(self):
        for expected, current in ((0, self.current), (1, self.current | {PAGE: '<Button/><Button/>'})):
            with self.subTest(expected=expected), patch('ui_policy.snapshot', return_value=self.base), \
                    patch('ui_policy.current_snapshot', return_value=current), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(), expected)
                self.assertIn('PASS' if expected == 0 else 'FAIL', output.getvalue())
        with patch('ui_policy.snapshot', side_effect=ValueError('missing history')), \
                redirect_stderr(io.StringIO()) as output:
            self.assertEqual(main(), 2)
            self.assertIn('missing history', output.getvalue())

    def test_story_with_real_context_passes(self):
        self.assertEqual(story_errors(self.story_snapshot()), [])

    def test_vue_file_in_stories_fails(self):
        errors = story_errors(self.story_snapshot(**{"apps/web/stories/shared/Copy.vue": "<template><p /></template>"}))
        self.assertEqual(errors, ["apps/web/stories/shared/Copy.vue: Storybook renders real components; no .vue files in stories"])

    def test_story_importing_component_outside_components_fails(self):
        errors = story_errors(self.story_snapshot(**{STORY: self.story(target="../../app/pages/example.vue")}))
        self.assertIn(STORY + ": stories import components only from apps/web/app/components, packages/ui/app/components or packages/commercial-ui/app/components", errors)

    def test_app_importing_story_fails(self):
        errors = story_errors(self.story_snapshot(**{PAGE: "<script setup>\nimport x from '../../stories/support/context'\n</script>"}))
        self.assertEqual(errors, [PAGE + ": app code must not import Storybook files"])

    def test_story_without_context_fails(self):
        errors = story_errors(self.story_snapshot(**{STORY: self.story(context="{}")}))
        self.assertEqual(errors, [STORY + ": story needs storyContext(<file:line> or unused)"])

    def test_context_that_does_not_use_component_fails(self):
        errors = story_errors(self.story_snapshot(**{USAGE_PAGE: "<template><p /></template>"}))
        self.assertEqual(errors, [f"{STORY}: storyContext apps/web/app/pages/example.vue:2 does not point at a real usage of {COMPONENT}"])

    def test_unused_context_passes(self):
        self.assertEqual(story_errors(self.story_snapshot(**{STORY: self.story(context="storyContext('unused')")})), [])

    def test_shifted_context_line_warns_without_failing(self):
        snapshot = self.story_snapshot(**{USAGE_PAGE: "<template>\n  <p />\n  <SharedExample />\n</template>"})
        self.assertEqual(story_errors(snapshot), [])
        self.assertEqual(story_warnings(snapshot), [f"{STORY}: update storyContext apps/web/app/pages/example.vue:2; that line no longer uses the component"])

    def test_coverage_requires_a_story_when_enabled(self):
        snapshot = self.story_snapshot()
        del snapshot[STORY]
        with patch("ui_policy.STORYBOOK_COMPONENTS", (COMPONENT,)):
            self.assertEqual(story_errors(snapshot), [COMPONENT + ": component needs a story"])
            self.assertEqual(story_errors(self.story_snapshot()), [])

    def test_coverage_list_entry_must_exist(self):
        missing = APP + "components/shared/Missing.vue"
        with patch("ui_policy.STORYBOOK_COMPONENTS", (missing,)):
            self.assertEqual(story_errors(self.story_snapshot()), [missing + ": listed Storybook component does not exist"])

    def test_check_reports_story_errors(self):
        changes = {"apps/web/stories/shared/Copy.vue": "<template><p /></template>"}
        self.assertIn("apps/web/stories/shared/Copy.vue: Storybook renders real components; no .vue files in stories", self.errors(changes))

    def test_check_wires_all_six_global_ux_guards(self):
        self.assertTrue(any("primary outline button" in e for e in self.errors({PAGE: '<UButton color="primary" variant="outline" />'})))
        self.assertTrue(any("raw Tailwind radius" in e for e in self.errors({PAGE: '<div class="rounded-md" />'})))
        self.assertTrue(any("scale-x mirroring" in e for e in self.errors({PAGE: '<UIcon name="i-lucide-chevron-left" class="rtl:-scale-x-100" />'})))
        self.assertTrue(any("directional arrow/chevron" in e for e in self.errors({PAGE: '<UIcon name="i-lucide-chevron-left" class="size-4" />'})))
        self.assertTrue(any('dir="ltr"' in e for e in self.errors({PAGE: '<UInput type="email" />'})))
        self.assertTrue(any("routePrefixes" in e for e in self.errors({APP + "modules/demo/manifest.ts": "export default { id: 'demo' }"})))
        self.assertTrue(any("retired Arabic term" in e for e in self.errors({
            "apps/web/i18n/locales/ar/demo.json": '{"a": "خطتك"}',
            "apps/web/i18n/locales/en/demo.json": '{"a": "Your plan"}',
        })))

    def test_commented_out_context_does_not_count(self):
        story_source = (
            "import Example from '../../app/components/shared/Example.vue'\n"
            "import { storyContext } from '../support/context'\n"
            "export default { component: Example }\n"
            "export const InPage = { parameters: {} }\n"
            "// storyContext('apps/web/app/pages/example.vue:2')\n"
        )
        errors = story_errors(self.story_snapshot(**{STORY: story_source}))
        self.assertEqual(errors, [STORY + ": story needs storyContext(<file:line> or unused)"])


    # --- story context refresh -------------------------------------------------

    def test_a_moved_usage_is_repointed_to_its_new_line(self):
        snapshot = self.story_snapshot(**{
            USAGE_PAGE: "<template>\n  <div />\n  <div />\n  <SharedExample />\n</template>"})
        refreshed = policy.refreshed_story_context(snapshot)
        self.assertIn(USAGE_PAGE + ":4", refreshed[STORY])
        self.assertEqual(story_warnings({**snapshot, **refreshed}), [])

    def test_a_reference_already_on_its_usage_is_left_alone(self):
        self.assertEqual(policy.refreshed_story_context(self.story_snapshot()), {})

    def test_a_declaration_is_the_last_resort_not_the_target(self):
        # An import names the component too; pointing there would open the
        # wrong place and still satisfy the check.
        page = ("import SharedExample from '@/components/shared/Example.vue'\n"
                "<template>\n  <SharedExample />\n</template>")
        refreshed = policy.refreshed_story_context(self.story_snapshot(**{USAGE_PAGE: page}))
        self.assertIn(USAGE_PAGE + ":3", refreshed[STORY])

    def test_a_deleted_usage_is_a_finding_not_a_line_to_move(self):
        gone = self.story_snapshot(**{USAGE_PAGE: "<template>\n  <div />\n</template>"})
        self.assertEqual(policy.refreshed_story_context(gone), {})
        self.assertTrue(story_errors(gone))


class StaticGateTest(unittest.TestCase):
    """Each gate must fire on a real violation and stay silent on clean source.

    A gate that only ever returns [] passes every run and guards nothing, so
    every rule here is asserted in both directions.
    """

    COMPONENTS = APP + "components/"
    PAGES = APP + "pages/"
    LOCALES = "apps/web/i18n/locales/"
    HR_COMPONENT = COMPONENTS + "hr/DirectoryTable.vue"

    def whole(self, **files):
        """A snapshot the completeness rules accept, with the required content."""
        snapshot = {
            APP + "app.vue": "<template><NuxtPage /></template>",
            UI + "app.config.ts": "export default defineAppConfig({\n  ui: {\n"
                                   "    colors: { primary: 'brand', neutral: 'stone' },\n  },\n})",
            UI + "assets/css/tokens.css": ":root { --color-brand-500: #06c; --ui-radius: 0.428571rem;\n"
                                           "  --liwan-sand: #eadfc8;\n"
                                           "  --status-success: green; --status-warning: amber; --status-info: blue;\n"
                                           "  --status-danger: red; --status-danger-foreground: white;\n"
                                           "  --unread-count-foreground: white;\n"
                                           "  font-family: 'IBM Plex Sans Arabic'; }\n"
                                           "\n.dark { color: #fff; }",
            UI + "assets/css/components.css": ".liwan-status-text-warning { color: var(--status-warning); }\n"
                                               ".liwan-unread-count { color: var(--unread-count-foreground); }",
            UI + "assets/css/layout.css": ".liwan-auto-grid { display: grid; "
                                          "grid-template-columns: repeat(auto-fill, minmax(15rem, 1fr)); }",
        }
        snapshot.update(files)
        return snapshot

    def test_cream_mode_is_retired(self):
        snapshot = self.whole(**{UI + "assets/css/tokens.css": self.whole()[UI + "assets/css/tokens.css"] + "\n:root.cream { color: #000; }"})
        self.assertIn(UI + "assets/css/tokens.css: retired token :root.cream", policy.theme_errors(snapshot))

    # --- auto-import namespace -------------------------------------------------

    def test_auto_import_name_with_two_owners_is_reported(self):
        clash = policy.auto_import_errors({
            APP + "composables/useThing.ts": "export function useThing() {}",
            APP + "utils/thing.ts": "export const useThing = 1",
        })
        self.assertEqual(len(clash), 1)
        self.assertIn("useThing", clash[0])
        self.assertEqual(policy.auto_import_errors({
            APP + "composables/useThing.ts": "export function useThing() {}",
            APP + "utils/thing.ts": "export const other = 1",
        }), [])

    def test_auto_import_names_are_unique_per_nuxt_app_not_across_apps(self):
        same_name = "export function useThing() {}"
        self.assertEqual(policy.auto_import_errors({
            APP + "composables/useThing.ts": same_name, VENDOR + "composables/useThing.ts": same_name}), [])
        self.assertEqual(len(policy.auto_import_errors({
            VENDOR + "composables/useThing.ts": same_name, UI + "composables/useThing.ts": same_name})), 1)
        self.assertEqual(len(policy.auto_import_errors({
            VENDOR + "composables/useThing.ts": same_name, VENDOR + "utils/thing.ts": same_name})), 1)
        self.assertEqual(policy.auto_import_errors({
            APP + "components/Same.vue": "", VENDOR + "components/Same.vue": ""}), [])
        self.assertEqual(len(policy.auto_import_errors({
            VENDOR + "components/Same.vue": "", UI + "components/Same.vue": ""})), 1)

    def test_renamed_export_publishes_the_new_name_only(self):
        # `export { a as b }` publishes b, so b is what may collide.
        self.assertEqual(
            policy.exported_names("const a = 1\nexport { a as useThing }\n"), ["useThing"])

    def test_component_name_claimed_twice_is_reported(self):
        collision = policy.auto_import_errors({
            self.COMPONENTS + "task/Card.vue": "", self.COMPONENTS + "task/card.ts": ""})
        self.assertEqual(len(collision), 1)
        self.assertIn("task-card", collision[0])

    def test_prefixed_component_folders_use_their_nuxt_names(self):
        # nuxt.config.ts registers pmo/tasks with prefix Task: pmo/tasks/Card.vue is TaskCard.
        collision = policy.auto_import_errors({
            self.COMPONENTS + "pmo/tasks/Card.vue": "", self.COMPONENTS + "task/card.ts": ""})
        self.assertEqual(len(collision), 1)
        self.assertIn("task-card", collision[0])
        self.assertIn("TaskCard", policy.component_names(self.COMPONENTS + "pmo/tasks/Card.vue"))

    # --- business overlays -----------------------------------------------------

    def test_overlay_tag_and_native_popup_are_reported(self):
        self.assertTrue(policy.overlay_errors({self.PAGES + "x.vue": "<template><Dialog /></template>"}))
        self.assertTrue(policy.overlay_errors({self.COMPONENTS + "x.vue": 'if (confirm("sure")) {}'}))

    def test_nuxt_overlays_are_reported_outside_their_approved_owners(self):
        for tag in ("UModal", "USlideover", "UDialog", "LazyUModal", "LazyUSlideover", "LazyUDialog",
                    "u-modal", "u-slideover", "u-dialog", "lazy-u-modal", "lazy-u-slideover", "lazy-u-dialog"):
            with self.subTest(tag=tag):
                self.assertTrue(policy.overlay_errors({self.PAGES + "x.vue": f"<template><{tag} /></template>"}))

    def test_approved_overlay_owners_keep_their_overlays(self):
        owners = {
            self.COMPONENTS + "shell/GlobalSearch.vue": "<UModal />",
            self.COMPONENTS + "shell/AppDrawer.vue": "<USlideover />",
            policy.UI_COMPONENTS + "shared/layout/ActionModal.vue": "<UModal />",
            policy.UI_COMPONENTS + "shared/form/UnsavedChanges.vue": "<UModal />",
            policy.VENDOR_ADMIN_COMPONENTS + "AdminMobileNav.vue": "<USlideover />",
        }
        self.assertEqual(policy.OVERLAY_OWNERS, set(owners))
        self.assertEqual(policy.overlay_errors(owners), [])
        self.assertTrue(policy.overlay_errors({
            self.COMPONENTS + "crm/opportunity/CrmOpportunityMoveSheet.vue": "<USlideover />",
        }))
        self.assertTrue(policy.overlay_errors({
            self.COMPONENTS + "setup/SetupWizardModal.vue": "<UModal />",
        }))

    def test_command_palette_and_define_shortcuts_have_one_owner(self):
        palette = "<template><UCommandPalette :groups='g' /></template>"
        self.assertEqual(policy.keyboard_layer_errors({self.COMPONENTS + "shell/GlobalSearch.vue": palette}), [])
        self.assertTrue(policy.keyboard_layer_errors({self.PAGES + "x.vue": palette}))
        self.assertTrue(policy.keyboard_layer_errors({self.COMPONENTS + "shell/AppDrawer.vue": palette}))
        for tag in ("UDashboardSearch", "u-dashboard-search", "UContentSearch", "u-content-search",
                    "LazyUCommandPalette", "lazy-u-command-palette", "LazyUDashboardSearch", "lazy-u-content-search"):
            other = f"<template><{tag} :groups='g' /></template>"
            self.assertTrue(policy.keyboard_layer_errors({self.PAGES + "x.vue": other}), tag)
            self.assertEqual(policy.keyboard_layer_errors({self.COMPONENTS + "shell/GlobalSearch.vue": other}), [], tag)
        self.assertTrue(policy.keyboard_layer_errors({self.COMPONENTS + "x.vue": "defineShortcuts({ g: () => {} })"}))
        self.assertEqual(policy.keyboard_layer_errors({self.COMPONENTS + "x.vue": "/* defineShortcuts(x) */"}), [])

    def test_overlay_named_in_a_comment_is_not_a_finding(self):
        self.assertEqual(policy.overlay_errors({
            self.PAGES + "x.vue": "<!-- the <Dialog> this replaced --><template><div /></template>"}), [])

    def test_a_confirm_handler_is_not_a_native_popup(self):
        self.assertEqual(policy.overlay_errors({
            self.COMPONENTS + "x.vue": '<SharedInlineConfirm @confirm="confirmDelete(id)" />'}), [])

    # --- theme and recipes -----------------------------------------------------

    def test_custom_recipe_class_is_reported_and_z_tokens_are_not(self):
        self.assertTrue(policy.recipe_errors({self.COMPONENTS + "x.vue": '<div class="liwan-ui-panel" />'}))
        self.assertEqual(policy.recipe_errors({self.COMPONENTS + "x.vue": '<div class="liwan-ui-z-40" />'}), [])

    def test_theme_colors_and_undocumented_recipe_key_are_reported(self):
        config = UI + "app.config.ts"
        moved = self.whole(**{config: "  ui: {\n    colors: { primary: 'sky', neutral: 'slate' },\n  }"})
        self.assertTrue(any("theme colors" in error for error in policy.theme_errors(moved)))
        added = self.whole(**{config: self.whole()[config].replace("  },", "    carousel: {},\n  },")})
        self.assertTrue(any("carousel" in error for error in policy.theme_errors(added)))
        stepper = self.whole(**{config: self.whole()[config].replace("  },", "    stepper: {},\n  },")})
        self.assertEqual([error for error in policy.theme_errors(stepper) if "stepper" in error], [])

    def test_theme_probes_tolerate_reformatting(self):
        spaced = self.whole(**{UI + "app.config.ts":
                               "  ui: {\n    colors: {   primary: 'brand',\n      neutral: 'stone' },\n  }"})
        self.assertEqual([e for e in policy.theme_errors(spaced) if "theme colors" in e], [])

    def test_retired_theme_token_is_reported(self):
        snapshot = self.whole()
        snapshot[UI + "assets/css/tokens.css"] += "\n--elevation-1: 0 1px 2px #0001;"
        self.assertTrue(any("--elevation-1" in error for error in policy.theme_errors(snapshot)))

    def test_retired_identity_tokens_are_reported(self):
        for token in ("--liwan-midnight", "--liwan-lime"):
            snapshot = self.whole()
            snapshot[UI + "assets/css/tokens.css"] += f"\n{token}: #000;"
            self.assertTrue(any(token in error for error in policy.theme_errors(snapshot)))

    # --- page shell ------------------------------------------------------------

    def test_page_without_an_approved_shell_is_reported(self):
        bare = self.whole(**{self.PAGES + "probe.vue": "<template><div /></template>"})
        self.assertTrue(any("approved shells" in error for error in policy.page_shell_errors(bare)))
        shelled = self.whole(**{self.PAGES + "probe.vue": '<SharedPageContainer width="list" />'})
        self.assertEqual([e for e in policy.page_shell_errors(shelled) if "approved shells" in e], [])

    def test_template_pages_count_as_approved_shells(self):
        for tag in ('SharedListPage', 'SharedRecordPage', 'SharedRecordWorkspace', 'SharedDashboardPage', 'SharedTimelineFrame',
                    'SharedConversationLayout', 'SharedStandalonePage'):
            page = self.whole(**{self.PAGES + "probe.vue": f'<{tag} title="x" />'})
            self.assertEqual([e for e in policy.page_shell_errors(page) if "approved shells" in e], [], tag)

    def test_shared_hr_leave_templates_count_as_approved_shells(self):
        for tag in ('HrLeaveList', 'HrLeaveRecord'):
            page = self.whole(**{self.PAGES + 'probe.vue': f'<{tag} personal />'})
            self.assertEqual([e for e in policy.page_shell_errors(page) if 'approved shells' in e], [], tag)

    def test_route_parent_exemption_holds(self):
        parent = self.whole(**{self.PAGES + "projects.vue": "<template><NuxtPage /></template>"})
        self.assertEqual([e for e in policy.page_shell_errors(parent) if "approved shells" in e], [])

    def test_ad_hoc_page_width_is_reported(self):
        wide = {self.PAGES + "probe.vue": '<div class="mx-auto max-w-5xl">'}
        self.assertTrue(any("max-width" in error for error in policy.page_shell_errors(wide)))

    def test_auto_grid_probe_tolerates_minified_css(self):
        minified = self.whole()
        minified[UI + "assets/css/layout.css"] = ".liwan-auto-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(15rem,1fr))}"
        self.assertEqual([e for e in policy.page_shell_errors(minified) if "layout.css" in e], [])

    def test_a_page_width_band_is_reported(self):
        banded = self.whole()
        banded[UI + "assets/css/layout.css"] += "\n.liwan-page-width-detail { max-width: 68rem; }"
        self.assertTrue(any("retired page width band" in e for e in policy.page_shell_errors(banded)))

    def test_completeness_rules_say_nothing_about_a_partial_snapshot(self):
        # The caller passed one file; reporting every missing token would be noise.
        partial = {self.PAGES + "probe.vue": "<template><div /></template>"}
        self.assertFalse(policy.whole_tree(partial))
        self.assertEqual(policy.page_shell_errors(partial), [])
        self.assertEqual(policy.theme_errors(partial), [])

    # --- credentials -----------------------------------------------------------

    def test_rendered_credential_and_credential_in_url_are_reported(self):
        self.assertTrue(policy.secret_render_errors({self.COMPONENTS + "x.vue": "{{ user.password }}"}))
        self.assertTrue(policy.secret_render_errors({
            self.COMPONENTS + "x.ts": "useApi()('/api/v1/admin/users?password=' + value)"}))

    def test_an_unrelated_identifier_is_not_a_credential(self):
        self.assertEqual(policy.secret_render_errors({self.COMPONENTS + "x.vue": "{{ user.name }}"}), [])

    # --- shell, styles, button ranks ------------------------------------------

    def test_breadcrumb_is_owned_by_the_shell(self):
        owner = UI + 'components/shell/ShellBreadcrumb.vue'
        page = APP + 'pages/tasks.vue'
        trail = '<template><UBreadcrumb :items="items" /></template>'
        self.assertEqual(policy.breadcrumb_errors({owner: trail}), [])
        self.assertEqual(policy.breadcrumb_errors({page: trail}),
                         [page + ': the breadcrumb belongs to shell/ShellBreadcrumb.vue (DESIGN.md)'])
        self.assertEqual(policy.breadcrumb_errors({page: '<!-- <UBreadcrumb /> -->'}), [])

    def test_breadcrumb_check_covers_the_shell_component_and_kebab_tags(self):
        header = APP + 'components/shell/AppTopBar.vue'
        page = APP + 'pages/tasks.vue'
        self.assertEqual(policy.breadcrumb_errors({header: '<template><ShellBreadcrumb :items="items" /></template>'}), [])
        for tag in ('<ShellBreadcrumb />', '<shell-breadcrumb />', '<u-breadcrumb />', '<ubreadcrumb />'):
            self.assertEqual(policy.breadcrumb_errors({page: '<template>' + tag + '</template>'}),
                             [page + ': the breadcrumb belongs to shell/ShellBreadcrumb.vue (DESIGN.md)'], tag)

    def test_the_header_may_mount_only_shell_breadcrumb(self):
        for header in (APP + 'components/shell/AppTopBar.vue', VENDOR + 'components/AdminHeader.vue'):
            self.assert_header_rejects_raw_breadcrumb(header)

    def assert_header_rejects_raw_breadcrumb(self, header):
        self.assertEqual(policy.breadcrumb_errors({header: '<template><ShellBreadcrumb :items="items" /></template>'}), [])
        for tag in ('<UBreadcrumb :items="items" />', '<u-breadcrumb />', '<ubreadcrumb />'):
            self.assertEqual(policy.breadcrumb_errors({header: '<template>' + tag + '</template>'}),
                             [header + ': the breadcrumb belongs to shell/ShellBreadcrumb.vue (DESIGN.md)'], tag)

    def test_component_styles_have_no_remaining_private_owner(self):
        self.assertTrue(policy.scoped_style_errors({self.COMPONENTS + "task/New.vue": "<style scoped>.a{}</style>"}))
        owner = self.COMPONENTS + "shared/form/RichText.vue"
        self.assertEqual(policy.STYLE_OWNERS, frozenset())
        self.assertTrue(policy.scoped_style_errors({owner: "<style scoped>.a{}</style>"}))
        self.assertTrue(policy.scoped_style_errors({policy.UI_COMPONENTS + "shared/form/RichText.vue": "<style scoped>.a{}</style>"}))

    def test_layer_components_are_scanned_by_the_app_wide_rules(self):
        layer = policy.UI_COMPONENTS + "shared/data/X.vue"
        self.assertTrue(policy.button_rank_errors({layer: '<UButton color="secondary">Go</UButton>'}))
        self.assertTrue(policy.recipe_errors({layer: "<template><div class=\"liwan-ui-card\" /></template>"}))
        self.assertTrue(policy.template_errors({policy.UI_COMPONENTS + "shared/data/OtherBadge.vue": "<template />"}))
        self.assertEqual(policy.resolve_specifier(APP + "pages/x.vue", "@liwan/ui/app/utils/sectionTabs"), UI + "utils/sectionTabs")

    def test_commercial_layer_is_scanned_and_resolved_like_the_ui_layer(self):
        commercial = "packages/commercial-ui/app/"
        layer = commercial + "components/shared/data/InvoiceLines.vue"
        self.assertIn(commercial, policy.APP_SOURCES)
        self.assertEqual(policy.component_file("shared/data/InvoiceLines.vue"), layer)
        self.assertEqual(policy.component_file("shared/commerce/PriceBreakdown.vue"), commercial + "components/shared/commerce/PriceBreakdown.vue")
        self.assertEqual(policy.component_file("shared/data/DataTable.vue"), UI + "components/shared/data/DataTable.vue")
        self.assertEqual(policy.resolve_specifier(APP + "pages/x.vue", "@liwan/commercial-ui/app/utils/commercial"), commercial + "utils/commercial")
        self.assertEqual(policy.baseline_path(layer), APP + "components/shared/data/InvoiceLines.vue")
        self.assertTrue(policy.button_rank_errors({layer: '<UButton color="secondary">Go</UButton>'}))
        self.assertIn("packages/commercial-ui/package.json", policy.MANIFESTS)

    def test_filled_secondary_button_is_reported_and_quiet_variants_are_not(self):
        self.assertTrue(policy.button_rank_errors({
            self.COMPONENTS + "x.vue": '<UButton color="secondary">Go</UButton>'}))
        for variant in ("outline", "ghost", "soft", "subtle", "link"):
            self.assertEqual(policy.button_rank_errors({
                self.COMPONENTS + "x.vue": f'<UButton color="secondary" variant="{variant}">Go</UButton>'}), [])

    def test_primary_outline_button_is_reported_in_any_order_and_neutral_or_solid_passes(self):
        for markup in (
            '<UButton color="primary" variant="outline">Go</UButton>',
            '<UButton variant="outline" color="primary">Go</UButton>',
            "<UButton color='primary' variant='outline' />",
            '<u-button color="primary" variant="outline" />',
            '<UButton :disabled="count > 0" @click="xs.map(x => x)" color="primary" variant="outline" />',
            # Omitting color defaults to primary in Nuxt UI, so bare variant="outline" renders primary/outline.
            '<UButton variant="outline">Go</UButton>',
            '<u-button variant="outline" />',
        ):
            with self.subTest(rejected=markup):
                self.assertTrue(policy.button_rank_errors({self.COMPONENTS + "x.vue": markup}))
        self.assertTrue(policy.button_rank_errors({VENDOR + "components/X.vue": '<UButton color="primary" variant="outline" />'}))
        self.assertTrue(policy.button_rank_errors({UI + "components/X.vue": '<UButton color="primary" variant="outline" />'}))
        for markup in (
            '<UButton color="primary">Save</UButton>',
            '<UButton color="primary" variant="soft">Action</UButton>',
            '<UButton color="neutral" variant="outline">Cancel</UButton>',
            '<UButton color="error" variant="outline">Delete</UButton>',
            '<UButton :color="tone" variant="outline">Dynamic</UButton>',
            '<UButton v-bind="buttonProps" variant="outline">Bound</UButton>',
            '<u-button-group color="primary" variant="outline" />',
            '<!-- <UButton color="primary" variant="outline" /> -->',
        ):
            with self.subTest(allowed=markup):
                self.assertEqual(policy.button_rank_errors({self.COMPONENTS + "x.vue": markup}), [])
        self.assertEqual(policy.button_rank_errors({self.COMPONENTS + "__tests__/x.vue": '<UButton color="primary" variant="outline" />'}), [])

    # --- global radius tokens --------------------------------------------------

    def test_raw_tailwind_radius_is_reported_globally_and_design_tokens_pass(self):
        for markup in (
            '<div class="rounded-sm" />',
            '<div class="rounded-md" />',
            '<div class="rounded-lg" />',
            '<div class="rounded-xl" />',
            '<div class="rounded-2xl" />',
            '<div class="rounded-3xl" />',
            '<div class="rounded-[10px]" />',
            '<div class="sm:rounded-lg" />',
        ):
            with self.subTest(rejected=markup):
                self.assertTrue(policy.radius_errors({self.COMPONENTS + "x.vue": markup}))
        for path in (VENDOR + "components/X.vue", UI + "components/X.vue", "packages/commercial-ui/app/components/X.vue"):
            with self.subTest(root=path):
                self.assertTrue(policy.radius_errors({path: '<div class="rounded-md" />'}))
        for markup in (
            '<div class="rounded-inner rounded-control rounded-card rounded-surface rounded-tile" />',
            '<div class="rounded-full rounded-none rounded-t-card rounded-t-control" />',
            '<div class="rounded-es-[5px] rounded-ee-[5px]" />',
            '<!-- <div class="rounded-lg" /> -->',
        ):
            with self.subTest(allowed=markup):
                self.assertEqual(policy.radius_errors({self.COMPONENTS + "x.vue": markup}), [])
        self.assertEqual(policy.radius_errors({self.COMPONENTS + "__tests__/x.vue": '<div class="rounded-md" />'}), [])
        self.assertEqual(policy.radius_errors({UI + "app.config.ts": "base: 'rounded-[2px]'"}), [])

    # --- directional icons and scale-x ----------------------------------------

    def test_scale_x_mirroring_and_unrotated_directional_icons_are_reported(self):
        for markup in (
            '<UIcon name="i-lucide-chevron-left" class="rtl:-scale-x-100" />',
            '<UIcon name="i-lucide-chevron-right" class="ltr:-scale-x-100" />',
            '<div class="scale-x-100" />',
            '<div class="-scale-x-100" />',
            '<div class="rtl:scale-x-[-1]" />',
        ):
            with self.subTest(scale_x=markup):
                self.assertTrue(any("scale-x" in e for e in policy.directional_icon_errors({self.COMPONENTS + "x.vue": markup})))
        for markup in (
            '<UIcon name="i-lucide-chevron-left" class="size-4" />',
            '<UIcon name="i-lucide-chevron-right" class="size-4" />',
            '<UIcon name="i-lucide-arrow-left" class="size-4" />',
            '<UIcon name="i-lucide-arrow-right" class="size-4" />',
            '<UIcon :name="open ? \'i-lucide-chevron-down\' : \'i-lucide-chevron-left\'" class="size-4" />',
            '<UIcon name="i-lucide-arrow-left" class="size-4 rotate-180" />',
            '<u-icon name="i-lucide-arrow-right" class="size-4" />',
        ):
            with self.subTest(unrotated=markup):
                self.assertTrue(any("directional" in e for e in policy.directional_icon_errors({self.COMPONENTS + "x.vue": markup})))
        for markup in (
            '<UIcon name="i-lucide-chevron-left" class="size-4 rtl:rotate-180" />',
            '<UIcon name="i-lucide-chevron-right" class="size-4 ltr:rotate-180" />',
            '<UIcon name="i-lucide-arrow-left" class="size-4 ltr:rotate-180" />',
            # Bidirectional swap icons are 180-degree symmetric and must not require a no-op rotate-180.
            '<UIcon name="i-lucide-arrow-right-left" class="size-4" />',
            '<UIcon name="i-lucide-arrow-left-right" class="size-4" />',
            '<UIcon :name="open ? \'i-lucide-chevron-down\' : \'i-lucide-chevron-left\'" :class="[\'size-4\', !open && \'ltr:rotate-180\']" />',
            '<UIcon name="i-lucide-chevron-down" class="size-4" />',
            '<UIcon name="i-lucide-arrow-up" class="size-4" />',
            '<u-icon-button name="i-lucide-arrow-left" class="size-4" />',
            '<!-- <UIcon name="i-lucide-arrow-left" class="rtl:-scale-x-100" /> -->',
        ):
            with self.subTest(allowed=markup):
                self.assertEqual(policy.directional_icon_errors({self.COMPONENTS + "x.vue": markup}), [])
        self.assertEqual(policy.directional_icon_errors({self.COMPONENTS + "__tests__/x.vue": '<UIcon name="i-lucide-arrow-left" class="rtl:-scale-x-100" />'}), [])

    # --- LTR inputs ------------------------------------------------------------

    def test_structured_ltr_uinput_requires_dir_ltr(self):
        for input_type in ("email", "url", "tel", "number"):
            with self.subTest(missing_dir=input_type):
                self.assertTrue(policy.ltr_input_errors({self.COMPONENTS + "x.vue": f'<UInput type="{input_type}" v-model="v" />'}))
                self.assertTrue(policy.ltr_input_errors({self.COMPONENTS + "x.vue": f"<UInput type='{input_type}' v-model='v' />"}))
        for markup in (
            '<UInput type="email" dir="rtl" />',
            '<UInput type="url" dir="auto" />',
            '<UInput :disabled="n > 0" type="number" />',
            '<u-input type="tel" />',
        ):
            with self.subTest(rejected=markup):
                self.assertTrue(policy.ltr_input_errors({self.COMPONENTS + "x.vue": markup}))
        self.assertTrue(policy.ltr_input_errors({VENDOR + "components/X.vue": '<UInput type="number" />'}))
        for markup in (
            '<UInput type="email" dir="ltr" />',
            "<UInput type='url' dir='ltr' />",
            '<UInput type="tel" :dir="inputDir" />',
            '<UInput dir="ltr" type="number" />',
            '<UInput type="text" />',
            '<UInput type="search" />',
            '<UInput v-model="name" />',
            '<u-input-menu type="email" />',
            '<u-input-number type="number" />',
            '<!-- <UInput type="email" /> -->',
        ):
            with self.subTest(allowed=markup):
                self.assertEqual(policy.ltr_input_errors({self.COMPONENTS + "x.vue": markup}), [])
        self.assertEqual(policy.ltr_input_errors({self.COMPONENTS + "__tests__/x.vue": '<UInput type="email" />'}), [])

    # --- module manifests ------------------------------------------------------

    def test_module_manifest_requires_route_prefixes(self):
        manifest = APP + "modules/demo/manifest.ts"
        self.assertTrue(policy.module_manifest_errors({manifest: "export default { id: 'demo', rail: [] }"}))
        self.assertTrue(policy.module_manifest_errors({manifest: "// routePrefixes: ['/demo']\nexport default { id: 'demo' }"}))
        self.assertTrue(policy.module_manifest_errors({manifest: "export default { id: 'demo' /* routePrefixes: [] */ }"}))
        self.assertEqual(policy.module_manifest_errors({manifest: "export default { id: 'demo', routePrefixes: ['/demo'] }"}), [])
        self.assertEqual(policy.module_manifest_errors({manifest: "export default { id: 'payments', routePrefixes: [] }"}), [])
        # Non-manifest module files are ignored.
        self.assertEqual(policy.module_manifest_errors({APP + "modules/demo/sidebar.ts": "export const s = []"}), [])

    # --- Arabic UX glossary ----------------------------------------------------

    def test_arabic_glossary_rejects_retired_terms_and_allows_approved_ones(self):
        for term in ("أخفق الحفظ", "إخفاق الاتصال", "10 ميبيبايت", "2 جيبيبايت", "5 كيبيبايت",
                     "5 MiB", "5MiB", "2 GiB", "2GiB", "10 KiB", "10KiB",
                     "الطلب في الطابور", "فتح صندوق الوارد", "خطتك الحالية"):
            with self.subTest(web_rejected=term):
                errors = policy.arabic_glossary_errors({self.LOCALES + "ar/sample.json": json.dumps({"msg": term}, ensure_ascii=False)})
                self.assertEqual(len(errors), 1)
                self.assertIn("key msg", errors[0])
        # Vendor admin and shared UI layer Arabic locales (nested and array values) are checked too.
        for path in (
            VENDOR_LOCALES + "ar/vendor.json",
            "packages/ui/i18n/locales/ar/ui.json",
            "packages/commercial-ui/i18n/locales/ar/commercial.json",
        ):
            with self.subTest(locale_root=path):
                layer_errors = policy.arabic_glossary_errors({
                    path: json.dumps({"a": {"list": ["رسائل في الطابور"]}}, ensure_ascii=False),
                })
                self.assertEqual(len(layer_errors), 1)
                self.assertIn("a.list[0]", layer_errors[0])
        # Approved terms, key names like mib/kib/gib, English catalogues and invalid JSON pass this gate.
        self.assertEqual(policy.arabic_glossary_errors({
            self.LOCALES + "ar/sample.json": json.dumps({
                "fail": "تعذّر الحفظ",
                "mib": "{value} ميجابايت",
                "kib": "{value} كيلوبايت",
                "gib": "جيجابايت",
                "queued": "في قائمة الانتظار",
                "waiting": "قيد الانتظار",
                "inbox": "رسائل العملاء",
                "messages": "الرسائل",
                "plan": "باقتك الحالية",
            }, ensure_ascii=False),
            self.LOCALES + "en/sample.json": json.dumps({"size": "5 MiB"}),
            self.LOCALES + "ar/broken.json": "{",
        }), [])

    def test_retired_route_sheet_file_and_artifact_are_reported(self):
        self.assertTrue(policy.retired_artifact_errors({policy.RETIRED_FILES[0]: "<template><div /></template>"}))
        self.assertTrue(policy.retired_artifact_errors({
            UI + "assets/css/components.css": ".liwan-sheet-in { opacity: 0; }"}))

    # --- HR boundary -----------------------------------------------------------

    def test_hr_role_branch_and_legacy_access_composable_are_reported(self):
        self.assertTrue(policy.hr_boundary_errors({self.HR_COMPONENT: "if (me.value?.role === 'hr') {}"}))
        self.assertTrue(policy.hr_boundary_errors({
            APP + "composables/useHrEmployees.ts": "export function useGrantHrAccess() {}"}))
        self.assertEqual(policy.hr_boundary_errors({self.HR_COMPONENT: "can('hr.employees.manage')"}), [])

    # --- locale parity ---------------------------------------------------------

    def test_locale_key_missing_from_one_catalogue_is_reported(self):
        gap = policy.locale_parity_errors({
            self.LOCALES + "hr.json": "{}",  # not under a locale directory; ignored
            self.LOCALES + "ar/hr.json": '{"a": {"b": "x"}}',
            self.LOCALES + "en/hr.json": '{"a": {}}',
        })
        self.assertEqual(gap, [self.LOCALES + "en/hr.json: missing key a.b"])

    def test_arabic_plural_categories_are_one_key_not_six(self):
        # Arabic declines six categories where English has two.
        self.assertEqual(policy.locale_parity_errors({
            self.LOCALES + "ar/x.json": '{"n": {"one": "1", "two": "2", "few": "3", "many": "4", "other": "n"}}',
            self.LOCALES + "en/x.json": '{"n": {"one": "1", "other": "n"}}',
        }), [])

    def test_vendor_admin_locales_must_match_between_ar_and_en(self):
        gap = policy.locale_parity_errors({
            VENDOR_LOCALES + "ar/vendor.json": '{"a": {"b": "x"}}',
            VENDOR_LOCALES + "en/vendor.json": '{"a": {}}',
            self.LOCALES + "ar/vendor.json": '{"c": 1}',
            self.LOCALES + "en/vendor.json": '{"c": 1}',
        })
        self.assertEqual(gap, [VENDOR_LOCALES + "en/vendor.json: missing key a.b"])

    def test_a_catalogue_without_a_counterpart_is_reported(self):
        self.assertTrue(policy.locale_parity_errors({self.LOCALES + "ar/only.json": '{"a": 1}'}))

    def test_invalid_locale_json_is_reported_rather_than_raised(self):
        errors = policy.locale_parity_errors({self.LOCALES + "ar/x.json": "{",
                                              self.LOCALES + "en/x.json": "{}"})
        self.assertTrue(any("invalid JSON" in error for error in errors))

    # --- physical CSS ----------------------------------------------------------

    def test_physical_edges_are_reported_and_logical_ones_are_not(self):
        for markup in ('<div class="ml-2" />', '<div class="pr-4" />', '<div class="left-0" />',
                       '<div class="text-right" />', '<div class="ltr:ml-2" />'):
            self.assertTrue(policy.retired_pattern_errors({self.COMPONENTS + "x.vue": markup}), markup)
        for markup in ('<div class="ms-2 pe-4 start-0 text-start" />', '<div class="rtl:rotate-180" />',
                       '<div class="border-r" />', '<div class="rounded-l-md" />'):
            self.assertEqual(policy.retired_pattern_errors({self.COMPONENTS + "x.vue": markup}), [], markup)


    # --- list toolbar ----------------------------------------------------------

    def test_hand_rolled_page_search_is_reported(self):
        rolled = self.whole(**{self.PAGES + "probe.vue":
                               '<SharedPageContainer><UInput icon="i-lucide-search" /></SharedPageContainer>'})
        self.assertTrue(any("FilterBar" in error for error in policy.toolbar_errors(rolled)))
        shared = self.whole(**{self.PAGES + "probe.vue":
                               '<FilterBar :active-count="n"><template #search>'
                               '<UInput icon="i-lucide-search" /></template></FilterBar>'})
        self.assertEqual(policy.toolbar_errors(shared), [])

    def test_the_search_page_itself_is_exempt(self):
        search = self.whole(**{self.PAGES + "search.vue": '<UInput icon="i-lucide-search" />'})
        self.assertEqual(policy.toolbar_errors(search), [])

    # --- templates and merges (Tasmim Plan 4) ----------------------------------

    def test_a_per_app_badge_is_reported_and_the_shared_one_is_not(self):
        for path in ("task/StateBadge.vue", "project/ProjectStatusBadge.vue", "vendor/OrderStateBadge.vue",
                     "access/AccessStateBadge.vue", "meetings/StatusBadge.vue", "task/DeadlineBadge.vue",
                     "plan/LifecycleBadge.vue"):
            errors = policy.template_errors({self.COMPONENTS + path: "<template><UBadge /></template>"})
            self.assertTrue(any("StatusBadge" in error for error in errors), path)
        self.assertEqual(policy.template_errors({
            policy.STATUS_BADGE_OWNER: "<template><UBadge /></template>",
            self.COMPONENTS + "task/taskStateTone.ts": "export const TONES = {}",
        }), [])

    def test_filter_card_file_and_tag_are_reported(self):
        for file in policy.FILTER_CARD_FILES:
            self.assertTrue(policy.template_errors({file: "<template><div /></template>"}), file)
        for markup in ("<FilterCard />", "<SharedFilterCard :active-count='1' />", "<shared-filter-card />",
                       "<LazySharedFilterCard />"):
            self.assertTrue(policy.template_errors({self.PAGES + "x.vue": f"<template>{markup}</template>"}), markup)
        for markup in ("<SharedFilterBar /><!-- FilterCard folded in here -->",
                       "<SharedFilterBar :content-id=\"'filter-card-' + id\" />"):
            self.assertEqual(policy.template_errors({self.PAGES + "x.vue": f"<template>{markup}</template>"}), [], markup)

    def test_every_contract_template_must_be_listed_in_storybook(self):
        whole = self.whole()
        missing = policy.CONTRACT_TEMPLATES[0]
        with patch("ui_policy.STORYBOOK_COMPONENTS", policy.CONTRACT_TEMPLATES[1:]):
            self.assertEqual(policy.template_errors(whole),
                             [missing + ": contract template must be listed in STORYBOOK_COMPONENTS"])
        with patch("ui_policy.STORYBOOK_COMPONENTS", policy.CONTRACT_TEMPLATES):
            self.assertEqual(policy.template_errors(whole), [])
        # A partial snapshot says nothing about the list.
        with patch("ui_policy.STORYBOOK_COMPONENTS", ()):
            self.assertEqual(policy.template_errors({self.PAGES + "x.vue": "<template />"}), [])

    def test_the_real_list_names_every_contract_template(self):
        self.assertEqual([path for path in policy.CONTRACT_TEMPLATES if path not in policy.STORYBOOK_COMPONENTS], [])

    def lock_snapshot(self, override="3.3.1", declared="3.2.2", copies=("node_modules/tailwind-variants",)):
        packages = {"node_modules/@nuxt/ui": {"dependencies": {"tailwind-variants": declared}}}
        packages.update({path: {"version": "3.3.1"} for path in copies})
        return {"package.json": json.dumps({"overrides": {"tailwind-variants": override}}),
                policy.LOCKFILE: json.dumps({"packages": packages})}

    def test_tailwind_variants_override_stays_while_nuxt_ui_pins_older(self):
        self.assertEqual(policy.override_errors(self.lock_snapshot()), [])
        self.assertEqual(policy.override_errors(self.lock_snapshot(declared="^3.4.0")), [])
        self.assertEqual(policy.override_errors({"package.json": "{}"}), [])

    def test_tailwind_variants_override_must_go_when_nuxt_ui_accepts_it(self):
        for declared in ("3.3.1", "^3.2.2", "~3.3.0", "^3.3.1"):
            errors = policy.override_errors(self.lock_snapshot(declared=declared))
            self.assertEqual(len(errors), 1, declared)
            self.assertIn("remove the tailwind-variants override", errors[0])
        self.assertEqual(policy.override_errors(self.lock_snapshot(declared="~3.2.2")), [])
        self.assertEqual(policy.override_errors(self.lock_snapshot(declared="^2.9.0")), [])

    def test_second_tailwind_variants_copy_fails(self):
        errors = policy.override_errors(self.lock_snapshot(
            copies=("node_modules/tailwind-variants", "node_modules/@nuxt/ui/node_modules/tailwind-variants")))
        self.assertEqual(len(errors), 1)
        self.assertIn("more than one tailwind-variants copy", errors[0])

    def test_settings_form_currency_in_trailing_slot_is_reported(self):
        page = "apps/web/app/pages/x.vue"
        bad = "<template><UInput><template #trailing><span class=\"text-sm\">{{ t('vendor.currency.sar') }}</span></template></UInput></template>"
        self.assertEqual(len(policy.settings_form_errors({page: bad})), 1)
        good = "<template><SharedMoneyField v-model=\"v\" label=\"L\" unit=\"SAR\" /></template>"
        self.assertEqual(policy.settings_form_errors({page: good}), [])
        # The same markup inside a comment is not usage.
        self.assertEqual(policy.settings_form_errors({page: "<!-- " + bad + " -->"}), [])

    def test_vendor_settings_page_locked_two_column_grid_is_reported(self):
        settings = "apps/vendor-admin/app/pages/billing-settings.vue"
        self.assertEqual(len(policy.settings_form_errors({settings: '<template><div class="grid sm:grid-cols-2" /></template>'})), 1)
        self.assertEqual(policy.settings_form_errors({settings: '<template><div class="liwan-auto-grid liwan-field-grid" /></template>'}), [])
        # Other vendor pages are not settings pages: they keep their grid until the rollout reaches them.
        other = "apps/vendor-admin/app/pages/plans.vue"
        self.assertEqual(policy.settings_form_errors({other: '<template><div class="grid sm:grid-cols-2" /></template>'}), [])

    # --- page templates ---------------------------------------------------------

    # A text that satisfies each regex pattern of PAGE_TEMPLATES.
    TEMPLATE_SAMPLES = {
        r"<UTable\b|<USkeleton\b|<table\b|<UModal\b|v-html": "<UTable",
        r"<UTable\b": "<UTable",
        r"<USkeleton\b": "<USkeleton",
        r"v-html": "v-html",
        r"md:hidden": "md:hidden",
        r"v-if=": "v-if=",
        r"<style\b": "<style",
        r"\b(?:ml|mr|pl|pr|left|right)-\d": "ml-2",
        r"rounded-(md|lg|xl|\[)": "rounded-lg",
        r"confirm\(": "confirm(",
        r"Editor\.vue": "Editor.vue",
        r"method: 'DELETE'": "method: 'DELETE'",
        r"SharedKpiStrip|kpiToggle": "kpiToggle",
        r"tenant|authority": "Tenant",
        policy.DISCLAIMER_ABOVE_RESULTS.pattern: "<UAlert />\n<MisLinesTable />",
        policy.notice_first("finance-vat-return-notice").pattern: '<UAlert data-testid="finance-vat-return-notice" />\n<SharedDataTable',
        policy.notice_first("finance-cash-flow-notice").pattern: '<UAlert data-testid="finance-cash-flow-notice" />\n<SharedDataTable',
        r"blocker\.message": "blocker.message",
        r"<UCard[^>]*rounded-lg ring ring-default bg-default overflow-hidden": '<UCard class="rounded-lg ring ring-default bg-default overflow-hidden">',
        r"rounded-lg ring ring-default bg-default overflow-hidden": "rounded-lg ring ring-default bg-default overflow-hidden",
        r"</?(?:Dialog|AlertDialog|Sheet|Drawer|UModal)\b": "<UModal",
        r"totp": "TOTP",
        r"authenticator": "Authenticator",
        r"\b60\b": "60",
        r"\b(?:ml|mr|pl|pr)-(?:\d|px|auto)": "pl-px",
        r'\{6\}|maxlength="6"': "{6}",
        policy.CHIPS_ABOVE_LIST_CARD.pattern: "<ProjectListChips />\n<SharedListCard>",
        r"<ProjectListChips[\s\S]*<ProjectListChips": "<ProjectListChips />\n<ProjectListChips />",
        r"<SharedListFooter[\s\S]*<SharedListFooter": "<SharedListFooter />\n<SharedListFooter />",
        r'(?:<SharedSettingsCard (?:v-if="[^"]+" )?id="project-[a-z]+"[\s\S]*?){6}': "\n".join(f'<SharedSettingsCard id="project-{name}">' for name in "abcdef"),
        r'(?:<SharedSettingsCard (?:v-if="[^"]+" )?id="project-[a-z]+"[\s\S]*?){7}': "\n".join(f'<SharedSettingsCard id="project-{name}">' for name in "abcdefg"),
        r"SharedSettingsCard[^>]*space-y-": '<SharedSettingsCard class="space-y-2">',
        r'<SharedFormActions>\s*<div class="ms-auto flex items-center gap-2">': '<SharedFormActions>\n  <div class="ms-auto flex items-center gap-2">',
        r"<SharedListPage[^>]*\bkpi-toggle\b": "<SharedListPage kpi-toggle",
        r'''<div\s+v-show="activeTab === 'resolutions'"[\s\S]*?<MeetingResolutionsTab''': "<div v-show=\"activeTab === 'resolutions'\">\n<MeetingResolutionsTab />",
        r'''<MeetingAttachmentsTab\s+v-show="activeTab === 'attachments'"''': "<MeetingAttachmentsTab v-show=\"activeTab === 'attachments'\" />",
        r'<UTabs\s+:model-value="activeTab"': '<UTabs :model-value="activeTab">',
        r"h-\[calc|min-h-\[|min-w-52": "min-h-[2rem]",
        r"<SharedFormSection[^>]*(mt-4|space-y-)": '<SharedFormSection class="mt-4">',
        r"liwan-auto-grid mt-4": "liwan-auto-grid mt-4",
        r"<SharedDataTable\b": "<SharedDataTable",
        r"throw": "throw",
    }

    def template_error(self, path, side, pattern):
        return (path if path.startswith(policy.APP_SOURCES) else policy.APP + path) + ": page template " + side + " " + policy.pattern_name(pattern)

    def template_good_text(self, required):
        samples = [self.TEMPLATE_SAMPLES[pattern.pattern] for pattern in required if not isinstance(pattern, str)]
        # A literal that a sample already carries is not written a second time: an "exactly one" row would see two.
        literals = [pattern for pattern in required if isinstance(pattern, str) and not any(pattern in sample for sample in samples)]
        return "\n".join(literals + samples)

    def row_errors(self, row, path, text):
        """What one row reports for one file, with the other rows put aside."""
        with patch.object(policy, "PAGE_TEMPLATES", (row,)):
            return policy.page_template_errors({path: text})

    def test_every_page_template_pattern_fails_when_it_is_broken(self):
        for row in policy.PAGE_TEMPLATES:
            target, required, forbidden = row
            if isinstance(target, tuple) and isinstance(target[1], re.Pattern):
                continue  # The part of a file has its own test below.
            path = target[0] if isinstance(target, tuple) else target
            path += "Probe.vue" if path.endswith("/") else ""
            path = path if path.startswith(policy.APP_SOURCES) else policy.APP + path
            good = self.template_good_text(required)
            clean = self.row_errors(row, path, good)
            with self.subTest(path=path):
                for pattern in required:
                    error = self.template_error(path, "needs", pattern)
                    self.assertNotIn(error, clean)
                    broken = good.replace(pattern, "") if isinstance(pattern, str) else pattern.sub("", good)
                    self.assertIn(error, self.row_errors(row, path, broken))
                for pattern in forbidden:
                    error = self.template_error(path, "forbids", pattern)
                    self.assertNotIn(error, clean)
                    sample = pattern if isinstance(pattern, str) else self.TEMPLATE_SAMPLES[pattern.pattern]
                    self.assertIn(error, self.row_errors(row, path, good + "\n" + sample))

    def test_a_part_of_a_file_is_read_inside_its_scope(self):
        def errors(path, text):
            return policy.page_template_errors({policy.APP + path: text})

        # The title column: the line that defines it carries the flag, wherever another line puts it.
        flagged = "meta: { title: true"
        columns = (("components/access/users/UserTable.vue", "accessorKey", "name"), ("components/access/roles/RoleTable.vue", "accessorKey", "name"),
                   ("components/access/audit/AuditTable.vue", "accessorKey", "occurred_at"), ("pages/settings/system/storage.vue", "accessorKey", "name"),
                   ("components/access/users/UserTable.vue", "id", "name"))
        for path, key, name in columns:
            self.assertNotIn(self.template_error(path, "needs", flagged),
                             errors(path, "  { " + key + ": '" + name + "', meta: { title: true } },"), (path, key))
            self.assertIn(self.template_error(path, "needs", flagged),
                          errors(path, "  { " + key + ": '" + name + "' },\n  { other: 'x', meta: { title: true } },"), (path, key))
        self.assertIn(self.template_part_error("components/access/users/UserTable.vue", policy.column_line("name")),
                      errors("components/access/users/UserTable.vue", ""))  # no such column at all

        # The calendar create button: the shortcut and the hydration guard sit on that button, not on another one.
        calendar = "pages/meetings/calendar.vue"
        button = 'data-shortcut-create aria-keyshortcuts="c" :disabled="!hydrated"'
        for literal in ("data-shortcut-create", 'aria-keyshortcuts="c"', ':disabled="!hydrated"'):
            self.assertNotIn(self.template_error(calendar, "needs", literal), errors(calendar, '<UButton data-testid="meeting-calendar-new" ' + button + ' />'))
            self.assertIn(self.template_error(calendar, "needs", literal),
                          errors(calendar, "<UButton " + button + " />\n<UButton data-testid=\"meeting-calendar-new\" />"), literal)

        # The series record keeps the properties panel in the aside; a summary slot is not allowed at all.
        series = "pages/meetings/series/[id].vue"
        panel = "<SharedPropertiesPanel"
        self.assertIn(self.template_part_error(series, policy.ASIDE_SLOT), errors(series, panel + " />"))  # no aside slot at all
        self.assertIn(self.template_error(series, "needs", panel), errors(series, "<template #aside>\n  <p />\n</template>"))
        self.assertNotIn(self.template_error(series, "needs", panel), errors(series, "<template #aside>\n  " + panel + " />\n</template>"))
        self.assertIn(self.template_error(series, "forbids", "#summary"), errors(series, "<template #summary>\n  " + panel + " />\n</template>"))

        # The remembered-device hop never throws: a throwing one would block a person with a working code.
        login = "pages/login.vue"
        throw = re.compile(r"throw")
        rules = (("needs", "$fetch('/api/auth/device'"), ("needs", re.compile(r"catch \{ return null \}")), ("forbids", throw))
        for text in (self.HOP, self.HOP + "async function signOut() { throw signedOut }\n"):  # a later function may throw
            for side, pattern in rules:
                self.assertNotIn(self.template_error(login, side, pattern), errors(login, text))
        self.assertIn(self.template_error(login, "forbids", throw),
                      errors(login, self.HOP.replace("catch { return null }", "catch (error) {\n    throw error\n  }")))

        # A notice is never behind a condition, self-closing or with children; a child's condition is its own.
        condition = re.compile(r"v-if=")
        for table, notice in (("VatReturnTable", "finance-vat-return-notice"), ("CashFlowTable", "finance-cash-flow-notice")):
            path = "components/finance/reports/" + table + ".vue"
            error = self.template_error(path, "forbids", condition)
            shown = '<UAlert data-testid="' + notice + '" />'
            self.assertNotIn(error, errors(path, '<UAlert v-if="difference" />\n' + shown), table)
            self.assertIn(error, errors(path, shown.replace("<UAlert ", '<UAlert v-if="shown" ')), table)
            for clean in ('<UAlert data-testid="' + notice + '">body</UAlert>',
                          '<UAlert data-testid="' + notice + '"><UButton v-if="open" /></UAlert>'):
                self.assertNotIn(error, errors(path, clean), table)
            self.assertIn(error, errors(path, '<UAlert v-if="cond" data-testid="' + notice + '">body</UAlert>'), table)
            self.assertIn(error, errors(path, '<UAlert data-testid="' + notice + '" v-if="cond">body</UAlert>'), table)

    # The part of a file each scoped row reads: the text that satisfies the row, the token that names the part and a
    # different one that hides it, and where a forbidden pattern may be put inside the part.
    HOP = "async function rememberedDevice(): Promise<unknown | null> {\n  try {\n    return await $fetch('/api/auth/device', { method: 'POST', body: {} })\n  } catch { return null }\n}\n"
    PART_SAMPLES = {
        policy.column_line("name").pattern: ("  { accessorKey: 'name', meta: { title: true } },", "'name'", "'title'", "{ "),
        policy.column_line("occurred_at").pattern: ("  { accessorKey: 'occurred_at', meta: { title: true } },", "'occurred_at'", "'when'", "{ "),
        policy.CALENDAR_CREATE_BUTTON.pattern: ('<UButton data-testid="meeting-calendar-new" data-shortcut-create aria-keyshortcuts="c" :disabled="!hydrated" />',
                                                "meeting-calendar-new", "meeting-calendar-other", "<UButton "),
        policy.ASIDE_SLOT.pattern: ("<template #aside>\n  <SharedPropertiesPanel />\n</template>", "#aside", "#other", "#aside>"),
        policy.REMEMBERED_DEVICE_HOP.pattern: (HOP, "rememberedDevice", "otherHop", "null> {\n"),
        policy.notice_alert("finance-vat-return-notice").pattern: ('<UAlert data-testid="finance-vat-return-notice" />', "finance-vat-return-notice", "another-notice", "<UAlert "),
        policy.notice_alert("finance-cash-flow-notice").pattern: ('<UAlert data-testid="finance-cash-flow-notice" />', "finance-cash-flow-notice", "another-notice", "<UAlert "),
    }

    def template_part_error(self, path, part):
        return (path if path.startswith(policy.APP_SOURCES) else policy.APP + path) + ": page template part " + policy.pattern_name(part) + " is missing"

    def test_a_scoped_row_never_passes_because_its_part_is_missing(self):
        scoped = [row for row in policy.PAGE_TEMPLATES if isinstance(row[0], tuple) and isinstance(row[0][1], re.Pattern)]
        self.assertEqual({row[0][1].pattern for row in scoped}, set(self.PART_SAMPLES))
        for row in scoped:
            (path, part), required, forbidden = row
            path = path if path.startswith(policy.APP_SOURCES) else policy.APP + path
            good, named, hidden, inside = self.PART_SAMPLES[part.pattern]
            missing = self.template_part_error(path, part)
            with self.subTest(path=path):
                self.assertEqual(self.row_errors(row, path, good), [])
                # Removed, or reshaped past what the row recognises: the row fails instead of passing on an empty part.
                self.assertEqual(self.row_errors(row, path, "<template><div /></template>"), [missing])
                self.assertEqual(self.row_errors(row, path, good.replace(named, hidden)), [missing])
                # The row's patterns are read inside the part.
                for pattern in required:
                    broken = good.replace(pattern, "") if isinstance(pattern, str) else pattern.sub("", good)
                    self.assertIn(self.template_error(path, "needs", pattern), self.row_errors(row, path, broken))
                for pattern in forbidden:
                    sample = pattern if isinstance(pattern, str) else self.TEMPLATE_SAMPLES[pattern.pattern]
                    self.assertIn(self.template_error(path, "forbids", pattern), self.row_errors(row, path, good.replace(inside, inside + sample, 1)))
        # A part that matches nothing is missing as well: an empty part would pass every forbidden pattern.
        page = policy.APP + "pages/probe.vue"
        nothing = re.compile(r"(?!)")
        row = ((page, nothing), (), ("<UTable",))
        self.assertEqual(self.row_errors(row, page, "<SharedListPage />"), [self.template_part_error(page, nothing)])

    def test_a_page_template_row_naming_a_missing_file_fails_on_a_whole_tree(self):
        page = policy.APP + "pages/tasks.vue"
        missing = page + ": page template row names a file that does not exist"
        self.assertIn(missing, policy.page_template_errors(self.whole()))
        self.assertNotIn(missing, policy.page_template_errors(self.whole(**{page: '<SharedListPage :views="views" />'})))
        # A partial snapshot says nothing about the files the caller did not pass.
        self.assertEqual(policy.page_template_errors({}), [])

    def test_the_finance_badge_file_name_stays_with_the_shared_badge_rule(self):
        # The old finance loops walked the page folders and the finance composables too: a page or a composable folder
        # file named *Badge.vue failed like a component, and the one StatusBadge rule owns that guard for all three.
        elsewhere = ("apps/web/app/pages/finance/assets/CostBadge.vue", "apps/web/app/pages/settings/apps/finance/StateBadge.vue",
                     "apps/web/app/pages/hr/WarningsBadge.vue", "apps/web/app/pages/meetings/[id]/StatusBadge.vue",
                     "apps/web/app/composables/finance/CostBadge.vue", "apps/web/app/layouts/Badge.vue")
        for path in [self.COMPONENTS + "finance/" + area + "/CostBadge.vue" for area in ("analytic", "budgets", "accounting", "assets", "governance")] + list(elsewhere):
            self.assertTrue(policy.template_errors({path: "<template><UBadge /></template>"}), path)

    def test_an_ordering_row_asks_for_the_first_before_the_first(self):
        # The old guards compared indexOf: the first anchor precedes the first follower. A follower that also comes
        # later must not excuse one that comes first.
        cases = (
            ("components/finance/reports/ZakatBaseTable.vue", "<MisLinesTable", "<UAlert />\n<MisLinesTable />",
             "<MisLinesTable />\n<UAlert />\n<MisLinesTable />"),
            ("pages/projects/index.vue", "<SharedListCard>", "<ProjectListChips />\n<SharedListCard>",
             "<SharedListCard>\n<ProjectListChips />\n<SharedListCard>"),
            ("components/finance/reports/VatReturnTable.vue", "<SharedDataTable", '<UAlert data-testid="finance-vat-return-notice" />\n<SharedDataTable />',
             '<SharedDataTable />\n<UAlert data-testid="finance-vat-return-notice" />\n<SharedDataTable />'),
            ("components/finance/reports/CashFlowTable.vue", "<SharedDataTable", '<UAlert data-testid="finance-cash-flow-notice" />\n<SharedDataTable />',
             '<SharedDataTable />\n<UAlert data-testid="finance-cash-flow-notice" />\n<SharedDataTable />'),
        )
        for path, follower, ordered, reordered in cases:
            row = next(r for r in policy.PAGE_TEMPLATES if r[0] == path and any(isinstance(p, re.Pattern) and p.pattern.endswith(follower) for p in r[1]))
            pattern = next(p for p in row[1] if isinstance(p, re.Pattern) and p.pattern.endswith(follower))
            error = self.template_error(path, "needs", pattern)
            with self.subTest(path=path):
                self.assertNotIn(error, self.row_errors(row, policy.APP + path, ordered))
                self.assertIn(error, self.row_errors(row, policy.APP + path, reordered))

    def test_assignment_comment_does_not_satisfy_accounts_guard(self):
        page = 'pages/settings/apps/finance/accounts/new.vue'
        capability = "can('finance.accounts.manage')"
        row = (page, (capability,), ())
        source = 'const canManage=// ' + capability + '\ncomputed(() => true)'
        self.assertIn(self.template_error(page, 'needs', capability), self.row_errors(row, policy.APP + page, source))
        for prefix in ('<img src=//host>', '<img src="//host">', "'https://x'", '"//cdn/x.js"', '`//host`'):
            with self.subTest(prefix=prefix):
                self.assertEqual(policy.uncommented(prefix), prefix)
                self.assertEqual(self.row_errors(row, policy.APP + page, prefix + '\n' + capability), [])

    def test_adjacent_line_comments_do_not_satisfy_accounts_guard(self):
        page = 'pages/settings/apps/finance/accounts/new.vue'
        capability = "can('finance.accounts.manage')"
        row = (page, (capability,), ())
        for prefix in ('computed(() => true)', '}', ']', ';', '1', 'letter '):
            with self.subTest(prefix=prefix):
                self.assertIn(self.template_error(page, 'needs', capability),
                              self.row_errors(row, policy.APP + page, prefix + '// ' + capability))
        for value in ("'https://x'", '"//cdn/x.js"', '`template // value`', "'a // b'", '"[^/]*//[^/]*"'):
            with self.subTest(value=value):
                self.assertEqual(self.row_errors(row, policy.APP + page, value + '; ' + capability), [])

    def test_a_comment_is_not_an_occurrence_even_after_code(self):
        page = "components/finance/budgets/useBudgetCreatePage.ts"
        needs = lambda pattern: ("components/finance/budgets/useBudgetCreatePage.ts", (pattern,), ())
        capability = "can('finance.budgets.manage')"
        full = policy.APP + page
        # A capability check that survives only in a trailing comment is gone; one in a block or page comment too.
        for source in ("const allowed = false // was: " + capability + "\n", "/* " + capability + " */", "<!-- " + capability + " -->",
                       "// " + capability + "\nconst allowed = false\n"):
            with self.subTest(source=source):
                self.assertIn(self.template_error(page, "needs", capability), self.row_errors(needs(capability), full, source), source)
        self.assertEqual(self.row_errors(needs(capability), full, "const allowed = " + capability + " // the write gate\n"), [])
        # A // inside a string, or inside an address, is text: the rest of its line stays.
        for source in ("const link = 'https://example.com/a?b=1'; " + capability + "\n",
                       "const pattern = \"[^/]*//[^/]*\"; " + capability + "\n",
                       '<a href=https://fonts.example.com/css> ' + capability + ' </a>'):
            with self.subTest(source=source):
                self.assertEqual(self.row_errors(needs(capability), full, source), [], source)
        # The same text serves the forbidden side: a pattern that survives only in a comment is not an occurrence.
        forbids = ("components/finance/budgets/useBudgetCreatePage.ts", (), ("<UTable", "<style"))
        self.assertEqual(self.row_errors(forbids, full, "<SharedDataTable /> // <UTable />\n/* <style /> <UTable /> */\n<!-- <UTable /> -->"), [])


if __name__ == '__main__':
    unittest.main()
