<script setup lang="ts">
import { useNow } from '@vueuse/core'
import type { AppointmentAttendance } from '@liwan/contracts'
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { STATUS_COLOR } from '@liwan/ui/app/utils/statusTone'
import { ApiError } from '@/composables/useApi'
import {
  bookingCancelBody, bookingCancelGate, canSubmitBookingCancel, isCancelReasonRefusal, isCancelReasonRequired,
  useAppointmentReasons,
} from '@/composables/appointments/useAppointmentReasons'
import { useAppointmentSettings } from '@/composables/appointments/useAppointmentSettings'
import { useAppointmentBooking, useAppointmentBookingMutation } from '@/composables/appointments/useAppointments'
import { bookingDateTime } from '@/utils/appointmentTime'
import { appointmentAttendanceOptions, appointmentHeroTone, appointmentStateTone } from '@/utils/appointmentKpis'

// One booking: who asked, when it is, and the actions the server allows. «المواعيد» is a staff application, so the page
// is the record a receptionist opens to confirm, reschedule, cancel, mark attendance or copy the requester's booking link.
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const toast = useToast()
const hydrated = useHydrated()
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
// The edit page is a child route: this page draws the record only on the record's own path, so the two do not stack.
const isRecord = computed(() => route.path.replace(/\/+$/, '') === `/appointments/${route.params.id}`)
const backTo = computed(() => safeReturnTo(route.query.returnTo, '/appointments', ['/appointments']))
const canRead = computed(() => hydrated.value && isRecord.value && can('appointments.bookings.read'))
const canManage = computed(() => can('appointments.bookings.write'))
const booking = useAppointmentBooking(id, canRead)
const settings = useAppointmentSettings(computed(() => canRead.value && canManage.value))
const cancelReasons = useAppointmentReasons({ kind: 'cancel', active: 'true', limit: 200 }, computed(() => canRead.value && canManage.value))
const mutation = useAppointmentBookingMutation()

const record = computed(() => booking.data.value ?? null)
const pageError = computed(() => booking.error.value ?? (id.value === null ? new ApiError(404, 'not_found', t('appointments.record.notFound')) : null))

const recentAppointments = useRecentRecords('appointment')
watch(() => [record.value?.id, record.value?.requester_name] as const, ([bookingId, name]) => {
  if (bookingId !== undefined && name && bookingId === id.value && !pageError.value) {
    recentAppointments.remember({ id: bookingId, name })
  }
}, { immediate: true })

const headerTags = computed<PageHeaderTag[]>(() => {
  if (!record.value) return []
  return [{
    label: t(`appointments.state.${record.value.state}`),
    tone: STATUS_COLOR[appointmentStateTone(record.value.state)],
  }]
})

const pending = computed(() => mutation.isPending.value)
const failure = ref<string | null>(null)
const confirmError = ref<unknown>(null)
type ConfirmAction =
  | { kind: 'cancel' }
  | { kind: 'confirm' }
  | { kind: 'attendance'; outcome: AppointmentAttendance }
const confirming = ref<ConfirmAction | null>(null)
const NO_REASON = 'none'
const cancelReasonId = ref<number | undefined>(undefined)
const activeCancelReasons = computed(() => cancelReasons.data.value?.items ?? [])
const cancelReasonRequired = computed(() => isCancelReasonRequired(settings.data.value?.cancel_reason_required, activeCancelReasons.value))
const cancelReasonItems = computed(() => {
  const options = activeCancelReasons.value.map(reason => ({ value: String(reason.id), label: reason.name }))
  return cancelReasonRequired.value
    ? options
    : [{ value: NO_REASON, label: t('appointments.record.noCancelReason') }, ...options]
})
const cancelReasonModel = computed<string | undefined>({
  get: () => (cancelReasonId.value === undefined ? (cancelReasonRequired.value ? undefined : NO_REASON) : String(cancelReasonId.value)),
  set: (value) => {
    cancelReasonId.value = !value || value === NO_REASON ? undefined : Number(value)
    confirmError.value = null
  },
})
const cancelGate = computed(() => bookingCancelGate(
  { data: settings.data.value, isError: settings.isError.value },
  { data: cancelReasons.data.value, isError: cancelReasons.isError.value },
))
const canConfirmAction = computed(() =>
  confirming.value?.kind !== 'cancel'
  || (cancelGate.value === 'ready'
    && canSubmitBookingCancel(settings.data.value?.cancel_reason_required, activeCancelReasons.value, cancelReasonId.value)),
)
// A refusal over the reason asks for one only while the rule just read still requires it.
const cancelErrorText = computed(() => {
  const cause = confirmError.value
  if (!cause) return null
  if (isCancelReasonRefusal(cause)) return cancelReasonRequired.value ? t('appointments.record.cancelReasonPlaceholder') : null
  return cause instanceof Error ? cause.message : t('errors.generic')
})
function refetchCancelReads() {
  void settings.refetch()
  void cancelReasons.refetch()
}
function openConfirm(action: ConfirmAction) {
  confirming.value = action
  cancelReasonId.value = undefined
  confirmError.value = null
}
function dismissConfirm() {
  confirming.value = null
  cancelReasonId.value = undefined
  confirmError.value = null
}
const shareUrl = ref<string | null>(null)
const shareCopied = ref(false)
function clearShareUrl() {
  shareUrl.value = null
  shareCopied.value = false
}
watch(id, clearShareUrl)
watch(() => [record.value?.state, record.value?.is_modifiable] as const, ([state, modifiable]) => {
  if (state === 'canceled' || modifiable === false) clearShareUrl()
})

