<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { HrEmployeeDeparture } from '@liwan/contracts'
import { lifecycleLaunchErrorMessage } from '@/utils/hrLifecycleErrors'
import { ApiError } from '@/composables/useApi'
import {
  useHrDepartureReasons,
  usePatchHrDeparture,
  useRegisterHrDeparture,
} from '@/composables/useHrDepartures'

// Base employee departure fields; archiving stays on the employee archive action.
const props = defineProps<{
  departure: HrEmployeeDeparture
  backTo: RouteLocationRaw
}>()
const emit = defineEmits<{ saved: [departure: HrEmployeeDeparture] }>()
const { t } = useI18n()
const namespace = 'hr.departure'
const hydrated = useHydrated()
const { can } = useAccess()
const formError = ref<unknown>(null)
const errorMessage = computed(() => formError.value
  ? lifecycleLaunchErrorMessage(formError.value, t, t(`${namespace}.form.saveError`))
  : undefined)
const canManage = computed(() => can('hr.employees.manage'))
const reasons = useHrDepartureReasons()

const departureDate = ref<string | null>(props.departure?.departure_date ?? null)
const reasonId = ref<number | null>(props.departure?.reason?.id ?? null)
const description = ref(props.departure?.description ?? '')
const setContractEnd = ref(true)
// The draft against the record it started from. A registration is released just before `saved` lets the
// page navigate away; an edited record stays guarded, its baseline following the refreshed departure.
const saved = ref(false)
const dirty = computed(() => !saved.value && (
  departureDate.value !== (props.departure?.departure_date ?? null)
  || reasonId.value !== (props.departure?.reason?.id ?? null)
  || description.value !== (props.departure?.description ?? '')
  || !setContractEnd.value
))
const dateError = ref<string>()
const reasonError = ref<string>()

const reasonOptions = computed(() => (reasons.data.value?.items ?? [])
  .map(reason => ({ value: String(reason.id), label: reason.name })))
const { mutateAsync: register, isPending: registering } = useRegisterHrDeparture()
const { mutateAsync: patch, isPending: patching } = usePatchHrDeparture()
const pending = computed(() => registering.value || patching.value)

function fieldError(field: string) {
  if (field === 'departure_date' && dateError.value) return dateError.value
  if (field === 'departure_reason_id' && reasonError.value) return reasonError.value
  return formError.value instanceof ApiError && formError.value.field === field ? formError.value.message : undefined
}

let submitting = false
async function submit() {
  if (!canManage.value || !hydrated.value || pending.value || submitting) return
  dateError.value = undefined
  reasonError.value = undefined
  if (!departureDate.value) {
    dateError.value = t(`${namespace}.form.departureDate`)
    return
  }
  if (!reasonId.value) {
    reasonError.value = t(`${namespace}.form.departureReasonRequired`)
    return
  }
  submitting = true
  try {
    const departure = props.departure.departure_date
      ? await patch({
        employeeId: props.departure.employee.id,
        patch: { departure_date: departureDate.value, departure_reason_id: reasonId.value, description: description.value },
      })
      : await register({ employeeId: props.departure.employee.id, body: {
        departure_date: departureDate.value,
        departure_reason_id: reasonId.value,
        description: description.value,
        set_contract_end: setContractEnd.value,
      } })
    formError.value = null
    if (props.departure.departure_date) {
      // The server normalizes the fields (a trimmed description): the saved record is the new baseline.
      departureDate.value = departure.departure_date
      reasonId.value = departure.reason?.id ?? null
      description.value = departure.description ?? ''
    } else {
      saved.value = true
      await nextTick()
    }
    emit('saved', departure)
  } catch (error) {
    formError.value = error
  } finally { submitting = false }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="{ departureDate, reasonId, description }" class="liwan-form" method="post" :loading-auto="false" novalidate @submit="submit">
    <UAlert v-if="formError" role="alert" color="error" variant="subtle" :title="t(`${namespace}.form.saveError`)" :description="errorMessage" />
    <SharedFormSection panel :title="t(`${namespace}.title`)">
      <div class="liwan-auto-grid">
        <UFormField :label="t(`${namespace}.form.departureDate`)" name="hr-departure-date" required :error="fieldError('departure_date')">
          <SharedDateField id="hr-departure-date" v-model="departureDate" class="w-full" :disabled="!canManage || !hydrated || pending" />
        </UFormField>
        <UFormField :label="t(`${namespace}.form.departureReason`)" name="hr-departure-reason" required :error="fieldError('departure_reason_id')">
          <USelect
            id="hr-departure-reason"
            class="w-full"
            :model-value="reasonId ? String(reasonId) : undefined"
            :items="reasonOptions"
            :disabled="!canManage || !hydrated || pending"
            @update:model-value="reasonId = $event ? Number($event) : null"
          />
        </UFormField>
        <UFormField :label="t(`${namespace}.form.description`)" name="hr-departure-description" class="liwan-span-full">
          <UTextarea v-model="description" class="w-full" :rows="3" :disabled="!canManage || !hydrated || pending" />
        </UFormField>
        <UFormField v-if="!departure.departure_date" :label="t(`${namespace}.form.setContractEnd`)" name="hr-departure-contract-end">
          <UCheckbox v-model="setContractEnd" :disabled="!canManage || !hydrated || pending" :label="t(`${namespace}.form.setContractEnd`)" />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormActions>
      <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
      <UButton type="submit" color="primary" :disabled="!canManage || !hydrated || pending" :loading="pending" :label="t(props.departure.departure_date ? 'app.saveChanges' : 'hr.departure.record')" />
    </SharedFormActions>
  </UForm>
</template>
