<script setup lang="ts">
import { computed, ref } from 'vue'
import { ApiError } from '@/composables/useApi'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import {
  MaintenancePreferencePatchSchema,
  type MaintenanceBooking, type MaintenancePreference, type MaintenancePreferencePatch, type MaintenanceSnapshot,
} from '@liwan/contracts'

const COMMON_TIMEZONE_KEYS: Record<string, string> = {
  'Asia/Riyadh': 'settings.maintenance.timezones.riyadh',
  'Asia/Dubai': 'settings.maintenance.timezones.dubai',
  'Asia/Kuwait': 'settings.maintenance.timezones.kuwait',
  'Asia/Qatar': 'settings.maintenance.timezones.qatar',
  'Asia/Bahrain': 'settings.maintenance.timezones.bahrain',
  'Asia/Muscat': 'settings.maintenance.timezones.muscat',
  'Asia/Baghdad': 'settings.maintenance.timezones.baghdad',
  'Asia/Amman': 'settings.maintenance.timezones.amman',
  'Asia/Beirut': 'settings.maintenance.timezones.beirut',
  'Africa/Cairo': 'settings.maintenance.timezones.cairo',
  'Africa/Casablanca': 'settings.maintenance.timezones.casablanca',
  'Europe/Istanbul': 'settings.maintenance.timezones.istanbul',
  'Europe/London': 'settings.maintenance.timezones.london',
  'America/New_York': 'settings.maintenance.timezones.newYork',
  UTC: 'settings.maintenance.timezones.utc',
}
const COMMON_TIMEZONES = Object.keys(COMMON_TIMEZONE_KEYS)

