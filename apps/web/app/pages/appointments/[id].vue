<script setup lang="ts">
import type { AppointmentAttendance } from '@liwan/contracts'
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { STATUS_COLOR } from '@liwan/ui/app/utils/statusTone'
import { ApiError } from '@/composables/useApi'
import { useAppointmentBooking, useAppointmentBookingMutation } from '@/composables/appointments/useAppointments'
import { appointmentHeroTone, appointmentStateTone } from '@/utils/appointmentKpis'

// One booking: who asked, when it is, and the actions the server allows. «المواعيد» is a staff application, so the page
// is the record a receptionist opens to confirm, reschedule, cancel or mark attendance; it never sends an invitation to
// someone who did not ask for one without the explicit button.
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
// The edit page is a child route: this page draws the record only on the record's own path, so the two do not stack.
const isRecord = computed(() => route.path.replace(/\/+$/, '') === `/appointments/${route.params.id}`)
const backTo = computed(() => safeReturnTo(route.query.returnTo, '/appointments', ['/appointments']))
const booking = useAppointmentBooking(id, computed(() => hydrated.value && isRecord.value && can('appointments.bookings.read')))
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

const canManage = computed(() => can('appointments.bookings.manage'))
const pending = computed(() => mutation.isPending.value)
const failure = ref<string | null>(null)
type ConfirmAction =
  | { kind: 'cancel' }
  | { kind: 'confirm' }
  | { kind: 'invitation' }
  | { kind: 'attendance'; outcome: AppointmentAttendance }
const confirming = ref<ConfirmAction | null>(null)

async function run(command: Parameters<typeof mutation.mutateAsync>[0]) {
  if (!hydrated.value || pending.value) return
  failure.value = null
  try {
    await mutation.mutateAsync(command)
    confirming.value = null
    await booking.refetch()
  } catch (cause) {
    failure.value = cause instanceof Error ? cause.message : t('errors.generic')
  }
}

const attendanceLabels: Record<AppointmentAttendance, string> = {
  arrived: 'appointments.record.markArrived',
  in_service: 'appointments.record.markInService',
  done: 'appointments.record.markDone',
  no_show: 'appointments.record.markNoShow',
}

/**
 * Attendance transitions still open for a confirmed booking. Once attendance reaches `done` or `no_show`,
 * transitions are hidden so finished or missed appointments do not expose stale buttons.
 */
const attendanceOptions = computed<AppointmentAttendance[]>(() => {
  const item = record.value
  if (!item || item.state !== 'confirmed') return []
  if (item.attendance === null) return ['arrived', 'no_show']
  if (item.attendance === 'arrived') return ['in_service', 'done']
  if (item.attendance === 'in_service') return ['done']
  return []
})

const primaryAction = computed<{ label: string; testId: string; onSelect: () => void } | null>(() => {
  const item = record.value
  if (!item || !canManage.value || !item.is_modifiable) return null
  if (item.state === 'scheduled') {
    return { label: t('appointments.record.confirm'), testId: 'appointments-confirm', onSelect: () => { confirming.value = { kind: 'confirm' } } }
  }
  const firstAttendance = attendanceOptions.value[0]
  if (firstAttendance) {
    return {
      label: t(attendanceLabels[firstAttendance]),
      testId: `appointments-attendance-${firstAttendance}`,
      onSelect: () => { confirming.value = { kind: 'attendance', outcome: firstAttendance } },
    }
  }
  return null
})

const secondaryActions = computed<RowAction[]>(() => {
  const item = record.value
  if (!item || !canManage.value || !item.is_modifiable) return []
  const items: RowAction[] = []
  for (const outcome of attendanceOptions.value.slice(1)) {
    items.push({
      label: t(attendanceLabels[outcome]),
      icon: outcome === 'no_show' ? 'i-lucide-user-x' : 'i-lucide-check-circle',
      destructive: outcome === 'no_show',
      onSelect: () => { confirming.value = { kind: 'attendance', outcome } },
    })
  }
  if (item.state !== 'canceled') {
    items.push({
      label: t('appointments.record.reschedule'),
      icon: 'i-lucide-calendar-clock',
      to: { path: `/appointments/${item.id}/edit`, query: { returnTo: route.fullPath } },
    })
  }
  items.push({
    label: t('appointments.record.invitation'),
    icon: 'i-lucide-send',
    onSelect: () => { confirming.value = { kind: 'invitation' } },
  })
  if (item.state !== 'canceled') {
    items.push({
      label: t('appointments.record.cancel'),
      icon: 'i-lucide-calendar-x',
      destructive: true,
      onSelect: () => { confirming.value = { kind: 'cancel' } },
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
    case 'invitation': return { title: t('appointments.record.invitationTitle'), label: t('appointments.record.invitation'), color: 'primary' as const }
  }
})

function act() {
  const action = confirming.value
  if (!action || !record.value) return
  if (action.kind === 'cancel') return void run({ action: 'cancel', id: record.value.id, body: {} })
  if (action.kind === 'confirm') return void run({ action: 'confirm', id: record.value.id })
  if (action.kind === 'attendance') return void run({ action: 'attendance', id: record.value.id, body: { outcome: action.outcome } })
  return void run({ action: 'invitation', id: record.value.id })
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
    <template v-if="record && canManage && record.is_modifiable" #actions>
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
            {{ formatDateTime(record.start) }}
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
            <span class="tabular-nums">{{ t('appointments.duration', { count: record.duration_minutes }) }}</span>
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
        :disabled="!hydrated"
        data-testid="appointments-confirm-action"
        @confirm="act"
        @cancel="confirming = null"
      />
      <SharedRecordSection variant="panel" :title="t('appointments.record.notes')" data-testid="appointments-notes">
        <p v-if="record.notes" class="whitespace-pre-line text-sm text-default">{{ record.notes }}</p>
        <p v-else class="text-sm text-muted">{{ t('appointments.record.noNotes') }}</p>
      </SharedRecordSection>
    </template>
    <SharedEmptyState v-else-if="!booking.isLoading.value && !pageError" icon="i-lucide-calendar-x" :title="t('appointments.record.notFound')" />

    <template v-if="record" #aside>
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