async function copyShareUrl(url: string) {
  try {
    await navigator.clipboard.writeText(url)
    shareCopied.value = true
    toast.add({ title: t('appointments.record.linkCopied'), description: t('appointments.record.bookingLinkHint'), color: 'success' })
  } catch {
    shareCopied.value = false
    toast.add({ title: t('appointments.record.linkCopyFailed'), color: 'warning' })
  }
}

async function copyBookingLink() {
  if (!hydrated.value || pending.value || !record.value) return
  failure.value = null
  try {
    const result = await mutation.mutateAsync({ action: 'invitation', id: record.value.id })
    if (result && typeof result === 'object' && 'path' in result && typeof result.path === 'string') {
      const fullUrl = `${window.location.origin}${result.path}`
      shareUrl.value = fullUrl
      await copyShareUrl(fullUrl)
    }
  } catch (cause) {
    failure.value = cause instanceof Error ? cause.message : t('errors.generic')
  }
}

async function run(command: Parameters<typeof mutation.mutateAsync>[0]) {
  if (!hydrated.value || pending.value) return
  failure.value = null
  confirmError.value = null
  try {
    await mutation.mutateAsync(command)
    confirming.value = null
    cancelReasonId.value = undefined
    if (command.action === 'cancel') clearShareUrl()
    await booking.refetch()
  } catch (cause) {
    if (command.action !== 'cancel') failure.value = cause instanceof Error ? cause.message : t('errors.generic')
    else {
      confirmError.value = cause
      if (!isCancelReasonRefusal(cause)) return
      cancelReasonId.value = undefined
      refetchCancelReads()
    }
  }
}

const attendanceLabels: Record<AppointmentAttendance, string> = {
  arrived: 'appointments.record.markArrived',
  in_service: 'appointments.record.markInService',
  done: 'appointments.record.markDone',
  no_show: 'appointments.record.markNoShow',
}

/**
 * Attendance transitions still open for a scheduled or confirmed booking, matching backend `ATTENDANCE_TRANSITIONS`
 * (including `no_show -> arrived` for late arrivals; `done` is final).
 */
const now = useNow({ interval: 1000 })
const attendanceOptions = computed<AppointmentAttendance[]>(() => {
  const item = record.value
  return item ? appointmentAttendanceOptions(item.state, item.attendance, { tracking: settings.data.value?.attendance_tracking === true, start: item.start, now: now.value.getTime() }) : []
})

const primaryAction = computed<{ label: string; testId: string; onSelect: () => void } | null>(() => {
  const item = record.value
  if (!item || !canManage.value) return null
  if (item.state === 'scheduled') {
    return { label: t('appointments.record.confirm'), testId: 'appointments-confirm', onSelect: () => { openConfirm({ kind: 'confirm' }) } }
  }
  const firstAttendance = attendanceOptions.value[0]
  if (firstAttendance) {
    return {
      label: t(attendanceLabels[firstAttendance]),
      testId: `appointments-attendance-${firstAttendance}`,
      onSelect: () => { openConfirm({ kind: 'attendance', outcome: firstAttendance }) },
    }
  }
  return null
})

