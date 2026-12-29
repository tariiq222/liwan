<script setup lang="ts">
import SharedDateField from '@liwan/ui/app/components/shared/form/DateField.vue'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { ApiError } from '@/composables/useApi'
import { useAppointmentBooking, useAppointmentBookingMutation } from '@/composables/appointments/useAppointments'
import { bookingParts, bookingTimestamp } from '@/utils/appointmentTime'

// Rescheduling one booking: the start is the only field, because that is what the schedule route changes. The record
// keeps its requester, type and reason; cancelling and re-booking would lose them.
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const canManage = computed(() => can('appointments.bookings.write'))
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const backTo = computed(() => safeReturnTo(route.query.returnTo, `/appointments/${id.value ?? ''}`, ['/appointments']))
const booking = useAppointmentBooking(id, computed(() => hydrated.value && canManage.value))
const mutation = useAppointmentBookingMutation()

const pageError = computed(() => booking.error.value ?? (id.value === null ? new ApiError(404, 'not_found', t('appointments.record.notFound')) : null))

// The day and time the record holds in its own zone, split for the two inputs; a booking with no time starts empty.
const stored = computed(() => {
  const record = booking.data.value
  return record ? bookingParts(record.start, record.timezone) : { day: '', time: '' }
})
const day = ref('')
const time = ref('')
let initialisedId: number | null = null
watch(() => booking.data.value, (record) => {
  if (!record) return
  if (initialisedId === record.id && dirty.value) return
  initialisedId = record.id
  day.value = stored.value.day
  time.value = stored.value.time
}, { immediate: true })

const edited = computed(() => day.value !== stored.value.day || time.value !== stored.value.time)
// Unchanged inputs keep the stored instant: an hour the clocks repeat reads the same twice, so it cannot be rebuilt from them.
const start = computed(() => {
  const record = booking.data.value
  if (!record) return ''
  return (edited.value ? bookingTimestamp(day.value, time.value, record.timezone) : record.start) ?? ''
})
const submitted = ref(false)
const saved = ref(false)
const failure = ref<string | null>(null)
const formEl = ref<HTMLFormElement | null>(null)
const summaryRef = ref<{ focus: () => void } | null>(null)
const saving = computed(() => mutation.isPending.value)

const dayError = computed(() => !day.value ? t('appointments.form.dayRequired') : undefined)
const timeError = computed(() => !time.value || (day.value && !start.value) ? t('appointments.form.timeRequired') : undefined)

const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!submitted.value) return []
  const list: ErrorSummaryItem[] = []
  if (dayError.value) list.push({ field: 'appointments-day', message: dayError.value })
  if (timeError.value) list.push({ field: 'appointments-time', message: timeError.value })
  return list
})

const dirty = computed(() => !saved.value && edited.value)

async function save() {
  submitted.value = true
  if (!hydrated.value || saving.value || !id.value) return
  if (summaryErrors.value.length || !start.value) {
    await nextTick()
    if (formEl.value && summaryErrors.value[0]) focusFormField(formEl.value, summaryErrors.value[0].field)
    else summaryRef.value?.focus()
    return
  }
  failure.value = null
  try {
    await mutation.mutateAsync({ action: 'schedule', id: id.value, body: { start: start.value } })
    saved.value = true
    await navigateTo(backTo.value, { replace: true })
  } catch (cause) {
    failure.value = cause instanceof Error ? cause.message : t('errors.generic')
  }
}
</script>

<template>
  <SharedRecordPage :title="t('appointments.record.reschedule')" :back-to="backTo">
    <SharedForbiddenState v-if="!canManage" :description="t('errors.pageForbidden')" />
    <template v-else>
      <SharedUnsavedChanges :dirty="dirty" />
      <SharedPageState
        :loading="booking.isLoading.value"
        :error="pageError"
        :empty="!booking.data.value && !booking.isLoading.value && !pageError"
        :empty-text="t('appointments.record.notFound')"
        @retry="booking.refetch()"
      >
        <form v-if="booking.data.value" ref="formEl" class="liwan-form" novalidate @submit.prevent="save">
          <SharedErrorSummary ref="summaryRef" :title="t('appointments.form.errorSummary')" :errors="summaryErrors" />
          <SharedFormSection panel :title="booking.data.value.requester_name">
            <SharedFormField :label="t('appointments.record.day')" name="appointments-day" required :error="dayError" :submitted="submitted">
              <SharedDateField :model-value="day" :disabled="!hydrated || saving" data-testid="appointments-edit-day" @update:model-value="value => { day = value ?? '' }" />
            </SharedFormField>
            <SharedFormField :label="t('appointments.record.time')" name="appointments-time" required :error="timeError" :submitted="submitted">
              <UInput v-model="time" type="time" dir="ltr" class="w-full tabular-nums" :disabled="!hydrated || saving" data-testid="appointments-edit-time" />
            </SharedFormField>
            <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" class="liwan-span-full" data-testid="appointments-edit-error" />
          </SharedFormSection>
          <SharedFormActions>
            <div class="ms-auto flex flex-wrap items-center gap-2">
              <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="saving" :label="t('app.cancel')" />
              <UButton type="submit" :disabled="!hydrated || saving" :loading="saving" :label="t('app.saveChanges')" data-testid="appointments-edit-save" />
            </div>
          </SharedFormActions>
        </form>
      </SharedPageState>
    </template>
  </SharedRecordPage>
</template>
