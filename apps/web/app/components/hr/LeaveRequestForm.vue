<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { ApiError } from '@/composables/useApi'
import { useCreateLeaveRequest, useHrLeaveBalances, useHrLeaveTypes } from '@/composables/useHrLeave'
import EmployeeSearchSelect from '@/components/hr/EmployeeSearchSelect.vue'

const props = defineProps<{ backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const { mutateAsync: create, isPending } = useCreateLeaveRequest()

// Leave managers may file a request for another employee; everyone else files their own.
const canFileForOthers = computed(() => can('hr.leave.manage'))
const employeeId = ref<number | null>(null)
// Filing for oneself happens in the home company, so only then are the home company's types listed.
const types = useHrLeaveTypes({ mine: computed(() => employeeId.value === null) })
const leaveTypeId = ref<number | null>(null)
// The balance of the chosen type, and the days this range asks for: the form used to accept a request without ever
// saying how much leave the person had left or how many days it took.
const balances = useHrLeaveBalances(computed(() => employeeId.value), computed(() => hydrated.value))
const chosenBalance = computed(() => (balances.data.value?.items ?? []).find(row => row.leave_type.id === leaveTypeId.value) ?? null)
const balanceLine = computed(() => {
  const parts: string[] = []
  if (chosenBalance.value) parts.push(t('hr.leave.form.balanceLeft', { days: chosenBalance.value.remaining }, chosenBalance.value.remaining))
  if (requestedDays.value !== null) parts.push(t('hr.leave.form.daysCount', { count: requestedDays.value }, requestedDays.value))
  return parts.join(' · ')
})
const requestedDays = computed(() => {
  if (!dateFrom.value || !dateTo.value) return null
  const from = new Date(`${dateFrom.value}T00:00:00`)
  const to = new Date(`${dateTo.value}T00:00:00`)
  const days = Math.round((to.getTime() - from.getTime()) / 86_400_000) + 1
  return days > 0 ? days : null
})
// Own and another employee's types are different lists: a type chosen on one side is not offered on the other.
watch(() => employeeId.value === null, () => { leaveTypeId.value = null })
const dateFrom = ref<string | null>(null)
const dateTo = ref<string | null>(null)
const notes = ref('')
const attempted = ref(false)
const saved = ref(false)
const error = ref('')
const serverField = ref('')

const typeOptions = computed(() => (types.data.value?.items ?? []).map(type => ({ value: String(type.id), label: type.name })))
const selectedType = computed(() => types.data.value?.items.find(type => type.id === leaveTypeId.value) ?? null)
const dirty = computed(() => !saved.value && Boolean(employeeId.value || leaveTypeId.value || dateFrom.value || dateTo.value || notes.value.trim()))

const typeError = computed(() => attempted.value && !leaveTypeId.value ? t('hr.leave.form.typeRequired') : fieldError('leave_type_id'))
const fromError = computed(() => attempted.value && !dateFrom.value ? t('hr.leave.form.dateRequired') : fieldError('date_from'))
const toError = computed(() => {
  if (attempted.value && !dateTo.value) return t('hr.leave.form.dateRequired')
  if (dateFrom.value && dateTo.value && dateTo.value < dateFrom.value) return t('hr.leave.form.dateOrder')
  return fieldError('date_to')
})
function fieldError(field: string) {
  return serverField.value === field ? error.value : undefined
}
const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!attempted.value) return []
  const list: ErrorSummaryItem[] = []
  const empErr = fieldError('employee_id')
  if (empErr) list.push({ field: 'employee_id', message: empErr })
  if (typeError.value) list.push({ field: 'leave_type_id', message: typeError.value })
  if (fromError.value) list.push({ field: 'date_from', message: fromError.value })
  if (toError.value) list.push({ field: 'date_to', message: toError.value })
  return list
})

function pickType(value: unknown) {
  leaveTypeId.value = value ? Number(value) : null
}
function pickFrom(value: string | null) {
  dateFrom.value = value
  if (value && (!dateTo.value || dateTo.value < value)) dateTo.value = value
}

async function focusFirstInvalid(field?: string) {
  await nextTick()
  if (typeof document === 'undefined') return
  const target = field || summaryErrors.value[0]?.field
  if (target) focusFormField(document, target)
}

