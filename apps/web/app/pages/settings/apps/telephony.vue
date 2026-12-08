<script setup lang="ts">
import TelephonyExtensionsCard from '@/components/telephony/TelephonyExtensionsCard.vue'
import TelephonyLinesCard from '@/components/telephony/TelephonyLinesCard.vue'
import TelephonyRecordingSettingsCard from '@/components/telephony/TelephonyRecordingSettingsCard.vue'

/**
 * The telephony application's settings under Settings > Applications. Three parts: lines (SIP trunks and FXO/GSM
 * gateways), extensions, and recording settings. Adding a line opens `SharedCreatePanel` over this page via `<NuxtPage />`,
 * while editing a line (`/settings/apps/telephony/lines/<id>/edit`) renders as a full sub-page.
 */
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const { parts, shows } = useSettingsPage('telephony')
const canManage = computed(() => can('telephony.manage'))
const normalizedPath = computed(() => route.path.replace(/\/+$/, '') || '/')
const isSubPage = computed(() => /^\/settings\/apps\/telephony\/lines\/(?!new$)[^/]+\/edit(?:\/|$)/.test(normalizedPath.value))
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
        <TelephonyRecordingSettingsCard v-if="shows('recording')" id="recording" :can-edit="canManage" />
      </template>
    </SharedSettingsPage>
    <NuxtPage />
  </template>
</template>
