<script setup lang="ts">
import { hasFeature } from '@/modules/registry'
import TelephonyBusinessHoursSettingsCard from '@/components/telephony/TelephonyBusinessHoursSettingsCard.vue'
import TelephonyBreakReasonsCard from '@/components/telephony/TelephonyBreakReasonsCard.vue'
import TelephonyExtensionsCard from '@/components/telephony/TelephonyExtensionsCard.vue'
import TelephonyLinesCard from '@/components/telephony/TelephonyLinesCard.vue'
import TelephonyQueueSettingsCard from '@/components/telephony/TelephonyQueueSettingsCard.vue'
import TelephonyQueuesCard from '@/components/telephony/TelephonyQueuesCard.vue'
import TelephonyRecordingSettingsCard from '@/components/telephony/TelephonyRecordingSettingsCard.vue'

/**
 * The telephony application's settings under the telephony-appointments domain: domain tabs link Telephony,
 * Appointments (when visible) and Settings (hours, recording, queue defaults and break reasons), while hidden tabs
 * stay mounted via v-show so unsaved drafts survive tab switches. Adding a line or a queue opens `SharedCreatePanel`
 * over this page via `<NuxtPage />`, while IVR and editing a line/queue render as full sub-pages.
 */
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const domain = useSettingsDomain('telephony-appointments')
const { parts, shows, activeTab } = useSettingsPage('telephony')
const { me } = useMe()
const canManage = computed(() => can('telephony.manage'))
const hoursWithdrawn = computed(() => canManage.value && !hasFeature(me.value, 'telephony.ivr'))
const onSettingsTab = computed(() => activeTab.value === 'settings')
const domainTabs = computed(() => domain.buildTabs([
  {
    id: 'telephony',
    labelKey: 'settings.domains.telephony-appointments.tabs.telephony',
    to: { path: '/settings/apps/telephony', query: { tab: 'telephony' }, hash: '' },
    visible: domain.hasPage('telephony'),
    active: !onSettingsTab.value,
  },
  {
    id: 'appointments',
    labelKey: 'settings.domains.telephony-appointments.tabs.appointments',
    to: domain.pageTarget('appointments') ?? '/settings/apps/appointments',
    visible: domain.hasPage('appointments'),
    active: false,
  },
  {
    id: 'settings',
    labelKey: 'settings.domains.telephony-appointments.tabs.settings',
    to: { path: '/settings/apps/telephony', query: { tab: 'settings' }, hash: '' },
    visible: domain.hasPage('telephony'),
    active: onSettingsTab.value,
  },
]))
const normalizedPath = computed(() => route.path.replace(/\/+$/, '') || '/')
const isSubPage = computed(() => normalizedPath.value === '/settings/apps/telephony/ivr' || /^\/settings\/apps\/telephony\/(?:lines|queues)\/(?!new$)[^/]+\/edit(?:\/|$)/.test(normalizedPath.value))
</script>

<template>
  <NuxtPage v-if="isSubPage" />
  <template v-else>
    <SharedSettingsPage>
      <SharedPageHeader
        :title="domain.title.value || t('telephony.title')"
        :description="domain.hasPage('appointments') ? domain.description.value : undefined"
      />
      <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
      <template v-else>
        <SharedRouteTabs
          v-if="domainTabs.length"
          :items="domainTabs"
          :ariaLabel="domain.title.value || t('settings.domains.telephony-appointments.title')"
        />
        <div v-show="!onSettingsTab" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-telephony">
          <TelephonyLinesCard v-if="shows('lines')" id="lines" :can-edit="canManage" />
          <TelephonyExtensionsCard v-if="shows('extensions')" id="extensions" :can-edit="canManage" />
          <SharedSettingsNavList v-if="shows('ivr')">
            <SharedSettingsNavRow
              id="ivr"
              class="liwan-settings-anchor"
              to="/settings/apps/telephony/ivr"
              icon="i-lucide-workflow"
              tint="violet"
              :label="t('telephony.ivr.title')"
              :summary="t('telephony.ivr.entryHint')"
              test-id="telephony-ivr-row"
            />
          </SharedSettingsNavList>
          <TelephonyQueuesCard v-if="shows('queues')" id="queues" :can-edit="canManage" />
        </div>
        <div v-show="onSettingsTab" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-settings">
          <TelephonyBusinessHoursSettingsCard v-if="shows('businessHours')" id="businessHours" :can-edit="canManage" />
          <TelephonyBusinessHoursSettingsCard v-else-if="hoursWithdrawn" id="businessHours" :can-edit="canManage" withdrawn />
          <TelephonyRecordingSettingsCard v-if="shows('recording')" id="recording" :can-edit="canManage" />
          <TelephonyQueueSettingsCard v-if="shows('queueSettings')" id="queueSettings" :can-edit="canManage" />
          <TelephonyBreakReasonsCard v-if="shows('breakReasons')" id="breakReasons" :can-edit="canManage" />
        </div>
      </template>
    </SharedSettingsPage>
    <NuxtPage />
  </template>
</template>
