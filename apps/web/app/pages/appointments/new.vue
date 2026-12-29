<script setup lang="ts">
import type { AppointmentBookingCreate, AppointmentFieldRequirement, CustomerLink } from '@liwan/contracts'
import CustomerConflictStep from '@/components/customers/CustomerConflictStep.vue'
import { useCustomerConflict } from '@/composables/customers/useCustomerConflict'
import { useAppointmentSettings } from '@/composables/appointments/useAppointmentSettings'
import { useAppointmentReasons } from '@/composables/appointments/useAppointmentReasons'
import SharedDateField from '@liwan/ui/app/components/shared/form/DateField.vue'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import AppointmentsBookingList from '@/components/appointments/AppointmentsBookingList.vue'
import { useAppointmentBookingMutation } from '@/composables/appointments/useAppointments'
import { useAppointmentTypes } from '@/composables/appointments/useAppointmentTypes'
import { bookingTimestamp } from '@/utils/appointmentTime'

// Staff booking follows the company's requester policies and resolves returning customers through the shared conflict step.
const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const backTo = computed(() => safeReturnTo(route.query.returnTo, '/appointments', ['/appointments']))
const canManage = computed(() => can('appointments.bookings.write'))
const types = useAppointmentTypes({ active: 'true', limit: 200 }, computed(() => hydrated.value && canManage.value))
const mutation = useAppointmentBookingMutation()
const conflict = useCustomerConflict()
const settings = useAppointmentSettings(computed(() => hydrated.value && canManage.value))
const reasons = useAppointmentReasons({ kind: 'visit', active: 'true', limit: 200 }, computed(() => hydrated.value && canManage.value))
const policy = (field: 'phone' | 'email' | 'national_id' | 'notes' | 'visit_reason'): AppointmentFieldRequirement => settings.data.value?.[`${field}_field`] ?? 'hidden'
const visitReasonItems = computed(() => (reasons.data.value?.items ?? []).map(reason => ({ value: String(reason.id), label: reason.name })))

const presetDay = typeof route.query.day === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(route.query.day) ? route.query.day : ''

const typeId = ref<string>('')
const requesterName = ref('')
const requesterPhone = ref('')
const requesterEmail = ref('')
const nationalId = ref('')
const visitReasonId = ref('')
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
// The typed time belongs to the chosen type's zone, so there is no start before a type is chosen.
const selectedType = computed(() => types.data.value?.items.find(type => String(type.id) === typeId.value))
const start = computed(() => selectedType.value ? bookingTimestamp(day.value, time.value, selectedType.value.timezone) : null)
const typeError = computed(() => !selectedType.value ? t('appointments.form.typeRequired') : undefined)
const nameError = computed(() => !requesterName.value.trim() ? t('appointments.form.nameRequired') : undefined)
const dayError = computed(() => !walkIn.value && !day.value ? t('appointments.form.dayRequired') : undefined)
const timeError = computed(() => {
  if (!walkIn.value && (!time.value || (selectedType.value && day.value && !start.value))) return t('appointments.form.timeRequired')
  return undefined
})

// The fields the company's policy may require, each named in its own message.
const policyLabels = {
  phone: 'appointments.form.phone',
  email: 'appointments.settings.requester.fields.email_field',
  national_id: 'appointments.settings.requester.fields.national_id_field',
  notes: 'appointments.record.notes',
  visit_reason: 'appointments.form.visitReason',
} as const
const requiredError = (field: keyof typeof policyLabels, value: string) => policy(field) === 'required' && !value.trim()
  ? t('appointments.form.fieldRequired', { field: t(policyLabels[field]) })
  : undefined
const phoneError = computed(() => requiredError('phone', requesterPhone.value))
const emailError = computed(() => requiredError('email', requesterEmail.value))
const nationalIdError = computed(() => requiredError('national_id', nationalId.value))
const notesError = computed(() => requiredError('notes', notes.value))
const visitReasonError = computed(() => requiredError('visit_reason', visitReasonId.value))

