<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { RouteLocationRaw } from 'vue-router'
import type { HrPayrollTotals, HrPayslipInputs, HrPayslipInputsPatch, HrPayslipRow } from '@liwan/contracts'
import { parseMoneyInput } from '@/utils/moneyInput'
import { formatPayrollAmount } from '@/utils/payrollFormat'

// The payslip register of one payroll run: a row per employee with the five monthly inputs and the computed
// figures. With `editable` the input cells are number fields that save on change (the page owns the request and the
// server's row replaces the edited one); otherwise they are read-only. The footer is the totals row, which prints.
const props = defineProps<{
  rows: HrPayslipRow[]
  rowTo: (row: HrPayslipRow) => RouteLocationRaw
  totals: HrPayrollTotals
  caption: string
  editable?: boolean
  /** The cells whose save is in flight, as `<payslip id>:<input name>`: only those wait for the server. */
  saving?: readonly string[]
  loading?: boolean
}>()
const emit = defineEmits<{ save: [payload: { payslipId: number; body: HrPayslipInputsPatch }] }>()

const { t, locale } = useI18n()
const hydrated = useHydrated()

// The inputs, in the order the register and the payslip show them.
const INPUT_FIELDS = ['overtime_amount', 'absence_days', 'bonus_amount', 'deduction_amount', 'advance_recovery_amount'] as const satisfies readonly (keyof HrPayslipInputs)[]
type InputField = typeof INPUT_FIELDS[number]

const columns = computed<TableColumn<HrPayslipRow>[]>(() => [
  { id: 'employee', header: t('hrPayroll.register.columns.employee') },
  { accessorKey: 'paid_days', header: t('hrPayroll.register.columns.paidDays') },
  ...INPUT_FIELDS.map(field => ({ id: field, header: t(`hrPayroll.register.inputs.${field}`) })),
  { id: 'gross', header: t('hrPayroll.register.columns.gross') },
  { id: 'deductions', header: t('hrPayroll.register.columns.deductions') },
  { id: 'net', header: t('hrPayroll.register.columns.net') },
])

const amount = (value: number) => formatPayrollAmount(value, locale.value)

// What the user typed in a cell and the server has not confirmed yet, by `<payslip id>:<field>`.
const drafts = reactive<Record<string, string>>({})
const invalid = reactive<Record<string, boolean>>({})
const justSaved = ref(false)
const cellKey = (row: HrPayslipRow, field: InputField) => `${row.id}:${field}`
const cellText = (row: HrPayslipRow, field: InputField) => drafts[cellKey(row, field)] ?? String(row.inputs[field])
const hasPendingDrafts = computed(() => Object.keys(drafts).length > 0)
const isSaving = computed(() => (props.saving?.length ?? 0) > 0)
const hasUnsavedChanges = computed(() => props.editable === true && (hasPendingDrafts.value || isSaving.value))

function edit(row: HrPayslipRow, field: InputField, text: string) {
  justSaved.value = false
  drafts[cellKey(row, field)] = text
  delete invalid[cellKey(row, field)]
}

function commit(row: HrPayslipRow, field: InputField) {
  const key = cellKey(row, field)
  const text = drafts[key]
  if (text === undefined) return
  const parsed = parseMoneyInput(text, 2)
  if (!parsed.ok) { invalid[key] = true; return }
  if (parsed.value === row.inputs[field]) { delete drafts[key]; return }
  emit('save', { payslipId: row.id, body: { [field]: parsed.value } })
}

// The server's row is the truth: a draft that now equals it is done, a refused one stays for the user to fix,
// and off-page drafts (after switching page or search) are discarded unless their save is still in flight.
watch(() => props.rows, (rows) => {
  const visibleIds = new Set(rows.map(row => row.id))
  const savingSet = new Set(props.saving ?? [])
  for (const key of Object.keys(drafts)) {
    const id = Number(key.split(':')[0])
    if (!visibleIds.has(id) && !savingSet.has(key)) {
      delete drafts[key]
      delete invalid[key]
    }
  }
  let cleared = false
  for (const row of rows) {
    for (const field of INPUT_FIELDS) {
      const key = cellKey(row, field)
      const parsed = key in drafts ? parseMoneyInput(drafts[key]!, 2) : null
      if (parsed?.ok && parsed.value === row.inputs[field]) {
        delete drafts[key]
        cleared = true
      }
    }
  }
  if (cleared && !isSaving.value && !hasPendingDrafts.value && Object.keys(invalid).length === 0) {
    justSaved.value = true
  }
})
watch(isSaving, (now, was) => {
  if (was && !now && !hasPendingDrafts.value && Object.keys(invalid).length === 0) {
    justSaved.value = true
  }
})
</script>

