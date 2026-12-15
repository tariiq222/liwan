<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { HrPayrollCostCenter } from '@liwan/contracts'
import { NO_RECORD, withCurrent } from '@/utils/payrollFinanceSettings'

// The cost center each department's payroll cost is charged to. A choice is saved at once; only the row being saved
// waits. Without `canEdit`, or without the right to read analytic accounts, the table is read-only.
const props = defineProps<{
  centers: HrPayrollCostCenter[]
  /** The analytic accounts to choose from; null when the user cannot read them. */
  analyticAccounts: { id: number; name: string; code?: string }[] | null
  /** True when the analytic accounts hold more records than were loaded. */
  truncated: boolean
  canEdit: boolean
  /** The departments whose choice is being saved. */
  saving: number[]
}>()
const emit = defineEmits<{ change: [payload: { departmentId: number; analyticAccountId: number | null }] }>()

const { t } = useI18n()
const hydrated = useHydrated()
// With the analytic section of Finance switched off the server refuses a mapping (403 `module_disabled`), so the table is read-only.
const sections = useTenantSections()

const columns = computed<TableColumn<HrPayrollCostCenter>[]>(() => [
  { id: 'department', header: t('hrPayroll.costCenters.department') },
  { id: 'analytic', header: t('hrPayroll.costCenters.analytic') },
])
const editable = computed(() => props.canEdit && props.analyticAccounts !== null && sections.value['finance.analytic'] !== false)
// A row always offers the account it holds, even when it is archived or beyond the loaded page.
const itemsFor = (center: HrPayrollCostCenter) => [
  { value: NO_RECORD, label: t('hrPayroll.costCenters.none') },
  ...withCurrent(props.analyticAccounts ?? [], center.analytic_account).map(account => ({ value: String(account.id), label: account.code ? `${account.code} ${account.name}` : account.name })),
]
const select = (center: HrPayrollCostCenter, value: unknown) => emit('change', {
  departmentId: center.department.id,
  analyticAccountId: value === NO_RECORD ? null : Number(value),
})
</script>

<template>
  <UAlert v-if="props.truncated" class="mb-3" color="info" variant="subtle" icon="i-lucide-info" :title="t('hrPayroll.costCenters.truncated')" data-testid="hr-payroll-cost-centers-truncated" />
  <SharedDataTable
    :rows="props.centers"
    :columns="columns"
    :row-key="(row: HrPayrollCostCenter) => row.department.id"
    :empty-text="t('hrPayroll.costCenters.empty')"
    :caption="t('hrPayroll.costCenters.title')"
  >
    <template #department-cell="{ row }">{{ row.original.department.name }}</template>
    <template #analytic-cell="{ row }">
      <USelect
        v-if="editable"
        class="w-full min-w-48"
        :model-value="row.original.analytic_account ? String(row.original.analytic_account.id) : NO_RECORD"
        :items="itemsFor(row.original)"
        :disabled="!hydrated || props.saving.includes(row.original.department.id)"
        :aria-label="t('hrPayroll.costCenters.analytic')"
        :data-testid="`hr-payroll-cost-center-${row.original.department.id}`"
        @update:model-value="select(row.original, $event)"
      />
      <span v-else>{{ row.original.analytic_account?.name ?? t('hrPayroll.costCenters.none') }}</span>
    </template>
    <template #mobile-row="{ row }">
      <p class="font-semibold text-highlighted">{{ row.department.name }}</p>
      <USelect
        v-if="editable"
        class="mt-2 w-full"
        :model-value="row.analytic_account ? String(row.analytic_account.id) : NO_RECORD"
        :items="itemsFor(row)"
        :disabled="!hydrated || props.saving.includes(row.department.id)"
        :aria-label="t('hrPayroll.costCenters.analytic')"
        @update:model-value="select(row, $event)"
      />
      <p v-else class="text-sm text-muted">{{ row.analytic_account?.name ?? t('hrPayroll.costCenters.none') }}</p>
    </template>
  </SharedDataTable>
</template>