const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!submitted.value) return []
  const list: ErrorSummaryItem[] = []
  if (typeError.value) list.push({ field: 'appointments-type', message: typeError.value })
  if (nameError.value) list.push({ field: 'appointments-requester', message: nameError.value })
  if (phoneError.value) list.push({ field: 'appointments-phone', message: phoneError.value })
  if (emailError.value) list.push({ field: 'appointments-email', message: emailError.value })
  if (nationalIdError.value) list.push({ field: 'appointments-national-id', message: nationalIdError.value })
  if (notesError.value) list.push({ field: 'appointments-notes', message: notesError.value })
  if (visitReasonError.value) list.push({ field: 'appointments-visit-reason', message: visitReasonError.value })
  if (dayError.value) list.push({ field: 'appointments-day', message: dayError.value })
  if (timeError.value) list.push({ field: 'appointments-time', message: timeError.value })
  return list
})

const dirty = computed(() => !saved.value && Boolean(typeId.value || requesterName.value || requesterPhone.value || requesterEmail.value || nationalId.value || visitReasonId.value || day.value !== presetDay || time.value || walkIn.value || notes.value))

async function save(choice: CustomerLink = {}) {
  submitted.value = true
  if (!hydrated.value || saving.value || !canManage.value || !settings.data.value) return
  if (summaryErrors.value.length || (!walkIn.value && !start.value) || (walkIn.value && !settings.data.value.walk_in_allowed)) {
    await nextTick()
    if (formEl.value && summaryErrors.value[0]) focusFormField(formEl.value, summaryErrors.value[0].field)
    else summaryRef.value?.focus()
    return
  }
  failure.value = null
  const body: AppointmentBookingCreate = {
    type_id: Number(typeId.value),
    ...(choice.customer_id ? { requester_id: choice.customer_id } : {
      requester: {
        name: requesterName.value.trim(),
        ...(policy('phone') !== 'hidden' && requesterPhone.value.trim() ? { phone: requesterPhone.value.trim() } : {}),
        ...(policy('email') !== 'hidden' && requesterEmail.value.trim() ? { email: requesterEmail.value.trim() } : {}),
      },
      ...(choice.create_new ? { create_new: true } : {}),
    }),
    ...(walkIn.value ? { walk_in: true } : { start: start.value! }),
    ...(policy('national_id') !== 'hidden' ? { national_id: nationalId.value.trim() || null } : {}),
    ...(policy('notes') !== 'hidden' ? { notes: notes.value.trim() || null } : {}),
    ...(policy('visit_reason') !== 'hidden' ? { visit_reason_id: visitReasonId.value ? Number(visitReasonId.value) : null } : {}),
  }
  try {
    const created = await mutation.mutateAsync({ action: 'create', body })
    if (!('id' in created)) return
    conflict.clear()
    saved.value = true
    await navigateTo({ path: `/appointments/${created.id}`, query: { returnTo: backTo.value } }, { replace: true })
  } catch (cause) {
    if (conflict.offer(cause, next => save(next))) return
    failure.value = cause instanceof Error ? cause.message : t('errors.generic')
  }
}
</script>

