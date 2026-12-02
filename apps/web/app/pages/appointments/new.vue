<script setup lang="ts">
import SharedDateField from '@liwan/ui/app/components/shared/form/DateField.vue'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import AppointmentsBookingList from '@/components/appointments/AppointmentsBookingList.vue'
import { useAppointmentBookingMutation } from '@/composables/appointments/useAppointments'
import { useAppointmentTypes } from '@/composables/appointments/useAppointmentTypes'
import { bookingTimestamp } from '@/utils/appointmentTime'

// A staff booking: the type, the requester and the time. `walk_in` marks a person who arrived without an appointment,
// which is why the requester is typed here rather than picked from the customer list: a walk-in may be new.
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const backTo = computed(() => safeReturnTo(route.query.returnTo, '/appointments', ['/appointments']))
const canManage = computed(() => can('appointments.bookings.manage'))
const types = useAppointmentTypes({ active: 'true', limit: 200 }, computed(() => hydrated.value && canManage.value))
const mutation = useAppointmentBookingMutation()

const presetDay = typeof route.query.day === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(route.query.day) ? route.query.day : ''

const typeId = ref<string>('')
const requesterName = ref('')
const requesterPhone = ref('')
const day = ref(presetDay)
const time = ref('')
const walkIn = ref(false)
const notes = ref('')
const submitted = ref(false)
const saved = ref(false)
const failure = ref<string | null>(null)
const formEl = ref<HTMLFormElement | null>(null)
const summaryRef = ref<{ focus: () => void } | null>(null)
const saving = computed(() => mutation.isPending.value)

const typeItems = computed(() => (types.data.value?.items ?? []).map(type => ({ value: String(type.id), label: type.name })))
const noTypes = computed(() => !types.isLoading.value && !types.error.value && Boolean(types.data.value) && typeItems.value.length === 0)

// The wire form the server validates: whole seconds, no `.000` (utils/appointmentTime).
const start = computed(() => bookingTimestamp(day.value, time.value))
const typeError = computed(() => !typeId.value ? t('appointments.form.typeRequired') : undefined)
const nameError = computed(() => !requesterName.value.trim() ? t('appointments.form.nameRequired') : undefined)
const dayError = computed(() => !day.value ? t('appointments.form.dayRequired') : undefined)
const timeError = computed(() => {
  if (!time.value || (day.value && !start.value)) return t('appointments.form.timeRequired')
  return undefined
})

const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!submitted.value) return []
  const list: ErrorSummaryItem[] = []
  if (typeError.value) list.push({ field: 'appointments-type', message: typeError.value })
  if (nameError.value) list.push({ field: 'appointments-requester', message: nameError.value })
  if (dayError.value) list.push({ field: 'appointments-day', message: dayError.value })
  if (timeError.value) list.push({ field: 'appointments-time', message: timeError.value })
  return list
})

const dirty = computed(() => !saved.value && Boolean(typeId.value || requesterName.value || requesterPhone.value || day.value !== presetDay || time.value || walkIn.value || notes.value))

async function save() {
  submitted.value = true
  if (!hydrated.value || saving.value) return
  if (summaryErrors.value.length || !start.value) {
    await nextTick()
    if (formEl.value && summaryErrors.value[0]) focusFormField(formEl.value, summaryErrors.value[0].field)
    else summaryRef.value?.focus()
    return
  }
  failure.value = null
  try {
    const created = await mutation.mutateAsync({
      action: 'create',
      body: {
        type_id: Number(typeId.value),
        requester: { name: requesterName.value.trim(), ...(requesterPhone.value.trim() ? { phone: requesterPhone.value.trim() } : {}) },
        start: start.value,
        walk_in: walkIn.value,
        notes: notes.value.trim() || null,
      },
    })
    // Only a create answers a booking; the union includes the invitation's `{path}`.
    if (!('id' in created)) return
    saved.value = true
    await navigateTo({ path: `/appointments/${created.id}`, query: { returnTo: backTo.value } }, { replace: true })
  } catch (cause) {
    failure.value = cause instanceof Error ? cause.message : t('errors.generic')
  }
}
</script>