const secondaryActions = computed<RowAction[]>(() => {
  const item = record.value
  if (!item || !canManage.value) return []
  const items: RowAction[] = []
  for (const outcome of attendanceOptions.value.slice(item.state === 'scheduled' ? 0 : 1)) {
    items.push({
      label: t(attendanceLabels[outcome]),
      icon: outcome === 'no_show' ? 'i-lucide-user-x' : 'i-lucide-check-circle',
      destructive: outcome === 'no_show',
      onSelect: () => { openConfirm({ kind: 'attendance', outcome }) },
    })
  }
  if (item.is_modifiable && item.state !== 'canceled') {
    items.push({
      label: t('appointments.record.reschedule'),
      icon: 'i-lucide-calendar-clock',
      to: { path: `/appointments/${item.id}/edit`, query: { returnTo: route.fullPath } },
    })
  }
  if (item.state !== 'canceled') {
    items.push({
      label: t('appointments.record.invitation'),
      icon: 'i-lucide-link',
      onSelect: () => { void copyBookingLink() },
    })
  }
  if (item.is_modifiable && item.state !== 'canceled') {
    items.push({
      label: t('appointments.record.cancel'),
      icon: 'i-lucide-calendar-x',
      destructive: true,
      onSelect: () => { openConfirm({ kind: 'cancel' }) },
    })
  }
  return items
})

const confirmCopy = computed(() => {
  const action = confirming.value
  if (!action) return null
  switch (action.kind) {
    case 'cancel': return { title: t('appointments.record.cancelTitle'), label: t('appointments.record.cancel'), color: 'error' as const }
    case 'confirm': return { title: t('appointments.record.confirmTitle'), label: t('appointments.record.confirm'), color: 'primary' as const }
    case 'attendance': return {
      title: t(`appointments.record.attendanceConfirm.${action.outcome}`),
      label: t(attendanceLabels[action.outcome]),
      color: action.outcome === 'no_show' ? 'error' as const : 'primary' as const,
    }
  }
})

function act() {
  const action = confirming.value
  if (!action || !record.value) return
  if (action.kind === 'cancel') {
    if (!canConfirmAction.value) return
    return void run({ action: 'cancel', id: record.value.id, body: bookingCancelBody(cancelReasonId.value) })
  }
  if (action.kind === 'confirm') return void run({ action: 'confirm', id: record.value.id })
  return void run({ action: 'attendance', id: record.value.id, body: { outcome: action.outcome } })
}

const attendanceTone = computed(() => {
  if (record.value?.attendance === 'no_show') return 'danger' as const
  if (record.value?.attendance === 'done') return 'success' as const
  return 'neutral' as const
})
</script>

