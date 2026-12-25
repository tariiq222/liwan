<script setup lang="ts">
import AppointmentBookingCard from '@/components/appointments/settings/AppointmentBookingCard.vue'
import AppointmentCancelPolicyCard from '@/components/appointments/settings/AppointmentCancelPolicyCard.vue'
import AppointmentCancelReasonsCard from '@/components/appointments/settings/AppointmentCancelReasonsCard.vue'
import AppointmentPresetCard from '@/components/appointments/settings/AppointmentPresetCard.vue'
import AppointmentRequesterCard from '@/components/appointments/settings/AppointmentRequesterCard.vue'
import { mergeReasonRows, useAppointmentReasons } from '@/composables/appointments/useAppointmentReasons'
import { useAppointmentSettings } from '@/composables/appointments/useAppointmentSettings'

// The appointment policy of the company under the telephony-appointments domain: booking timing rules and requester
// fields sit on the main Appointments tab, while the sector preset and cancellation policy/reasons sit on the Settings
// tab; both stay mounted via v-show so unsaved drafts survive tab switches. Every part is shown to the holder of
// `appointments.bookings.manage` only.
const route = useRoute()
const hydrated = useHydrated()
const { t } = useI18n()
const { can } = useAccess()
const domain = useSettingsDomain('telephony-appointments')
const { parts, shows } = useSettingsPage('appointments')
const enabled = computed(() => parts.value.length > 0)
const settings = useAppointmentSettings(enabled)
const activeCancelReasons = useAppointmentReasons({ kind: 'cancel', active: 'true', limit: 200 }, enabled)
const archivedCancelReasons = useAppointmentReasons({ kind: 'cancel', active: 'false', limit: 200 }, enabled)
const canEdit = computed(() => can('appointments.bookings.manage'))
const cancelReasonRows = computed(() => mergeReasonRows(
  { items: activeCancelReasons.data.value?.items ?? [], updatedAt: activeCancelReasons.dataUpdatedAt.value },
  { items: archivedCancelReasons.data.value?.items ?? [], updatedAt: archivedCancelReasons.dataUpdatedAt.value },
))
const hasActiveCancelReasons = computed(() => (activeCancelReasons.data.value?.items.length ?? 0) > 0)
const cancelReasonsLoading = computed(() => activeCancelReasons.isLoading.value || archivedCancelReasons.isLoading.value)
const cancelReasonsError = computed(() =>
  activeCancelReasons.data.value && archivedCancelReasons.data.value
    ? null
    : (activeCancelReasons.error.value ?? archivedCancelReasons.error.value),
)
function retryCancelReasons() {
  void activeCancelReasons.refetch()
  void archivedCancelReasons.refetch()
}
const onSettingsTab = computed(() => {
  const hash = hydrated.value ? route.hash.replace(/^#/, '') : ''
  if (hash === 'preset' || hash === 'cancellation' || hash === 'cancel-reasons') return true
  if (hash === 'booking' || hash === 'requester') return false
  return route.query.tab === 'settings'
})
const domainTabs = computed(() => domain.buildTabs([
  {
    id: 'telephony',
    labelKey: 'settings.domains.telephony-appointments.tabs.telephony',
    to: { path: domain.pageTarget('telephony') ?? '/settings/apps/telephony', query: { tab: 'telephony' } },
    visible: domain.hasPage('telephony'),
    active: false,
  },
  {
    id: 'appointments',
    labelKey: 'settings.domains.telephony-appointments.tabs.appointments',
    to: { path: '/settings/apps/appointments', query: {}, hash: '' },
    visible: domain.hasPage('appointments'),
    active: !onSettingsTab.value,
  },
  {
    id: 'settings',
    labelKey: 'settings.domains.telephony-appointments.tabs.settings',
    to: { path: '/settings/apps/appointments', query: { tab: 'settings' }, hash: '' },
    visible: domain.hasPage('appointments'),
    active: onSettingsTab.value,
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
    <SharedPageHeader
      :title="domain.title.value || t('appointments.title')"
      :description="domain.hasPage('telephony') ? domain.description.value : undefined"
    />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedRouteTabs
        v-if="domainTabs.length"
        :items="domainTabs"
        :ariaLabel="domain.title.value || t('settings.domains.telephony-appointments.title')"
      />
      <SharedPageState
        empty-icon="i-lucide-settings"
        :loading="settings.isLoading.value"
        :error="settings.data.value ? null : settings.error.value"
        :empty="!settings.data.value"
        @retry="settings.refetch()"
      >
        <template v-if="settings.data.value">
          <div v-show="!onSettingsTab" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-appointments">
            <AppointmentBookingCard v-if="shows('booking')" :settings="settings.data.value" :can-edit="canEdit" :reload-settings="reloadSettings" />
            <AppointmentRequesterCard v-if="shows('requester')" :settings="settings.data.value" :can-edit="canEdit" :reload-settings="reloadSettings" />
          </div>
          <div v-show="onSettingsTab" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-settings">
            <AppointmentPresetCard v-if="shows('preset')" :settings="settings.data.value" :can-edit="canEdit" :reload-settings="reloadSettings" />
            <AppointmentCancelPolicyCard
              v-if="shows('cancellation')"
              :settings="settings.data.value"
              :can-edit="canEdit"
              :has-active-reasons="hasActiveCancelReasons"
              :reload-settings="reloadSettings"
            />
            <AppointmentCancelReasonsCard
              v-if="shows('cancel-reasons')"
              :rows="cancelReasonRows"
              :loading="cancelReasonsLoading"
              :error="cancelReasonsError"
              :can-edit="canEdit"
              @retry="retryCancelReasons"
            />
          </div>
        </template>
      </SharedPageState>
    </template>
  </SharedSettingsPage>
</template>