<template>
  <SharedListPage :title="t('appointments.title')" hide-header>
    <AppointmentsBookingList background />
  </SharedListPage>
  <SharedCreatePanel :title="t('appointments.list.new')" :back-to="backTo">
    <SharedForbiddenState v-if="!canManage" :description="t('errors.pageForbidden')" />
    <template v-else>
      <SharedUnsavedChanges :dirty="dirty" />
      <form ref="formEl" class="liwan-form" novalidate data-testid="appointments-create-form" @submit.prevent="save">
        <SharedErrorSummary ref="summaryRef" :title="t('appointments.form.errorSummary')" :errors="summaryErrors" />
        <UAlert
          v-if="noTypes"
          color="warning"
          variant="subtle"
          icon="i-lucide-layers"
          :title="t('appointments.form.noTypesTitle')"
          :description="t('appointments.form.noTypesBody')"
          data-testid="appointments-no-types-nudge"
        >
          <template #actions>
            <UButton color="neutral" variant="outline" to="/appointments/types" :label="t('appointments.form.manageTypes')" data-testid="appointments-manage-types-link" />
          </template>
        </UAlert>

        <SharedFormField :label="t('appointments.form.type')" name="appointments-type" required :error="typeError" :submitted="submitted">
          <USelect id="appointments-type" v-model="typeId" :items="typeItems" class="w-full" :placeholder="t('appointments.form.chooseType')" :disabled="!hydrated || saving" data-testid="appointments-form-type" />
        </SharedFormField>
        <SharedFormField :label="t('appointments.form.requester')" name="appointments-requester" required :error="nameError" :submitted="submitted">
          <UInput id="appointments-requester" v-model="requesterName" class="w-full" :disabled="!hydrated || saving" data-testid="appointments-form-name" />
        </SharedFormField>
        <SharedFormField :label="t('appointments.form.phone')" name="appointments-phone">
          <UInput id="appointments-phone" v-model="requesterPhone" dir="ltr" class="w-full tabular-nums" :disabled="!hydrated || saving" data-testid="appointments-form-phone" />
        </SharedFormField>
        <div class="liwan-auto-grid gap-4">
          <SharedFormField :label="t('appointments.record.day')" name="appointments-day" required :error="dayError" :submitted="submitted">
            <SharedDateField id="appointments-day" :model-value="day" :disabled="!hydrated || saving" data-testid="appointments-form-day" @update:model-value="value => { day = value ?? '' }" />
          </SharedFormField>
          <SharedFormField :label="t('appointments.record.time')" name="appointments-time" required :error="timeError" :submitted="submitted">
            <UInput id="appointments-time" v-model="time" type="time" dir="ltr" class="w-full tabular-nums" :disabled="!hydrated || saving" data-testid="appointments-form-time" />
          </SharedFormField>
        </div>
        <SharedFormField :label="t('appointments.form.walkIn')" name="appointments-walk-in" :help="t('appointments.form.walkInHint')">
          <USwitch v-model="walkIn" :disabled="!hydrated || saving" data-testid="appointments-form-walk-in" />
        </SharedFormField>
        <SharedFormField :label="t('appointments.record.notes')" name="appointments-notes">
          <UTextarea id="appointments-notes" v-model="notes" class="w-full" :rows="3" :maxlength="2000" :disabled="!hydrated || saving" data-testid="appointments-form-notes" />
        </SharedFormField>
        <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="appointments-create-error" />
        <SharedFormActions>
          <div class="ms-auto flex flex-wrap items-center gap-2">
            <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="saving" :label="t('app.cancel')" />
            <UButton type="submit" icon="i-lucide-plus" :disabled="!hydrated || saving" :loading="saving" :label="t('appointments.form.create')" data-testid="appointments-create-save" />
          </div>
        </SharedFormActions>
      </form>
    </template>
  </SharedCreatePanel>
</template>