<template>
  <SharedListPage :title="t('appointments.title')" hide-header>
    <AppointmentsBookingList background />
  </SharedListPage>
  <SharedActionModal :title="t('appointments.list.new')" :back-to="backTo">
    <SharedForbiddenState v-if="!canManage" :description="t('errors.pageForbidden')" />
    <template v-else>
      <SharedUnsavedChanges :dirty="dirty" />
      <form ref="formEl" class="liwan-form" novalidate data-testid="appointments-create-form" @submit.prevent="save()">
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
        <SharedFormField v-if="policy('phone') !== 'hidden'" :required="policy('phone') === 'required'" :label="t('appointments.form.phone')" name="appointments-phone" :error="phoneError" :submitted="submitted">
          <UInput id="appointments-phone" v-model="requesterPhone" dir="ltr" class="w-full tabular-nums" :disabled="!hydrated || saving" data-testid="appointments-form-phone" />
        </SharedFormField>
        <SharedFormField v-if="policy('email') !== 'hidden'" :required="policy('email') === 'required'" :label="t('appointments.settings.requester.fields.email_field')" name="appointments-email" :error="emailError" :submitted="submitted">
          <UInput id="appointments-email" v-model="requesterEmail" type="email" dir="ltr" class="w-full" :disabled="!hydrated || saving" />
        </SharedFormField>
        <SharedFormField v-if="policy('national_id') !== 'hidden'" :required="policy('national_id') === 'required'" :label="t('appointments.settings.requester.fields.national_id_field')" name="appointments-national-id" :error="nationalIdError" :submitted="submitted">
          <UInput id="appointments-national-id" v-model="nationalId" :maxlength="32" dir="ltr" class="w-full" :disabled="!hydrated || saving" />
        </SharedFormField>
        <SharedFormField v-if="policy('visit_reason') !== 'hidden'" :required="policy('visit_reason') === 'required'" :label="t('appointments.form.visitReason')" name="appointments-visit-reason" :error="visitReasonError" :submitted="submitted">
          <USelect id="appointments-visit-reason" v-model="visitReasonId" :items="visitReasonItems" class="w-full" :disabled="!hydrated || saving || reasons.isLoading.value" />
        </SharedFormField>
        <div v-if="!walkIn" class="liwan-auto-grid gap-4">
          <SharedFormField :label="t('appointments.record.day')" name="appointments-day" required :error="dayError" :submitted="submitted">
            <SharedDateField id="appointments-day" :model-value="day" :disabled="!hydrated || saving" data-testid="appointments-form-day" @update:model-value="value => { day = value ?? '' }" />
          </SharedFormField>
          <SharedFormField :label="t('appointments.record.time')" name="appointments-time" required :error="timeError" :submitted="submitted">
            <UInput id="appointments-time" v-model="time" type="time" dir="ltr" class="w-full tabular-nums" :disabled="!hydrated || saving" data-testid="appointments-form-time" />
          </SharedFormField>
        </div>
        <SharedFormField v-if="settings.data.value?.walk_in_allowed" :label="t('appointments.form.walkIn')" name="appointments-walk-in" :help="t('appointments.form.walkInHint')">
          <USwitch v-model="walkIn" :disabled="!hydrated || saving" data-testid="appointments-form-walk-in" />
        </SharedFormField>
        <SharedFormField v-if="policy('notes') !== 'hidden'" :required="policy('notes') === 'required'" :label="t('appointments.record.notes')" name="appointments-notes" :error="notesError" :submitted="submitted">
          <UTextarea id="appointments-notes" v-model="notes" class="w-full" :rows="3" :maxlength="2000" :disabled="!hydrated || saving" data-testid="appointments-form-notes" />
        </SharedFormField>
        <SharedPageState :loading="settings.isLoading.value" :error="settings.error.value ?? reasons.error.value" @retry="settings.refetch(); reasons.refetch()" />
        <CustomerConflictStep v-if="conflict.candidates.value" :candidates="conflict.candidates.value" :pending="saving" @open="conflict.choose({ customer_id: $event })" @create-new="conflict.choose({ create_new: true })" @cancel="conflict.clear()" />
        <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="appointments-create-error" />
        <SharedFormActions>
          <div class="ms-auto flex flex-wrap items-center gap-2">
            <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="saving" :label="t('app.cancel')" />
            <UButton type="submit" icon="i-lucide-plus" :disabled="!hydrated || saving || !settings.data.value || Boolean(conflict.candidates.value)" :loading="saving" :label="t('appointments.form.create')" data-testid="appointments-create-save" />
          </div>
        </SharedFormActions>
      </form>
    </template>
  </SharedActionModal>
</template>
