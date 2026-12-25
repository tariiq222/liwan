<script setup lang="ts">
import MeetingScheduleCard from '@/components/meetings/MeetingScheduleCard.vue'
import { useMeetingSettings } from '@/composables/useMeetingSettings'

// The meetings application's settings under the Work & Projects domain: domain tabs on top, meeting schedule settings
// card, and a calm navigation row to Operations processes when accessible.
const { t } = useI18n()
const { can } = useAccess()
const domain = useSettingsDomain('work-projects')
const { parts, shows } = useSettingsPage('meetings')
const settings = useMeetingSettings(() => shows('schedule'))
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
    to: '/settings/apps/meetings',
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
async function reloadSettings() {
  const result = await settings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="domain.title.value || t('nav.meetings')" :description="domain.description.value || undefined" :icon="domain.icon.value" />
    <SharedRouteTabs v-if="domainTabs.length" :items="domainTabs" :ariaLabel="domain.title.value || t('nav.meetings')" data-testid="work-projects-domain-tabs" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <section v-if="shows('schedule')" id="schedule" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
        <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch()">
          <MeetingScheduleCard v-if="settings.data.value" :settings="settings.data.value" :can-edit="can('meetings.settings.manage')" :reload-settings="reloadSettings" />
        </SharedPageState>
      </section>
      <SharedSettingsNavList v-if="domain.hasPage('operations')" test-id="work-projects-meetings-related">
        <SharedSettingsNavRow
          :label="t('operations.nav.processes')"
          icon="i-lucide-workflow"
          tint="indigo"
          :to="domain.pageTarget('operations')!"
          test-id="work-projects-nav-operations"
        />
      </SharedSettingsNavList>
    </template>
  </SharedSettingsPage>
</template>
