<script setup lang="ts">
import EmployeeSearchSelect from '@/components/hr/EmployeeSearchSelect.vue'
import EnrollmentTable from '@/components/hr/insurance/EnrollmentTable.vue'
import InsuranceProvidersCard from '@/components/hr/insurance/InsuranceProvidersCard.vue'
import InsuranceSummaryStrip from '@/components/hr/insurance/InsuranceSummaryStrip.vue'
import PlanTable from '@/components/hr/insurance/PlanTable.vue'
import { HR_INSURANCE_ENROLLMENT_STATES, HR_INSURANCE_PLAN_STATES, type HrInsuranceEnrollmentState, type HrInsurancePlanState } from '@liwan/contracts'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { HR_INSURANCE_PAGE_SIZE } from '@/composables/useHrInsurance'
import { hrInsurancePlanKpiQueries, hrInsurancePlanKpiTiles } from '@/utils/hrKpis'

const SECTIONS = ['enrollments', 'plans', 'providers'] as const
type Section = typeof SECTIONS[number]

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const { shown: kpisShown } = useKpiVisibility()

const LIMIT = HR_INSURANCE_PAGE_SIZE
const canRead = computed(() => can('hr.insurance.read'))
// The list is this page's own screen and stays behind its create panels; an enrollment or a plan record is a full page.
const isListRoute = computed(() => {
  const path = route.path.replace(/\/+$/, '') || '/'
  return ['/hr/insurance', '/hr/insurance/enrollments/new', '/hr/insurance/plans/new'].includes(path)
})
const listEnabled = computed(() => isListRoute.value && canRead.value)

function positiveParam(value: unknown) {
  const raw = Array.isArray(value) ? value[0] : value
  const parsed = Number(raw)
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null
}
const section = computed<Section>(() => {
  const raw = Array.isArray(route.query.section) ? route.query.section[0] : route.query.section
  return SECTIONS.find(candidate => candidate === raw) ?? 'enrollments'
})
function choice<T extends string>(value: unknown, allowed: readonly T[]): T | 'all' {
  const raw = Array.isArray(value) ? value[0] : value
  return allowed.find(candidate => candidate === raw) ?? 'all'
}
const employeeId = computed(() => positiveParam(route.query.employee_id))
const planId = computed(() => positiveParam(route.query.plan_id))
const enrollmentState = computed(() => choice<HrInsuranceEnrollmentState>(route.query.state, HR_INSURANCE_ENROLLMENT_STATES))
const planState = computed(() => choice<HrInsurancePlanState>(route.query.plan_state, HR_INSURANCE_PLAN_STATES))
const expiring = computed(() => route.query.expiring === 'true')
const offset = computed(() => Math.max(0, Number(route.query.offset ?? 0) || 0))

const enrollments = useHrInsuranceEnrollments(computed(() => ({
  employeeId: employeeId.value, planId: planId.value, state: enrollmentState.value, expiring: expiring.value, limit: LIMIT, offset: offset.value,
})), computed(() => listEnabled.value && section.value === 'enrollments'))
const plans = useHrInsurancePlans(computed(() => ({ state: planState.value, limit: LIMIT, offset: offset.value })), computed(() => listEnabled.value && section.value === 'plans'))
const planChoices = useHrInsurancePlans({ limit: 100 }, computed(() => listEnabled.value && section.value === 'enrollments'))
const providers = useHrInsuranceProviders('all', computed(() => listEnabled.value && section.value === 'providers'))
const settings = useHrInsuranceSettings(listEnabled)

const active = computed(() => section.value === 'plans' ? plans : enrollments)
const items = computed(() => active.value.data.value?.items ?? [])
const total = computed(() => active.value.data.value?.total ?? 0)
const page = computed(() => Math.floor(offset.value / LIMIT) + 1)
const pages = computed(() => Math.max(1, Math.ceil(total.value / LIMIT)))
const showEmpty = computed(() => !active.value.isLoading.value && !active.value.error.value && items.value.length === 0)
const activeFilterCount = computed(() => section.value === 'plans'
  ? [planState.value === 'all' ? null : planState.value].filter(Boolean).length
  : [employeeId.value, planId.value, enrollmentState.value === 'all' ? null : enrollmentState.value, expiring.value || null].filter(Boolean).length)

const planOptions = computed(() => (planChoices.data.value?.items ?? []).map(plan => ({ value: String(plan.id), label: plan.name })))
const planName = computed(() => planOptions.value.find(option => option.value === String(planId.value))?.label ?? t('hrInsurance.columns.plan'))
const sectionItems = computed(() => SECTIONS.map(value => ({ value, label: t(`hrInsurance.section.${value}`), testId: `hr-insurance-section-${value}` })))
const enrollmentStateItems = computed(() => (['all', ...HR_INSURANCE_ENROLLMENT_STATES] as const).map(value => ({
  value, label: value === 'all' ? t('hrInsurance.allStates') : t(`hrInsurance.enrollmentState.${value}`), testId: `hr-insurance-state-${value}`,
})))
const planStateItems = computed(() => (['all', ...HR_INSURANCE_PLAN_STATES] as const).map(value => ({
  value, label: value === 'all' ? t('hrInsurance.allStates') : t(`hrInsurance.planState.${value}`), testId: `hr-insurance-plan-state-${value}`,
})))