<template>
  <div class="min-w-0">
    <SharedUnsavedChanges v-if="props.editable" :dirty="hasUnsavedChanges" guard-route-updates />
    <div
      v-if="props.editable"
      class="flex min-h-6 items-center justify-end px-4 pt-2 text-xs text-muted"
      role="status"
      aria-live="polite"
      data-testid="hr-payroll-register-save-status"
    >
      <span v-if="isSaving">{{ t('hrPayroll.register.saving') }}</span>
      <span v-else-if="hasPendingDrafts">{{ t('hrPayroll.register.unsaved') }}</span>
      <span v-else-if="justSaved">{{ t('hrPayroll.register.saved') }}</span>
    </div>
    <SharedDataTable
      bare
      :rows="props.rows"
      :columns="columns"
      row-key="id"
      :loading="props.loading"
      :caption="props.caption"
    >
      <template #employee-cell="{ row }">
        <NuxtLink :to="props.rowTo(row.original)" class="font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" :data-testid="`hr-payroll-payslip-${row.original.id}`">{{ row.original.employee.name }}</NuxtLink>
        <span v-if="row.original.department" class="block text-xs text-muted">{{ row.original.department.name }}</span>
        <SharedStatusBadge v-if="row.original.iban_missing" class="mt-1" size="sm" tone="warning" :label="t('hrPayroll.register.ibanMissing')" />
      </template>
      <template #paid_days-cell="{ row }"><span class="tabular-nums">{{ row.original.paid_days }}</span></template>
      <template v-for="field in INPUT_FIELDS" :key="field" #[`${field}-cell`]="{ row }">
        <UInput
          v-if="props.editable"
          :model-value="cellText(row.original, field)"
          class="w-24"
          size="sm"
          dir="ltr"
          inputmode="decimal"
          :aria-label="`${row.original.employee.name}: ${t(`hrPayroll.register.inputs.${field}`)}`"
          :aria-invalid="invalid[cellKey(row.original, field)] || undefined"
          :color="invalid[cellKey(row.original, field)] ? 'error' : undefined"
          :disabled="!hydrated || props.saving?.includes(cellKey(row.original, field))"
          :data-testid="`hr-payroll-input-${row.original.id}-${field}`"
          @update:model-value="edit(row.original, field, String($event ?? ''))"
          @change="commit(row.original, field)"
        />
        <span v-else class="tabular-nums">{{ amount(row.original.inputs[field]) }}</span>
      </template>
      <template #gross-cell="{ row }"><span class="tabular-nums">{{ amount(row.original.gross) }}</span></template>
      <template #deductions-cell="{ row }"><span class="tabular-nums">{{ amount(row.original.deductions) }}</span></template>
      <template #net-cell="{ row }"><span class="font-semibold tabular-nums text-highlighted">{{ amount(row.original.net) }}</span></template>
      <template #mobile-row="{ row }">
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0">
            <NuxtLink
              :to="props.rowTo(row)"
              class="font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
              :data-testid="`hr-payroll-mobile-payslip-${row.id}`"
            >
              {{ row.employee.name }}
            </NuxtLink>
            <p v-if="row.department" class="truncate text-xs text-muted">{{ row.department.name }}</p>
            <SharedStatusBadge v-if="row.iban_missing" class="mt-1" size="sm" tone="warning" :label="t('hrPayroll.register.ibanMissing')" />
          </div>
          <div class="shrink-0 text-end">
            <p class="text-xs text-muted">{{ t('hrPayroll.register.columns.net') }}</p>
            <p class="font-semibold tabular-nums text-highlighted">{{ amount(row.net) }}</p>
          </div>
        </div>
        <p class="mt-2 text-xs text-muted tabular-nums">
          {{ t('hrPayroll.register.columns.paidDays') }}: {{ row.paid_days }} · {{ t('hrPayroll.register.columns.gross') }}: {{ amount(row.gross) }} · {{ t('hrPayroll.register.columns.deductions') }}: {{ amount(row.deductions) }}
        </p>
        <div class="mt-3 grid grid-cols-2 gap-2">
          <div v-for="field in INPUT_FIELDS" :key="field" class="grid gap-1">
            <label v-if="props.editable" :for="`hr-payroll-mobile-input-${row.id}-${field}`" class="text-xs text-muted">
              {{ t(`hrPayroll.register.inputs.${field}`) }}
            </label>
            <span v-else class="text-xs text-muted">
              {{ t(`hrPayroll.register.inputs.${field}`) }}
            </span>
            <UInput
              v-if="props.editable"
              :id="`hr-payroll-mobile-input-${row.id}-${field}`"
              :model-value="cellText(row, field)"
              class="w-full"
              size="sm"
              dir="ltr"
              inputmode="decimal"
              :aria-label="`${row.employee.name}: ${t(`hrPayroll.register.inputs.${field}`)}`"
              :aria-invalid="invalid[cellKey(row, field)] || undefined"
              :color="invalid[cellKey(row, field)] ? 'error' : undefined"
              :disabled="!hydrated || props.saving?.includes(cellKey(row, field))"
              :data-testid="`hr-payroll-mobile-input-${row.id}-${field}`"
              @update:model-value="edit(row, field, String($event ?? ''))"
              @change="commit(row, field)"
            />
            <span v-else class="text-sm tabular-nums text-highlighted">{{ amount(row.inputs[field]) }}</span>
          </div>
        </div>
      </template>
      <template #footer>
        <dl class="flex w-full flex-wrap items-center justify-end gap-x-6 gap-y-1" data-testid="hr-payroll-register-totals">
          <div class="flex gap-2"><dt>{{ t('hrPayroll.register.columns.gross') }}</dt><dd class="tabular-nums text-highlighted">{{ amount(props.totals.gross) }}</dd></div>
          <div class="flex gap-2"><dt>{{ t('hrPayroll.register.columns.deductions') }}</dt><dd class="tabular-nums text-highlighted">{{ amount(props.totals.deductions) }}</dd></div>
          <div class="flex gap-2"><dt>{{ t('hrPayroll.register.columns.net') }}</dt><dd class="font-semibold tabular-nums text-highlighted">{{ amount(props.totals.net) }}</dd></div>
        </dl>
      </template>
    </SharedDataTable>
  </div>
</template>
