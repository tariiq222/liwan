<script setup lang="ts">
import ProcessList from '@/components/operations/ProcessList.vue'
import { useProcessListPage } from '@/composables/operations/listPage'

const { t } = useI18n()
const page = useProcessListPage()
const domain = useSettingsDomain('work-projects')
useSettingsPage('operations')
const backTo = computed(() => domain.pageTarget('projects') ?? undefined)
const domainTabs = computed(() => domain.buildTabs([
  {
    id: 'projects',
    labelKey: 'settings.domains.work-projects.tabs.projects',
    to: domain.pageTarget('projects') ?? '/settings/apps/projects',
    visible: domain.hasPage('projects'),
    active: false,
  },
  {
    id: 'operations',
    labelKey: 'settings.domains.work-projects.tabs.operations',
    to: '/settings/apps/operations/processes',
    visible: domain.hasPage('operations') || domain.hasPage('meetings'),
    active: true,
  },
  {
    id: 'settings',
    labelKey: 'settings.domains.work-projects.tabs.settings',
    to: { path: '/settings/apps/projects', query: { tab: 'reminders' } },
    visible: domain.hasPage('projects'),
    active: false,
  },
]))
</script>

<template>
  <SharedListPage v-bind="page" :back-to="backTo" :back-label="domain.title.value || undefined">
    <SharedRouteTabs v-if="domainTabs.length" :items="domainTabs" :ariaLabel="domain.title.value || t('operations.title')" data-testid="work-projects-domain-tabs" />
    <section id="processes" class="liwan-settings-anchor">
      <ProcessList />
    </section>
    <SharedSettingsNavList v-if="domain.hasPage('meetings')" test-id="work-projects-operations-related">
      <SharedSettingsNavRow
        :label="t('nav.meetings')"
        :summary="t('meetingsSettings.schedule.hint')"
        icon="i-lucide-calendar-days"
        tint="indigo"
        :to="domain.pageTarget('meetings')!"
        test-id="work-projects-nav-meetings"
      />
    </SharedSettingsNavList>
  </SharedListPage>
</template>