// The plans section's tiles: every plan, the running ones and the lapsed ones. The all-plans figure reuses the unfiltered
// plan list's own total; the state figures are one `limit: 1` request each, asked only while the plans list is open.
const planKpiQueries = hrInsurancePlanKpiQueries()
const plansKpisEnabled = computed(() => listEnabled.value && kpisShown.value && section.value === 'plans')
const allPlansKpi = useHrInsurancePlans(planKpiQueries.all, computed(() => plansKpisEnabled.value && planState.value !== 'all'))
const activePlansKpi = useHrInsurancePlans(planKpiQueries.active, plansKpisEnabled)
const expiredPlansKpi = useHrInsurancePlans(planKpiQueries.expired, plansKpisEnabled)
const planKpiTiles = computed(() => hrInsurancePlanKpiTiles({
  all: planState.value === 'all' ? plans.data.value?.total ?? null : allPlansKpi.data.value?.total ?? null,
  active: activePlansKpi.data.value?.total ?? null,
  expired: expiredPlansKpi.data.value?.total ?? null,
}, t))
const planKpiLoading = computed(() => (planState.value === 'all' ? !plans.data.value && !plans.error.value : allPlansKpi.isLoading.value)
  || activePlansKpi.isLoading.value
  || expiredPlansKpi.isLoading.value)

type Patch = Partial<{ section: Section; employee: number | null; plan: number | null; state: string; planState: string; expiring: boolean; offset: number }>
function writeQuery(patch: Patch) {
  if (!hydrated.value) return
  const next = patch.section ?? section.value
  const state = patch.state ?? enrollmentState.value
  const planStateNext = patch.planState ?? planState.value
  const switching = patch.section !== undefined
  void router.replace({
    query: {
      section: next === 'enrollments' ? undefined : next,
      employee_id: switching ? undefined : (patch.employee !== undefined ? patch.employee : employeeId.value) ?? undefined,
      plan_id: switching ? undefined : (patch.plan !== undefined ? patch.plan : planId.value) ?? undefined,
      state: switching || state === 'all' ? undefined : state,
      plan_state: switching || planStateNext === 'all' ? undefined : planStateNext,
      expiring: switching ? undefined : (patch.expiring ?? expiring.value) ? 'true' : undefined,
      offset: (patch.offset ?? 0) > 0 ? patch.offset : undefined,
    },
    hash: route.hash,
  })
}
function setPage(next: number) {
  if (!hydrated.value || active.value.isFetching.value || next < 1 || next > pages.value) return
  writeQuery({ offset: (next - 1) * LIMIT })
}
function clearFilters() {
  void router.replace({ query: { section: route.query.section, offset: undefined }, hash: route.hash })
}

const listQuery = computed(() => {
  const { returnTo: _referrer, ...context } = route.query
  return context
})
const canManage = computed(() => canRead.value && can('hr.insurance.manage'))
const createTo = computed(() => {
  if (!canManage.value || section.value === 'providers') return undefined
  return { path: section.value === 'plans' ? '/hr/insurance/plans/new' : '/hr/insurance/enrollments/new', query: listQuery.value }
})
const enrollmentTo = (row: { id: number }) => ({ path: `/hr/insurance/enrollments/${row.id}`, query: returnToQuery(route.fullPath) })
const planTo = (row: { id: number }) => ({ path: `/hr/insurance/plans/${row.id}`, query: returnToQuery(route.fullPath) })
const alertDays = computed(() => settings.data.value?.insurance_expiry_alert_days ?? 60)
async function reloadProviders() {
  const result = await providers.refetch()
  if (result.isError) throw result.error
}
</script>

