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
 * The telephony application's settings under Settings > Applications: lines (SIP trunks and FXO/GSM gateways),
 * extensions and recording, then queues, their shared settings and break reasons on a tenant with the queues feature.
 * Adding a line or a queue opens `SharedCreatePanel` over this page via `<NuxtPage />`, while editing one
 * (`.../lines/<id>/edit`, `.../queues/<id>/edit`) renders as a full sub-page.
 */
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const { parts, shows } = useSettingsPage('telephony')
const { me } = useMe()
const canManage = computed(() => can('telephony.manage'))
const hoursWithdrawn = computed(() => canManage.value && !hasFeature(me.value, 'telephony.ivr'))
const normalizedPath = computed(() => route.path.replace(/\/+$/, '') || '/')
const isSubPage = computed(() => normalizedPath.value === '/settings/apps/telephony/ivr' || /^\/settings\/apps\/telephony\/(?:lines|queues)\/(?!new$)[^/]+\/edit(?:\/|$)/.test(normalizedPath.value))
</script>

<template>
  <NuxtPage v-if="isSubPage" />
  <template v-else>
    <SharedSettingsPage>
      <SharedPageHeader :title="t('telephony.title')" />
      <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
      <template v-else>
        <TelephonyLinesCard v-if="shows('lines')" id="lines" :can-edit="canManage" />
        <TelephonyExtensionsCard v-if="shows('extensions')" id="extensions" :can-edit="canManage" />
        <TelephonyBusinessHoursSettingsCard v-if="shows('businessHours')" id="businessHours" :can-edit="canManage" />
        <TelephonyBusinessHoursSettingsCard v-else-if="hoursWithdrawn" id="businessHours" :can-edit="canManage" withdrawn />
        <SharedRecordSection v-if="shows('ivr')" id="ivr" variant="panel" :title="t('telephony.ivr.title')" :description="t('telephony.ivr.entryHint')"><UButton to="/settings/apps/telephony/ivr" icon="i-lucide-workflow" :label="t('telephony.ivr.open')" /></SharedRecordSection>
        <TelephonyRecordingSettingsCard v-if="shows('recording')" id="recording" :can-edit="canManage" />
        <TelephonyQueuesCard v-if="shows('queues')" id="queues" :can-edit="canManage" />
        <TelephonyQueueSettingsCard v-if="shows('queueSettings')" id="queueSettings" :can-edit="canManage" />
        <TelephonyBreakReasonsCard v-if="shows('breakReasons')" id="breakReasons" :can-edit="canManage" />
      </template>
    </SharedSettingsPage>
    <NuxtPage />
  </template>
</template>
