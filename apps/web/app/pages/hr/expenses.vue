<script setup lang="ts">
import EmployeeSearchSelect from '@/components/hr/EmployeeSearchSelect.vue'
import ExpenseClaimTable from '@/components/hr/expenses/ExpenseClaimTable.vue'
import { HR_EXPENSE_CLAIM_STATES, type HrExpenseClaimState } from '@liwan/contracts'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { HR_EXPENSES_PAGE_SIZE } from '@/composables/useHrExpenses'
import type { HrExpenseClaimSummary } from '@liwan/contracts'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()

const LIMIT = HR_EXPENSES_PAGE_SIZE
// The claims list is this page's own screen and stays behind its create panel; a claim is a full page of its own.
const isListRoute = computed(() => {
  const path = route.path.replace(/\/+$/, '') || '/'
  return path === '/hr/expenses' || path === '/hr/expenses/new'
})
// Everyone who works with claims opens the list: the server shows a claimant his own claims, a manager his reports'
// submitted ones, and the approval, posting and configuration holders what their role covers.
const canReview = computed(() => can('hr.expenses.approve') || can('hr.expenses.post') || can('hr.expenses.config'))
const canCreate = computed(() => can('hr.expenses.submit'))

function firstParam(value: unknown) {
  return Array.isArray(value) ? value[0] : value
}
function positiveParam(value: unknown) {
  const parsed = Number(firstParam(value))
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null
}
function stateParam(value: unknown): HrExpenseClaimState | 'all' {
  return HR_EXPENSE_CLAIM_STATES.find(candidate => candidate === firstParam(value)) ?? 'all'
}
type Scope = 'all' | 'mine'

const employeeId = computed(() => positiveParam(route.query.employee_id))
const state = computed(() => stateParam(route.query.state))
const scope = computed<Scope>(() => firstParam(route.query.mine) === '1' ? 'mine' : 'all')
const offset = computed(() => Math.max(0, Number(firstParam(route.query.offset) ?? 0) || 0))

const claims = useHrExpenseClaims(computed(() => ({
  employeeId: employeeId.value,
  state: state.value,
  mine: scope.value === 'mine',
  limit: LIMIT,
  offset: offset.value,
})), isListRoute)

const items = computed(() => claims.data.value?.items ?? [])
const total = computed(() => claims.data.value?.total ?? 0)
const page = computed(() => Math.floor(offset.value / LIMIT) + 1)
const pages = computed(() => Math.max(1, Math.ceil(total.value / LIMIT)))
const showEmpty = computed(() => !claims.isLoading.value && !claims.error.value && items.value.length === 0)
const activeFilterCount = computed(() => [employeeId.value, state.value === 'all' ? null : state.value, scope.value === 'mine' ? 'mine' : null].filter(Boolean).length)

const stateOptions = computed(() => (['all', ...HR_EXPENSE_CLAIM_STATES] as const).map(value => ({
  value,
  label: value === 'all' ? t('hrExpenses.allStates') : t(`hrExpenses.state.${value}`),
  testId: `hr-expenses-state-${value}`,
})))
const scopeOptions = computed(() => (['all', 'mine'] as const).map(value => ({ value, label: t(`hrExpenses.scope.${value}`), testId: `hr-expenses-scope-${value}` })))

function writeQuery(patch: Partial<{ employee: number | null; state: HrExpenseClaimState | 'all'; scope: Scope; offset: number }>) {
  if (!hydrated.value) return
  const nextState = patch.state ?? state.value
  const nextScope = patch.scope ?? scope.value
  void router.replace({
    query: {
      ...route.query,
      employee_id: (patch.employee !== undefined ? patch.employee : employeeId.value) ?? undefined,
      state: nextState === 'all' ? undefined : nextState,
      mine: nextScope === 'mine' ? '1' : undefined,
      offset: (patch.offset ?? 0) > 0 ? patch.offset : undefined,
    },
    hash: route.hash,
  })
}
function setPage(next: number) {
  if (!hydrated.value || claims.isFetching.value || next < 1 || next > pages.value) return
  writeQuery({ offset: (next - 1) * LIMIT })
}
function clearFilters() {
  void router.replace({ query: { ...route.query, employee_id: undefined, state: undefined, mine: undefined, offset: undefined }, hash: route.hash })
}

