# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Dependency-free UI migration gate; not a security boundary.

Read-only, except for --refresh-story-context, which repoints story
references whose line numbers a refactor left behind.
"""
from __future__ import annotations

import io
import json
import posixpath
import re
import subprocess
import sys
import tarfile
from collections import Counter
from pathlib import Path

BASELINE = 'fce4561330200947e4db88b508285fecf9bb05a5'
APP = 'apps/web/app/'
UI = 'packages/ui/app/'
COMMERCIAL = 'packages/commercial-ui/app/'
VENDOR_ADMIN = 'apps/vendor-admin/app/'
# Each Nuxt app auto-imports its own sources and those of the layers it extends: names must be unique per scope.
NUXT_SCOPES = ((APP, UI, COMMERCIAL), (VENDOR_ADMIN, UI, COMMERCIAL))
APP_SOURCES = (APP, UI, COMMERCIAL, VENDOR_ADMIN)
PREVIEW = 'apps/web/design-preview/app/'
SOURCE_ROOTS = (*APP_SOURCES, PREVIEW)
LEGACY = APP + 'components/ui/'
CHARTS = APP + 'components/charts/'
CATALOG = 'docs/design-system/components.md'
MANIFESTS = ('package.json', 'apps/web/package.json', 'packages/ui/package.json', 'packages/commercial-ui/package.json',
             'apps/vendor-admin/package.json')
# The npm lockfile records the installed copy and range of every package, so it is a policy input.
LOCKFILE = 'package-lock.json'
POLICY_FILES = (*MANIFESTS, CATALOG, LOCKFILE)
STORIES = 'apps/web/stories/'
STORYBOOK = 'apps/web/.storybook/'
STORY_ROOTS = (STORIES, STORYBOOK)
STORY_SUFFIXES = {'.vue', '.ts', '.mjs', '.mdx'}
COMPONENTS = APP + 'components/'
UI_COMPONENTS = UI + 'components/'
COMMERCIAL_COMPONENTS = COMMERCIAL + 'components/'
VENDOR_ADMIN_COMPONENTS = VENDOR_ADMIN + 'components/'
COMPONENT_ROOTS = (COMPONENTS, UI_COMPONENTS, COMMERCIAL_COMPONENTS, VENDOR_ADMIN_COMPONENTS)
# Presentational components that live in the @liwan/ui layer (relative to components/); every other
# component listed below stays in apps/web.
LAYER_COMPONENTS = frozenset(
    ['shared/feedback/' + name + '.vue' for name in ('EmptyState', 'ErrorState', 'ForbiddenState', 'LoadingSkeleton', 'NotFoundState', 'PageState', 'SaduLoader')]
    + ['shared/layout/' + name + '.vue' for name in (
        'BrandWordmark', 'ConversationLayout', 'CreatePanel', 'DashboardPage', 'FormSection', 'KpiStrip', 'KpiToggle', 'ListPage', 'PageContainer', 'SaduDivider',
        'PageHeader', 'ListCard', 'PropertiesPanel', 'PropertyRow', 'RecordHero', 'RecordPage', 'RecordSection', 'RecordWorkspace', 'RouteTabs', 'SettingRow', 'SettingsCard', 'SettingsSection', 'TimelineControls', 'SettingsList', 'SettingsListRow', 'SettingsPage',
        'SettingsSaveBar',
        'StandalonePage', 'SubCard', 'TimelineFrame', 'LinkCard', 'IdentityCard', 'HeaderTags')]
    + ['shared/data/' + name + '.vue' for name in (
        'ChartPanel', 'DataTable', 'FilterBar', 'FilterChip', 'FilterChoice', 'FilterField', 'FilterPopover', 'MetricTile', 'Pagination',
        'PersonAvatar', 'Progress', 'RecordNumber', 'RowActions', 'SegmentedControl', 'StatusBadge', 'ViewSwitch', 'ListFooter', 'FollowUpTasks')]
    + ['shared/form/' + name + '.vue' for name in ('DateField', 'ErrorSummary', 'FileField', 'FormActions', 'FormField', 'InlineConfirm', 'InlineText', 'MoneyField', 'MoneyListField', 'OptionCards', 'RichText', 'UnsavedChanges')]
    + ['shell/' + name + '.vue' for name in ('ShellAppTile', 'ShellBreadcrumb', 'ShellCallChip', 'ShellCoreApps', 'ShellFooterBar', 'ShellFrame', 'ShellNavRow', 'ShellNavSection', 'ShellOrgCard', 'ShellPanelRow', 'ShellPanelStatus', 'ShellSidebar', 'ShellSlideOver', 'ShellTabBar', 'ShellTip', 'ShellToolButton', 'ShellTopBar')]
)
# Billing presentation shared by the customer subscription pages and the vendor console (@liwan/commercial-ui).
COMMERCIAL_LAYER_COMPONENTS = frozenset(('shared/commerce/PriceBreakdown.vue', 'shared/data/InvoiceLines.vue', 'shared/data/InvoiceDocument.vue'))


def component_file(relative: str) -> str:
    """Repository path of a component given its path under components/."""
    if relative in COMMERCIAL_LAYER_COMPONENTS:
        return COMMERCIAL_COMPONENTS + relative
    return (UI_COMPONENTS if relative in LAYER_COMPONENTS else COMPONENTS) + relative
# Component folders registered in apps/web/nuxt.config.ts with an explicit `prefix`:
# their auto-import names start with the prefix instead of the folder path.
COMPONENT_PREFIXES = {
    'pmo/projects/': 'Project',
    'pmo/tasks/': 'Task',
    'personal-tasks/': 'MyTasks',
    'shared/layout/': 'Shared',
    'shared/data/': 'Shared',
    'shared/form/': 'Shared',
    'shared/feedback/': 'Shared',
}
PAGES = APP + 'pages/'
LAYOUTS = APP + 'layouts/'
LOCALE_ROOTS = (
    'apps/web/i18n/locales/',
    'apps/vendor-admin/i18n/locales/',
    'packages/ui/i18n/locales/',
    'packages/commercial-ui/i18n/locales/',
)
# Reused building blocks that must each have a story (spec §1). Add a path here when a
# component starts being reused across pages, together with its story.
STORYBOOK_COMPONENTS: tuple[str, ...] = tuple(component_file(path) for path in (
    'access/branches/BranchRoleAssignments.vue',
    'hr/shifts/ShiftSettingsForm.vue',
    'hr/warnings/WarningSettingsForm.vue', 'hr/warnings/WarningTypesCard.vue',
    'hr/insurance/InsuranceSettingsForm.vue', 'hr/insurance/InsuranceProvidersCard.vue',
    'hr/LeaveSettingsForm.vue', 'hr/LeaveApprovalCard.vue',
    'documents/DocumentEditor.vue',
    'hr/payroll/PayslipDocument.vue',
    'documents/DocumentReader.vue',
    'documents/DocumentList.vue',
    'documents/DocumentCreateForm.vue',
    'documents/DocumentFiles.vue',
    'documents/DocumentAccessForm.vue',
    'documents/DocumentContextField.vue',
    'documents/DocumentMetadataFields.vue',
    'operations/RequestList.vue', 'operations/ProcessList.vue', 'operations/RequestForm.vue',
    'operations/ProcessForm.vue', 'operations/RequestCreate.vue', 'operations/RequestRecord.vue', 'operations/RequestEdit.vue',
    'account/PersonalSummaryCard.vue', 'account/FeedbackForm.vue', 'hr/LeaveList.vue', 'hr/LeaveRecord.vue',
    'work/WorkRow.vue',
    'ai/AiSheet.vue', 'shell/AssistantButton.vue', 'shell/AppUserMenu.vue',
    'shared/layout/PageHeader.vue', 'shared/feedback/PageState.vue', 'shared/layout/PageContainer.vue', 'shared/form/UnsavedChanges.vue',
    'shared/feedback/LoadingSkeleton.vue', 'shared/feedback/ErrorState.vue', 'shared/feedback/ForbiddenState.vue', 'shared/feedback/NotFoundState.vue',
    'shared/layout/RecordPage.vue', 'shared/layout/RecordWorkspace.vue', 'shared/layout/RecordHero.vue', 'shared/form/InlineText.vue', 'shared/layout/PropertiesPanel.vue', 'shared/layout/PropertyRow.vue', 'shared/layout/RecordSection.vue',
    'shared/data/StatusBadge.vue',
    'shared/layout/CreatePanel.vue',
    'shared/layout/StandalonePage.vue',
    'shared/data/DataTable.vue',
    'shared/layout/ListPage.vue', 'shared/layout/ListCard.vue', 'shared/data/ViewSwitch.vue', 'shared/data/SegmentedControl.vue', 'shared/data/ListFooter.vue', 'shared/data/FollowUpTasks.vue',
    'shared/layout/BrandWordmark.vue',
    'shared/layout/FormSection.vue', 'shared/form/FormActions.vue', 'shared/form/FormField.vue', 'shared/form/MoneyField.vue', 'shared/form/MoneyListField.vue', 'shared/form/ErrorSummary.vue', 'shared/data/RecordNumber.vue', 'shared/layout/SettingsPage.vue', 'shared/feedback/EmptyState.vue', 'shared/layout/RouteTabs.vue',
    'shared/data/FilterBar.vue', 'shared/form/DateField.vue', 'shared/form/DescriptionEditor.vue', 'meetings/MeetingProjectFilter.vue',
    'meetings/MeetingPeopleFields.vue', 'meetings/MeetingEventList.vue', 'meetings/MeetingMinutesDocument.vue',
    'meetings/MeetingMinutesForm.vue', 'meetings/MeetingTimeline.vue', 'meetings/MeetingVersionList.vue',
    'meetings/MeetingResolutionsTab.vue', 'meetings/MeetingAttachmentsTab.vue',
    'shared/form/FileField.vue', 'pmo/projects/ProjectFieldHelp.vue',
    'pmo/tasks/PrioritySelect.vue', 'pmo/tasks/StateMenu.vue', 'shared/form/TagPicker.vue',
    'pmo/projects/ProjectMenu.vue', 'shell/ShellFrame.vue', 'shell/ShellSidebar.vue', 'shell/ShellTip.vue', 'shell/ShellNavSection.vue', 'shell/ShellNavRow.vue', 'shell/ShellAppTile.vue', 'shell/ShellOrgCard.vue', 'shell/ShellCoreApps.vue', 'shell/ShellFooterBar.vue', 'shell/ShellTopBar.vue', 'shell/ShellCallChip.vue', 'shell/ShellToolButton.vue', 'shell/ShellSlideOver.vue', 'shell/ShellPanelRow.vue', 'shell/ShellPanelStatus.vue', 'shell/ShellTabBar.vue', 'shell/AppSidebar.vue', 'shell/AppTopBar.vue', 'shell/ShellBreadcrumb.vue', 'shell/GlobalSearch.vue', 'chat/ChatAttachment.vue', 'pmo/tasks/TaskCard.vue',
    'pmo/projects/dashboard/DashboardChartPanel.vue', 'shared/data/DashboardChart.client.vue', 'charts/ChartContainer.vue',
    'pmo/projects/workspace/ProjectWorkspaceTabs.vue', 'pmo/projects/governance/RaciMatrix.vue',
    'shared/form/RichText.vue', 'shared/data/Pagination.vue', 'shared/data/MetricTile.vue', 'shared/form/InlineConfirm.vue',
    'shared/data/RowActions.vue', 'shared/form/PersonPicker.vue', 'shared/form/CustomerPicker.vue', 'shared/form/PickList.vue', 'shared/data/FilterChip.vue', 'shared/data/FilterChoice.vue',
    'shared/data/FilterField.vue', 'pmo/projects/ProjectCharterForm.vue',
    'pmo/projects/ProjectBasicsFields.vue', 'pmo/projects/ProjectCreateForm.vue',
    'pmo/projects/ProjectToolsSettings.vue',
    'shared/data/AttachmentList.vue', 'shared/form/CommentComposer.vue', 'shared/data/CommentThread.vue', 'shared/data/Checklist.vue',
    'shared/commerce/PriceBreakdown.vue',
    'subscription/UsagePanel.vue', 'subscription/AutoRenewControl.vue', 'subscription/PaymentForm.vue',
    'subscription/BranchSummary.vue', 'subscription/TrialEndPanel.vue', 'subscription/SupportNotice.vue',
    'shared/data/ChartPanel.vue', 'shared/layout/DashboardPage.vue',
    'shared/layout/TimelineFrame.vue', 'shared/layout/TimelineControls.vue', 'shared/layout/ConversationLayout.vue',
    'shared/data/InvoiceLines.vue', 'shared/data/InvoiceDocument.vue', 'shared/data/PersonAvatar.vue', 'pmo/tasks/TaskKpiStrip.vue', 'pmo/projects/ProjectKpiStrip.vue',
    'settings/SettingsPreviewCard.vue', 'settings/SettingsPreviewList.vue', 'settings/SettingsPreviewRow.vue', 'settings/IntegrationConnectionsCard.vue', 'settings/IntegrationProvidersCard.vue', 'settings/IntegrationConnectionForm.vue', 'settings/IntegrationConnectionDetails.vue', 'settings/IntegrationProviderGuide.vue', 'settings/CommunicationSendersCard.vue', 'settings/CommunicationSenderForm.vue', 'settings/CommunicationLimitCard.vue', 'settings/CommunicationTestCard.vue', 'settings/CommunicationLogCard.vue', 'settings/CommunicationMessageStatus.vue', 'settings/CommunicationVoiceTestCard.vue', 'settings/CommunicationCallStatus.vue', 'settings/CommunicationCallLogCard.vue', 'settings/CommunicationLookupCard.vue', 'settings/TenantExportPanel.vue', 'finance/governance/AuditPreview.vue', 'finance/records/FiscalPositionsSection.vue', 'finance/records/FiscalPositionEditor.vue',
    'finance/settings/FinanceCurrencyCard.vue',
    'finance/currency/CurrencyList.vue', 'finance/currency/CurrencyRateForm.vue', 'finance/currency/CurrencyRecordActions.vue',
    'finance/currency/CurrencyRecordBody.vue', 'finance/currency/FxRevaluationLines.vue', 'finance/currency/FxRevaluationList.vue',
    'finance/currency/FxRevaluationPreview.vue', 'finance/currency/FxRevaluationRecordActions.vue', 'finance/currency/FxRevaluationRecordAside.vue',
    'finance/currency/FxRevaluationRecordBody.vue', 'finance/currency/FxRevaluationSummary.vue',
    'shared/layout/SettingsCard.vue', 'shared/layout/SettingRow.vue', 'shared/layout/SettingsSection.vue', 'shared/form/OptionCards.vue', 'shared/layout/SettingsList.vue', 'shared/layout/SettingsListRow.vue', 'shared/layout/SettingsSaveBar.vue',
    'telephony/TelephonyQueueOverview.vue',
    'telephony/TelephonyQueuesCard.vue', 'telephony/TelephonyQueueForm.vue', 'telephony/TelephonyQueueSettingsCard.vue',
    'telephony/TelephonyBreakReasonsCard.vue', 'telephony/TelephonyDestinationField.vue',
    'telephony/TelephonyMyRoutingCard.vue',
    'telephony/TelephonyBusinessHoursFields.vue', 'telephony/TelephonyBusinessHoursSettingsCard.vue',
    'telephony/TelephonyIvrWorkspace.vue', 'telephony/TelephonyIvrReview.vue',
    'telephony/TelephonyIvrDiagram.vue', 'telephony/TelephonyIvrEditor.vue', 'telephony/TelephonyPromptManager.vue',
    'telephony/TelephonyQueueReportTable.vue',
    'telephony/TelephonyReportSchedulesCard.vue', 'telephony/TelephonyReportScheduleForm.vue',
    'shared/layout/SubCard.vue', 'shared/layout/KpiStrip.vue', 'shared/data/Progress.vue', 'shared/layout/LinkCard.vue', 'shared/layout/IdentityCard.vue', 'shared/layout/HeaderTags.vue',
    'shared/data/FilterPopover.vue', 'shared/feedback/SaduLoader.vue', 'shared/layout/SaduDivider.vue', 'shared/layout/KpiToggle.vue',
    'shared/form/LinesEditor.vue', 'shared/form/ProductPicker.vue', 'shared/form/CustomFieldsEditor.vue', 'shared/data/CustomFieldRows.vue',
))
STORY_CONTEXT = re.compile(r'''\bstoryContext\(\s*(['"])([^'"]+)\1''')
META_COMPONENT = re.compile(r'\bcomponent:\s*(\w+)')
DEFAULT_VUE_IMPORT = re.compile(r'''^\s*import\s+(\w+)\s+from\s+(['"])([^'"]+\.vue)\2''', re.M)
SCOPE = (*(root.rstrip('/') for root in SOURCE_ROOTS), *(root.rstrip('/') for root in STORY_ROOTS),
         *(root.rstrip('/') for root in LOCALE_ROOTS), *POLICY_FILES)
THEME_OWNERS = {
    UI + 'assets/css/main.css',
    UI + 'assets/css/tokens.css',
    UI + 'assets/css/app-identity.css',  # DESIGN.md §2: owner of per-app colours.
    UI + 'assets/css/components.css',
    UI + 'assets/css/shell.css',
    UI + 'assets/css/layout.css',
    UI + 'app.config.ts',
}
RETIRED_CSS = {
    root + 'assets/css/' + name
    for root in APP_SOURCES
    for name in ('approved-shell.css', 'project-theme.css', 'nuxt-theme.css', 'nuxt-shell.css')
}
# Match actual import/export statements, side-effect imports, and dynamic
# imports. Anchoring static imports to the start of a line prevents words such
# as "from" inside route query strings from becoming fake specifiers.
IMPORTS = re.compile(r'''(?mx)
(?:^[ \t]*(?:import|export)\b(?:(?!;|^[ \t]*(?:import|export)\b)[\s\S])*?\bfrom[ \t\r\n]+|^[ \t]*(?:@import|import)\s*|\b(?:import|require)\s*\(\s*)
(['"])([^'"]+)\1''')
COMMENTS = re.compile(r'/\*[\s\S]*?\*/|<!--[\s\S]*?-->|^[ \t]*//[^\n]*', re.MULTILINE)
CHART_IDENTIFIERS = {'chartcontainer', 'chartstyle', 'chartlegendcontent', 'charttooltipcontent'}
MOCK_FIXTURE_PATH = re.compile(r'(?:^|/)(?:__mocks?__|mocks?|__fixtures?__|fixtures?)(?:/|$)', re.I)
RETIRED_PACKAGES = {'@lucide/vue', 'lucide-vue-next'}
# Storybook renders the real components and is the mandatory component
# catalog agents build from; it is not a second UI library, so it cannot
# become the drift this guard catches.
REVIEWED_STORYBOOK_TOOLING = {
    'storybook', '@storybook/vue3-vite', '@storybook/addon-docs', '@storybook/addon-a11y',
    '@storybook/addon-mcp',
    '@axe-core/playwright',
    'msw', 'msw-storybook-addon', '@vitejs/plugin-vue', 'vite',
}
# Root-level dev-only agentic e2e runner tooling (e2e.config.ts, e2e/, docs/e2e.md).
# Never imported by app source or shipped to customers; it drives the UI from outside.
REVIEWED_E2E_TOOLING = {
    '@ai-sdk/openai', '@ai-sdk/openai-compatible', '@e2e-dev/web', 'ai', 'e2e', 'playwright',
}

# Test-only SFC compilation and server rendering used by the layer's unit tests (no runtime import);
# jiti loads the TypeScript contracts into the vendor admin's mock control service (e2e only).
REVIEWED_TEST_TOOLING = {'@vue/compiler-sfc', '@vue/server-renderer', 'typescript', 'jiti'}

# Packages the source already imported through a parent package (nuxt, @nuxt/ui, @tanstack/vue-query, @nuxtjs/i18n)
# and that are now declared at their locked versions, so a parent upgrade cannot remove them silently
# (tools/undeclared_imports.py). Owner approval 2026-11-13 (Tariq, in chat). None is a second UI library.
REVIEWED_DECLARED_IMPORTS = {
    '@iconify/vue', '@tanstack/query-core', '@tiptap/core', '@vue/runtime-core', 'devalue', 'esbuild', 'h3',
    'hookable', 'node-mock-http', 'ofetch', 'pg', 'tailwind-variants', 'ufo', 'vue-i18n',
}

# Error reporting SDKs for the optional self-hosted Sentry (owner decision 2026-11-18). They are not UI libraries and render
# nothing; they load only when NUXT_SENTRY_DSN is set. Listed with the source-allowed packages, since app source imports them.
REVIEWED_ERROR_REPORTING_SDKS = {'@sentry/browser', '@sentry/node'}

# Version changes from the baseline that the owner approved under docs/UPDATE_POLICY.md.
# Only the exact recorded specifier passes; any other change still needs review.
REVIEWED_VERSIONS = {
    # Owner approval 2026-10-27, launch blocker B1: closes npm audit high and critical advisories.
    'vitest': '4.1.12',
    'zod': '^4.6.7',
    # Owner approval 2026-11-07 (Tariq, in chat), npm group bump PR #428: minor and patch updates only.
    '@tailwindcss/vite': '^4.3.5',
    '@unovis/ts': '^1.8.1',
    '@unovis/vue': '^1.8.1',
    'tailwindcss': '^4.3.5',
    # Owner approval 2026-12-10 (Tariq, in chat), Dependabot PR #1092: minor and patch updates only.
    # vue-router is pinned exact, not by range: a caret range can resolve a later release than the one nuxt resolves, and two
    # copies give two router injection keys, so every story rendering RouterLink failed in rtl-stories. An exact pin also
    # needs a manual bump when nuxt moves its vue-router.
    '@nuxtjs/i18n': '^10.8.0',
    # Keep the Playwright family aligned with @e2e-dev/web's exact playwright-core dependency.
    '@playwright/test': '1.65.1',
    '@tanstack/vue-query': '^5.108.5',
    '@tiptap/extension-link': '^3.35.1',
    '@tiptap/starter-kit': '^3.35.1',
    '@tiptap/vue-3': '^3.35.1',
    'nuxt': '^4.7.1',
    # Match @nuxt/ui's exact Reka dependency so providers and consumers share one injection context.
    'reka-ui': '2.11.0',
    'vue': '^3.5.47',
    'vue-router': '5.6.1',
}


def source_file(path: str) -> bool:
    return (path.startswith(SOURCE_ROOTS) and Path(path).suffix in {'.vue', '.ts', '.js', '.mjs', '.css', '.scss'}
            and '/__tests__/' not in path and not re.search(r'\.(test|spec)\.', path))


def locale_file(path: str) -> bool:
    return path.startswith(LOCALE_ROOTS) and path.endswith('.json')


def story_file(path: str) -> bool:
    return (path.startswith(STORY_ROOTS) and Path(path).suffix in STORY_SUFFIXES
            and '/__tests__/' not in path and not re.search(r'\.(test|spec)\.', path))


def resolve_specifier(path: str, specifier: str) -> str | None:
    if specifier.startswith(('@/', '~/')):
        return APP + specifier[2:]
    if specifier.startswith('@liwan/ui/'):
        return 'packages/ui/' + specifier[len('@liwan/ui/'):]
    if specifier.startswith('@liwan/commercial-ui/'):
        return 'packages/commercial-ui/' + specifier[len('@liwan/commercial-ui/'):]
    if specifier.startswith('.'):
        return posixpath.normpath(posixpath.join(posixpath.dirname(path), specifier))
    return None


def nuxt_relative(relative: str) -> str:
    """A path under components/ with a prefixed folder replaced by its Nuxt prefix (pmo/tasks/X.vue -> Task/X.vue)."""
    for folder, prefix in COMPONENT_PREFIXES.items():
        if relative.startswith(folder):
            return prefix + '/' + relative[len(folder):]
    return relative


def component_names(component: str) -> set[str]:
    root = next(root for root in COMPONENT_ROOTS if component.startswith(root))
    relative = nuxt_relative(component[len(root):])
    stem = relative.rsplit('/', 1)[-1].removesuffix('.vue').removesuffix('.client')
    prefix = ''.join(part[:1].upper() + part[1:] for part in relative.split('/')[:-1])
    return {stem, prefix + stem}


def mentions(text: str, names: set[str]) -> bool:
    return any(re.search(rf'(?<![\w-]){re.escape(name)}(?![\w-])', text) for name in names)


def story_component(path: str, source: str) -> str | None:
    meta = META_COMPONENT.search(source)
    if not meta:
        return None
    for match in DEFAULT_VUE_IMPORT.finditer(source):
        if match.group(1) == meta.group(1):
            return resolve_specifier(path, match.group(3))
    return None


def dependencies(snapshot: dict[str, str]) -> set[str]:
    names = set()
    for path in MANIFESTS:
        data = json.loads(snapshot.get(path, '{}'))
        for field in ('dependencies', 'devDependencies', 'peerDependencies', 'optionalDependencies'):
            names.update(data.get(field, {}))
    return names


def dependency_versions(snapshot: dict[str, str]) -> dict[str, str]:
    versions = {}
    for path in MANIFESTS:
        data = json.loads(snapshot.get(path, '{}'))
        for field in ('dependencies', 'devDependencies', 'peerDependencies', 'optionalDependencies'):
            versions.update(data.get(field, {}))
    return versions


def normalize(name: str) -> str:
    return name.replace('-', '').lower()


def legacy_names(snapshot: dict[str, str]) -> set[str]:
    names = set()
    for path, source in snapshot.items():
        if not path.startswith(LEGACY):
            continue
        if path.endswith('.vue'):
            names.add(Path(path).stem)
        if path.endswith('/index.ts'):
            names.update(re.findall(r'\bdefault\s+as\s+(\w+)', source))
    return {normalize(prefix + name) for name in names for prefix in ('', 'Ui', 'Lazy', 'LazyUi')}


def package_name(specifier: str) -> str:
    parts = specifier.split('/')
    return '/'.join(parts[:2]) if specifier.startswith('@') else parts[0]


def findings(path: str, source: str, names: set[str], allowed: set[str], has_ui: bool) -> Counter:
    # ponytail: text patterns cover normal imports/templates, not arbitrary TS/Vue
    # expressions. Use compiler ASTs if dynamic aliases become a recurring gap.
    source = COMMENTS.sub('', source)
    result: Counter = Counter()
    chart_adapter = path.startswith(CHARTS)
    # Template attribute values such as date-from must not be parsed as imports.
    scriptless = re.sub(r'<script\b[^>]*>[\s\S]*?</script\s*>', '', source, flags=re.I) if path.endswith('.vue') else ''
    import_source = re.sub(r'<template\b[^>]*>[\s\S]*</template\s*>', '', source, flags=re.I) if path.endswith('.vue') else source
    if path.endswith('.vue'):
        # Inline SFC blocks may put an import immediately after the opening
        # tag. Replace block tags with boundaries so static imports retain the
        # same line-oriented guard used for ordinary TypeScript files.
        import_source = re.sub(r'</?(?:script|style)\b[^>]*>', '\n', import_source, flags=re.I)
    for match in IMPORTS.finditer(import_source):
        specifier = match.group(2)
        resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), specifier))
        if package_name(specifier) in RETIRED_PACKAGES:
            result['retired runtime import: ' + specifier] += 1
        elif MOCK_FIXTURE_PATH.search(specifier):
            result['runtime mock/fixture import: ' + specifier] += 1
        elif ('components/ui/' in specifier or specifier.endswith('components/ui')
                or resolved.startswith(LEGACY) or resolved == LEGACY.rstrip('/')
                or package_name(specifier) in {'vue-sonner', 'shadcn-nuxt'}
                or (package_name(specifier) == 'reka-ui' and not chart_adapter)):
            result['legacy import: ' + specifier] += 1
        elif resolved in RETIRED_CSS:
            result['retired stylesheet import: ' + specifier] += 1
        elif not specifier.startswith(('.', '#', '~/', '@/', '/', 'node:')):
            package = package_name(specifier)
            if package not in allowed:
                result['unreviewed import: ' + package] += 1
            if package == '@nuxt/ui' and not has_ui:
                result['Nuxt UI is not declared in apps/web/package.json'] += 1

    # Nuxt auto-imported legacy components and explicit #components aliases.
    tags = re.findall(r'<([A-Z][\w-]*|[a-z][\w]*-[\w-]+)\b', scriptless if path.endswith('.vue') else source)
    for group in re.findall(r'''(?:import|export)\s*\{([^}]+)\}\s*from\s*['"]#components['"]''', source):
        tags.extend(re.findall(r'\b\w+\b', group))
    tags.extend(re.findall(r'''resolveComponent\(\s*['"]([\w-]+)['"]''', source))
    tags.extend(re.findall(r''':is\s*=\s*["']\s*["']([\w-]+)["']\s*["']''', source))
    for name in tags:
        normalized_name = normalize(name)
        # Chart adapters are specialist rendering files, and the shared
        # dashboard is their explicit consumer. Their imported Chart* names
        # are not legacy UI controls even though the historical snapshot used
        # the same identifiers under components/ui/chart.
        if normalized_name in names and not (
            normalized_name in CHART_IDENTIFIERS
            and (chart_adapter or path == APP + 'components/shared/data/DashboardChart.client.vue')
        ):
            result['legacy component: ' + normalized_name] += 1
        if re.match(r'^(?:Lazy)?U[A-Z]|^(?:lazy-)?u-', name) and not has_ui:
            result['Nuxt UI is not declared in apps/web/package.json'] += 1

    if path not in THEME_OWNERS:
        for pattern, label in (
            (r':root\b|@font-face\b', 'local root/font theme'),
            (r'(?:[:\[]\s*)#[\da-fA-F]{3,8}\b', 'literal hex color'),
            (r'\b(?:bg|text|border|ring|fill|stroke|shadow)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3}\b', 'palette color outside theme'),
        ):
            for match in re.finditer(pattern, source):
                result[label + ': ' + match.group()] += 1
    return result


def story_errors(current: dict[str, str]) -> list[str]:
    errors = []
    covered = set()
    for path, source in sorted(current.items()):
        if source_file(path) and path.startswith(APP_SOURCES):
            for match in IMPORTS.finditer(COMMENTS.sub('', source)):
                target = resolve_specifier(path, match.group(2))
                if target and target.startswith(('apps/web/stories', 'apps/web/.storybook')):
                    errors.append(path + ': app code must not import Storybook files')
                    break
        if not story_file(path):
            continue
        if path.endswith('.vue'):
            errors.append(path + ': Storybook renders real components; no .vue files in stories')
            continue
        # Strip comments from story source before checking for imports and context
        story_source = COMMENTS.sub('', source)
        for match in IMPORTS.finditer(story_source):
            target = resolve_specifier(path, match.group(2))
            if target and target.endswith('.vue') and not target.startswith(COMPONENT_ROOTS):
                errors.append(path + ': stories import components only from apps/web/app/components, packages/ui/app/components or packages/commercial-ui/app/components')
                break
        component = story_component(path, story_source)
        if not component or not component.startswith(COMPONENT_ROOTS):
            continue
        covered.add(component)
        refs = [match.group(2) for match in STORY_CONTEXT.finditer(story_source)]
        if not refs:
            errors.append(path + ': story needs storyContext(<file:line> or unused)')
        for ref in refs:
            if ref == 'unused':
                continue
            file, _, line = ref.rpartition(':')
            if not line.isdigit() or file not in current or not mentions(current[file], component_names(component)):
                errors.append(f'{path}: storyContext {ref} does not point at a real usage of {component}')
    for component in STORYBOOK_COMPONENTS:
        if component not in current:
            errors.append(component + ': listed Storybook component does not exist')
        elif component not in covered:
            errors.append(component + ': component needs a story')
    return errors


def story_warnings(current: dict[str, str]) -> list[str]:
    warnings = []
    for path, source in sorted(current.items()):
        if not story_file(path) or path.endswith('.vue'):
            continue
        # Strip comments from story source before checking for context and component
        story_source = COMMENTS.sub('', source)
        component = story_component(path, story_source)
        if not component or not component.startswith(COMPONENT_ROOTS):
            continue
        for match in STORY_CONTEXT.finditer(story_source):
            file, _, line = match.group(2).rpartition(':')
            if file not in current or not line.isdigit():
                continue
            lines = current[file].splitlines()
            number = int(line)
            if not 1 <= number <= len(lines) or not mentions(lines[number - 1], component_names(component)):
                warnings.append(f'{path}: update storyContext {match.group(2)}; that line no longer uses the component')
    return warnings


# Patterns the 2026-09-14 unification retired. Each has one shared replacement
# (DESIGN.md §6), so a new occurrence is drift, not a design choice.
RETIRED_PATTERNS = (
    (re.compile(r'(?<![\w-])(?:text-muted-foreground|bg-muted-foreground|border-border|text-destructive|ring-ring|divide-border|bg-card|text-foreground|bg-background)(?![\w-])'),
     'retired shadcn colour class; use Nuxt UI tokens (text-muted, border-default, text-error, bg-default)'),
    (re.compile(r'shadow-\[inset'), 'hand-built tab underline; use routeTabClass/sectionTabsUi from utils/sectionTabs.ts'),
    (re.compile(r'(?<![\w-])(?:size|text)-\[\d+(?:\.\d+)?px\]'), 'arbitrary size or font size; use the Tailwind scale'),
    (re.compile(r'(?<![\w-])prose(?:-(?:sm|base|lg))?(?![\w-])'), 'prose classes have no plugin; render stored HTML with SharedRichText'),
    (re.compile(r'\bv-html='), 'raw v-html; render stored HTML with SharedRichText'),
    (re.compile(r'text-sm font-medium leading-none'), 'hand-built field label; use UFormField'),
    # RTL is the default direction (CLAUDE.md), so a physical edge is a defect, not a style.
    (re.compile(r'(?<![\w-])(?:ml|mr|pl|pr)-(?:\d|px|auto|\[)'
                r'|(?<![\w-])(?:left|right)-(?:\d|px|full|auto|\[)'
                r'|(?<![\w-])text-(?:left|right)(?![\w-])'),
     'physical property; use the logical form (ms-/me-/ps-/pe-/start-/end-/text-start)'),
    (re.compile(r'(?<![\w-])liwan-(?:input|toolbar|panel)(?![\w-])'),
     'retired pre-unification class; use the Nuxt UI primitive'),
)
RETIRED_PATTERN_OWNERS = {component_file('shared/form/RichText.vue')}


def retired_pattern_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not path.startswith(APP_SOURCES) or '/__tests__/' in path or path in RETIRED_PATTERN_OWNERS:
            continue
        if not path.endswith(('.vue', '.ts')):
            continue
        text = COMMENTS.sub('', source)
        for pattern, reason in RETIRED_PATTERNS:
            count = len(pattern.findall(text))
            if count:
                errors.append(f'{path}: {reason} (+{count})')
    return errors


# Nuxt flattens every export under composables/ and utils/ into one namespace and
# derives one component name per file. A name claimed twice is resolved silently:
# the bundler keeps one definition and drops the other, so a caller can get the
# wrong implementation with no error anywhere, and `nuxt prepare` only warns.
DECLARATION = re.compile(
    r'^export\s+(?:declare\s+)?(?:async\s+)?(?:function|const|let|var|class|type|interface|enum)\s+([A-Za-z_$][\w$]*)',
    re.M)
NAMED_BLOCK = re.compile(r'^export\s+(?:type\s+)?\{([^}]*)\}', re.M)
IDENTIFIER = re.compile(r'^[A-Za-z_$][\w$]*$')


def exported_names(source: str) -> list[str]:
    names = [match.group(1) for match in DECLARATION.finditer(source)]
    for match in NAMED_BLOCK.finditer(source):
        for clause in match.group(1).split(','):
            # `export { a as b }` publishes `b`; a bare `export { a }` publishes `a`.
            published = re.split(r'\sas\s', clause)[-1].replace('type', '').strip()
            if published != 'default' and IDENTIFIER.match(published):
                names.append(published)
    return names


def auto_import_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for scope in NUXT_SCOPES:
        owners: dict[str, set[str]] = {}
        for path, source in sorted(current.items()):
            if path.startswith(tuple(root + folder for root in scope for folder in ('composables/', 'utils/'))) and path.endswith('.ts'):
                for name in exported_names(source):
                    owners.setdefault(name, set()).add(path)
        errors.extend(f'{name}: auto-imported name has {len(files)} owners ({" + ".join(sorted(files))}); '
                      'rename it, or give it one owner and import it explicitly'
                      for name, files in sorted(owners.items()) if len(files) > 1)
        components: dict[str, list[str]] = {}
        for path in sorted(current):
            root = next((root + 'components/' for root in scope if path.startswith(root + 'components/')), None)
            if root and path.endswith(('.vue', '.ts')):
                # Nuxt joins the directory segments and the basename, ignoring case.
                stem = nuxt_relative(path[len(root):]).rsplit('.', 1)[0]
                components.setdefault(stem.replace('/', '-').lower(), []).append(path)
        errors.extend(f'{name}: component name is claimed by {" + ".join(sorted(files))}; '
                      'a non-component helper belongs in app/utils'
                      for name, files in sorted(components.items()) if len(files) > 1)
    # The layers belong to both scopes, so a clash inside a layer is found once per scope.
    return list(dict.fromkeys(errors))


# DESIGN.md §5 lists the approved dialogs and drawers. Records and edits are routed pages.
OVERLAY_TAG = re.compile(
    r'</?(?:(?:Lazy)?(?:Dialog|AlertDialog|Sheet|Drawer|CommandDialog|UModal|USlideover|UDialog)'
    r'|(?:lazy-)?u-(?:modal|slideover|dialog))(?=[\s>/])'
)
OVERLAY_IMPORT = re.compile(r'components/ui/(?:dialog|alert-dialog|sheet|drawer)(?:["\'/]|$)'
                            r'|components/ui/command/CommandDialog(?:\.vue)?["\']')
NATIVE_POPUP = re.compile(r'(?:\bwindow\s*\.\s*)?\b(?:alert|confirm|prompt)\s*\(')
SEARCH_OVERLAY_OWNER = COMPONENTS + 'shell/GlobalSearch.vue'
OVERLAY_OWNERS = {
    SEARCH_OVERLAY_OWNER,
    COMPONENTS + 'shell/AppDrawer.vue',
    COMPONENTS + 'setup/SetupWizardModal.vue',
    COMPONENTS + 'crm/opportunity/CrmOpportunityMoveSheet.vue',
    UI_COMPONENTS + 'shared/layout/CreatePanel.vue',
    UI_COMPONENTS + 'shared/form/UnsavedChanges.vue',
    VENDOR_ADMIN_COMPONENTS + 'AdminMobileNav.vue',
}
OVERLAY_ROOTS = (PAGES, LAYOUTS, *COMPONENT_ROOTS)


def overlay_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not path.startswith(OVERLAY_ROOTS) or not path.endswith(('.vue', '.ts')):
            continue
        text = COMMENTS.sub('', source)
        if path not in OVERLAY_OWNERS:
            if OVERLAY_TAG.search(text):
                errors.append(path + ': business dialog overlay; a record or form is a routed page')
            if OVERLAY_IMPORT.search(text):
                errors.append(path + ': overlay primitive import; a record or form is a routed page')
        if NATIVE_POPUP.search(text):
            errors.append(path + ': native alert/confirm/prompt; use SharedInlineConfirm')
    return errors


# Tasmim Plan 3: UCommandPalette (and Nuxt UI's two palette wrappers, UDashboardSearch and UContentSearch) render only in the approved search overlay, and no component
# registers Nuxt UI defineShortcuts beside the shell keymap (packages/ui/app/composables/shortcuts/keymap.ts).
COMMAND_PALETTE_TAG = re.compile(r'<(?:Lazy|lazy-)?(?:UCommandPalette|u-command-palette|UDashboardSearch|u-dashboard-search|UContentSearch|u-content-search)[\s>/]')
DEFINE_SHORTCUTS = re.compile(r'\bdefineShortcuts\s*\(')


def keyboard_layer_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not path.startswith(APP_SOURCES) or not path.endswith(('.vue', '.ts')) or '/__tests__/' in path:
            continue
        text = COMMENTS.sub('', source)
        if path != SEARCH_OVERLAY_OWNER and COMMAND_PALETTE_TAG.search(text):
            errors.append(path + ': a command palette (UCommandPalette, UDashboardSearch, UContentSearch) renders only in the header palette (shell/GlobalSearch.vue)')
        if DEFINE_SHORTCUTS.search(text):
            errors.append(path + ': defineShortcuts bypasses the shell keymap; use composables/shortcuts/keymap.ts')
    return errors


# Components render with Nuxt UI's stock recipes; the z-index tokens are the one
# shell exception.
CUSTOM_RECIPE = re.compile(r'liwan-ui-(?!z-)[a-z-]+|liwan-elevation-\d|data-liwan-reference-detail|--liwan-ui-progress')


def recipe_errors(current: dict[str, str]) -> list[str]:
    return [path + ': custom component recipe; use the Nuxt UI primitive and its utilities'
            for path, source in sorted(current.items())
            if path.startswith((*APP_SOURCES, STORIES)) and path.endswith(('.vue', '.ts'))
            and CUSTOM_RECIPE.search(COMMENTS.sub('', source))]


def whole_tree(current: dict[str, str]) -> bool:
    """Whether the snapshot is a full app tree rather than a few files.

    A rule that requires content to be present ("every page has a shell", "the
    token sheet defines the brand ramp") says nothing about a partial snapshot,
    and would otherwise report every file the caller simply did not pass.
    """
    return APP + 'app.vue' in current


# The theme inputs are the brand primary, the stone neutral, LiwanOS ink and charcoal,
# the official --ui-radius token, the Arabic font and the light/dark modes (DESIGN.md).
ALLOWED_RECIPE_KEYS = frozenset((
    'colors', 'button', 'input', 'inputNumber', 'textarea', 'select', 'selectMenu', 'card', 'table', 'badge',
    'tabs', 'progress', 'avatar', 'dropdownMenu', 'popover', 'tooltip', 'slideover', 'modal', 'checkbox',
    'switch', 'formField', 'tv', 'contextMenu', 'toast', 'alert', 'pageCard', 'listbox', 'fileUpload', 'inputMenu',
    'inputTags', 'inputDate', 'inputTime', 'icons',
))
BRAND_COLORS = re.compile(r"colors:\s*\{\s*primary:\s*'brand',\s*neutral:\s*'stone'\s*\}")
REQUIRED_TOKENS = ('--color-brand-500', 'IBM Plex Sans Arabic', '--liwan-sand', '.dark')
RETIRED_TOKENS = (
    '--liwan-radius', '--elevation-1', '--content-shadow', '--radius:', ':root.cream',
    '--liwan-midnight', '--liwan-lime',
)


def theme_errors(current: dict[str, str]) -> list[str]:
    errors = []
    config = current.get(UI + 'app.config.ts', '')
    tokens = current.get(UI + 'assets/css/tokens.css', '')
    components = current.get(UI + 'assets/css/components.css', '')
    shell = current.get(UI + 'assets/css/shell.css', '')
    complete = whole_tree(current)
    if complete:
        if not BRAND_COLORS.search(config):
            errors.append(UI + "app.config.ts: theme colors must stay { primary: 'brand', neutral: 'stone' }")
        for key in re.findall(r'^\s{4}([a-zA-Z]+):', config, re.M):
            if key not in ALLOWED_RECIPE_KEYS:
                errors.append(f'{UI}app.config.ts: undocumented theme recipe key {key}')
    if complete:
        for token in REQUIRED_TOKENS:
            if token not in tokens:
                errors.append(f'{UI}assets/css/tokens.css: missing theme input {token}')
        if not re.search(r'--ui-radius:\s*0\.571429rem', tokens):
            errors.append(f'{UI}assets/css/tokens.css: --ui-radius is the one official radius token (8px base: sm 8px, md 12px)')
    for token in RETIRED_TOKENS:
        if token in tokens:
            errors.append(f'{UI}assets/css/tokens.css: retired token {token}')
    if re.search(r'\.liwan-ui-|\.liwan-elevation-|data-liwan-reference-detail', components):
        errors.append(f'{UI}assets/css/components.css: component recipes belong to Nuxt UI, not this sheet')
    if 'content-shadow' in shell:
        errors.append(f'{UI}assets/css/shell.css: retired content-shadow')
    return errors


# Every internal page sits in one of the approved shells and fills the workspace
# (owner decision 2026-11-04): no page width band and no ad-hoc max-width utility.
# Equal-weight content tiles on the one shared auto grid.
PAGE_SHELLS = ('SharedPageContainer', 'SharedCreatePanel', 'SharedSettingsPage',
               'ChatWorkspace', 'InboxWorkspace', 'TaskDetailPage',
               # Application-owned reusable pages compose the approved shared shells.
               'HrLeaveList', 'HrLeaveRecord', 'RequestCreate', 'RequestRecord', 'RequestEdit',
               # The Plan 4 page templates are shells themselves (each wraps SharedPageContainer).
               'SharedListPage', 'SharedRecordPage', 'SharedRecordWorkspace', 'SharedDashboardPage', 'SharedTimelineFrame',
               'SharedConversationLayout', 'SharedStandalonePage')
# Route parents that render a list or <NuxtPage /> by route, plus the unshelled
# roots. Each entry is a deliberate exception, not a backlog.
PAGE_SHELL_EXEMPT = frozenset(PAGES + name for name in (
    'index.vue', 'hr/employees/[employeeId]/access.vue', 'meetings.vue',
    'projects.vue', 'hr.vue', 'hr/departments.vue', 'settings/team/users.vue',
    'settings/team/roles.vue', 'settings/apps/projects/catalogs/[resource].vue', 'finance/partners.vue',
))
AD_HOC_WIDTH = re.compile(r'liwan-page-stack[^"\n]*(?:max-w-\[1440px\]|max-w-\[940px\]|max-w-(?:2xl|3xl|4xl|5xl|7xl))'
                          r'|class="[^"]*max-w-(?:3xl|4xl|5xl|7xl)[^"]*"')
AUTO_GRID = re.compile(r'\.liwan-auto-grid\b[^{]*\{[^}]*repeat\((?:var\(--liwan-auto-grid-fill,\s*)?auto-fill')
STATUS_TOKENS = ('--status-success', '--status-warning', '--status-info', '--status-danger',
                 '--status-danger-foreground', '--unread-count-foreground', '.liwan-status-text-warning',
                 '.liwan-unread-count')


def page_shell_errors(current: dict[str, str]) -> list[str]:
    errors = []
    complete = whole_tree(current)
    for path, source in sorted(current.items()):
        if not path.startswith(PAGES) or not path.endswith('.vue'):
            continue
        if complete and path not in PAGE_SHELL_EXEMPT and not any(shell in source for shell in PAGE_SHELLS):
            errors.append(path + ': page needs one of the approved shells (' + ', '.join(PAGE_SHELLS) + ')')
        if AD_HOC_WIDTH.search(source):
            errors.append(path + ': ad-hoc page max-width; shell pages fill the workspace')
    if complete:
        layout = current.get(UI + 'assets/css/layout.css', '')
        if 'liwan-page-width-' in layout:
            errors.append(f'{UI}assets/css/layout.css: retired page width band; shell pages fill the workspace')
        if not AUTO_GRID.search(layout):
            errors.append(f'{UI}assets/css/layout.css: missing the shared .liwan-auto-grid rule')
    if complete:
        status = current.get(UI + 'assets/css/components.css', '') + current.get(UI + 'assets/css/tokens.css', '')
        for token in STATUS_TOKENS:
            if token not in status:
                errors.append(f'{UI}assets/css: missing theme-aware status token {token}')
    return errors


# Settings forms (DESIGN.md §6, the settings reference page apps/web/app/pages/settings/company/index.vue). Two drifts the vendor
# AI-billing audit found, each with one shared replacement, so a new occurrence is drift:
# - a currency unit drawn in a text field's `#trailing` slot sits on the reader's end, which in RTL is the left edge where an
#   `ltr` number starts, so the two overlap: use SharedMoneyField (the unit sits beside the box);
# - a field grid locked on two columns on a vendor settings page (`*-settings.vue`): fields tile on the shared auto grid
#   (`liwan-auto-grid liwan-field-grid`); the other vendor forms still carry the old grid and are listed in the rollout;
CURRENCY_TRAILING = re.compile(r"#trailing>\s*<span[^>]*>\s*\{\{\s*t\(['\"][^'\"]*\.sar['\"]")
LOCKED_FIELD_GRID = re.compile(r'(?:sm|md|lg):grid-cols-2')
VENDOR_SETTINGS_PAGE = re.compile(r'^apps/vendor-admin/app/pages/(?:[\w-]+/)*[\w-]*-settings\.vue$')


def settings_form_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not path.startswith(APP_SOURCES) or '/__tests__/' in path or not path.endswith('.vue'):
            continue
        text = COMMENTS.sub('', source)
        if CURRENCY_TRAILING.search(text):
            errors.append(f'{path}: currency unit in a #trailing slot overlaps an ltr number in RTL; use SharedMoneyField')
        if VENDOR_SETTINGS_PAGE.match(path) and LOCKED_FIELD_GRID.search(text):
            errors.append(f'{path}: settings field grid locked on two columns; use "liwan-auto-grid liwan-field-grid"')
    return errors


# A credential or session identifier must never be rendered, and never travel in
# a URL path or query string.
SECRET_RENDER = re.compile(r'\{\{[^}]*\b(?:password|password_hash|session_id|token)\b[^}]*\}\}', re.I)
SECRET_DIFF = re.compile(r'\b(?:before|after)\.(?:password|token|session_id|hash)\b', re.I)
SECRET_IN_URL = re.compile(r'/api/v1/[^"\'`]*password=|query:\s*\{[^}]*password', re.I)


def secret_render_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not path.startswith(APP_SOURCES) or not path.endswith(('.vue', '.ts')):
            continue
        text = COMMENTS.sub('', source)
        if SECRET_RENDER.search(text) or SECRET_DIFF.search(text):
            errors.append(path + ': renders a credential or session identifier')
        if SECRET_IN_URL.search(text):
            errors.append(path + ': credential in a URL path or query string; send it in the body')
    return errors


# The shell owns the one breadcrumb (Tasmim spec 2026-10-11 §5, DESIGN.md §3);
# a page or another component never builds its own trail. Only the owner renders
# the raw UBreadcrumb; the header that mounts it may use <ShellBreadcrumb> only
# (any case, kebab or Pascal).
BREADCRUMB_OWNER = UI_COMPONENTS + 'shell/ShellBreadcrumb.vue'
BREADCRUMB_HEADERS = (COMPONENTS + 'shell/AppTopBar.vue', VENDOR_ADMIN_COMPONENTS + 'AdminHeader.vue')
BREADCRUMB_TAG = re.compile(r'<(?:u|shell)-?breadcrumb\b', re.I)
RAW_BREADCRUMB_TAG = re.compile(r'<u-?breadcrumb\b', re.I)


def breadcrumb_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not (path.startswith((PAGES, LAYOUTS, *COMPONENT_ROOTS)) and path.endswith('.vue')) or path == BREADCRUMB_OWNER:
            continue
        pattern = RAW_BREADCRUMB_TAG if path in BREADCRUMB_HEADERS else BREADCRUMB_TAG
        if pattern.search(COMMENTS.sub('', source)):
            errors.append(path + ': the breadcrumb belongs to shell/ShellBreadcrumb.vue (DESIGN.md)')
    return errors


# Phase7: recipes live in shared sheets and Tailwind utilities.
# Canvas coordinates and tenant colour variables remain data-bound.
STYLE_OWNERS: frozenset[str] = frozenset()


def scoped_style_errors(current: dict[str, str]) -> list[str]:
    return [path + ': new scoped <style> block; use the shared sheets and Tailwind utilities'
            for path, source in sorted(current.items())
            if path.endswith('.vue') and path.startswith((*COMPONENT_ROOTS, PAGES, LAYOUTS))
            and path not in STYLE_OWNERS and '<style' in source]


# A filled secondary button competes with the page's primary action, so chrome
# actions carry a quiet variant instead. Primary is reserved for the single
# solid primary CTA; outline actions use neutral/outline (DESIGN.md §6).
TAG_ATTRS = r'''(?:"[^"]*"|'[^']*'|[^>'"])*'''
BUTTON_TAG = re.compile(rf'<(?:UButton|u-button)(?=[\s>/]){TAG_ATTRS}>', re.S)
SECONDARY_COLOR = re.compile(r'(?<![:\w-])color=["\']secondary["\']')
PRIMARY_COLOR = re.compile(r'(?<![:\w-])color=["\']primary["\']')
BUTTON_COLOR_ATTR = re.compile(r'(?<![\w-])(?::?color=|v-bind\b)')
OUTLINE_VARIANT = re.compile(r'(?<![:\w-])variant=["\']outline["\']')
QUIET_VARIANT = re.compile(r'(?<![:\w-])variant=["\'](?:outline|ghost|soft|subtle|link)["\']')


def button_rank_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not path.startswith(APP_SOURCES) or not path.endswith('.vue') or '/__tests__/' in path:
            continue
        for match in BUTTON_TAG.finditer(COMMENTS.sub('', source)):
            tag = match.group()
            if SECONDARY_COLOR.search(tag) and not QUIET_VARIANT.search(tag):
                errors.append(f'{path}: filled secondary button; a chrome action uses '
                              'outline/ghost/soft/subtle/link')
            if OUTLINE_VARIANT.search(tag) and (PRIMARY_COLOR.search(tag) or not BUTTON_COLOR_ATTR.search(tag)):
                errors.append(f'{path}: primary outline button; reserve primary for solid CTA '
                              'and use color="neutral" variant="outline" (DESIGN.md §6)')
    return errors


# DESIGN.md §1: four named radius steps (rounded-tile, rounded-card/rounded-surface,
# rounded-control, rounded-inner). Raw Tailwind radii (rounded-sm/md/lg/xl/2xl/3xl/[...]) drift.
RAW_RADIUS = re.compile(r'(?<![\w-])rounded-(?:sm|md|lg|xl|2xl|3xl|\[)')


def radius_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not path.startswith(APP_SOURCES) or not path.endswith('.vue') or '/__tests__/' in path:
            continue
        count = len(RAW_RADIUS.findall(COMMENTS.sub('', source)))
        if count:
            errors.append(f'{path}: raw Tailwind radius (rounded-sm/md/lg/xl/2xl/3xl/[...]); use design tokens '
                          f'rounded-inner/rounded-control/rounded-card/rounded-surface/rounded-tile (DESIGN.md §1) (+{count})')
    return errors


# DESIGN.md §6: directional icons flip by reading direction with rtl:rotate-180 or ltr:rotate-180, never scale-x-.
SCALE_X_MIRROR = re.compile(r'(?<![\w-])-?scale-x-')
ICON_TAG = re.compile(rf'<(?:UIcon|u-icon)(?=[\s>/]){TAG_ATTRS}>', re.S)
DIRECTIONAL_ICON = re.compile(r'i-lucide-(?:arrow|chevron)-(?:left|right)(?![\w-])')
DIRECTIONAL_ROTATE = re.compile(r'(?:rtl|ltr):rotate-180\b')


def directional_icon_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not path.startswith(APP_SOURCES) or not path.endswith('.vue') or '/__tests__/' in path:
            continue
        text = COMMENTS.sub('', source)
        scale_count = len(SCALE_X_MIRROR.findall(text))
        if scale_count:
            errors.append(f'{path}: scale-x mirroring; use rtl:rotate-180 or ltr:rotate-180 (DESIGN.md §6) (+{scale_count})')
        for match in ICON_TAG.finditer(text):
            tag = match.group()
            if DIRECTIONAL_ICON.search(tag) and not DIRECTIONAL_ROTATE.search(tag):
                errors.append(f'{path}: directional arrow/chevron UIcon must mirror with rtl:rotate-180 or ltr:rotate-180 (DESIGN.md §6)')
    return errors


# Structured LTR values (email, URL, phone, numbers) stay LTR inside RTL screens.
INPUT_TAG = re.compile(rf'<(?:UInput|u-input)(?=[\s>/]){TAG_ATTRS}>', re.S)
LTR_INPUT_TYPE = re.compile(r'(?<![:\w-])type=["\'](?:email|url|tel|number)["\']')
LTR_INPUT_DIR = re.compile(r'(?<![\w-])(?::dir=|dir=["\']ltr["\'])')


def ltr_input_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not path.startswith(APP_SOURCES) or not path.endswith('.vue') or '/__tests__/' in path:
            continue
        for match in INPUT_TAG.finditer(COMMENTS.sub('', source)):
            tag = match.group()
            if LTR_INPUT_TYPE.search(tag) and not LTR_INPUT_DIR.search(tag):
                errors.append(f'{path}: <UInput type="email|url|tel|number"> must declare dir="ltr" (or :dir=)')
    return errors


# Every application manifest declares routePrefixes so central <title>, data-app identity
# and sidebar active matching work for every route the module owns.
MODULE_MANIFEST = re.compile(r'^apps/web/app/modules/[^/]+/manifest\.ts$')
ROUTE_PREFIXES = re.compile(r'\broutePrefixes\s*:')


def module_manifest_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not MODULE_MANIFEST.match(path):
            continue
        if not ROUTE_PREFIXES.search(uncommented(COMMENTS.sub('', source))):
            errors.append(f'{path}: module manifest must declare routePrefixes')
    return errors


# Arabic UX glossary (DESIGN.md §7): retired or rejected terms in Arabic locale catalogues.
ARABIC_GLOSSARY_FORBIDDEN = (
    (re.compile(r'أخفق|إخفاق'), 'use «تعذّر» instead of «أخفق»/«إخفاق»'),
    (re.compile(r'ميبيبايت|جيبيبايت|كيبيبايت|(?<![A-Za-z])(?:MiB|GiB|KiB)(?![A-Za-z])'),
     'use «ميجابايت»/«جيجابايت»/«كيلوبايت» instead of binary IEC units'),
    (re.compile(r'في الطابور'), 'use «في قائمة الانتظار» or «قيد الانتظار» instead of «في الطابور»'),
    (re.compile(r'صندوق الوارد'), 'use «رسائل العملاء»/«الرسائل» instead of «صندوق الوارد»'),
    (re.compile(r'خطتك'), 'use «باقتك» instead of «خطتك»'),
)


def locale_strings(prefix: str, value: object):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from locale_strings(f'{prefix}.{key}' if prefix else str(key), child)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from locale_strings(f'{prefix}[{index}]', child)
    elif isinstance(value, str):
        yield prefix, value


def arabic_glossary_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not locale_file(path):
            continue
        root = next(root for root in LOCALE_ROOTS if path.startswith(root))
        locale, _, name = path[len(root):].partition('/')
        if locale != 'ar' or '/' in name:
            continue
        try:
            data = json.loads(source)
        except json.JSONDecodeError:
            continue
        for key, text in locale_strings('', data):
            for pattern, guidance in ARABIC_GLOSSARY_FORBIDDEN:
                match = pattern.search(text)
                if match:
                    errors.append(f'{path}: key {key} contains retired Arabic term {match.group()!r}; {guidance} (DESIGN.md §7)')
    return errors


# Arabic declines six plural categories where English has two, so a plural
# message is one key in both catalogues, not one key per category.
PLURAL_CATEGORIES = frozenset(('zero', 'one', 'two', 'few', 'many', 'other'))


def flatten_keys(prefix: str, value: object, out: set[str]) -> None:
    if isinstance(value, dict) and value and set(value) <= PLURAL_CATEGORIES:
        out.add(prefix)
    elif isinstance(value, dict):
        for key, child in value.items():
            flatten_keys(f'{prefix}.{key}' if prefix else str(key), child, out)
    else:
        out.add(prefix)


def locale_parity_errors(current: dict[str, str]) -> list[str]:
    catalogs: dict[str, dict[str, set[str]]] = {}
    errors = []
    for path, source in sorted(current.items()):
        if not locale_file(path):
            continue
        root = next(root for root in LOCALE_ROOTS if path.startswith(root))
        locale, _, name = path[len(root):].partition('/')
        if locale not in ('ar', 'en') or '/' in name:
            continue
        try:
            keys: set[str] = set()
            flatten_keys('', json.loads(source), keys)
        except json.JSONDecodeError as exc:
            errors.append(f'{path}: invalid JSON ({exc.msg} at line {exc.lineno})')
            continue
        catalogs.setdefault((root, name), {})[locale] = keys
    for (root, name), by_locale in sorted(catalogs.items()):
        arabic, english = by_locale.get('ar'), by_locale.get('en')
        if arabic is None or english is None:
            errors.append(f'{root}{name}: needs both an ar and an en catalogue')
            continue
        for key in sorted(arabic - english):
            errors.append(f'{root}en/{name}: missing key {key}')
        for key in sorted(english - arabic):
            errors.append(f'{root}ar/{name}: missing key {key}')
    return errors


# The 2026-09-06 ruling deleted the route-backed sheet: a record is an ordinary
# page. These files and class names are its remains, and a reappearance is the
# regression, whichever file brings it back.
RETIRED_FILES = (
    COMPONENTS + 'pmo/projects/workspace/ProjectRouteHost.vue',
    COMPONENTS + 'pmo/projects/workspace/ProjectRouteModal.vue',
    APP + 'utils/projectOverlayRoute.ts',
)
RETIRED_ARTIFACT = re.compile(r'liwan-sheet-in|liwan-sheet-out|project-overlay-enter|project-overlay-exit'
                              r'|project-sheet-backdrop|liwan-ui-route-sheet|ProjectRouteHost')


def retired_artifact_errors(current: dict[str, str]) -> list[str]:
    errors = [path + ': retired route-sheet file; a record is an ordinary page'
              for path in RETIRED_FILES if path in current]
    errors.extend(path + ': retired route-sheet artifact; a record is an ordinary page'
                  for path, source in sorted(current.items())
                  if path.startswith(APP_SOURCES) and path.endswith(('.vue', '.ts', '.css'))
                  and RETIRED_ARTIFACT.search(COMMENTS.sub('', source)))
    return errors


# HR owns employee records. An account grant, a role assignment, a password
# reset and a reactivation belong to /settings/team/users and /api/v1/admin/users,
# and HR visibility is decided by a capability, never by a role label.
HR_ROOTS = (COMPONENTS + 'hr/', PAGES + 'hr/')
HR_ROLE_BRANCH = re.compile(r'\.value\?\.role\b|\brole\s*===')
LEGACY_HR_ACCESS = re.compile(r'\buse(?:Grant|Update|Revoke)HrAccess\b')


def hr_boundary_errors(current: dict[str, str]) -> list[str]:
    errors = []
    for path, source in sorted(current.items()):
        if not path.startswith(APP_SOURCES) or not path.endswith(('.vue', '.ts')):
            continue
        text = COMMENTS.sub('', source)
        if LEGACY_HR_ACCESS.search(text):
            errors.append(path + ': account grants belong to /api/v1/admin/users, not the HR pillar')
        if path.startswith(HR_ROOTS) and HR_ROLE_BRANCH.search(text):
            errors.append(path + ': HR visibility is decided by a capability, not by a role label')
    return errors


# One list toolbar: a page that offers a search control offers it through
# FilterBar, so filters, the active-filter row and the clear action behave the
# same everywhere. /search is the search surface itself, and the account form
# searches candidates inside a form rather than filtering a list.
SEARCH_CONTROL = re.compile(r'i-lucide-search|name="[a-z-]*search"|t\(\'app\.search\'\)')
TOOLBAR_EXEMPT = frozenset((PAGES + 'search.vue', PAGES + 'settings/team/users/new.vue'))


def toolbar_errors(current: dict[str, str]) -> list[str]:
    if not whole_tree(current):
        return []
    return [path + ': a page search control belongs in FilterBar, with :active-count'
            for path, source in sorted(current.items())
            if path.startswith(PAGES) and path.endswith('.vue') and path not in TOOLBAR_EXEMPT
            and SEARCH_CONTROL.search(source) and 'FilterBar' not in source]


# Tasmim Plan 4 (spec §6): one StatusBadge driven by application tone maps, FilterCard
# folded into FilterBar, and every contract template and state kept in Storybook.
# Every *Badge.vue is rejected except the shared one; list a legitimate one here with a reason.
STATUS_BADGE_OWNER = component_file('shared/data/StatusBadge.vue')
BADGE_FILE = re.compile(r'Badge\.vue$')
BADGE_ALLOWED = frozenset((STATUS_BADGE_OWNER,))
FILTER_CARD_FILES = tuple(root + 'shared/FilterCard.vue' for root in COMPONENT_ROOTS)
FILTER_CARD_TAG = re.compile(r'<(?:Lazy)?(?:Shared)?FilterCard\b|<(?:lazy-)?(?:shared-)?filter-card\b')
CONTRACT_TEMPLATES: tuple[str, ...] = tuple(component_file('shared/' + name + '.vue') for name in (
    'feedback/LoadingSkeleton', 'feedback/ErrorState', 'feedback/ForbiddenState', 'feedback/NotFoundState', 'feedback/EmptyState', 'feedback/PageState',
    'data/StatusBadge', 'data/FilterBar', 'data/InvoiceLines', 'layout/RouteTabs', 'layout/SettingsPage', 'layout/SettingsSaveBar',
    'data/DataTable', 'data/ViewSwitch', 'layout/ListPage', 'layout/RecordPage', 'layout/RecordWorkspace', 'layout/PropertiesPanel', 'layout/PropertyRow', 'layout/RecordSection',
    'layout/CreatePanel', 'layout/FormSection', 'form/UnsavedChanges',
    'layout/DashboardPage', 'data/ChartPanel', 'layout/TimelineFrame', 'layout/ConversationLayout', 'layout/StandalonePage',
))


def template_errors(current: dict[str, str]) -> list[str]:
    # DESIGN.md: no *Badge.vue but the shared one, wherever the file sits (a page or a composable folder too).
    errors = [path + ': one StatusBadge (shared/data/StatusBadge.vue) with an application tone map; no per-app badge'
              for path in sorted(current)
              if path.startswith(APP_SOURCES) and path.endswith('.vue') and BADGE_FILE.search(path) and path not in BADGE_ALLOWED]
    errors.extend(path + ': FilterCard is folded into FilterBar' for path in FILTER_CARD_FILES if path in current)
    errors.extend(path + ': FilterCard is folded into FilterBar; use SharedFilterBar'
                  for path, source in sorted(current.items())
                  if path.startswith(APP_SOURCES) and path.endswith('.vue') and FILTER_CARD_TAG.search(COMMENTS.sub('', source)))
    if whole_tree(current):
        listed = set(STORYBOOK_COMPONENTS)
        errors.extend(path + ': contract template must be listed in STORYBOOK_COMPONENTS'
                      for path in CONTRACT_TEMPLATES if path not in listed)
    return errors


# Every page, its components and its composables stay on the shared templates they were built on. The rows moved here
# from the vitest "source guard" files under apps/web/app/pages/**/__tests__/, which keep only their behaviour tests.
# A row is (target, must contain, must not contain). A target is a path under apps/web/app/, a folder when it ends
# with /, several of either, or (path, regex) for the part of the file the regex first matches; a file without that
# part fails the row. A pattern is a literal or a regex; a comment is not an occurrence. The *Badge.vue file-name
# check of the old finance loops is the rule in template_errors.
PHYSICAL_EDGE = re.compile(r'\b(?:ml|mr|pl|pr|left|right)-\d')
HAND_MADE_RADIUS = re.compile(r'rounded-(md|lg|xl|\[)')
# Hand-made parts a source leaves to the shared templates; each folder forbids the set its rows name.
OWN_TABLE = (re.compile(r'<UTable\b'), re.compile(r'<USkeleton\b'), re.compile(r'v-html'))
RAW_TABLE = (re.compile(r'<UTable\b|<USkeleton\b|<table\b|<UModal\b|v-html'),)
SCOPED_STYLE = (re.compile(r'<style\b'),)
PHONE_HIDE = (re.compile(r'md:hidden'),)
NATIVE_CONFIRM = (re.compile(r'confirm\('),)
HAND_EDGES = (PHYSICAL_EDGE, HAND_MADE_RADIUS)
NO_DELETE = re.compile(r"method: 'DELETE'")
# A settings page shows no KPI strip.
NO_KPI_STRIP = re.compile(r'SharedKpiStrip|kpiToggle')
REPORT_PARTS = RAW_TABLE + SCOPED_STYLE + HAND_EDGES
RECORD_PARTS = REPORT_PARTS + NATIVE_CONFIRM
BANK_PARTS = OWN_TABLE + SCOPED_STYLE + HAND_EDGES
LIST_PARTS = BANK_PARTS + PHONE_HIDE
GOVERNANCE_PARTS = LIST_PARTS + NATIVE_CONFIRM
PARTNER_PARTS = OWN_TABLE + PHONE_HIDE + HAND_EDGES
HR_LIST_PARTS = OWN_TABLE + PHONE_HIDE
HAND_MADE_CARD = re.compile(r'rounded-lg ring ring-default bg-default overflow-hidden')
CARD_CLASS = re.compile(r'<UCard[^>]*rounded-lg ring ring-default bg-default overflow-hidden')
KPI_TOGGLE_PROP = re.compile(r'<SharedListPage[^>]*\bkpi-toggle\b')
OLD_TASK_TABS = re.compile(r'<UTabs\s+:model-value="activeTab"')
DIALOG_TAG = re.compile(r'</?(?:Dialog|AlertDialog|Sheet|Drawer|UModal)\b')
# The parts of a file some rows are about: the line that defines a DataTable column, the opening tag of a notice
# alert, the meeting aside slot and create button, and the remembered-device hop of the sign-in page (through the
# end of that function). A file without the part fails its row.
CALENDAR_CREATE_BUTTON = re.compile(r'<UButton[^>]*data-testid="meeting-calendar-new"[^>]*/>')
ASIDE_SLOT = re.compile(r'<template[^>]*#aside>[\s\S]*?</template>')
REMEMBERED_DEVICE_HOP = re.compile(r'async function rememberedDevice(?:(?!\n}\n)[\s\S])*\n}\n')
SETTINGS_CARD = r'<SharedSettingsCard (?:v-if="[^"]+" )?id="project-[a-z]+"'


def column_line(key: str) -> re.Pattern:
    """The line that defines a DataTable column with this accessor or id."""
    return re.compile(r"^[^\n]*(?:accessorKey|id): '" + re.escape(key) + r"'[^\n]*$", re.M)


def notice_alert(test_id: str) -> re.Pattern:
    """The opening tag of the alert with this test id, self-closing or with children.

    A quoted attribute value is stepped over whole, so a `>` inside one does not end the tag.
    """
    attributes = r'''(?:"[^"]*"|'[^']*'|[^>'"])*?'''
    return re.compile(r'<UAlert' + attributes + 'data-testid="' + re.escape(test_id) + r'"' + attributes + '>')


def before(anchor: str, following: str) -> re.Pattern:
    """The first `anchor` precedes the first `following`; both are regexes.

    The scan may not cross a `following`, so one that comes later does not excuse one that comes first.
    """
    scan = r'(?:(?!' + following + r')[\s\S])*?'
    return re.compile(r'\A' + scan + anchor + scan + following)


def notice_first(test_id: str) -> re.Pattern:
    """The notice alert opens before the first report table."""
    return before(notice_alert(test_id).pattern, r'<SharedDataTable')


# The Zakat disclaimer sits above its result lines; the preset chips sit above the list card.
DISCLAIMER_ABOVE_RESULTS = before(r'<UAlert', r'<MisLinesTable')
CHIPS_ABOVE_LIST_CARD = before(r'<ProjectListChips', r'<SharedListCard>')


# Finance setup records: (route, section component, editor component, manage capability).
FINANCE_RECORDS = (
    ('accounts', 'Accounts', 'AccountEditor', 'accounts.manage'),
    ('journals', 'Journals', 'JournalEditor', 'journals.manage'),
    ('taxes', 'Taxes', 'TaxEditor', 'taxes.manage'),
    ('fiscal-positions', 'FiscalPositions', 'FiscalPositionEditor', 'taxes.manage'),
    ('payment-terms', 'PaymentTerms', 'PaymentTermEditor', 'payment_terms.manage'),
    ('asset-profiles', 'AssetProfiles', 'AssetProfileEditor', 'assets.manage'),
    ('reconcile-models', 'ReconcileModels', 'ReconcileModelEditor', 'bank.manage'),
)
RECORD_LIST_PAGES = tuple(f'pages/settings/apps/finance/{route}/index.vue' for route, _, _, _ in FINANCE_RECORDS)
RECORD_CREATE_PAGES = tuple(f'pages/settings/apps/finance/{route}/new.vue' for route, _, _, _ in FINANCE_RECORDS)
RECORD_EDIT_PAGES = tuple(f'pages/settings/apps/finance/{route}/[id]/edit.vue' for route, _, _, _ in FINANCE_RECORDS)
RECORD_SECTIONS = tuple(f'components/finance/records/{section}Section.vue' for _, section, _, _ in FINANCE_RECORDS)
RECORD_EDITORS = tuple(f'components/finance/records/{editor}.vue' for _, _, editor, _ in FINANCE_RECORDS)
REPORT_TABLES = tuple('components/finance/reports/' + name + '.vue' for name in (
    'TrialBalanceTable', 'GeneralLedgerTable', 'AgedBalanceTable', 'PartnerStatementTable', 'VatTable', 'WithholdingTable',
    'AnalyticTable', 'MisLinesTable', 'CashFlowTable', 'VatReturnTable'))
REPORT_FOOTER_TABLES = tuple(path for path in REPORT_TABLES
                             if not path.endswith(('GeneralLedgerTable.vue', 'MisLinesTable.vue', 'VatReturnTable.vue')))
HR_AREA_PAGES = tuple('pages/hr/' + area + '.vue' for area in ('onboarding', 'offboarding', 'recruitment', 'shifts', 'assets', 'warnings', 'expenses', 'custody'))
HR_CREATE_PAGES = ('pages/hr/employees/new.vue', 'pages/hr/departments/new.vue', 'pages/hr/self/leave/new.vue', 'pages/hr/leave/allocations/new.vue')
HR_FORM_EDGES = (HAND_MADE_RADIUS, re.compile(r'h-\[calc|min-h-\[|min-w-52'), re.compile(r'<SharedFormSection[^>]*(mt-4|space-y-)'),
                 re.compile(r'liwan-auto-grid mt-4'))
BANK_FILES = ('pages/finance/bank/statements/index.vue', 'pages/finance/bank/statements/new.vue', 'pages/finance/bank/statements/[id]/index.vue',
              'pages/finance/bank/statements/[id]/lines/[lineId].vue', 'components/finance/bank/BankStatementList.vue',
              'components/finance/bank/BankStatementForm.vue', 'components/finance/bank/BankStatementBody.vue', 'components/finance/bank/BankStatementAside.vue',
              'components/finance/bank/ReconcileBody.vue', 'components/finance/bank/BankRuleProposalCard.vue', 'components/finance/bank/BankProposalBatch.vue')

# A people search that asks for the customer's own people alone (`deciders` of SharedPersonPicker).
DECIDERS_PICKER = re.compile(r'<SharedPersonPicker\b[^>]*\sdeciders\s')
PAGE_TEMPLATES: tuple[tuple[str | tuple, tuple[str | re.Pattern[str], ...], tuple[str | re.Pattern[str], ...]], ...] = (
    # --- finance setup records: chart of accounts, journals, taxes, payment terms, asset profiles ------------------
    (RECORD_LIST_PAGES, ('<SharedListPage', ':create-to="allowed && canManage ?', 'returnToQuery', '<SharedForbiddenState', "can('finance."),
     RECORD_PARTS + ('<SharedSettingsPage', '<SharedPageHeader')),
    (RECORD_CREATE_PAGES, ('<SharedListPage', 'hide-header', 'background', '<SharedCreatePanel', '<SharedForbiddenState', 'safeReturnTo', "can('finance."),
     RECORD_PARTS),
    (RECORD_EDIT_PAGES, ('<SharedPageContainer', '<SharedPageHeader', '<SharedPageState', '<SharedFormSection', 'panel', '<SharedForbiddenState', 'safeReturnTo',
                         "can('finance."), RECORD_PARTS),
    ('pages/settings/apps/finance/payment-terms/[id]/edit.vue', ('?.shared', 'financeRecords.paymentTerms.sharedReadOnly'), ()),
    ('pages/settings/apps/finance/fiscal-positions/[id]/index.vue',
     ('<SharedRecordPage', '<SharedPropertiesPanel', '<SharedDataTable', '<RecordArchiveConfirm', 'safeReturnTo', "can('finance.taxes.read')"),
     RECORD_PARTS),
    ('components/finance/records/', (), RECORD_PARTS),
    (RECORD_SECTIONS, ('<SharedListCard', 'defineProps<{ background?: boolean }>()', 'useRecordList', '<RecordsFilters', '<SharedDataTable', ' bare', '#mobile-row',
                       '<SharedRowActions', '<SharedStatusBadge', '<SharedListFooter', '<SharedPageState', '<SharedEmptyState', '<RecordArchiveConfirm', 'returnToQuery'),
     ('<SharedRecordSection', re.compile(r'Editor\.vue'))),
    ('components/finance/records/AccountsSection.vue', ("can('finance.accounts.manage')",), ()),
    ('components/finance/records/JournalsSection.vue', ("can('finance.journals.manage')",), ()),
    ('components/finance/records/TaxesSection.vue', ("can('finance.taxes.manage')",), ()),
    ('components/finance/records/FiscalPositionsSection.vue', ("can('finance.taxes.manage')",), ()),
    ('components/finance/records/PaymentTermsSection.vue', ("can('finance.payment_terms.manage')",), ()),
    ('components/finance/records/AssetProfilesSection.vue', ("can('finance.assets.manage')",), ()),
    ('components/finance/records/ReconcileModelsSection.vue', ("can('finance.bank.manage')",), ()),
    ('components/finance/records/RecordsFilters.vue', ('<SharedFilterBar embedded',), ('<SharedFilterBar inline',)),
    (RECORD_EDITORS, ('<SharedUnsavedChanges', '<SharedFormActions', 'color="error" variant="subtle"', 'saveErrorMessage', ':disabled="!hydrated',
                      'app.saveChanges', 'app.create'), ()),
    ('components/finance/records/RecordArchiveConfirm.vue', ('<SharedInlineConfirm',), ()),
    ('components/finance/records/ReconcileModelEditor.vue', ('<PartnerPicker', ':allow="canBookRuleLineTo"', ':error="fieldError('), ()),
    ('composables/finance/useFinanceRecords.ts', (), RECORD_PARTS + (NO_DELETE,)),
    # --- finance settings page: setup checklist, analytic cards, closing, ZATCA, audit and the fiscal cards -----------
    ('pages/settings/apps/finance/index.vue',
     ('<SharedSettingsPage', '<SharedPageHeader', '<SharedRecordSection', '<SharedPropertiesPanel', '<SetupChecklist', '<AnalyticPlansSection',
      '<AnalyticAccountsSection', 'id="analytic"', "shows('analytic')", '<ClosingView', 'id="closing"', "shows('closing')", '<ZatcaView', 'id="zatca"',
      "shows('zatca')", '<SettingsPreviewCard', '<AuditPreview', "shows('audit')", 'id="setup"', '<FiscalSetupCard', '<FiscalHardLockCard',
      '<FinanceCreditLimitCard', "shows('credit-limits')", ':can-edit="settings.data.value.can_manage"',
      "const canManage = computed(() => can('finance.setup.manage'))", ':can-edit="canManage"', ':key="financeSetupScopeToken(fiscalScope)"'),
     GOVERNANCE_PARTS + (NO_KPI_STRIP, '<SharedCreatePanel', 'SharedModal', '/settings/apps/finance/fiscal', 'id="credit-limits"')),
    # --- finance analytic plans and cost centers --------------------------------------------------------------
    ('components/finance/analytic/', (), RECORD_PARTS + ('SharedKpiStrip',)),
    ('components/finance/analytic/AnalyticPlansSection.vue',
     ('<SharedRecordSection variant="list"', '<SharedRowActions', '<SharedPageState', '<SharedEmptyState', 'canWritePlan(can', 'mustChooseParent(can)',
      '/settings/apps/finance/analytic-plans/new', '/edit'),
     ('AnalyticPlanEditor',)),
    (('components/finance/analytic/AnalyticPlanEditor.vue', 'components/finance/analytic/AnalyticAccountEditor.vue'),
     ('color="error" variant="subtle"', 'saveErrorMessage', ':disabled="!hydrated', '<SharedUnsavedChanges', '<SharedFormActions'), ()),
    ('components/finance/analytic/AnalyticAccountsSection.vue',
     ('<SharedRecordSection variant="flat"', '<SharedListCard', 'useRouteListFilters', '<SharedFilterBar embedded', '<SharedDataTable', ' bare', '#mobile-row',
      '<SharedRowActions', '<SharedStatusBadge', '<SharedListFooter', '<SharedPageState', '<SharedEmptyState', "can('finance.analytic.manage')",
      '/settings/apps/finance/analytic-accounts/new', '/edit'),
     ('AnalyticAccountEditor',)),
    ('components/finance/analytic/AnalyticArchiveConfirm.vue', ('<SharedInlineConfirm',), ()),
    ('pages/settings/apps/finance/analytic-plans/new.vue',
     ('<SharedCreatePanel', '<AnalyticPlanEditor', '<SharedForbiddenState', "can('finance.analytic.manage')", "can('finance.analytic.read')", 'safeReturnTo'),
     RECORD_PARTS + ('SharedKpiStrip',)),
    ('pages/settings/apps/finance/analytic-plans/[id]/edit.vue',
     ('<SharedPageContainer', '<SharedPageHeader', '<SharedFormSection', 'panel', '<AnalyticPlanEditor', '<SharedForbiddenState', 'canWritePlan(can',
      'useFinanceAnalyticPlan', 'safeReturnTo'),
     RECORD_PARTS + ('SharedKpiStrip',)),
    ('pages/settings/apps/finance/analytic-accounts/new.vue',
     ('<SharedCreatePanel', '<AnalyticAccountEditor', '<SharedForbiddenState', "can('finance.analytic.manage')", "can('finance.analytic.read')", 'safeReturnTo'),
     RECORD_PARTS + ('SharedKpiStrip',)),
    ('pages/settings/apps/finance/analytic-accounts/[id]/edit.vue',
     ('<SharedPageContainer', '<SharedPageHeader', '<SharedFormSection', 'panel', '<AnalyticAccountEditor', '<SharedForbiddenState',
      "can('finance.analytic.manage')", 'useFinanceAnalyticAccount', 'safeReturnTo'),
     RECORD_PARTS + ('SharedKpiStrip',)),
    ('composables/finance/useFinanceAnalytic.ts', (), RECORD_PARTS + (NO_DELETE,)),
    # --- finance fiscal year: an inline card of the setup page, never a screen or a dialog of its own ---------------
    ('components/finance/FiscalSetupCard.vue',
     ('id="setup-fiscal"', 'data-testid="finance-setup-fiscal"', '<SharedSettingsCard', 'useSettingsForm', '@save="submit"', ':disabled="locked"',
      '!props.canEdit', 'FINANCE_FISCAL_LOCK_FIELDS', '<SharedDateField', 'v-model="draft[field]"',
      'financeFiscalDelta(values, financeFiscalDraftFromValues(latest.fiscal))', 'if (!delta) return latest', 'saveFiscal({ delta, scope: props.scope })',
      'sameFinanceSetupScope(props.scope, readScope())', 'onBeforeRouteLeave(() => !state.value.saving)'),
     ('<SharedCreatePanel', 'SharedModal', '/settings/apps/finance/fiscal', '<SharedPropertiesPanel', '<SharedFormActions', ':min-value=', 'hard_lock_date',
      'company_id')),
    ('components/finance/FiscalHardLockCard.vue',
     ('id="setup-hard-lock"', '<SharedInlineConfirm', 'v-model="acknowledged"', ':disabled="!acknowledged"', ':max-value="today"', ':min-value="current"',
      'useLockFinanceFiscal'),
     ('SharedModal', 'UModal', 'company_id')),
    ('components/finance/settings/FinanceBankReconcileCard.vue',
     ('<SharedSettingsList', 'id="bank-reconcile"', '<SharedInlineConfirm', 'auto_match_scope', 'revision: props.settings.revision', 'app.settingsConflict'),
     ('<SharedCreatePanel', '<UModal', 'SharedModal')),
    ('components/finance/settings/FinanceCreditLimitCard.vue',
     ('<SharedSettingsCard', 'id="credit-limits"', '<SharedOptionCards', '<SharedMoneyField', ':can-edit="canEdit"', 'fieldErrors', '@save="saveChanges"',
      'credit_limit_mode', 'account_default_credit_limit'),
     ('<SharedCreatePanel', '<UModal', '<USlideover', 'policy_inherited', 'policy_read_only')),
    ('composables/finance/useFinanceSetup.ts',
     ("'/api/v1/finance/setup/fiscal/lock'", 'confirm: true', 'financeExpectedContextHeaders(request.scope)', 'sameFinanceSetupScope(request.scope, scope.value)'),
     ('company_id', re.compile(r'tenant|authority', re.I))),
    # --- finance partners --------------------------------------------------------------------------------------
    ('pages/finance/index.vue', ('<SharedListPage', 'kpi-toggle', '<SharedKpiStrip', '<SharedRecordSection', '<SharedPageState'), PARTNER_PARTS),
    ('pages/finance/partners/index.vue',
     ('<SharedListPage', 'create-test-id="finance-partner-new"', ':tags="headerTags"', "kind: 'count'", '<SharedListCard', '<SharedListFooter', 'embedded',
      '<SharedFilterChoice', '<SharedSegmentedControl', '<SharedInlineConfirm', '<SharedEmptyState', "can('finance.partners.manage')"),
     PARTNER_PARTS),
    ('pages/finance/partners/[partnerId].vue',
     ('<SharedRecordPage', '<SharedIdentityCard', '<SharedInlineConfirm', '<SharedRowActions', ':tags="headerTags"', "kind: 'category'", '#aside',
      "can('finance.partners.manage')", '<PartnerCreditLimitSection', 'canReadCreditLimit', "can('finance.setup.read')"),
     ()),
    ('pages/finance/partners/[partnerId]/edit.vue', ('<PartnerForm', ':back-to="backTo"', '<SharedPageContainer'), ()),
    ('pages/finance/partners/[partnerId]/credit-limit.vue',
     ('<SharedPageContainer', '<SharedPageHeader', '<SharedPageState', '<SharedForbiddenState', '<PartnerCreditLimitForm', 'const canRead = computed',
      "can('finance.partners.read') && can('finance.setup.read')", 'recordParentTo', 'validId'),
     ('<SharedCreatePanel', '<USlideover', '<UModal', 'SharedModal', 'company_id')),
    ('components/finance/PartnerCreditLimitSection.vue',
     ('<SharedRecordSection', '<SharedPropertiesPanel', '<SharedPropertyRow', 'can_manage', 'data-testid="finance-partner-credit-limit-edit"', 'status === 404'),
     ('<SharedCreatePanel', '<UModal', '<USlideover')),
    ('components/finance/PartnerCreditLimitForm.vue',
     ('<SharedUnsavedChanges', '<SharedFormSection', 'panel', '<SharedFormActions', '<SharedOptionCards', '<SharedMoneyField', 'record.value.can_manage',
      'buildCreditLimitPatch', 'isCreditLimitConflict', 'partnerCreditLimitFailure'),
     ('<SharedCreatePanel', '<UModal', '<USlideover')),
    ('composables/finance/useFinancePartnerCreditLimit.ts',
     ('financePartnerCreditLimitKeys', 'financeSetupScopeToken', 'FinancePartnerCreditLimitSchema', 'FinancePartnerCreditLimitPatchSchema', 'useFinanceSetupScope',
      'invalidateQueries'),
     ('company_id', 'tenant')),
    ('pages/finance/partners/new.vue', ('<SharedCreatePanel', "can('finance.partners.manage')"), ()),
    ('pages/finance/partners.vue', ("'/finance/partners/new'", '<PartnerList v-if="isCreateRoute" />'), ()),
    ('components/finance/PartnerTable.vue', ('<SharedDataTable', ' bare', '#mobile-row', '<SharedRowActions', '<SharedStatusBadge'), PARTNER_PARTS),
    ('components/finance/PartnerProperties.vue', ('<SharedPropertiesPanel', '<SharedPropertyRow'), ()),
    ('components/finance/PartnerForm.vue', ('<SharedFormSection panel', '<SharedFormActions', '<SharedUnsavedChanges'), PARTNER_PARTS),
    ('components/finance/DraftDocumentList.vue', (), PARTNER_PARTS),
    ('components/finance/SetupChecklist.vue', ('<SharedChecklist',), ()),
    # --- finance reports ---------------------------------------------------------------------------------------
    ('pages/finance/reports/[report].vue', ('<ReportView', '<SharedNotFoundState', 'reportSlug'), REPORT_PARTS),
    ('components/finance/reports/ReportView.vue',
     ('<SharedListPage', 'kpi-toggle', '<SharedKpiStrip', 'kpisShown', '<SharedListCard', '<SharedPageState', '<SharedForbiddenState', '<SharedEmptyState',
      '<SharedListFooter', 'useRouteListFilters', 'can(config.value.capability)', '<BudgetVarianceTable', 'financeReports.pickBudget', 'REPORTS[props.slug]',
      '<TrialBalanceTable', '<GeneralLedgerTable', '<AgedBalanceTable', '<PartnerStatementTable', '<VatTable', '<WithholdingTable', '<AnalyticTable',
      '<MisLinesTable', '<CashFlowTable', '<VatReturnTable'),
     REPORT_PARTS),
    ('components/finance/reports/ReportFilters.vue',
     ('<SharedFilterBar embedded', '<SharedDateField', '<SharedSegmentedControl', '<PartnerPicker', 'finance-report-plan', 'finance-report-budget'), REPORT_PARTS),
    (REPORT_TABLES, ('<SharedDataTable bare', '#mobile-row', 'amountColumn', 'Money'), REPORT_PARTS),
    (REPORT_FOOTER_TABLES, ('#footer',), ()),
    ('components/finance/reports/ZakatBaseTable.vue',
     ('<UAlert', 'color="warning"', 'variant="subtle"', 'financeReports.zakat.disclaimerBody', '<MisLinesTable', '<ZakatAdjustments', '<ZakatReview',
      DISCLAIMER_ABOVE_RESULTS),
     REPORT_PARTS + (re.compile(r'v-if='), 'report.disclaimer')),
    ('components/finance/reports/ZakatAdjustments.vue', ("can('finance.zakat.manage')", '<SharedInlineConfirm'), REPORT_PARTS),
    ('components/finance/reports/ZakatReview.vue', ("can('finance.zakat.review')",), REPORT_PARTS),
    ('components/finance/reports/VatReturnTable.vue', ('<VatReturnItems', notice_first('finance-vat-return-notice')), ()),
    (('components/finance/reports/VatReturnTable.vue', notice_alert('finance-vat-return-notice')), (), (re.compile(r'v-if='),)),
    ('components/finance/reports/CashFlowTable.vue', (notice_first('finance-cash-flow-notice'),), ()),
    (('components/finance/reports/CashFlowTable.vue', notice_alert('finance-cash-flow-notice')), (), (re.compile(r'v-if='),)),
    ('components/finance/reports/VatReturnItems.vue', (), REPORT_PARTS),
    ('composables/finance/useFinanceZakat.ts', (), REPORT_PARTS),
    # The cost center report belongs to the analytic guards as well as the report ones.
    ('components/finance/reports/AnalyticTable.vue', ('accountToggleTo',), NATIVE_CONFIRM),
    ('components/finance/budgets/BudgetVarianceTable.vue', ('<SharedDataTable bare', '#mobile-row', '<SharedStatusBadge', 'Money'),
     RAW_TABLE + SCOPED_STYLE + PHONE_HIDE + HAND_EDGES),
    # --- finance cheques ---------------------------------------------------------------------------------------
    ('pages/finance/cheques/', (), LIST_PARTS),
    ('components/finance/cheques/', (), LIST_PARTS),
    ('composables/finance/useFinanceCheques.ts', (), LIST_PARTS),
    ('pages/finance/cheques/index.vue', ('<SharedListPage', '#kpis', '<SharedKpiStrip', 'data-testid="finance-cheque-kpis"'), ()),
    ('components/finance/cheques/useChequeListPage.ts', ('useKpiVisibility', "kind: 'count'", "can('finance.payments.manage')", 'returnTo'), ()),
    ('components/finance/cheques/ChequeList.vue',
     ('<SharedListCard', '<SharedDataTable', ' bare', '#mobile-row', '<SharedStatusBadge', '<SharedListFooter', '<SharedPageState', "can('finance.payments.read')"), ()),
    ('components/finance/cheques/ChequeDepositList.vue',
     ('<SharedListCard', '<SharedDataTable', ' bare', '#mobile-row', '<SharedStatusBadge', '<SharedListFooter', '<SharedPageState', "can('finance.payments.read')"), ()),
    ('pages/finance/cheques/new.vue', ('<SharedCreatePanel', '<SharedForbiddenState', '<ChequeList background'), ()),
    ('pages/finance/cheques/deposits/new.vue', ('<SharedCreatePanel', '<SharedForbiddenState', '<ChequeDepositList background'), ()),
    ('components/finance/cheques/ChequeForm.vue', ('<SharedFormSection panel', '<SharedFormActions', '<SharedUnsavedChanges', '<SharedDateField'), ()),
    ('components/finance/settings/FinanceChequesSettingsCard.vue', ('<SharedSettingsList', '<SharedSettingRow', '<USwitch', 'data-testid="finance-cheques-postdated"'), ()),
    ('components/finance/settings/FinancePaymentRemindersCard.vue', ('<SharedSettingsCard', '<USwitch', '<UInputNumber', 'data-testid="finance-payment-reminders-enabled"'), ()),
    # --- finance budgets ---------------------------------------------------------------------------------------
    ('pages/finance/budgets/', (), LIST_PARTS),
    ('components/finance/budgets/', (), LIST_PARTS),
    ('composables/finance/useFinanceBudgets.ts', (), LIST_PARTS),
    ('pages/finance/budgets/index.vue', ('<SharedListPage', 'v-bind="page.header"', '#kpis', '<SharedKpiStrip', 'data-testid="finance-budget-kpis"'), ()),
    ('components/finance/budgets/useBudgetListPage.ts', ('useKpiVisibility', "kind: 'count'", "can('finance.budgets.manage')", 'returnTo'), ()),
    ('components/finance/budgets/BudgetList.vue',
     ('<SharedListCard', 'embedded', '<SharedFilterBar', '<SharedDataTable', ' bare', '<SharedRecordNumber', '#mobile-row', '<SharedStatusBadge', '<SharedListFooter',
      '<SharedPageState', '<SharedEmptyState', "can('finance.budgets.read')"),
     ()),
    ('pages/finance/budgets/new.vue', ('<SharedCreatePanel', '<SharedForbiddenState', '<SharedKpiStrip', '<BudgetList background'), ()),
    ('components/finance/budgets/BudgetForm.vue',
     ('<SharedFormSection panel', '<SharedFormActions', '<SharedUnsavedChanges', '<SharedDateField', 'color="error" variant="subtle"', ':error='), ()),
    (('pages/finance/budgets/[id].vue', 'pages/finance/accounting/entries/[id].vue', 'pages/finance/assets/[id]/index.vue'),
     ('<SharedRecordPage', '#aside', '#actions'), ()),
    ('components/finance/budgets/useBudgetRecord.ts', ("kind: 'category'", "kind: 'schedule'", 'statusTag(', 'readFinanceActions('), ()),
    (('components/finance/budgets/BudgetRecordActions.vue', 'components/finance/accounting/EntryRecordActions.vue'), ('<SharedRowActions',), ()),
    ('components/finance/budgets/BudgetRecordBody.vue', ('<SharedInlineConfirm', '<UAlert', '<BudgetLinesPanel', '<BudgetVsActualPanel'), ()),
    (('components/finance/budgets/BudgetRecordAside.vue', 'components/finance/accounting/EntryRecordAside.vue', 'components/finance/assets/AssetRecordAside.vue',
      'components/finance/bank/BankStatementAside.vue'),
     ('<SharedPropertiesPanel', '<SharedPropertyRow'), ()),
    ('components/finance/budgets/BudgetLinesPanel.vue', ('<SharedRecordSection', '<SharedDataTable', ' bare', '#mobile-row', '<BudgetLineForm'), ()),
    ('components/finance/budgets/BudgetLineForm.vue', ('<AccountPicker', 'color="error" variant="subtle"', ':error='), ()),
    ('components/finance/budgets/BudgetVsActualPanel.vue',
     ('<SharedRecordSection', '<BudgetVarianceTable', '#actions', '/finance/reports/budget-vs-actual?budget_id=', '<SharedMetricTile', 'density="compact"',
      '<SharedPageState'),
     ()),
    ('components/finance/budgets/useBudgetCreatePage.ts', ("can('finance.budgets.manage')",), ()),
    # --- finance accounting ------------------------------------------------------------------------------------
    ('pages/finance/accounting/', (), LIST_PARTS),
    ('components/finance/accounting/', (), LIST_PARTS),
    (('components/finance/AccountPicker.vue', 'composables/finance/useFinanceEntries.ts', 'composables/finance/useFinanceAccounts.ts'), (), LIST_PARTS),
    ('pages/finance/accounting/entries/index.vue', ('<SharedListPage', 'v-bind="page.header"', '#kpis', '<SharedKpiStrip', 'data-testid="finance-entry-kpis"'), ()),
    ('components/finance/accounting/useEntryListPage.ts', ('useKpiVisibility', "kind: 'count'", "can('finance.entries.manage')", 'returnTo'), ()),
    ('components/finance/accounting/EntryList.vue',
     ('<SharedListCard', 'embedded', '<SharedFilterBar', '<SharedDateField', '<SharedDataTable', ' bare', '<SharedRecordNumber', '#mobile-row', '<SharedStatusBadge',
      '<SharedListFooter', '<SharedPageState', '<SharedEmptyState'),
     ()),
    ('pages/finance/accounting/entries/new.vue', ('<SharedCreatePanel', '<SharedForbiddenState', '<SharedKpiStrip', '<EntryList background'), ()),
    ('components/finance/accounting/EntryForm.vue',
     ('<SharedFormSection panel', '<SharedFormActions', '<SharedUnsavedChanges', 'color="error" variant="subtle"', ':error='), ()),
    ('components/finance/accounting/useEntryRecord.ts', ("kind: 'category'", 'statusTag(', 'readFinanceActions('), ()),
    ('components/finance/accounting/EntryRecordBody.vue', ('<SharedInlineConfirm', '<UAlert'), ()),
    ('components/finance/accounting/EntryLinesPanel.vue', ('<SharedDataTable', ' bare', '#mobile-row'), ()),
    ('pages/finance/accounting/accounts/index.vue', ('<SharedListPage',), ()),
    ('components/finance/accounting/AccountList.vue',
     ('<SharedListCard', '<SharedDataTable', ' bare', '#mobile-row', '<SharedListFooter', '<SharedPageState', '<SharedEmptyState', "can('finance.accounts.read')"), ()),
    ('components/finance/accounting/useEntryCreatePage.ts', ("can('finance.entries.manage')",), ()),
    # --- finance assets ----------------------------------------------------------------------------------------
    ('pages/finance/assets/', (), LIST_PARTS),
    ('components/finance/assets/', (), LIST_PARTS),
    ('composables/finance/useFinanceAssets.ts', (), LIST_PARTS),
    ('pages/finance/assets/index.vue',
     ('<SharedListPage', 'v-bind="page.header"', '#kpis', '<SharedKpiStrip', 'data-testid="finance-asset-kpis"', '#actions', '<AssetComputeButton'), ()),
    ('components/finance/assets/useAssetListPage.ts', ('useKpiVisibility', "kind: 'count'", "can('finance.assets.manage')", 'returnTo'), ()),
    ('components/finance/assets/AssetList.vue',
     ('<SharedListCard', 'embedded', '<SharedFilterBar', '<SharedDataTable', ' bare', '<SharedRecordNumber', '#mobile-row', '<SharedStatusBadge', '<SharedListFooter',
      '<SharedPageState', '<SharedEmptyState', '<AssetComputeSection', "can('finance.assets.read')"),
     ()),
    ('components/finance/assets/AssetComputeSection.vue', ('<SharedInlineConfirm', '<SharedDateField', '<UAlert'), ()),
    ('pages/finance/assets/new.vue', ('<SharedCreatePanel', '<SharedForbiddenState', '<SharedKpiStrip', '<AssetList background'), ()),
    ('pages/finance/assets/[id]/correct.vue', ('<SharedPageContainer', '<SharedPageHeader', '<AssetCorrectForm', '<SharedPageState'), ('<SharedCreatePanel', '<UModal', '<USlideover')),
    ('components/finance/assets/AssetCorrectForm.vue', ('<SharedFormSection panel', '<SharedFormActions', '<SharedUnsavedChanges', '<SharedPropertiesPanel', '<SharedPropertyRow', ':error='), ('<UModal', '<USlideover')),
    ('components/finance/assets/AssetForm.vue',
     ('<SharedFormSection panel', '<SharedFormActions', '<SharedUnsavedChanges', '<SharedDateField', '<PartnerPicker', 'color="error" variant="subtle"', ':error='), ()),
    ('components/finance/assets/useAssetRecord.ts', ("kind: 'category'", 'statusTag(', 'readFinanceActions('), ()),
    ('components/finance/assets/AssetRecordActions.vue', ('finance-asset-validate', 'finance-asset-edit', '<SharedRowActions'), ()),
    ('components/finance/assets/AssetRecordBody.vue', ('<AssetForm', '<SharedInlineConfirm', '<FinanceBlockedNotice', '<UAlert', 'variant="tinted"'), ()),
    ('components/finance/assets/AssetBoardPanel.vue', ('<SharedDataTable', ' bare', '#mobile-row', '<SharedStatusBadge'), ()),
    (('components/finance/assets/useAssetCreatePage.ts', 'components/finance/assets/useAssetCompute.ts'), ("can('finance.assets.manage')",), ()),
    # --- finance bank statements --------------------------------------------------------------------------------
    (BANK_FILES, (), BANK_PARTS),
    ('pages/finance/bank/statements/index.vue', ('<SharedListPage', '<BankStatementList'), ()),
    ('pages/finance/bank/statements/new.vue', ('<SharedListPage', '<SharedCreatePanel', 'background', '<SharedForbiddenState'), ()),
    ('pages/finance/bank/statements/[id]/index.vue', ('<SharedRecordPage', '#aside'), ()),
    ('pages/finance/bank/statements/[id]/lines/[lineId].vue', ('<SharedRecordPage', '<SharedForbiddenState'), ()),
    ('components/finance/bank/useBankListPage.ts', ("kind: 'count'", "can('finance.bank.manage')", 'returnTo'), ()),
    ('components/finance/bank/BankStatementList.vue',
     ('<SharedListCard', 'embedded', '<SharedDateField', '<SharedDataTable', ' bare', '#mobile-row', '<SharedListFooter', '<SharedRecordNumber', '<SharedStatusBadge',
      '<SharedPageState', '<SharedEmptyState'),
     ()),
    ('components/finance/bank/BankStatementForm.vue',
     ('<SharedUnsavedChanges', '<SharedFormSection panel', '<SharedFormActions', 'color="error" variant="subtle"', '<PartnerPicker', '<UFormField'), ()),
    ('components/finance/bank/useBankStatementRecord.ts', ("kind: 'category'", "kind: 'count'", 'statusTag('), ()),
    ('components/finance/bank/BankStatementBody.vue', ('<SharedDataTable', "can('finance.bank.manage')", '#mobile-row'), ()),
    ('components/finance/bank/ReconcileBody.vue',
     ('<SharedRecordSection variant="action"', '<SharedRecordSection v-if="!page.open" variant="tinted"', '<SharedDataTable', 'selectable', '<SharedInlineConfirm',
      '<SharedStatusBadge', '<AccountPicker'),
     ()),
    ('components/finance/bank/BankRuleProposalCard.vue',
     ('<SharedRecordSection variant="tinted"', '<SharedDataTable', ' bare', '#mobile-row', '<SharedInlineConfirm', 'page.decide()'), ('variant="action"',)),
    ('components/finance/bank/BankProposalBatch.vue', ('<SharedInlineConfirm', 'decisions.confirmAll()', 'decisions.plan.rest', 'decisions.plan.unbalanced'), ()),
    ('components/finance/bank/BankStatementBody.vue', ('<BankProposalBatch', '<SharedInlineConfirm', 'decisions.decide()'), ()),
    ('components/finance/bank/useBankCreatePage.ts', ("can('finance.bank.manage')", 'useBankListPage(true)'), ()),
    ('components/finance/bank/useBankReconcilePage.ts', ("can('finance.bank.manage')",), ()),
    # --- finance currencies, exchange rates and FX revaluation --------------------------------------------------
    ('pages/settings/apps/finance/currencies/', (), LIST_PARTS),
    ('components/finance/currency/', (), LIST_PARTS),
    ('composables/finance/useFinanceCurrency.ts', (), LIST_PARTS),
    ('composables/finance/useFinanceFxRevaluations.ts', (), LIST_PARTS),
    ('pages/settings/apps/finance/currencies/index.vue', ('<SharedListPage', '<CurrencyList', "t('financeCurrency.title')"), ()),
    ('pages/settings/apps/finance/currencies/[code]/index.vue', ('<SharedRecordPage', '#actions', '<CurrencyRecordActions', '<CurrencyRecordBody'), ()),
    ('pages/settings/apps/finance/currencies/[code]/rates/new.vue',
     ('<SharedRecordPage', 'background', '<CurrencyRecordBody', '<SharedCreatePanel', '<SharedPageState', '<CurrencyRateForm', '<SharedForbiddenState'), ()),
    ('pages/settings/apps/finance/currencies/[code]/rates/[id]/edit.vue',
     ('<SharedPageContainer', '<SharedPageHeader', '<SharedPageState', '<CurrencyRateForm', '<SharedForbiddenState'), ('<SharedFormSection',)),
    ('components/finance/settings/FinanceCurrencyCard.vue',
     ('<SharedSettingsList', 'id="currency"', '<SharedSettingRow', '<USelect', '<SharedSegmentedControl', 'data-testid="finance-fx-method-select"',
      'data-testid="finance-fx-reversal-select"', "can('finance.currency.read')"), ()),
    ('components/finance/currency/CurrencyList.vue',
     ('<SharedListCard', '<SharedFilterBar embedded', '<SharedDataTable', ' bare', '#mobile-row', '<SharedListFooter', '<SharedPageState', '<SharedEmptyState',
      "can('finance.currency.read')"), ()),
    ('components/finance/currency/CurrencyRecordActions.vue',
     ("can('finance.currency.manage')", 'is_company_currency', 'data-testid="finance-currency-rate-new"'), ()),
    ('components/finance/currency/CurrencyRecordBody.vue',
     ('<SharedRecordHero', '<SharedInlineConfirm', '<SharedListCard', '<SharedDataTable', ' bare', '#mobile-row', '<SharedRowActions', '<SharedListFooter',
      '<SharedPageState', '<SharedEmptyState'), ()),
    ('components/finance/currency/CurrencyRateForm.vue',
     ('<SharedUnsavedChanges', '<SharedFormSection panel', '<SharedFormActions', '<SharedDateField', 'data-testid="finance-rate-submit"',
      'color="error" variant="subtle"'), ()),
    ('components/finance/currency/FxRevaluationList.vue',
     ('<SharedListCard', '<SharedDataTable', ' bare', '#mobile-row', '<SharedRecordNumber', '<SharedStatusBadge', '<SharedListFooter', '<SharedPageState',
      '<SharedEmptyState'), ()),
    ('components/finance/currency/FxRevaluationLines.vue',
     ('<SharedListCard', '<SharedDataTable', ' bare', '#mobile-row', '<SharedListFooter', '<SharedEmptyState', 'financeCurrency.fx.lines.target'), ()),
    ('components/finance/currency/FxRevaluationPreview.vue',
     ('<SharedFormSection panel', '<SharedFormActions', '<SharedDateField', '<SharedPageState', '<FxRevaluationSummary', '<FxRevaluationLines',
      'data-testid="finance-fx-blockers"', 'data-testid="finance-fx-post"'),
     ('<SharedUnsavedChanges', '<SharedCreatePanel')),
    ('components/finance/currency/FxRevaluationRecordActions.vue', ('record.canCancel', 'data-testid="finance-fx-cancel"', '<UButton'), ()),
    ('components/finance/currency/FxRevaluationRecordBody.vue',
     ('<SharedInlineConfirm', '<UAlert', '<FxRevaluationSummary', '<FxRevaluationLines', 'data-testid="finance-fx-stale-alert"',
      'color="warning" variant="subtle"'), ()),
    ('components/finance/currency/FxRevaluationRecordAside.vue',
     ('<SharedPropertiesPanel', '<SharedPropertyRow', 'data-testid="finance-fx-entries"', "can('finance.entries.read')"), ()),
    ('components/finance/currency/FxRevaluationSummary.vue', ('<SharedMetricTile', 'SharedRecordSection', '<Money'), ()),
    ('components/finance/currency/currencyModel.ts', ('CURRENCIES_PATH', 'FX_REVALUATIONS_PATH', 'FISCAL_SETUP_TO'), ()),
    ('components/finance/currency/useCurrencyRecord.ts', ('safeReturnTo', 'statusTag('), ()),
    ('components/finance/currency/useFxRevaluationRecord.ts', ('safeReturnTo', 'statusTag(', 'can_cancel', "can('finance.currency.read')"), ()),
    ('pages/finance/accounting/fx-revaluations/index.vue',
     ('<SharedListPage', 'create-test-id="finance-fx-new"', '<FxRevaluationList'), ()),
    ('pages/finance/accounting/fx-revaluations/new.vue',
     ('<SharedCreatePanel', 'size="wide"', 'background', '<FxRevaluationPreview', '<SharedForbiddenState'), ()),
    ('pages/finance/accounting/fx-revaluations/[id].vue',
     ('<SharedRecordPage', '#actions', '#aside', '<FxRevaluationRecordActions', '<FxRevaluationRecordBody', '<FxRevaluationRecordAside'), ()),
    # --- finance governance: closing, ZATCA and the audit log ---------------------------------------------------
    ('pages/settings/apps/finance/audit.vue', ('<SharedListPage', "kind: 'count'"), GOVERNANCE_PARTS + (NO_KPI_STRIP,)),
    ('components/finance/governance/', (), GOVERNANCE_PARTS + (NO_KPI_STRIP,)),
    (('composables/finance/useFinanceClosing.ts', 'composables/finance/useFinanceZatca.ts', 'composables/finance/useFinanceAudit.ts'), (), GOVERNANCE_PARTS + (NO_KPI_STRIP,)),
    ('components/finance/governance/AuditPreview.vue', ('<SettingsPreviewList', "can('finance.audit.read')"), ()),
    ('components/finance/governance/ClosingYears.vue', ('<SharedRecordSection', '<SharedDataTable', ' bare', '#mobile-row', '<SharedStatusBadge'), ()),
    ('components/finance/governance/ClosingPreview.vue',
     ('variant="action"', '<SharedInlineConfirm', 'color="error" variant="subtle"', '<SharedDataTable', ' bare', '#mobile-row', "can('finance.closing.manage')",
      "can('finance.setup.manage')", 'confirming || blocked', 'finance-closing-blocked-hint'),
     (re.compile(r'blocker\.message'), 'blockers.value.length === 0')),
    ('components/finance/governance/ZatcaBacklog.vue', ('<SharedMetricTile', 'density="compact"'), ()),
    ('components/finance/governance/ZatcaWorkList.vue',
     ('<SharedRecordSection', '<SharedDataTable', ' bare', '#mobile-row', '<SharedListFooter', '<SharedPageState', '<SharedEmptyState', "can('finance.zatca.read')"), ()),
    ('components/finance/governance/ZatcaJournals.vue', ('<SharedStatusBadge', "can('finance.zatca.manage')"), ()),
    ('components/finance/governance/ZatcaOnboardForm.vue', ('inputmode="numeric"', '<SharedInlineConfirm', 'color="error" variant="subtle"', "can('finance.zatca.manage')"), ()),
    ('components/finance/governance/AuditList.vue',
     ('<SharedListCard', 'embedded', '<SharedFilterBar', '<SharedDateField', '<SharedDataTable', ' bare', '#mobile-row', '<SharedListFooter', '<SharedPageState',
      '<SharedEmptyState', 'useRouteListFilters', "can('finance.audit.read')"),
     ()),
    # --- access and settings pages: list, record, settings and standalone templates --------------------------
    (('pages/settings/team/users/index.vue', 'pages/settings/team/roles/index.vue', 'pages/settings/team/access-log/index.vue'),
     ('<SharedListPage', 'data-testid="settings-layout"'), ('<SharedPageHeader',)),
    ('pages/notifications.vue', ('<SharedListPage', 'useRowNavigation'), ('<SharedPageHeader', '<style', CARD_CLASS)),
    (('pages/settings/team/roles/[roleId]/index.vue', 'pages/settings/team/users/[userId]/index.vue', 'pages/settings/team/access-log/[eventId].vue',
      'pages/notification-digests/[id].vue'),
     ('<SharedRecordPage',), ('<SharedPageHeader', HAND_MADE_CARD)),
    ('pages/search.vue', ('<SharedRecordPage',), ('<SharedPageHeader', HAND_MADE_CARD, '<style', CARD_CLASS)),
    (('pages/settings/company/index.vue', 'pages/settings/system.vue', 'pages/settings/team/users/[userId]/access.vue',
      'pages/settings/team/users/[userId]/security.vue', 'pages/settings/team/roles/[roleId]/edit.vue'),
     ('<SharedSettingsPage',), (HAND_MADE_CARD,)),
    ('pages/account/settings.vue', ('<SharedSettingsPage', '<RememberedDevicesSection'), (HAND_MADE_CARD, '<style', CARD_CLASS)),
    ('components/account/RememberedDevicesSection.vue', ('<SharedInlineConfirm', 'useForgetDevices'), (DIALOG_TAG,)),
    ('pages/account/feedback.vue', ('<SharedPageContainer', '<SharedPageHeader', '<SharedNotFoundState', '<FeedbackForm', 'useHelpdeskRequest'), (HAND_MADE_CARD, '<style', CARD_CLASS)),
    ('components/account/FeedbackForm.vue', ('<SharedUnsavedChanges', '<SharedFormSection panel', '<SharedFormActions', '<SharedFormField', 'color="error" variant="subtle"', ':disabled="!canSend"', 'useHydrated'), (DIALOG_TAG, 'v-html')),
    ('components/account/FeedbackReceipt.vue', ('<SharedRecordSection', 'rel="noopener"'), (DIALOG_TAG, 'v-html')),
    (('components/access/users/UserTable.vue', 'components/access/roles/RoleTable.vue', 'components/access/audit/AuditTable.vue'),
     ('<SharedDataTable', '#mobile-row'), ('<UTable',)),
    # The title column takes the width the other columns leave, so a record number keeps its own.
    (('components/access/users/UserTable.vue', column_line('name')), ('meta: { title: true',), ()),
    (('components/access/roles/RoleTable.vue', column_line('name')), ('meta: { title: true',), ()),
    (('components/access/audit/AuditTable.vue', column_line('occurred_at')), ('meta: { title: true',), ()),
    (('pages/settings/system/storage.vue', column_line('name')), ('meta: { title: true',), ()),
    ('components/access/users/UserTable.vue', (), ('<style', CARD_CLASS)),
    ('components/access/users/UserSecurityForm.vue', ('<SharedFormSection panel', ''':title="t('access.users.securityTitle')"'''), ('<UCard', '<style', CARD_CLASS)),
    # --- sign-in: a standalone card with a password step and a code step, never an authenticator step -----------
    ('pages/login.vue',
     ('<SharedStandalonePage', 'variant="split"', 'v-if="branding?.logo_url"', 'route.query.login', 'useHydrated', "access: 'guest'", 'LoginStepSchema.parse', "'/api/auth/login'", "'/api/auth/channels'",
      "'/api/auth/code'", "'/api/auth/verify'", 'sent.value.resend_after', "$t('auth.password')"),
     ('<main', '<style', CARD_CLASS, re.compile(r'totp', re.I), re.compile(r'authenticator', re.I), re.compile(r'\b60\b'),
      re.compile(r'\b(?:ml|mr|pl|pr)-(?:\d|px|auto)'))),
    # A throwing device hop would leave a person with a working code unable to sign in.
    (('pages/login.vue', REMEMBERED_DEVICE_HOP), ("$fetch('/api/auth/device'", re.compile(r'catch \{ return null \}')), (re.compile(r'throw'),)),
    ('components/auth/LoginCodeStep.vue',
     ('autocomplete="one-time-code"', 'inputmode="numeric"', 'dir="ltr"', 'id="login-code"', 'isCompleteCode', "t('auth.rememberDevice')",
      "t('auth.useAnotherAccount')"),
     (re.compile(r'totp', re.I), re.compile(r'authenticator', re.I), re.compile(r'\b60\b'), re.compile(r'\{6\}|maxlength="6"'),
      re.compile(r'\b(?:ml|mr|pl|pr)-(?:\d|px|auto)'))),
    ('pages/invite/accept.vue', ('<SharedStandalonePage', 'variant="split"'), ('<main',)),
    ('error.vue', ('<SharedStandalonePage',), ('<main',)),
    # --- branding without a logo: the wordmark or the initial, never the stock logo ----------------------------
    ('pages/meetings/[id]/print.vue', ('<SharedStandalonePage', 'variant="print"', 'liwan-print-landscape', 'v-if="branding?.logo_url"'),
     ('<SharedPageHeader', '<SharedPageContainer', '<style')),
    ('components/shell/AppSidebar.vue', (':logo-url="branding?.logo_url"',), ()),
    (UI_COMPONENTS + 'shell/ShellOrgCard.vue', ('v-if="props.logoUrl"', 'v-else data-slot="initial"'), ()),
    # --- projects list, charts and settings --------------------------------------------------------------------
    # One chip row above the card and one pager in its footer: a second is forbidden.
    ('pages/projects/index.vue',
     ('<SharedListPage', 'create-test-id="project-new"', '<SharedListCard>', '<FilterBar embedded', 'views-in-filters', 'data-testid="projects-toolbar"',
      '#footer', 'count-test-id="projects-result-count"', '<ProjectListChips', '<SharedListFooter', CHIPS_ABOVE_LIST_CARD),
     ('<SharedPageHeader', '<SharedFilterChip', 'SharedFilterChoice', '<UTabs', 'projects-status-filter', 'projects-scope',
      'projects.refresh.workspace.resultCount', re.compile(r'<ProjectListChips[\s\S]*<ProjectListChips'), re.compile(r'<SharedListFooter[\s\S]*<SharedListFooter'))),
    ('pages/tasks.vue', ('<SharedListPage', ':views="views"'), ('<SharedPageHeader',)),
    ('pages/projects/[id]/tasks.vue', ('<SharedListPage', 'hide-header', 'create-test-id="project-header-create"'), ('<SharedPageHeader',)),
    ('pages/projects/[id]/index.vue', ('<SharedRecordPage', 'hide-header', '<ProjectOverview'), ('<SharedPageHeader',)),
    ('pages/projects/dashboard.vue', ('<SharedDashboardPage', '#filters'), ('<SharedPageHeader',)),
    ('components/pmo/projects/ProjectTable.vue', ('<SharedDataTable bare', '#mobile-row'), ('<UTable', '<UProgress')),
    ('components/pmo/tasks/TaskTable.vue', ('<SharedDataTable', '#mobile-row'), ('<UTable',)),
    (('components/pmo/projects/ProjectCardBody.vue', 'components/pmo/projects/ProjectProgress.vue'), ('<SharedProgress',), ('<UProgress',)),
    ('components/pmo/projects/dashboard/DashboardChartPanel.vue', ('<ChartPanel',), ()),
    ('components/pmo/projects/dashboard/ProjectDashboardCharts.vue', ('<SharedChartPanel',), ('<UCard', '<style')),
    ('components/pmo/projects/ProjectOverview.vue', (), ('<style', 'liwan-page-width')),
    ('pages/settings/apps/projects/catalogs/[resource]/index.vue',
     ('<SharedListCard>', '<FilterBar embedded', '<SharedDataTable\n          bare', '<SharedRowActions'), ('<UTabs',)),
    # Six settings cards (creation, tools, governance/approval, finance, reminders, extensions): a seventh is forbidden.
    ('components/settings/ProjectSettingsForm.vue',
     (re.compile(r'(?:' + SETTINGS_CARD + r'[\s\S]*?){6}'),),
     (re.compile(r'(?:' + SETTINGS_CARD + r'[\s\S]*?){7}'), re.compile(r'SharedSettingsCard[^>]*space-y-'))),
    ('pages/settings/apps/projects.vue', (), ('space-y-',)),
    (('components/pmo/projects/ProjectCopyForm.vue', 'components/pmo/projects/settings/ProjectCharterReferenceForm.vue'),
     (re.compile(r'<SharedFormActions>\s*<div class="ms-auto flex items-center gap-2">'),), ()),
    # --- meetings and chat -------------------------------------------------------------------------------------
    (('pages/meetings/index.vue', 'pages/meetings/series.vue', 'pages/meetings/follow-up.vue'),
     ('<SharedListPage', '<template #kpis>', '<SharedDataTable'), ('<SharedPageHeader', '<SharedPageContainer', KPI_TOGGLE_PROP)),
    ('pages/meetings/index.vue', ('data-testid="meeting-kpi-strip"', 'create-test-id="meeting-new"'), ('<UTable',)),
    ('pages/meetings/series.vue', ('data-testid="meeting-series-kpi-strip"', 'create-test-id="meeting-series-new"'), ('<UTable',)),
    ('pages/meetings/follow-up.vue', ('data-testid="meeting-followup-kpi-strip"',), ()),
    ('pages/meetings/calendar.vue', ('<SharedTimelineFrame', '<FilterBar embedded', '#scope', 'data-testid="meeting-scope"'), ('<SharedPageHeader', '<SharedPageContainer')),
    (('pages/meetings/calendar.vue', CALENDAR_CREATE_BUTTON), ('data-shortcut-create', 'aria-keyshortcuts="c"', ':disabled="!hydrated"'), ()),
    ('pages/meetings/[id].vue',
     ('<SharedRecordWorkspace', '<SharedRecordHero', 'data-testid="meeting-hero"', '<SharedRouteTabs data-testid="meeting-tabs"', 'separatorBefore',
      'data-testid="meeting-properties"', '<SharedRecordSection',
      re.compile(r'''<div\s+v-show="activeTab === 'resolutions'"[\s\S]*?<MeetingResolutionsTab'''),
      re.compile(r'''<MeetingAttachmentsTab\s+v-show="activeTab === 'attachments'"''')),
     ('<SharedPageHeader', '<SharedPageContainer', OLD_TASK_TABS)),
    ('pages/meetings/series/[id].vue',
     ('<SharedRecordPage', '<SharedRouteTabs data-testid="meeting-series-tabs"', '#aside', '<SharedPropertiesPanel'),
     ('<SharedPageHeader', '<SharedPageContainer', OLD_TASK_TABS, '#summary')),
    (('pages/meetings/series/[id].vue', ASIDE_SLOT), ('<SharedPropertiesPanel',), ()),
    ('components/meetings/MeetingTimeline.vue', (), ('<UTable',)),
    (('components/meetings/MeetingEventList.vue', 'components/meetings/MeetingVersionList.vue'), ('<SharedPageState',), ('<USkeleton',)),
    ('components/chat/ChatWorkspace.vue',
     ('<SharedPageHeader', ':compact="hasSelection"', '<SharedConversationLayout', 'data-testid="chat-thread"', 'data-testid="chat-thread-header"'),
     ('data-template="conversation-layout"',)),
    ('components/chat/MessageComposer.vue', ("defineModel<string>('draft'", 'mentionIdsInText(body'), ("mentionIds'",)),
    # --- HR ----------------------------------------------------------------------------------------------------
    ('pages/hr/index.vue', ('<SharedListPage', 'create-test-id="hr-employee-new"'), HR_LIST_PARTS),
    ('pages/hr/departments/index.vue',
     ('<SharedListPage', 'create-test-id="hr-department-new"', ':views="views"', 'views-in-filters', '<SharedListCard', '<SharedListFooter', 'embedded'),
     HR_LIST_PARTS),
    ('pages/hr/leave.vue', (), HR_LIST_PARTS),
    ('pages/hr/reports.vue',
     ('<SharedListPage', '<SharedForbiddenState', '<SharedListCard', '<SharedMetricTile', '<SharedProgress', '<SharedDataTable', ' bare', '#mobile-row',
      '<SharedSegmentedControl', '<SharedListFooter'),
     HR_LIST_PARTS),
    ('components/hr/DirectoryTable.vue',
     ('<SharedListCard', '<SharedListFooter', '<SharedDataTable', ' bare', '#mobile-row', 'data-testid="hr-employee-name"'), HR_LIST_PARTS),
    ('components/hr/DepartmentTable.vue', ('<SharedDataTable', ' bare', '#mobile-row'), HR_LIST_PARTS),
    ('components/hr/EmployeeCard.vue', ('<SharedIdentityCard',), HR_LIST_PARTS + HR_FORM_EDGES),
    (('components/hr/DepartmentTree.vue', 'components/hr/DepartmentOrgChart.vue'), (), HR_FORM_EDGES),
    ('components/hr/LeaveList.vue',
     ('<SharedListPage', 'create-test-id="hr-leave-new"', '<SharedListCard', '<SharedDataTable', ' bare', '#mobile-row', '<SharedListFooter',
      '<SharedSegmentedControl', '<HrLeaveDecisionConfirm', '<SharedRowActions', '<SharedMetricTile'),
     ()),
    ('components/hr/LeaveRecord.vue',
     ('<SharedRecordPage', '<SharedIdentityCard', '<SharedPropertiesPanel', '<SharedPropertyRow', '#aside', '<HrLeaveDecisionConfirm'), ()),
    ('components/hr/LeaveDecisionConfirm.vue', ('<SharedInlineConfirm', '<UTextarea'), ()),
    ('components/hr/LeaveRequestForm.vue', ('<SharedFormSection panel', '<SharedFormActions', '<SharedUnsavedChanges', '<SharedDateField'), ()),
    ('components/hr/LeaveAllocationForm.vue', ('<SharedFormSection panel', '<SharedFormActions', '<SharedUnsavedChanges'), ()),
    ('pages/hr/leave/allocations/index.vue', ('<SharedListPage', '<SharedListCard', '<SharedDataTable', ' bare', '#mobile-row', '<SharedListFooter'), ()),
    ('pages/hr/leave/allocations/[allocationId].vue',
     ('<SharedRecordPage', '<SharedIdentityCard', '<SharedPropertiesPanel', '#aside', '<LeaveAllocationForm'), ()),
    ('pages/hr/shifts/assignments/[assignmentId].vue',
     ('<SharedRecordPage', '<SharedIdentityCard', '<SharedPropertiesPanel', '#aside', '<ShiftAssignmentForm'), ()),
    ('pages/hr/onboarding/new.vue', ('<SharedCreatePanel', '<SharedUnsavedChanges :dirty="dirty"'), ()),
    ('components/hr/lifecycle/DepartureForm.vue', ('<SharedUnsavedChanges :dirty="dirty"', '<SharedFormSection panel'), ()),
    ('components/hr/lifecycle/RunCancel.vue', ('<SharedInlineConfirm', '<UTextarea', 'color="error"'), ()),
    ('pages/hr/departments/[departmentId].vue',
     ('<SharedRecordPage', '<SharedIdentityCard', '<SharedPropertiesPanel', '#aside', '/hr/documents/department-'), (re.compile(r'<SharedDataTable\b'),)),
    ('pages/hr/employees/[employeeId].vue',
     ('<SharedRecordPage', '<EmployeeCard', '<EmployeeProperties', 'variant="tinted"', 'data-testid="hr-access-badge"', '<CompensationSection', '#aside',
      '<SharedRowActions'),
     ()),
    ('components/hr/EmployeeProperties.vue', ('<SharedPropertiesPanel', '<SharedPropertyRow'), ()),
    ('pages/hr/employees/[employeeId]/edit.vue', ('<EmployeeGeneralForm', ':back-to="backTo"'), ()),
    ('pages/hr/departments/[departmentId]/edit.vue', ('<DepartmentForm', ':back-to="backTo"'), ()),
    ('components/hr/EmployeeGeneralForm.vue', ('<SharedFormSection panel', '<SharedFormActions'), HR_FORM_EDGES),
    ('components/hr/DepartmentForm.vue', ('<SharedFormSection panel', '<SharedFormActions'), HR_FORM_EDGES),
    (HR_AREA_PAGES, ('v-if="isListRoute"', '<NuxtPage'), ()),
    (HR_CREATE_PAGES, ('<SharedCreatePanel',), ()),
    # --- the pickers of someone who does the customer's work leave the vendor support account out ---------------------
    ('components/crm/settings/CrmDistributionCard.vue', (DECIDERS_PICKER,), ()),
    ('components/crm/settings/CrmIntakeForm.vue', (DECIDERS_PICKER,), ()),
    ('components/helpdesk/settings/HelpdeskTeamForm.vue', (DECIDERS_PICKER,), ()),
    ('components/telephony/TelephonyExtensionsCard.vue', (DECIDERS_PICKER,), ()),
    ('pages/helpdesk/[id].vue', (DECIDERS_PICKER,), ()),
)


def contains(text: str, pattern: str | re.Pattern) -> bool:
    return pattern in text if isinstance(pattern, str) else bool(pattern.search(text))


def pattern_name(pattern: str | re.Pattern) -> str:
    return f"'{pattern}'" if isinstance(pattern, str) else f'/{pattern.pattern}/'


def uncommented(source: str) -> str:
    """The source without its comments, for the required and the forbidden patterns alike.

    COMMENTS removes the block and page comments and a // at the start of a line; this removes a // after code too.
    Quoted text is stepped over whole, so a // inside a string (an address, a path) stays. URL schemes and
    unquoted protocol-relative attribute values are not comments.
    """
    out = []
    i, size = 0, len(source)
    while i < size:
        char = source[i]
        if char in "'\"`":
            end = i + 1
            while end < size and source[end] != char:
                end += 2 if source[end] == '\\' else 1
            out.append(source[i:end + 1])
            i = end + 1
        elif source.startswith('//', i) and not (re.search(r'[A-Za-z][A-Za-z0-9+.-]*:$', source[:i])
                                               or re.search(r'<[A-Za-z][^<>]*\s[\w:-]+\s*=\s*$', source[:i])):
            end = source.find('\n', i)
            i = size if end < 0 else end
        else:
            out.append(char)
            i += 1
    return ''.join(out)


def page_template_errors(current: dict[str, str]) -> list[str]:
    errors = []
    complete = whole_tree(current)
    for target, required, forbidden in PAGE_TEMPLATES:
        part = target[1] if isinstance(target, tuple) and isinstance(target[1], re.Pattern) else None
        paths = (target[0],) if part else target if isinstance(target, tuple) else (target,)
        for path in paths:
            path = path if path.startswith(APP_SOURCES) else APP + path
            if path.endswith('/'):
                files = sorted(file for file in current if file.startswith(path) and file.endswith(('.vue', '.ts')))
            elif path in current:
                files = [path]
            elif complete:
                errors.append(path + ': page template row names a file that does not exist')
                continue
            else:
                files = []
            for file in files:
                text = uncommented(COMMENTS.sub('', current[file]))
                if part:
                    # A row about a part of the file never passes because the part is gone: an empty part would
                    # satisfy every forbidden pattern.
                    found = part.search(text)
                    if not found or not found.group():
                        errors.append(f'{file}: page template part {pattern_name(part)} is missing')
                        continue
                    text = found.group()
                errors.extend(f'{file}: page template needs {pattern_name(pattern)}' for pattern in required if not contains(text, pattern))
                errors.extend(f'{file}: page template forbids {pattern_name(pattern)}' for pattern in forbidden if contains(text, pattern))
    return errors


DECLARATION_LINE = re.compile(r'^\s*(?:import|export)\b')


def refreshed_story_context(current: dict[str, str]) -> dict[str, str]:
    """Story sources whose storyContext line numbers a refactor left behind.

    The reference names a real usage; the line number is navigation, not
    policy. Re-pointing it by hand after every refactor is how a guard gets
    edited instead of obeyed, so this repoints it mechanically. A reference
    whose file no longer uses the component at all is left alone: that is a
    finding for story_errors, not a line that moved.
    """
    updates = {}
    for path, source in sorted(current.items()):
        if not story_file(path) or path.endswith('.vue'):
            continue
        story_source = COMMENTS.sub('', source)
        component = story_component(path, story_source)
        if not component or not component.startswith(COMPONENT_ROOTS):
            continue
        names = component_names(component)
        updated = source
        for match in STORY_CONTEXT.finditer(story_source):
            reference = match.group(2)
            file, _, line = reference.rpartition(':')
            if file not in current or not line.isdigit():
                continue
            lines = current[file].splitlines()
            number = int(line)
            if 1 <= number <= len(lines) and mentions(lines[number - 1], names):
                continue
            # An import names the component too; the reference is meant to open
            # the place it is rendered, so a declaration is the last resort.
            moved = next((index + 1 for index, text in enumerate(lines)
                          if mentions(text, names) and not DECLARATION_LINE.match(text)), None)
            if moved is not None:
                updated = updated.replace(reference, f'{file}:{moved}')
        if updated != source:
            updates[path] = updated
    return updates


def baseline_path(path: str) -> str:
    """The path a file had in the baseline snapshot, from before the layer owned it."""
    for root in (UI, COMMERCIAL):
        if path.startswith(root):
            return APP + path[len(root):]
    return path


def version_tuple(version: str) -> tuple[int, int, int] | None:
    match = re.fullmatch(r'v?(\d+)(?:\.(\d+))?(?:\.(\d+))?', version.strip())
    return tuple(int(part or 0) for part in match.groups()) if match else None


def range_accepts(spec: str, version: str) -> bool:
    # Exact, ^ and ~ ranges only; anything else is treated as not accepting, so the override stays.
    target = version_tuple(version)
    operator = spec[0] if spec[:1] in '^~' else ''
    base = version_tuple(spec[len(operator):])
    if target is None or base is None:
        return False
    if not operator:
        return target == base
    if target < base:
        return False
    if operator == '~':
        return target[:2] == base[:2]
    pivot = next((i for i, part in enumerate(base) if part), 2)
    return target[:pivot + 1] == base[:pivot + 1]


def override_errors(current: dict[str, str]) -> list[str]:
    # @nuxt/ui pins an older tailwind-variants than packages/ui needs; the root override forces one copy.
    # It must go as soon as @nuxt/ui's own range accepts the override, and must never leave a nested copy.
    if LOCKFILE not in current:
        return []
    errors = []
    packages = json.loads(current[LOCKFILE]).get('packages', {})
    copies = sorted(path for path in packages if path == 'node_modules/tailwind-variants' or path.endswith('/node_modules/tailwind-variants'))
    if len(copies) > 1:
        errors.append(LOCKFILE + ': more than one tailwind-variants copy: ' + ', '.join(copies))
    override = json.loads(current.get('package.json', '{}')).get('overrides', {}).get('tailwind-variants')
    declared = packages.get('node_modules/@nuxt/ui', {}).get('dependencies', {}).get('tailwind-variants')
    if override and declared and range_accepts(declared, override):
        errors.append(f'package.json: @nuxt/ui accepts tailwind-variants {override} ({declared}); remove the tailwind-variants override')
    return errors


def check(current: dict[str, str], baseline: dict[str, str], head: dict[str, str]) -> list[str]:
    errors = []
    # @nuxt/schema ships inside nuxt itself and is where Nuxt's own docs put
    # RouterConfig, which app/router.options.ts is typed against. It carries no
    # components, so it cannot become the second UI library this guard exists
    # to catch.
    allowed_source = dependencies(baseline) | REVIEWED_ERROR_REPORTING_SDKS | {
        # The browser softphone (design 4.1): the SIP stack over WebSocket, MIT, pinned in apps/web/package.json
        # (the local call gate originally proved 3.12.0). It renders nothing and is the only SIP implementation in the product.
        'jssip',
        '@nuxt/ui', '@iconify-json/lucide', '@internationalized/date', '@nuxt/schema',
        # Internal schemas and server-only signing; no visual components or UI library.
        '@liwan/contracts',  # Same product schemas under the renamed workspace namespace.
        '@liwan/commercial-contracts',
        # LiwanOS's own Nuxt layer that owns the @nuxt/ui theme (the same library, not a second one).
        '@liwan/ui',
        # The billing presentation layer, which itself extends @liwan/ui.
        '@liwan/commercial-ui',
        # Browser half of WebAuthn for the vendor admin sign-in: calls navigator.credentials, renders nothing.
        '@simplewebauthn/browser',
        # Draws the vendor admin TOTP setup QR in the browser: dependency-free, renders no components.
        'qrcode-generator',
        # The payment provider's own card form (official package, MIT, no dependencies, pinned exactly): the card fields are the
        # provider's, so card data never touches our code. Only subscription/PaymentForm.vue imports it, in the browser, after mount.
        'moyasar-payment-form',
    }
    # The tooling manifest review accepts Storybook's own dev-time packages;
    # app runtime source importing them is still a finding (via allowed_source
    # below), since Storybook is a viewer, not a second UI library.
    allowed_manifest = allowed_source | REVIEWED_STORYBOOK_TOOLING | REVIEWED_E2E_TOOLING | REVIEWED_TEST_TOOLING | REVIEWED_DECLARED_IMPORTS
    names = legacy_names(baseline)
    has_ui = '@nuxt/ui' in json.loads(current.get('apps/web/package.json', '{}')).get('dependencies', {})
    baseline_versions = dependency_versions(baseline)
    current_versions = dependency_versions(current)
    for package in sorted(dependencies(current) - allowed_manifest):
        errors.append('dependency needs review: ' + package)
    for package in sorted(dependencies(current) & RETIRED_PACKAGES):
        errors.append('retired dependency: ' + package)
    for package in sorted(set(current_versions) & set(baseline_versions)):
        if current_versions[package] not in (baseline_versions[package], REVIEWED_VERSIONS.get(package)):
            errors.append('dependency version needs review: ' + package)
    for path, source in sorted(current.items()):
        if not source_file(path):
            continue
        if path.startswith(PREVIEW):
            errors.append(path + ': retired design-preview source tree')
        if path.startswith(LEGACY):
            errors.append(path + ': retired legacy component tree')
        if path in RETIRED_CSS:
            errors.append(path + ': retired stylesheet')
        if path.startswith(COMPONENT_ROOTS) and path.endswith('.vue') and baseline_path(path) not in baseline:
            if f'`{path}`' not in current.get(CATALOG, ''):
                errors.append(path + ': register exact path, recipe and primitives in the catalog')
        errors.extend(f'{path}: {reason} (+{count})' for reason, count in sorted(findings(path, source, names, allowed_source, has_ui).items()))
    errors.extend(story_errors(current))
    errors.extend(retired_pattern_errors(current))
    errors.extend(auto_import_errors(current))
    errors.extend(overlay_errors(current))
    errors.extend(keyboard_layer_errors(current))
    errors.extend(recipe_errors(current))
    errors.extend(theme_errors(current))
    errors.extend(page_shell_errors(current))
    errors.extend(secret_render_errors(current))
    errors.extend(breadcrumb_errors(current))
    errors.extend(scoped_style_errors(current))
    errors.extend(locale_parity_errors(current))
    errors.extend(arabic_glossary_errors(current))
    errors.extend(button_rank_errors(current))
    errors.extend(radius_errors(current))
    errors.extend(directional_icon_errors(current))
    errors.extend(ltr_input_errors(current))
    errors.extend(module_manifest_errors(current))
    errors.extend(settings_form_errors(current))
    errors.extend(retired_artifact_errors(current))
    errors.extend(hr_boundary_errors(current))
    errors.extend(toolbar_errors(current))
    errors.extend(template_errors(current))
    errors.extend(page_template_errors(current))
    errors.extend(override_errors(current))
    return errors


def git(root: Path, *args: str) -> bytes:
    return subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True).stdout


def snapshot(root: Path, ref: str) -> dict[str, str]:
    # A newly added preview root does not exist in the historical tree yet.
    paths = git(root, 'ls-tree', '-z', '--name-only', ref, '--', *SCOPE).decode().split('\0')
    data = git(root, 'archive', '--format=tar', ref, '--', *(path for path in paths if path))
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        return {entry.name: archive.extractfile(entry).read().decode('utf-8')
                for entry in archive if entry.isfile()
                and (source_file(entry.name) or story_file(entry.name) or locale_file(entry.name)
                     or entry.name in POLICY_FILES)}


def current_snapshot(root: Path) -> dict[str, str]:
    paths = git(root, 'ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', *SCOPE)
    current = {}
    for raw in paths.split(b'\0'):
        if not raw:
            continue
        path = raw.decode('utf-8')
        if not (source_file(path) or story_file(path) or locale_file(path) or path in POLICY_FILES):
            continue
        target = root / path
        if target.is_symlink():
            raise ValueError('source symlink requires review: ' + path)
        if target.is_file():
            current[path] = target.read_text(encoding='utf-8')
    for required in POLICY_FILES:
        if required not in current:
            raise ValueError('required policy input missing: ' + required)
    return current


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    try:
        baseline = snapshot(root, BASELINE)
        head = snapshot(root, 'HEAD')
        current = current_snapshot(root)
        if '--refresh-story-context' in sys.argv[1:]:
            refreshed = refreshed_story_context(current)
            for path, source in sorted(refreshed.items()):
                (root / path).write_text(source, encoding='utf-8')
                sys.stdout.write('refreshed storyContext in ' + path + '\n')
            current = {**current, **refreshed}
        errors = check(current, baseline, head)
        warnings = story_warnings(current)
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as exc:
        sys.stderr.write(f'UI policy could not run (baseline/history and inputs required): {exc}\n')
        return 2
    for warning in warnings:
        sys.stdout.write('WARN: ' + warning + '\n')
    if errors:
        sys.stdout.write('\n'.join(errors) + f'\nFAIL: {len(errors)} UI policy finding(s). No files changed.\n')
        return 1
    sys.stdout.write('PASS: no new static UI policy violations. Visual/behavior review still required.\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
