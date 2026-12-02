<script setup lang="ts">
import { computed, ref } from 'vue'
import { ApiError } from '@/composables/useApi'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import {
  MaintenancePreferencePatchSchema,
  type MaintenanceBooking, type MaintenancePreference, type MaintenancePreferencePatch, type MaintenanceSnapshot,
} from '@liwan/contracts'

const COMMON_TIMEZONES = [
  'Asia/Riyadh', 'Asia/Dubai', 'Asia/Kuwait', 'Asia/Qatar', 'Asia/Bahrain', 'Asia/Muscat',
  'Asia/Baghdad', 'Asia/Amman', 'Asia/Beirut', 'Africa/Cairo', 'Africa/Casablanca',
  'Europe/London', 'Europe/Istanbul', 'America/New_York', 'UTC',
] as const

const props = withDefaults(defineProps<{
  snapshot: MaintenanceSnapshot
  canEdit?: boolean
  pending?: boolean
  reload: () => Promise<MaintenanceSnapshot>
  savePreference: (value: MaintenancePreferencePatch) => Promise<MaintenancePreference>
  updateBooking: (id: number, value: { status: 'cancelled'; revision: number }) => Promise<unknown>
}>(), { canEdit: true })
const { t, locale } = useI18n()
const hydrated = useHydrated()
interface PreferenceDraft { timezone: string; weekday: number; startMinute: number; durationMinutes: number }
const readPreference = (value: MaintenancePreference | null): PreferenceDraft => ({
  timezone: value?.timezone ?? 'UTC', weekday: value?.weekday ?? 4, startMinute: value?.startMinute ?? 120, durationMinutes: value?.durationMinutes ?? 60,
})
const { draft, state, save: savePreferenceDraft, revert, reload: reloadPreference } = useSettingsForm<MaintenancePreference | null, PreferenceDraft>({
  source: () => props.snapshot.preference,
  read: readPreference,
  save: (values, latest) => {
    const parsed = MaintenancePreferencePatchSchema.safeParse({ timezone: values.timezone, weekday: Number(values.weekday), startMinute: Number(values.startMinute), durationMinutes: Number(values.durationMinutes), revision: latest?.revision ?? 0 })
    if (!parsed.success) throw new ApiError(422, 'invalid', t('settings.maintenance.invalid'))
    return props.savePreference(parsed.data)
  },
  reload: async () => (await props.reload()).preference,
})
const startTime = computed({
  get: () => `${String(Math.floor(draft.value.startMinute / 60)).padStart(2, '0')}:${String(draft.value.startMinute % 60).padStart(2, '0')}`,
  set: (value: string) => { const [hour, minute] = value.split(':').map(Number); draft.value.startMinute = hour! * 60 + minute! },
})
// The saved window's zone formats the release deadlines; the draft only counts once it is saved.
const timezone = computed(() => props.snapshot.preference?.timezone ?? 'UTC')
const timezoneItems = computed(() => {
  const intlZones = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : []
  const set = new Set<string>([...COMMON_TIMEZONES, ...intlZones])
  if (draft.value.timezone) set.add(draft.value.timezone)
  return [...set]
})
const cancelTarget = ref<MaintenanceBooking | null>(null)
const error = ref('')
const busy = ref(false)
const savingDefault = ref(false)
const disabled = computed(() => !hydrated.value || !props.canEdit || busy.value || props.pending)
const locked = computed(() => disabled.value || state.value.saving || state.value.reloading || savingDefault.value)
const deadlinePassed = (item: { deadlineAt: string }) => new Date(item.deadlineAt).getTime() <= Date.now()
const available = computed(() => props.snapshot.releases.items.filter(item => item.scope === 'tenant' && item.status === 'supported' && !deadlinePassed(item) && !props.snapshot.bookings.items.some(booking => booking.releaseId === item.id && booking.status !== 'cancelled')))
const weekdays = computed(() => Array.from({ length: 7 }, (_, value) => ({ value, label: t(`settings.maintenance.weekdays.${value}`) })))
function message(cause: unknown) {
  return cause instanceof Error ? cause.message : t('errors.generic')
}
async function confirmDefaultPreference() {
  if (locked.value || props.snapshot.preference || state.value.dirty) return
  savingDefault.value = true; error.value = ''
  try {
    const parsed = MaintenancePreferencePatchSchema.safeParse({
      timezone: draft.value.timezone,
      weekday: Number(draft.value.weekday),
      startMinute: Number(draft.value.startMinute),
      durationMinutes: Number(draft.value.durationMinutes),
      revision: 0,
    })
    if (!parsed.success) throw new ApiError(422, 'invalid', t('settings.maintenance.invalid'))
    await props.savePreference(parsed.data)
  } catch (cause) { error.value = message(cause) } finally { savingDefault.value = false }
}
async function cancelBooking() {
  if (disabled.value || !cancelTarget.value) return
  busy.value = true; error.value = ''
  try {
    await props.updateBooking(cancelTarget.value.id, { status: 'cancelled', revision: cancelTarget.value.revision })
    cancelTarget.value = null
  } catch (cause) { error.value = message(cause) } finally { busy.value = false }
}
function formatDate(value: string, zone = timezone.value) {
  try { return new Intl.DateTimeFormat(locale.value, { timeZone: zone, dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value)) } catch { return value }
}
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)">
    <UAlert v-if="error" data-testid="maintenance-bookings-error" color="error" :title="error" />
    <SharedSettingsCard id="maintenance" v-bind="state" data-testid="maintenance-preference-form" :title="t('settings.maintenance.preference')" :description="t('settings.maintenance.preferenceHint')" :can-edit="props.canEdit" @save="savePreferenceDraft" @revert="revert" @reload="reloadPreference">
      <template v-if="props.canEdit && !props.snapshot.preference && !state.dirty" #actions>
        <UButton type="button" size="xs" color="neutral" variant="outline" :loading="savingDefault" :disabled="locked" data-testid="maintenance-preference-confirm-default" @click="confirmDefaultPreference">
          {{ t('settings.maintenance.saveDefault') }}
        </UButton>
      </template>
      <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
        <UFormField :label="t('settings.maintenance.timezone')" name="timezone">
          <USelectMenu v-model="draft.timezone" :items="timezoneItems" class="w-full" data-testid="maintenance-timezone" :disabled="locked" dir="ltr" />
        </UFormField>
        <UFormField :label="t('settings.maintenance.weekday')" name="weekday">
          <USelect v-model="draft.weekday" class="w-full" :items="weekdays" :disabled="locked" />
        </UFormField>
        <UFormField :label="t('settings.maintenance.startTime')" name="startTime">
          <UInput v-model="startTime" class="w-full" type="time" dir="ltr" :disabled="locked" />
        </UFormField>
        <UFormField :label="t('settings.maintenance.duration')" :help="t('settings.maintenance.durationHint')" name="duration">
          <UInputNumber v-model="draft.durationMinutes" class="w-full" data-testid="maintenance-duration" :min="1" :max="1440" :step="1" :disabled="locked" />
        </UFormField>
      </div>
    </SharedSettingsCard>
    <SharedRecordSection variant="list" :title="t('settings.maintenance.releases')">
      <p v-if="!snapshot.releases.items.length" class="p-(--liwan-card-pad) text-sm text-muted">{{ t('settings.maintenance.noReleases') }}</p>
      <article v-for="notice in snapshot.releases.items" :key="notice.id" class="space-y-2 p-(--liwan-card-pad)">
        <div class="flex flex-wrap items-center gap-2">
          <h3 class="font-semibold" dir="ltr">{{ notice.releaseId }}</h3>
          <SharedStatusBadge tone="neutral" :label="t(`settings.maintenance.scope.${notice.scope}`)" />
          <SharedStatusBadge tone="neutral" :label="t(`settings.maintenance.releaseStatus.${notice.status}`)" />
          <SharedStatusBadge v-if="notice.urgency === 'security'" tone="warning" :label="t('settings.maintenance.security')" />
          <SharedStatusBadge v-if="deadlinePassed(notice)" tone="destructive" :label="t('settings.maintenance.deadlinePassed')" />
        </div>
        <p>{{ t('settings.maintenance.deadline', { date: formatDate(notice.deadlineAt), zone: timezone }) }}</p>
        <p>{{ t('settings.maintenance.estimate', { seconds: notice.estimatedSeconds }) }}</p>
        <p class="whitespace-pre-wrap">{{ notice.policy }}</p>
        <p v-if="notice.scope !== 'tenant'" class="text-muted">{{ t('settings.maintenance.sharedScope') }}</p>
      </article>
    </SharedRecordSection>
    <SharedRecordSection variant="list" :title="t('settings.maintenance.bookings')">
      <template #actions>
        <UButton v-if="props.canEdit && available.length" to="/settings/system/maintenance/new" icon="i-lucide-plus" data-testid="maintenance-booking-add">{{ t('settings.maintenance.newBooking') }}</UButton>
      </template>
      <p v-if="!snapshot.bookings.items.length" class="p-(--liwan-card-pad) text-sm text-muted">{{ t('settings.maintenance.noBookings') }}</p>
      <article v-for="booking in snapshot.bookings.items" :key="booking.id" class="space-y-2 p-(--liwan-card-pad)">
        <h3 class="font-semibold">{{ snapshot.releases.items.find(item => item.id === booking.releaseId)?.releaseId ?? booking.releaseId }}</h3>
        <p>{{ formatDate(booking.scheduledAt, booking.timezone) }} · {{ booking.timezone }}</p>
        <p>{{ t('settings.maintenance.windowMinutes', { minutes: booking.durationMinutes }) }}</p>
        <SharedStatusBadge tone="neutral" :label="t(`settings.maintenance.status.${booking.status}`)" />
        <div v-if="props.canEdit && booking.status === 'scheduled'" class="flex gap-2">
          <UButton :to="`/settings/system/maintenance/${booking.id}/edit`" color="neutral" variant="outline" :data-testid="`maintenance-edit-${booking.id}`">{{ t('settings.maintenance.editBooking') }}</UButton>
          <UButton type="button" color="error" variant="outline" :disabled="disabled" :data-testid="`maintenance-cancel-${booking.id}`" @click="cancelTarget = { ...booking }">{{ t('settings.maintenance.cancelBooking') }}</UButton>
        </div>
        <SharedInlineConfirm v-if="props.canEdit && booking.status === 'scheduled' && cancelTarget?.id === booking.id" :title="t('settings.maintenance.confirmCancel')" :confirm-label="t('settings.maintenance.cancelBooking')" :pending="busy" :disabled="disabled" @confirm="cancelBooking" @cancel="cancelTarget = null" />
      </article>
    </SharedRecordSection>
  </div>
</template>
