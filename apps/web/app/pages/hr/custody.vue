<script setup lang="ts">
import EmployeeSearchSelect from '@/components/hr/EmployeeSearchSelect.vue'
import CustodyTable from '@/components/hr/expenses/CustodyTable.vue'
import { HR_CUSTODY_STATES, type HrCustody, type HrCustodyState } from '@liwan/contracts'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { useHrExpenseSettings } from '@/composables/useHrExpenses'
import { HR_CUSTODY_PAGE_SIZE } from '@/composables/useHrCustody'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()

const LIMIT = HR_CUSTODY_PAGE_SIZE
// The custody list is this page's own screen and stays behind its create panel; a custody is a full page of its own.
const isListRoute = computed(() => {
  const path = route.path.replace(/\/+$/, '') || '/'
  return path === '/hr/custody' || path === '/hr/custody/new'
})
const canManage = computed(() => can('hr.custody.manage'))

function firstParam(value: unknown) {
  return Array.isArray(value) ? value[0] : value
}
function positiveParam(value: unknown) {
  const parsed = Number(firstParam(value))
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null
}
function stateParam(value: unknown): HrCustodyState | 'all' {
  return HR_CUSTODY_STATES.find(candidate => candidate === firstParam(value)) ?? 'all'
}

const employeeId = computed(() => positiveParam(route.query.employee_id))
const state = computed(() => stateParam(route.query.state))
const offset = computed(() => Math.max(0, Number(firstParam(route.query.offset) ?? 0) || 0))

// An employee without custody management reads his own custody only (the server scopes it), so he asks for `mine`.
const custodies = useHrCustodyList(computed(() => ({
  employeeId: employeeId.value,
  state: state.value,
  mine: !canManage.value,
  limit: LIMIT,
  offset: offset.value,
})), isListRoute)

const items = computed(() => custodies.data.value?.items ?? [])
const total = computed(() => custodies.data.value?.total ?? 0)
const page = computed(() => Math.floor(offset.value / LIMIT) + 1)
const pages = computed(() => Math.max(1, Math.ceil(total.value / LIMIT)))
// Custody switched off in the settings answers the list with an empty page: the settings say why, and that is a state to explain.
const settings = useHrExpenseSettings()
const off = computed(() => settings.data.value?.custody === 'off')
const showEmpty = computed(() => !custodies.isLoading.value && !custodies.error.value && items.value.length === 0)
const activeFilterCount = computed(() => [employeeId.value, state.value === 'all' ? null : state.value].filter(Boolean).length)

const stateOptions = computed(() => (['all', ...HR_CUSTODY_STATES] as const).map(value => ({
  value,
  label: value === 'all' ? t('hrExpenses.allStates') : t(`hrExpenses.custody.state.${value}`),
  testId: `hr-custody-state-${value}`,
})))

function writeQuery(patch: Partial<{ employee: number | null; state: HrCustodyState | 'all'; offset: number }>) {
  if (!hydrated.value) return
  const nextState = patch.state ?? state.value
  void router.replace({
    query: {
      ...route.query,
      employee_id: (patch.employee !== undefined ? patch.employee : employeeId.value) ?? undefined,
      state: nextState === 'all' ? undefined : nextState,
      offset: (patch.offset ?? 0) > 0 ? patch.offset : undefined,
    },
    hash: route.hash,
  })
}
function setPage(next: number) {
  if (!hydrated.value || custodies.isFetching.value || next < 1 || next > pages.value) return
  writeQuery({ offset: (next - 1) * LIMIT })
}
function clearFilters() {
  void router.replace({ query: { ...route.query, employee_id: undefined, state: undefined, offset: undefined }, hash: route.hash })
}

const listQuery = computed(() => {
  const { returnTo: _referrer, ...context } = route.query
  return context
})
const createTo = computed(() => canManage.value && !off.value ? { path: '/hr/custody/new', query: listQuery.value } : undefined)
function custodyTo(row: HrCustody) {
  return { path: `/hr/custody/${row.id}`, query: returnToQuery(route.fullPath) }
}
</script>

<template>
  <SharedListPage
    v-if="isListRoute"
    :title="t('hrExpenses.custody.title')"
    :description="t('hrExpenses.custody.description')"
    :create-to="createTo"
    :create-label="t('hrExpenses.custody.new')"
    create-test-id="hr-custody-new"
  >
    <SharedEmptyState v-if="off" icon="i-lucide-hand-coins" :title="t('hrExpenses.custody.offTitle')" :description="t('hrExpenses.custody.offHint')" data-testid="hr-custody-off">
      <template v-if="can('hr.expenses.config')" #action>
        <UButton color="neutral" variant="outline" icon="i-lucide-settings" to="/settings/apps/hr#expenses" :label="t('hrExpenses.custody.openSettings')" />
      </template>
    </SharedEmptyState>
    <SharedListCard v-else>
      <template #filters>
        <SharedFilterBar embedded class="w-full" :active-count="activeFilterCount" :disabled="!hydrated" @clear="clearFilters">
          <template #scope>
            <div class="max-w-full overflow-x-auto">
              <SharedSegmentedControl
                :model-value="state"
                :items="stateOptions"
                :label="t('hrExpenses.custody.filter.state')"
                :disabled="!hydrated"
                @update:model-value="writeQuery({ state: stateParam($event), offset: 0 })"
              />
            </div>
          </template>
          <template v-if="canManage && can('hr.employees.read')" #search>
            <EmployeeSearchSelect id="hr-custody-employee-filter" :model-value="employeeId" :any-label="t('hrExpenses.anyEmployee')" :placeholder="t('hr.employeePicker.search')" :disabled="!hydrated" test-id="hr-custody-employee-filter" @update:model-value="writeQuery({ employee: $event, offset: 0 })" />
          </template>
        </SharedFilterBar>
      </template>

      <SharedPageState :error="custodies.error.value" :keep-content="items.length > 0" @retry="custodies.refetch">
        <SharedEmptyState
          v-if="showEmpty"
          icon="i-lucide-hand-coins"
          class="m-(--liwan-card-pad-dense)"
          :title="activeFilterCount > 0 ? t('hrExpenses.custody.emptyFiltered') : t('hrExpenses.custody.emptyTitle')"
          :description="activeFilterCount > 0 ? undefined : t('hrExpenses.custody.emptyHint')"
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
              :label="t('hrExpenses.custody.new')"
            />
          </template>
        </SharedEmptyState>
        <CustodyTable v-else :custodies="items" :row-to="custodyTo" :loading="custodies.isLoading.value" :caption="t('hrExpenses.custody.title')" />
      </SharedPageState>
      <template v-if="custodies.data.value && !showEmpty" #footer>
        <SharedListFooter
          :count-label="t('hrExpenses.custody.footer', { shown: items.length, total }, total)"
          :page="page"
          :pages="pages"
          :disabled="custodies.isFetching.value"
          count-test-id="hr-custody-count"
          @update:page="setPage"
        />
      </template>
    </SharedListCard>
  </SharedListPage>
  <NuxtPage />
</template>
