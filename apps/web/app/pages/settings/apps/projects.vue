<script setup lang="ts">
import ProjectSettingsForm from '@/components/settings/ProjectSettingsForm.vue'
import { useProjectSettings } from '@/composables/useProjectSettings'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const domain = useSettingsDomain('work-projects')
const { parts, groups, shows, tabItems, activeTab, inTab } = useSettingsPage('projects')
const { data: settings, isLoading, error, refetch } = useProjectSettings(() => shows('project-creation'))
// Each card of the form carries its own anchor; until it renders (loading or a failed load) an empty target keeps the sub-list links working.
const CARD_IDS = ['project-creation', 'project-defaults', 'project-tools', 'project-approval', 'project-finance', 'project-change-categories', 'project-reminders', 'project-extensions']
const normalizedPath = computed(() => route.path.replace(/\/+$/, '') || '/')
const isBaseRoute = computed(() => normalizedPath.value === '/settings/apps/projects')
const opsTarget = computed(() => domain.pageTarget('operations') ?? domain.pageTarget('meetings'))
const isSettingsDomainTab = computed(() => activeTab.value === 'reminders')
const domainTabs = computed(() => domain.buildTabs([
  {
    id: 'projects',
    labelKey: 'settings.domains.work-projects.tabs.projects',
    to: '/settings/apps/projects',
    visible: domain.hasPage('projects'),
    active: !isSettingsDomainTab.value,
  },
  {
    id: 'operations',
    labelKey: 'settings.domains.work-projects.tabs.operations',
    to: opsTarget.value ?? '/settings/apps/operations/processes',
    visible: Boolean(opsTarget.value),
    active: false,
  },
  {
    id: 'settings',
    labelKey: 'settings.domains.work-projects.tabs.settings',
    to: { path: '/settings/apps/projects', query: { tab: 'reminders' } },
    visible: groups.value.some(group => group.id === 'reminders'),
    active: isSettingsDomainTab.value,
  },
]))
const catalogs = computed(() => [
  { path: '/settings/apps/projects/catalogs/types', testId: 'catalog-types-link', label: t('settings.projects.catalogs.types'), icon: 'i-lucide-folder-kanban', tint: 'indigo' as const },
  { path: '/settings/apps/projects/catalogs/owning-units', testId: 'catalog-units-link', label: t('settings.projects.catalogs.owningUnits'), icon: 'i-lucide-building-2', tint: 'blue' as const },
])
</script>

<template>
  <SharedSettingsPage v-if="isBaseRoute">
    <SharedPageHeader :title="domain.title.value || t('nav.projects')" :description="domain.description.value || t('settings.projects.description')" :icon="domain.icon.value" />
    <SharedRouteTabs v-if="domainTabs.length" :items="domainTabs" :ariaLabel="domain.title.value || t('nav.projects')" data-testid="work-projects-domain-tabs" />
    <SharedForbiddenState v-if="!parts.length" :description="t('settings.forbidden')" />
    <template v-else>
      <SharedRouteTabs :items="tabItems" variant="pill" :ariaLabel="t('settings.projects.groups.label')" />
      <template v-if="!settings"><span v-for="id in CARD_IDS" :id="id" :key="id" class="liwan-settings-anchor block h-0" /></template>
      <SharedPageState v-if="shows('project-creation')" :loading="isLoading" :error="error" @retry="refetch()">
        <ProjectSettingsForm v-if="settings" :settings="settings" :can-edit="can('pmo.settings.manage')" :in-tab="inTab" />
      </SharedPageState>
      <SharedSettingsNavList v-if="shows('catalogs')" v-show="inTab('catalogs')" id="catalogs" :title="t('settings.projects.catalogs.title')" :description="t('settings.projects.catalogs.hint')">
        <SharedSettingsNavRow
          v-for="catalog in catalogs"
          :key="catalog.testId"
          :label="catalog.label"
          :icon="catalog.icon"
          :tint="catalog.tint"
          :to="{ path: catalog.path, query: returnToQuery(route.fullPath) }"
          :test-id="catalog.testId"
        />
      </SharedSettingsNavList>
    </template>
  </SharedSettingsPage>
  <NuxtPage v-else />
</template>