const listQuery = computed(() => {
  const { returnTo: _referrer, ...context } = route.query
  return context
})
const createTo = computed(() => canCreate.value ? { path: '/hr/expenses/new', query: listQuery.value } : undefined)
function claimTo(row: HrExpenseClaimSummary) {
  return { path: `/hr/expenses/${row.id}`, query: returnToQuery(route.fullPath) }
}
</script>

<template>
  <SharedListPage
    v-if="isListRoute"
    :title="t('hrExpenses.title')"
    :description="t('hrExpenses.description')"
    :create-to="createTo"
    :create-label="t('hrExpenses.new')"
    create-test-id="hr-expense-new"
  >
    <SharedListCard>
      <template #filters>
        <SharedFilterBar embedded class="w-full" :active-count="activeFilterCount" :disabled="!hydrated" @clear="clearFilters">
          <template #scope>
            <div class="flex max-w-full flex-wrap items-center gap-2 overflow-x-auto">
              <SharedSegmentedControl
                :model-value="state"
                :items="stateOptions"
                :label="t('hrExpenses.filter.state')"
                :disabled="!hydrated"
                @update:model-value="writeQuery({ state: stateParam($event), offset: 0 })"
              />
              <SharedSegmentedControl
                v-if="canReview"
                :model-value="scope"
                :items="scopeOptions"
                :label="t('hrExpenses.filter.scope')"
                :disabled="!hydrated"
                @update:model-value="writeQuery({ scope: $event === 'mine' ? 'mine' : 'all', offset: 0 })"
              />
            </div>
          </template>
          <template v-if="canReview && can('hr.employees.read')" #search>
            <EmployeeSearchSelect id="hr-expenses-employee" :model-value="employeeId" :any-label="t('hrExpenses.anyEmployee')" :placeholder="t('hr.employeePicker.search')" :disabled="!hydrated" test-id="hr-expenses-employee" @update:model-value="writeQuery({ employee: $event, offset: 0 })" />
          </template>
        </SharedFilterBar>
      </template>

      <SharedPageState :error="claims.error.value" :keep-content="items.length > 0" @retry="claims.refetch">
        <SharedEmptyState
          v-if="showEmpty"
          icon="i-lucide-receipt"
          class="m-(--liwan-card-pad-dense)"
          :title="activeFilterCount > 0 ? t('hrExpenses.emptyFiltered') : t('hrExpenses.emptyTitle')"
          :description="activeFilterCount > 0 ? undefined : t('hrExpenses.emptyHint')"
        >
          <template v-if="activeFilterCount > 0 || createTo" #action>
            <UButton
              v-if="activeFilterCount > 0"
              type="button"
              color="neutral"
              variant="outline"
              icon="i-lucide-rotate-ccw"
              :disabled="!hydrated"
              :label="t('filterCard.clear')"
              @click="clearFilters"
            />
            <UButton
              v-else-if="createTo"
              color="primary"
              icon="i-lucide-plus"
              :to="createTo"
              :disabled="!hydrated"
              :label="t('hrExpenses.new')"
            />
          </template>
        </SharedEmptyState>
        <ExpenseClaimTable v-else :claims="items" :row-to="claimTo" :loading="claims.isLoading.value" :caption="t('hrExpenses.title')" />
      </SharedPageState>
      <template v-if="claims.data.value && !showEmpty" #footer>
        <SharedListFooter
          :count-label="t('hrExpenses.footer', { shown: items.length, total }, total)"
          :page="page"
          :pages="pages"
          :disabled="claims.isFetching.value"
          count-test-id="hr-expenses-count"
          @update:page="setPage"
        />
      </template>
    </SharedListCard>
  </SharedListPage>
  <NuxtPage />
</template>