<template>
  <SharedListPage
    v-if="isListRoute"
    :title="t('nav.insurance')"
    :create-to="createTo"
    :create-label="t(section === 'plans' ? 'hrInsurance.newPlan' : 'hrInsurance.newEnrollment')"
    create-test-id="hr-insurance-new"
  >
    <template v-if="hydrated && canRead && section !== 'providers'" #kpis>
      <InsuranceSummaryStrip v-if="kpisShown && section === 'enrollments'" />
      <SharedKpiStrip
        v-else-if="kpisShown && section === 'plans'"
        :tiles="planKpiTiles"
        :loading="planKpiLoading"
        :skeleton-count="3"
        :label="t('hrInsurance.kpi.planLabel')"
        data-testid="hr-insurance-kpis"
      />
    </template>

    <template v-if="canRead" #filters>
      <SharedSegmentedControl
        :model-value="section"
        :items="sectionItems"
        :label="t('hrInsurance.sectionLabel')"
        :disabled="!hydrated"
        @update:model-value="writeQuery({ section: $event as Section })"
      />
    </template>

    <SharedForbiddenState v-if="!canRead" />
    <SharedPageState v-else-if="section === 'providers'" empty-icon="i-lucide-heart-pulse" :loading="providers.isLoading.value" :error="providers.data.value ? null : providers.error.value" :empty="!providers.data.value" @retry="providers.refetch">
      <InsuranceProvidersCard v-if="providers.data.value" :providers="providers.data.value.items" :can-edit="canManage" :reload-providers="reloadProviders" />
    </SharedPageState>
    <SharedListCard v-else>
      <template #filters>
        <SharedFilterBar embedded class="w-full" :active-count="activeFilterCount" :disabled="!hydrated" @clear="clearFilters">
          <template #scope>
            <div class="max-w-full overflow-x-auto">
              <SharedSegmentedControl
                v-if="section === 'enrollments'"
                :model-value="enrollmentState"
                :items="enrollmentStateItems"
                :label="t('hrInsurance.filter.state')"
                :disabled="!hydrated"
                @update:model-value="writeQuery({ state: $event, offset: 0 })"
              />
              <SharedSegmentedControl
                v-else
                :model-value="planState"
                :items="planStateItems"
                :label="t('hrInsurance.filter.state')"
                :disabled="!hydrated"
                @update:model-value="writeQuery({ planState: $event, offset: 0 })"
              />
            </div>
          </template>
          <template v-if="section === 'enrollments'" #search>
            <EmployeeSearchSelect id="hr-insurance-filter-employee" :model-value="employeeId" :any-label="t('hrInsurance.anyEmployee')" :placeholder="t('hr.employeePicker.search')" :disabled="!hydrated" test-id="hr-insurance-filter-employee" @update:model-value="writeQuery({ employee: $event, offset: 0 })" />
          </template>
          <template v-if="section === 'enrollments'" #default>
            <SharedFilterPopover :count="(planId ? 1 : 0) + (expiring ? 1 : 0)" :disabled="!hydrated">
              <SharedFilterField :label="t('hrInsurance.columns.plan')" for="hr-insurance-filter-plan">
                <USelect id="hr-insurance-filter-plan" class="w-full" :model-value="planId ? String(planId) : undefined" :items="planOptions" :placeholder="t('hrInsurance.anyPlan')" :disabled="!hydrated || planChoices.isLoading.value" data-testid="hr-insurance-filter-plan" @update:model-value="writeQuery({ plan: $event ? Number($event) : null, offset: 0 })" />
              </SharedFilterField>
              <SharedFilterField :label="t('hrInsurance.filter.expiringLabel')" for="hr-insurance-filter-expiring">
                <USwitch id="hr-insurance-filter-expiring" :model-value="expiring" :label="t('hrInsurance.filter.expiring', { days: alertDays }, alertDays)" :disabled="!hydrated" data-testid="hr-insurance-filter-expiring" @update:model-value="writeQuery({ expiring: Boolean($event), offset: 0 })" />
              </SharedFilterField>
            </SharedFilterPopover>
          </template>
          <template v-if="section === 'enrollments'" #active>
            <SharedFilterChip v-if="planId" :label="planName" @remove="writeQuery({ plan: null, offset: 0 })" />
            <SharedFilterChip v-if="expiring" :label="t('hrInsurance.filter.expiring', { days: alertDays }, alertDays)" @remove="writeQuery({ expiring: false, offset: 0 })" />
          </template>
        </SharedFilterBar>
      </template>

      <SharedPageState :error="active.error.value" :keep-content="items.length > 0" @retry="active.refetch">
        <SharedEmptyState
          v-if="showEmpty"
          icon="i-lucide-heart-pulse"
          class="m-(--liwan-card-pad-dense)"
          :title="activeFilterCount > 0 ? t(section === 'plans' ? 'hrInsurance.plansEmptyFiltered' : 'hrInsurance.emptyFiltered') : t(section === 'plans' ? 'hrInsurance.plansEmptyTitle' : 'hrInsurance.emptyTitle')"
          :description="activeFilterCount > 0 ? undefined : t(section === 'plans' ? 'hrInsurance.plansEmptyHint' : 'hrInsurance.emptyHint')"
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
              :label="t(section === 'plans' ? 'hrInsurance.newPlan' : 'hrInsurance.newEnrollment')"
            />
          </template>
        </SharedEmptyState>
        <PlanTable v-else-if="section === 'plans'" :plans="plans.data.value?.items ?? []" :row-to="planTo" :alert-days="alertDays" :loading="plans.isLoading.value" :caption="t('hrInsurance.section.plans')" />
        <EnrollmentTable v-else :enrollments="enrollments.data.value?.items ?? []" :row-to="enrollmentTo" :loading="enrollments.isLoading.value" :caption="t('hrInsurance.section.enrollments')" />
      </SharedPageState>
      <template v-if="active.data.value && !showEmpty" #footer>
        <SharedListFooter
          :count-label="t(section === 'plans' ? 'hrInsurance.plansFooter' : 'hrInsurance.footer', { shown: items.length, total }, total)"
          :page="page"
          :pages="pages"
          :disabled="active.isFetching.value"
          count-test-id="hr-insurance-count"
          @update:page="setPage"
        />
      </template>
    </SharedListCard>
  </SharedListPage>
  <NuxtPage />
</template>