async function submit() {
  if (!hydrated.value || isPending.value) return
  attempted.value = true
  error.value = ''
  serverField.value = ''
  if (!leaveTypeId.value || !dateFrom.value || !dateTo.value || dateTo.value < dateFrom.value) {
    await focusFirstInvalid()
    return
  }
  try {
    await create({
      ...(employeeId.value ? { employee_id: employeeId.value } : {}),
      leave_type_id: leaveTypeId.value,
      date_from: dateFrom.value,
      date_to: dateTo.value,
      notes: notes.value.trim() || undefined,
    })
    saved.value = true
    await nextTick()
    emit('saved')
  } catch (cause) {
    error.value = cause instanceof ApiError ? (cause.code === 'leave_overlap' ? t('hr.leave.form.overlap') : cause.message) : t('errors.generic')
    serverField.value = cause instanceof ApiError ? cause.field ?? '' : ''
    if (serverField.value) await focusFirstInvalid(serverField.value)
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <SharedPageState empty-icon="i-lucide-calendar-days" :loading="types.isLoading.value" :error="types.error.value" :empty="!types.isLoading.value && !typeOptions.length" :empty-text="t('hr.leave.form.noTypes')" @retry="types.refetch">
    <UForm novalidate :state="{ employeeId, leaveTypeId, dateFrom, dateTo, notes }" class="liwan-form" method="post" data-testid="hr-leave-request-form" @submit="submit">
      <UAlert v-if="error && !serverField" role="alert" color="error" variant="subtle" :title="error" />
      <SharedErrorSummary v-if="summaryErrors.length > 1" :title="t('hr.form.errorSummary')" :errors="summaryErrors" />
      <SharedFormSection panel :title="t('hr.leave.form.details')">
        <div class="grid gap-4">
          <UFormField v-if="canFileForOthers" :label="t('hr.leave.form.onBehalf')" name="hr-leave-employee" data-field="employee_id" :error="fieldError('employee_id')">
            <EmployeeSearchSelect
              id="hr-leave-employee"
              :model-value="employeeId"
              :any-label="t('hr.leave.form.onBehalfSelf')"
              :placeholder="t('hr.leave.form.onBehalfSelf')"
              :disabled="!hydrated || isPending"
              test-id="hr-leave-employee"
              @update:model-value="employeeId = $event"
            />
          </UFormField>
          <UFormField :label="t('hr.leave.form.type')" name="hr-leave-type" data-field="leave_type_id" required :error="typeError">
            <USelect
              id="hr-leave-type"
              class="w-full"
              :model-value="leaveTypeId ? String(leaveTypeId) : undefined"
              :items="typeOptions"
              :placeholder="t('hr.leave.form.chooseType')"
              :disabled="!hydrated || isPending"
              data-testid="hr-leave-type"
              @update:model-value="pickType"
            />
          </UFormField>
          <!-- The balance of the chosen type and the days this range takes: the form used to say neither. -->
          <UAlert
            v-if="chosenBalance || requestedDays"
            color="neutral"
            variant="subtle"
            data-testid="hr-leave-summary"
            :description="balanceLine"
          />
          <p v-if="selectedType?.support_document" class="text-sm text-muted">{{ t('hr.leave.form.documentHint') }}</p>
          <div class="liwan-auto-grid gap-4">
            <UFormField :label="t('hr.leave.form.from')" name="hr-leave-from" data-field="date_from" required :error="fromError">
              <SharedDateField id="hr-leave-from" :model-value="dateFrom" :disabled="!hydrated || isPending" data-testid="hr-leave-from" @update:model-value="pickFrom" />
            </UFormField>
            <UFormField :label="t('hr.leave.form.to')" name="hr-leave-to" data-field="date_to" required :error="toError">
              <SharedDateField id="hr-leave-to" v-model="dateTo" :min-value="dateFrom" :disabled="!hydrated || isPending" data-testid="hr-leave-to" />
            </UFormField>
          </div>
          <UFormField :label="t('hr.leave.form.notes')" name="hr-leave-notes" data-field="notes">
            <UTextarea id="hr-leave-notes" v-model="notes" class="w-full" :rows="3" :disabled="!hydrated || isPending" />
          </UFormField>
        </div>
      </SharedFormSection>
      <SharedFormActions>
        <span class="text-xs text-muted">{{ t('hr.leave.form.requiredHint') }}</span>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
          <UButton type="submit" color="primary" :disabled="!hydrated || isPending" :loading="isPending" :label="t('hr.leave.form.submit')" data-testid="hr-leave-submit" />
        </div>
      </SharedFormActions>
    </UForm>
  </SharedPageState>
</template>
