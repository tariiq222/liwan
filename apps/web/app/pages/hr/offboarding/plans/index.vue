<script setup lang="ts">
import PlanTable from '@/components/hr/lifecycle/PlanTable.vue'
import FilterBar from '@liwan/ui/app/components/shared/data/FilterBar.vue'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import type { HrPlanListParams } from '@/composables/useHrOnboarding'
import { useHrOffboardingPlans } from '@/composables/useHrOffboarding'
import { hrPlanKpiQueries, hrPlanKpiTiles } from '@/utils/hrStaffingKpis'

const NAMESPACE = 'hrOffboarding'
const PAGE_SIZE = 25
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const forbidden = computed(() => !can('hr.offboarding.read'))
const canManage = computed(() => can('hr.offboarding.manage'))
const isList = computed(() => (route.path.replace(/\/+$/, '') || '/') === '/hr/offboarding/plans')
const active = computed<'true' | 'false' | 'all'>(() => route.query.active === 'false' ? 'false' : route.query.active === 'all' ? 'all' : 'true')
const offset = computed(() => {
  const value = Number(route.query.offset)
  return Number.isSafeInteger(value) && value > 0 ? value : 0
})
const params = computed<HrPlanListParams>(() => ({ active: active.value, limit: PAGE_SIZE, offset: offset.value }))
const query = useHrOffboardingPlans(params, computed(() => !forbidden.value))
const plans = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const page = computed(() => Math.floor(offset.value / PAGE_SIZE) + 1)
const pages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))

// The tiles count the active and the inactive plans the endpoint filters by; the tile the list is showing reads
// the list's own total, and the other asks one row.
const { shown: kpisShown } = useKpiVisibility()
const kpiQueries = hrPlanKpiQueries()
const kpisEnabled = computed(() => !forbidden.value && kpisShown.value)
const activeReused = computed(() => active.value === 'true')
const inactiveReused = computed(() => active.value === 'false')
const activeCount = useHrOffboardingPlans(kpiQueries.active, computed(() => kpisEnabled.value && !activeReused.value))
const inactiveCount = useHrOffboardingPlans(kpiQueries.inactive, computed(() => kpisEnabled.value && !inactiveReused.value))
const kpiCounts = computed(() => ({
  active: activeReused.value ? total.value : activeCount.data.value?.total ?? null,
  inactive: inactiveReused.value ? total.value : inactiveCount.data.value?.total ?? null,
}))
const kpiTiles = computed(() => hrPlanKpiTiles(kpiCounts.value, t, NAMESPACE, '/hr/offboarding/plans'))
const kpiLoading = computed(() => query.isLoading.value || activeCount.isLoading.value || inactiveCount.isLoading.value)

const activeOptions = computed(() => [
  { value: 'true', label: t(`hrOffboarding.plans.statusActive`) },
  { value: 'false', label: t(`hrOffboarding.plans.statusInactive`) },
  { value: 'all', label: t(`hrOffboarding.plans.everyState`) },
])
const listQuery = computed(() => {
  const { returnTo: _returnTo, ...rest } = route.query
  return rest
})
const createTo = computed(() => canManage.value ? { path: '/hr/offboarding/plans/new', query: listQuery.value } : undefined)
const planTo = (plan: { id: number }) => ({ path: `/hr/offboarding/plans/${plan.id}`, query: returnToQuery(route.fullPath) })
function syncQuery(next: { active?: string, offset?: number }) {
  if (!isList.value) return
  void router.replace({ query: {
    ...(next.active && next.active !== 'true' ? { active: next.active } : {}),
    ...(next.offset ? { offset: String(next.offset) } : {}),
  } })
}
function setActive(value: unknown) {
  syncQuery({ active: String(value ?? 'true'), offset: 0 })
}
function setPage(next: number) {
  if (hydrated.value && next >= 1 && next <= pages.value) syncQuery({ active: active.value, offset: (next - 1) * PAGE_SIZE })
}
const toggleError = ref<unknown>(null)
const toggling = ref<number | null>(null)
const { mutateAsync: patchPlan } = usePatchHrOffboardingPlan()
async function confirmToggle(plan: { id: number, name: string, active: boolean }) {
  if (!hydrated.value || !canManage.value || toggling.value !== null) return
  toggling.value = plan.id
  try {
    await patchPlan({ id: plan.id, patch: { active: !plan.active } })
    toggleError.value = null
    pendingToggle.value = null
  } catch (error) {
    toggleError.value = error
  } finally { toggling.value = null }
}
const pendingToggle = ref<{ id: number, name: string, active: boolean } | null>(null)
function askToggle(plan: { id: number, name: string, active: boolean }) {
  pendingToggle.value = plan
  toggleError.value = null
}
</script>

<template>
  <SharedListPage
    data-testid="hr-offboarding-plans"
    :title="t(`hrOffboarding.plans.title`)"
    :create-to="createTo"
    :create-label="t(`hrOffboarding.plans.new`)"
    create-test-id="hr-offboarding-plan-new"
  >
    <template v-if="!forbidden" #kpis>
      <SharedKpiStrip :tiles="kpiTiles" :loading="kpiLoading" :label="t(`hrOffboarding.kpi.label`)" data-testid="hr-offboarding-plans-kpi-strip" />
    </template>
    <SharedForbiddenState v-if="forbidden" :description="t(`hrOffboarding.errors.forbidden`)" />
    <SharedListCard v-else>
      <template #filters>
        <div id="filters" class="w-full min-w-0">
          <FilterBar embedded class="w-full" :active-count="active !== 'true' ? 1 : 0" :disabled="!hydrated" @clear="setActive('true')">
            <template #default>
              <USelect
                class="w-full md:w-56"
                :items="activeOptions"
                :model-value="active"
                :aria-label="t(`hrOffboarding.form.active`)"
                :disabled="!hydrated"
                @update:model-value="setActive"
              />
            </template>
          </FilterBar>
        </div>
      </template>
      <SharedInlineConfirm
        v-if="pendingToggle"
        class="m-(--liwan-card-pad-dense)"
        :title="pendingToggle.active ? t(`hrOffboarding.plans.deactivateTitle`) : t(`hrOffboarding.plans.activateTitle`)"
        :description="toggleError ? t(`hrOffboarding.form.saveError`) : pendingToggle.active ? t(`hrOffboarding.plans.deactivateDescription`) : t(`hrOffboarding.plans.activateDescription`)"
        :confirm-label="pendingToggle.active ? t(`hrOffboarding.plans.deactivate`) : t(`hrOffboarding.plans.activate`)"
        :pending="toggling === pendingToggle.id"
        @confirm="confirmToggle(pendingToggle)"
        @cancel="pendingToggle = null"
      />
      <SharedPageState empty-icon="i-lucide-list-checks"
        v-if="query.isLoading.value || query.error.value || !plans.length"
        class="m-(--liwan-card-pad-dense)"
        :loading="query.isLoading.value"
        :error="query.error.value"
        :empty="!plans.length"
        :empty-text="t(`hrOffboarding.plans.empty`)"
        @retry="query.refetch"
      />
      <PlanTable v-else :plans="plans" :namespace="NAMESPACE" :to-for="planTo" :can-manage="canManage" @toggle="askToggle" />
      <template v-if="plans.length" #footer>
        <SharedListFooter
          :count-label="t(`hrOffboarding.footer.results`, { shown: plans.length, total }, total)"
          :page="page"
          :pages="pages"
          :disabled="query.isFetching.value"
          @update:page="setPage"
        />
      </template>
    </SharedListCard>
  </SharedListPage>
</template>
