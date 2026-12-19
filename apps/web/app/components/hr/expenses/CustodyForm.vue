<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { HrCustody } from '@liwan/contracts'
import EmployeeSearchSelect from '@/components/hr/EmployeeSearchSelect.vue'
import { ApiError } from '@/composables/useApi'
import { hrExpenseErrorMessage } from '@/utils/hrExpenses'
import { parseMoneyInput } from '@/utils/moneyInput'

// The custody form, inside the /hr/custody/new create panel and the /hr/custody/<id>/edit page of a draft: the
// employee who will hold the money, the amount and the purpose. The employee cannot change once the draft exists.
// The page owns the navigation after the save.
const props = defineProps<{
  /** The draft being edited; absent for a new custody. */
  custody?: HrCustody
  currency: string
  backTo: RouteLocationRaw
}>()
const emit = defineEmits<{ saved: [custody: HrCustody] }>()

const { t, te } = useI18n()
const hydrated = useHydrated()
const create = useCreateHrCustody()
const patch = usePatchHrCustody()
const pending = computed(() => create.isPending.value || patch.isPending.value)

const employeeId = ref<number | null>(props.custody?.employee.id ?? null)
const amount = ref(props.custody ? String(props.custody.amount) : '')
const purpose = ref(props.custody?.purpose ?? '')
const attempted = ref(false)
const saved = ref(false)
const error = ref('')
const serverField = ref('')

const parsed = computed(() => parseMoneyInput(amount.value, 2))
const snapshot = () => JSON.stringify([employeeId.value, amount.value, purpose.value])
const initial = snapshot()
const dirty = computed(() => !saved.value && snapshot() !== initial)
const employeeError = computed(() => attempted.value && !employeeId.value ? t('hrExpenses.custody.form.employeeRequired') : serverField.value === 'employee_id' ? error.value : undefined)
const amountError = computed(() => attempted.value && (!parsed.value.ok || parsed.value.value <= 0) ? t('hrExpenses.custody.form.amountInvalid') : serverField.value === 'amount' ? error.value : undefined)
const purposeError = computed(() => attempted.value && !purpose.value.trim() ? t('hrExpenses.custody.form.purposeRequired') : serverField.value === 'purpose' ? error.value : undefined)

async function submit() {
  if (!hydrated.value || pending.value) return
  attempted.value = true
  error.value = ''
  serverField.value = ''
  if (!employeeId.value || !parsed.value.ok || parsed.value.value <= 0 || !purpose.value.trim()) return
  try {
    const custody = props.custody
      ? await patch.mutateAsync({ id: props.custody.id, body: { amount: parsed.value.value, purpose: purpose.value.trim(), revision: props.custody.revision } })
      : await create.mutateAsync({ employee_id: employeeId.value, amount: parsed.value.value, purpose: purpose.value.trim() })
    saved.value = true
    await nextTick()
    emit('saved', custody)
  } catch (cause) {
    error.value = hrExpenseErrorMessage(cause, t, te)
    serverField.value = cause instanceof ApiError ? cause.field ?? '' : ''
  }
}
</script>

<template>
  <UForm novalidate :state="{ employeeId, amount, purpose }" class="liwan-form" method="post" data-testid="hr-custody-form" @submit="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert v-if="error && !serverField" role="alert" color="error" variant="subtle" :title="error" />
    <SharedFormSection panel :title="t('hrExpenses.custody.form.details')">
      <div class="grid gap-4">
        <UFormField :label="t('hrExpenses.custody.form.employee')" name="hr-custody-employee" required :error="employeeError">
          <EmployeeSearchSelect
            id="hr-custody-employee"
            :model-value="employeeId"
            :current-option="props.custody?.employee"
            :placeholder="t('hr.employeePicker.search')"
            :disabled="!hydrated || pending || !!props.custody"
            test-id="hr-custody-employee"
            @update:model-value="employeeId = $event"
          />
        </UFormField>
        <SharedMoneyField v-model="amount" name="hr-custody-amount" :label="t('hrExpenses.custody.form.amount')" :unit="props.currency" required :error="amountError ?? false" :submitted="attempted" :disabled="!hydrated || pending" />
        <UFormField :label="t('hrExpenses.custody.form.purpose')" name="hr-custody-purpose" required :error="purposeError">
          <UTextarea id="hr-custody-purpose" v-model="purpose" class="w-full" :rows="3" :disabled="!hydrated || pending" data-testid="hr-custody-purpose" />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormActions>
      <span class="text-xs text-muted">{{ t('hrExpenses.form.requiredHint') }}</span>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :disabled="!hydrated || pending" :loading="pending" :label="t(props.custody ? 'hrExpenses.custody.form.save' : 'hrExpenses.custody.form.create')" data-testid="hr-custody-submit" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
