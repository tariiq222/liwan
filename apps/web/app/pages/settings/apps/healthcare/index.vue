<script setup lang="ts">
import BranchStrictCard from '@/components/access/branches/BranchStrictCard.vue'
import HealthcareSettingsForm from '@/components/healthcare/SettingsForm.vue'
import { HEALTHCARE_SETTINGS_SECTIONS, type HealthcareSettingsSection } from '@/components/healthcare/settingsFields'
import { useHealthcareSettings } from '@/composables/healthcare/useHealthcareSettings'
import { useVisitedSettingsParts } from '@/composables/settings/useVisitedSettingsParts'
import { isRootCompanySession } from '@/utils/customerCapabilities'

// The healthcare settings under Settings > Applications: the patient file and its confidentiality, then visits and
// prescriptions, then the two branch switches. Whoever holds any healthcare capability reads the values; the settings
// capability changes them. Each switch card hides itself when it cannot be read.
const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const { title, description, icon } = useSettingsDomain('healthcare')
const { parts, shows, tabItems, inTab } = useSettingsPage('healthcare')
const readPart = useVisitedSettingsParts(parts, inTab)

const sections = Object.keys(HEALTHCARE_SETTINGS_SECTIONS) as HealthcareSettingsSection[]
const canManage = computed(() => can('healthcare.settings.manage'))
const inRootCompany = computed(() => isRootCompanySession(me.value))
const identity = computed(() => me.value ? `${me.value.id}:${me.value.company.id}` : '')
const settings = useHealthcareSettings(() => sections.some(readPart))
// The explicit reload after a 409: the form gets the current values or the refetch's failure, never stale cached data.
async function reloadSettings() {
  const result = await settings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="title" :description="description" :icon="icon" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedRouteTabs :items="tabItems" :ariaLabel="t('healthcare.settings.tabs.label')" />

      <SharedPageState
        v-if="sections.some(section => readPart(section) && inTab(section))"
        empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch"
      />
      <!-- Cards mount on the first visit of their tab and stay mounted, so drafts survive tab switches and save together. -->
      <template v-if="settings.data.value">
        <template v-for="section in sections" :key="`${section}:${identity}`">
          <div v-if="readPart(section)" v-show="inTab(section)">
            <HealthcareSettingsForm :section="section" :settings="settings.data.value" :can-edit="canManage" :in-root-company="inRootCompany" :reload="reloadSettings" />
          </div>
        </template>
      </template>
      <section v-if="shows('branch-access')" v-show="inTab('branch-access')" id="branch-access" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
        <BranchStrictCard scope="healthcare" path="/api/v1/healthcare/branch-strictness" :can-read="canManage" :can-edit="canManage" />
        <BranchStrictCard scope="healthcare_records" path="/api/v1/healthcare/records/branch-strictness" :can-read="canManage" :can-edit="canManage" />
      </section>
    </template>
  </SharedSettingsPage>
</template>