<template>
  <NuxtPage v-if="!isRecord" />
  <SharedRecordPage
    v-else
    :title="record?.requester_name ?? t('appointments.title')"
    :back-to="backTo"
    :back-label="t('appointments.title')"
    :tags="headerTags"
    :loading="booking.isLoading.value"
    :error="pageError"
    :keep-content="Boolean(record)"
    @retry="booking.refetch()"
  >
    <template v-if="record && canManage" #actions>
      <UButton
        v-if="primaryAction"
        color="primary"
        variant="solid"
        :disabled="!hydrated || pending"
        :label="primaryAction.label"
        :data-testid="primaryAction.testId"
        @click="primaryAction.onSelect()"
      />
      <SharedRowActions
        v-if="secondaryActions.length"
        :actions="secondaryActions"
        :label="t('app.actions')"
        :disabled="!hydrated || pending"
      />
    </template>

    <template v-if="record" #summary>
      <SharedRecordHero
        :tone="appointmentHeroTone(record.state)"
        icon="i-lucide-calendar-clock"
        data-testid="appointments-hero"
      >
        <template #title>
          <bdi v-if="record.start" dir="ltr" class="whitespace-nowrap tabular-nums">
            {{ bookingDateTime(record.start, record.timezone) }}
          </bdi>
          <span v-else>{{ t('appointments.list.unscheduled') }}</span>
        </template>
        <template #meta>
          <span class="inline-flex items-center gap-1.5">
            <UIcon name="i-lucide-tag" class="size-4 shrink-0" aria-hidden="true" />
            <span>{{ record.type_name }}</span>
          </span>
          <span class="inline-flex items-center gap-1.5">
            <UIcon name="i-lucide-clock" class="size-4 shrink-0" aria-hidden="true" />
            <span class="tabular-nums">{{ t('appointments.duration', { count: record.duration_minutes }, record.duration_minutes) }}</span>
          </span>
        </template>
        <SharedMetricTile
          v-if="record.attendance"
          density="compact"
          icon="i-lucide-user-check"
          :tone="attendanceTone"
          :label="t('appointments.record.attendanceStatus')"
          :value="t(`appointments.attendance.${record.attendance}`)"
        />
        <SharedMetricTile
          v-if="record.visit_reason"
          density="compact"
          icon="i-lucide-clipboard-list"
          tone="neutral"
          :label="t('appointments.record.visitReason')"
          :value="record.visit_reason.name"
        />
      </SharedRecordHero>
    </template>

    <template v-if="record">
      <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="appointments-record-error" />
      <SharedInlineConfirm
        v-if="confirming && confirmCopy"
        :title="confirmCopy.title"
        :confirm-label="confirmCopy.label"
        :color="confirmCopy.color"
        :pending="pending"
        :disabled="!hydrated || !canConfirmAction"
        data-testid="appointments-confirm-action"
        @confirm="act"
        @cancel="dismissConfirm"
      >
        <SharedLoadingSkeleton v-if="confirming.kind === 'cancel' && cancelGate === 'loading'" :count="1" />
        <SharedErrorState
          v-else-if="confirming.kind === 'cancel' && cancelGate === 'error'"
          :error="settings.error.value ?? cancelReasons.error.value"
          @retry="refetchCancelReads"
        />
        <UFormField
          v-else-if="confirming.kind === 'cancel' && activeCancelReasons.length"
          :label="t('appointments.record.cancelReason')"
          :required="cancelReasonRequired"
          class="mt-3"
        >
          <USelect
            v-model="cancelReasonModel"
            :items="cancelReasonItems"
            :placeholder="cancelReasonRequired ? t('appointments.record.cancelReasonPlaceholder') : undefined"
            :disabled="!hydrated || pending"
            class="w-full max-w-sm"
            data-testid="appointments-cancel-reason-select"
          />
        </UFormField>
        <p
          v-if="confirming.kind === 'cancel' && cancelErrorText"
          role="alert"
          class="mt-2 text-sm font-medium text-error"
          data-testid="appointments-cancel-error"
        >
          {{ cancelErrorText }}
        </p>
      </SharedInlineConfirm>
      <SharedRecordSection variant="panel" :title="t('appointments.record.notes')" data-testid="appointments-notes">
        <p v-if="record.notes" class="whitespace-pre-line text-sm text-default">{{ record.notes }}</p>
        <p v-else class="text-sm text-muted">{{ t('appointments.record.noNotes') }}</p>
      </SharedRecordSection>
    </template>
    <SharedEmptyState v-else-if="!booking.isLoading.value && !pageError" icon="i-lucide-calendar-x" :title="t('appointments.record.notFound')" />

    <template v-if="record" #aside>
      <SharedRecordSection v-if="shareUrl" variant="panel" :title="t('appointments.record.bookingLink')" data-testid="appointments-booking-link">
        <template #actions>
          <UButton type="button" color="neutral" variant="outline" size="sm" icon="i-lucide-copy" :disabled="!hydrated" :label="t('appointments.record.copyLink')" data-testid="appointments-booking-link-copy" @click="copyShareUrl(shareUrl)" />
        </template>
        <p class="text-sm text-muted">{{ t('appointments.record.bookingLinkHint') }}</p>
        <UInput :model-value="shareUrl" dir="ltr" readonly class="mt-2 w-full" :aria-label="t('appointments.record.bookingLink')" data-testid="appointments-booking-link-url" />
        <p v-if="shareCopied" role="status" class="mt-2 text-xs text-muted" data-testid="appointments-booking-link-copied">{{ t('appointments.record.linkCopied') }}</p>
      </SharedRecordSection>
      <SharedPropertiesPanel :title="t('appointments.record.details')" data-testid="appointments-properties">
        <SharedPropertyRow v-if="record.reference" :label="t('app.recordNumber')">
          <SharedRecordNumber :value="record.reference" />
        </SharedPropertyRow>
        <SharedPropertyRow v-if="record.requester.phone" :label="t('appointments.form.phone')">
          <a :href="`tel:${record.requester.phone}`" class="hover:underline">
            <bdi dir="ltr" class="tabular-nums">{{ record.requester.phone }}</bdi>
          </a>
        </SharedPropertyRow>
        <SharedPropertyRow v-if="record.requester.email" :label="t('appointments.settings.requester.fields.email_field')">
          <bdi dir="ltr">{{ record.requester.email }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow v-if="record.national_id" :label="t('appointments.settings.requester.fields.national_id_field')">
          <bdi dir="ltr" class="tabular-nums">{{ record.national_id }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow
          v-if="record.state === 'canceled' || record.cancel_reason"
          :label="t('appointments.record.cancelReason')"
          :value="record.cancel_reason?.name"
        />
      </SharedPropertiesPanel>
    </template>
  </SharedRecordPage>
</template>