const props = withDefaults(defineProps<{
  snapshot: MaintenanceSnapshot
  canEdit?: boolean
  pending?: boolean
  reload: () => Promise<MaintenanceSnapshot>
  savePreference: (value: MaintenancePreferencePatch) => Promise<MaintenancePreference>
  updateBooking: (id: number, value: { status: 'cancelled'; revision: number }) => Promise<unknown>
}>(), { canEdit: true })
const { t, locale } = useI18n()
const { me } = useMe()
const hydrated = useHydrated()
const defaultTimezone = computed(() => me.value?.tz || 'Asia/Riyadh')
interface PreferenceDraft { timezone: string; weekday: number; startMinute: number; durationMinutes: number }
const readPreference = (value: MaintenancePreference | null): PreferenceDraft => ({
  timezone: value?.timezone ?? defaultTimezone.value,
  weekday: value?.weekday ?? 4,
  startMinute: value?.startMinute ?? 120,
  durationMinutes: value?.durationMinutes ?? 60,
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
const startTimeItems = computed(() => {
  const activeLocale = locale?.value || 'ar'
  const formatter = (() => {
    try {
      return new Intl.DateTimeFormat(activeLocale, { hour: '2-digit', minute: '2-digit', numberingSystem: 'latn', timeZone: 'UTC' })
    } catch {
      return null
    }
  })()
  const slots = new Set<number>(Array.from({ length: 48 }, (_, index) => index * 30))
  const current = Number(draft.value.startMinute)
  if (Number.isInteger(current) && current >= 0 && current < 1440) slots.add(current)
  return [...slots].sort((a, b) => a - b).map(value => {
    const hour = Math.floor(value / 60)
    const minute = value % 60
    const label = formatter
      ? formatter.format(new Date(Date.UTC(2020, 0, 1, hour, minute)))
      : `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`
    return { value, label }
  })
})
// The saved window's zone formats the release deadlines; the draft only counts once it is saved.
const timezone = computed(() => props.snapshot.preference?.timezone ?? defaultTimezone.value)
const referenceDate = new Date()
const utcOffsetCache = new Map<string, string | null>()
function utcOffset(tz: string): string | null {
  if (utcOffsetCache.has(tz)) return utcOffsetCache.get(tz) ?? null
  let offset: string | null = null
  if (tz === 'UTC') {
    offset = 'UTC'
  } else {
    try {
      const part = new Intl.DateTimeFormat('en-US', {
        timeZone: tz,
        timeZoneName: 'shortOffset',
      }).formatToParts(referenceDate).find(entry => entry.type === 'timeZoneName')?.value
      if (part === 'GMT' || part === 'UTC') offset = 'UTC+0'
      else if (part) offset = part.replace(/^GMT/, 'UTC')
    } catch {
      offset = null
    }
  }
  utcOffsetCache.set(tz, offset)
  return offset
}
function formatTimezoneLabel(tz: string): string {
  const offset = utcOffset(tz)
  const key = COMMON_TIMEZONE_KEYS[tz]
  if (key) {
    const name = t(key)
    return offset ? `${name} (${offset})` : name
  }
  const readable = tz.replace(/_/g, ' ').replace(/\//g, ' / ')
  return offset ? `${readable} (${offset})` : readable
}
const timezoneItems = computed(() => {
  void locale?.value
  const intlZones = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : []
  const set = new Set<string>([...COMMON_TIMEZONES, ...intlZones])
  if (draft.value.timezone) set.add(draft.value.timezone)
  return [...set].map(value => ({ value, label: formatTimezoneLabel(value) }))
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
  try { return new Intl.DateTimeFormat(locale?.value || 'ar', { timeZone: zone, dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value)) } catch { return value }
}
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)">
    <UAlert v-if="error" data-testid="maintenance-bookings-error" color="error" :title="error" />
    <SharedSettingsCard id="maintenance" v-bind="state" data-testid="maintenance-preference-form" :title="t('settings.maintenance.preference')" :description="t('settings.maintenance.preferenceHint')" :can-edit="props.canEdit" :default-pending="!props.snapshot.preference" @save="savePreferenceDraft" @revert="revert" @reload="reloadPreference">
      <template v-if="props.canEdit && !props.snapshot.preference && !state.dirty" #actions>
        <UButton type="button" size="sm" color="neutral" variant="outline" :loading="savingDefault" :disabled="locked" data-testid="maintenance-preference-confirm-default" @click="confirmDefaultPreference">
          {{ t('settings.maintenance.saveDefault') }}
        </UButton>
      </template>
      <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
        <UFormField :label="t('settings.maintenance.timezone')" name="timezone">
          <USelectMenu v-model="draft.timezone" :items="timezoneItems" value-key="value" class="w-full" data-testid="maintenance-timezone" :disabled="locked" />
        </UFormField>
        <UFormField :label="t('settings.maintenance.weekday')" name="weekday">
          <USelect v-model="draft.weekday" class="w-full" :items="weekdays" :disabled="locked" />
        </UFormField>
        <UFormField :label="t('settings.maintenance.startTime')" name="startTime">
          <USelect v-model="draft.startMinute" class="w-full" :items="startTimeItems" data-testid="maintenance-start-time" :disabled="locked" />
        </UFormField>
        <UFormField :label="t('settings.maintenance.duration')" :help="t('settings.maintenance.durationHint')" name="duration">
          <UInputNumber v-model="draft.durationMinutes" class="w-full" data-testid="maintenance-duration" :min="1" :max="1440" :step="1" :disabled="locked" />
        </UFormField>
      </div>
    </SharedSettingsCard>
    <SharedRecordSection variant="panel" :title="t('settings.maintenance.updatesAndBookings')" data-testid="maintenance-updates-bookings">
      <template v-if="props.canEdit && available.length" #actions>
        <UButton to="/settings/system/maintenance/new" size="sm" icon="i-lucide-plus" data-testid="maintenance-booking-add">{{ t('settings.maintenance.newBooking') }}</UButton>
      </template>
      <div class="divide-y divide-default">
        <div class="space-y-3 pb-4" data-testid="maintenance-releases">
          <h3 class="text-xs font-semibold text-muted">{{ t('settings.maintenance.releases') }}</h3>
          <p v-if="!snapshot.releases.items.length" class="text-sm text-muted">{{ t('settings.maintenance.noReleases') }}</p>
          <div v-else class="grid gap-3">
            <SharedSubCard v-for="notice in snapshot.releases.items" :key="notice.id" as="article" class="space-y-2">
              <div class="flex flex-wrap items-center gap-2">
                <h4 class="font-semibold" dir="ltr">{{ notice.releaseId }}</h4>
                <SharedStatusBadge tone="neutral" :label="t(`settings.maintenance.scope.${notice.scope}`)" />
                <SharedStatusBadge tone="neutral" :label="t(`settings.maintenance.releaseStatus.${notice.status}`)" />
                <SharedStatusBadge v-if="notice.urgency === 'security'" tone="warning" :label="t('settings.maintenance.security')" />
                <SharedStatusBadge v-if="deadlinePassed(notice)" tone="destructive" :label="t('settings.maintenance.deadlinePassed')" />
              </div>
              <p class="text-sm">{{ t('settings.maintenance.deadline', { date: formatDate(notice.deadlineAt), zone: formatTimezoneLabel(timezone) }) }}</p>
              <p class="text-sm">{{ t('settings.maintenance.estimate', { seconds: notice.estimatedSeconds }) }}</p>
              <p class="whitespace-pre-wrap text-sm">{{ notice.policy }}</p>
              <p v-if="notice.scope !== 'tenant'" class="text-sm text-muted">{{ t('settings.maintenance.sharedScope') }}</p>
            </SharedSubCard>
          </div>
        </div>
        <div class="space-y-3 pt-4" data-testid="maintenance-bookings">
          <h3 class="text-xs font-semibold text-muted">{{ t('settings.maintenance.bookings') }}</h3>
          <p v-if="!snapshot.bookings.items.length" class="text-sm text-muted">{{ t('settings.maintenance.noBookings') }}</p>
          <div v-else class="grid gap-3">
            <SharedSubCard v-for="booking in snapshot.bookings.items" :key="booking.id" as="article" class="space-y-2">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <h4 class="font-semibold">{{ snapshot.releases.items.find(item => item.id === booking.releaseId)?.releaseId ?? booking.releaseId }}</h4>
                <SharedStatusBadge tone="neutral" :label="t(`settings.maintenance.status.${booking.status}`)" />
              </div>
              <p class="text-sm">{{ formatDate(booking.scheduledAt, booking.timezone) }} · {{ formatTimezoneLabel(booking.timezone) }}</p>
              <p class="text-sm text-muted">{{ t('settings.maintenance.windowMinutes', { minutes: booking.durationMinutes }) }}</p>
              <div v-if="props.canEdit && booking.status === 'scheduled'" class="flex flex-wrap gap-2">
                <UButton :to="`/settings/system/maintenance/${booking.id}/edit`" size="sm" color="neutral" variant="outline" :data-testid="`maintenance-edit-${booking.id}`">{{ t('settings.maintenance.editBooking') }}</UButton>
                <UButton type="button" size="sm" color="error" variant="outline" :disabled="disabled" :data-testid="`maintenance-cancel-${booking.id}`" @click="cancelTarget = { ...booking }">{{ t('settings.maintenance.cancelBooking') }}</UButton>
              </div>
              <SharedInlineConfirm v-if="props.canEdit && booking.status === 'scheduled' && cancelTarget?.id === booking.id" :title="t('settings.maintenance.confirmCancel')" :confirm-label="t('settings.maintenance.cancelBooking')" :pending="busy" :disabled="disabled" @confirm="cancelBooking" @cancel="cancelTarget = null" />
            </SharedSubCard>
          </div>
        </div>
      </div>
    </SharedRecordSection>
  </div>
</template>
