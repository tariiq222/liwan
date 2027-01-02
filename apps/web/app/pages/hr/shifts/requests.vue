<script setup lang="ts">
import { HR_SHIFTS_PAGE_SIZE } from '@/composables/useHrShifts'
import { useHrShiftRequests, type HrShiftRequest } from '@/composables/useHrShiftRequests'
import ShiftRequestTable from '@/components/hr/shifts/ShiftRequestTable.vue'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const hydrated = useHydrated()

// The request record is a child of this route: `/hr/shifts/requests/<id>` opens one page, not two.
const isListRoute = computed(() => (route.path.replace(/\/+$/, '') || '/') === '/hr/shifts/requests')
const STATES: HrShiftRequest['state'][] = ['pending', 'applied', 'rejected', 'withdrawn']
const stateFilter = computed(() => {
  const asked = Array.isArray(route.query.state) ? route.query.state[0] : route.query.state
  return STATES.find(state => state === asked)
})
const offset = computed(() => Math.max(0, Number(route.query.offset ?? 0) || 0))
const query = useHrShiftRequests(computed(() => ({ state: stateFilter.value, limit: HR_SHIFTS_PAGE_SIZE, offset: offset.value })))

const requests = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const page = computed(() => Math.floor(offset.value / HR_SHIFTS_PAGE_SIZE) + 1)
const pages = computed(() => Math.max(1, Math.ceil(total.value / HR_SHIFTS_PAGE_SIZE)))

const stateItems = computed(() => [
  { value: 'all', label: t('hrShifts.filters.allStates'), testId: 'hr-shifts-requests-all' },
  ...STATES.map(state => ({ value: state, label: t(`hrShifts.requests.state.${state}`), testId: `hr-shifts-requests-${state}` })),
])

function setState(value: string) {
  if (!hydrated.value) return
  void router.replace({
    query: { ...route.query, state: value === 'all' ? undefined : value, offset: undefined },
    hash: route.hash,
  })
}

function setPage(next: number) {
  if (!hydrated.value || query.isFetching.value || next < 1 || next > pages.value) return
  void router.replace({
    query: { ...route.query, offset: next > 1 ? (next - 1) * HR_SHIFTS_PAGE_SIZE : undefined },
    hash: route.hash,
  })
}
</script>

<template>
  <SharedListPage
    v-if="isListRoute"
    :title="t('hrShifts.requests.title')"
    :back-to="{ path: '/hr/shifts' }"
    :back-label="t('hrShifts.title')"
  >
    <SharedListCard>
      <template #filters>
        <SharedSegmentedControl
          :model-value="stateFilter ?? 'all'"
          :items="stateItems"
          :label="t('hrShifts.filters.state')"
          :disabled="!hydrated"
          @update:model-value="setState"
        />
      </template>
      <SharedPageState :error="query.error.value" :keep-content="requests.length > 0" @retry="query.refetch">
        <ShiftRequestTable
          :requests="requests"
          :caption="t('hrShifts.requests.title')"
          :loading="query.isLoading.value"
          @retry="query.refetch"
        />
      </SharedPageState>
      <template v-if="query.data.value && requests.length" #footer>
        <SharedListFooter
          :count-label="t('hrShifts.footer', { shown: requests.length, total }, total)"
          :page="page"
          :pages="pages"
          :disabled="query.isFetching.value"
          count-test-id="hr-shifts-requests-count"
          @update:page="setPage"
        />
      </template>
    </SharedListCard>
  </SharedListPage>
  <NuxtPage />
</template>
