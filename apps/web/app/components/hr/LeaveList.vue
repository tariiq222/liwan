<script setup lang="ts">
import { h } from 'vue'
import type { TableColumn } from '@nuxt/ui'
import RecordNumber from '@liwan/ui/app/components/shared/data/RecordNumber.vue'
import { recordNumberHeader } from '@liwan/ui/app/utils/recordNumberHeader'
import { ApiError } from '@/composables/useApi'
import {
  useHrLeaveBalances,
  useHrLeaveRequests,
  useLeaveDecision,
  useCancellationDecision,
  useWithdrawLeaveRequest,
  type HrLeave,
  type HrLeaveDecision,
  type HrLeaveScope,
} from '@/composables/useHrLeave'
import { useHrLeaveFormat } from '@/composables/useHrLeaveFormat'
import { hrLeaveKpiQueries, hrLeaveKpiTiles } from '@/utils/hrKpis'
import { hrLeaveBadge } from '@/utils/hrLeaveBadge'
import { hrLeaveDecisionFeedback } from '@/utils/hrLeaveDecisionFeedback'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'

const props = defineProps<{ personal?: boolean }>()
const route = useRoute()
const router = useRouter()
const { t, n } = useI18n()
const toast = useToast()
const { period, days } = useHrLeaveFormat()
const hydrated = useHydrated()
const { shown: kpisShown } = useKpiVisibility()
const { can, canPersonal, mayDecide } = useAccess()

const LIMIT = 25
const isListRoute = computed(() => {
  const path = route.path.replace(/\/+$/, '') || '/'
  return props.personal
    ? path === '/account/leave' || path === '/account/leave/new'
    : path === '/hr/leave' || path === '/hr/leave/allocations/new'
})
const canApprove = computed(() => !props.personal && can('hr.leave.approve'))
const canAllocate = computed(() => !props.personal && can('hr.leave.manage'))
const canGrant = computed(() => canAllocate.value && mayDecide.value)

function scopeFrom(value: unknown): HrLeaveScope {
  if (props.personal) return 'mine'
  return value === 'all' ? 'all' : 'pending'
}
const scope = computed(() => scopeFrom(route.query.scope))
const offset = computed(() => Math.max(0, Number(route.query.offset ?? 0) || 0))
const cancellationFilter = computed(() => !props.personal && route.query.cancellation_state === 'pending')
const params = computed(() => ({ scope: scope.value, limit: LIMIT, offset: offset.value, ...(cancellationFilter.value ? { cancellation_state: 'pending' as const } : {}) }))
const scopeSelection = computed(() => cancellationFilter.value ? 'cancellations' : scope.value)

const profile = useMyHrProfile(computed(() => !!props.personal && isListRoute.value))
const ready = computed(() => !props.personal || !!profile.data.value)
const canRequest = computed(() => props.personal && ready.value && canPersonal('hr.leave.request'))
const requests = useHrLeaveRequests(params, computed(() => isListRoute.value && ready.value))
const balances = useHrLeaveBalances(null, computed(() => !!props.personal && isListRoute.value && ready.value))
const decision = useLeaveDecision()
const cancellationDecision = useCancellationDecision()
const withdrawal = useWithdrawLeaveRequest()

const items = computed(() => requests.data.value?.items ?? [])
const total = computed(() => requests.data.value?.total ?? 0)
// The list's total as a tag in the heading, once the first page has arrived.
const countTags = computed(() => requests.data.value ? [{ label: t('hr.leave.countTag', { count: total.value }, total.value), kind: 'count' as const }] : [])
const page = computed(() => Math.floor(offset.value / LIMIT) + 1)
const pages = computed(() => Math.max(1, Math.ceil(total.value / LIMIT)))
const showEmpty = computed(() => !requests.isLoading.value && !requests.error.value && items.value.length === 0)
const balanceItems = computed(() => balances.data.value?.items ?? [])
// The management list's tiles: one `limit: 1` request each, asked only while the strip is shown.
const kpiQueries = hrLeaveKpiQueries()
const kpisEnabled = computed(() => !props.personal && isListRoute.value && kpisShown.value)
const pendingCount = useHrLeaveRequests(kpiQueries.pending, kpisEnabled)
const approvedCount = useHrLeaveRequests(kpiQueries.approved, kpisEnabled)
const kpiTiles = computed(() => hrLeaveKpiTiles({ pending: pendingCount.data.value?.total, approved: approvedCount.data.value?.total }, t))
const kpiLoading = computed(() => pendingCount.isLoading.value || approvedCount.isLoading.value)

const scopeItems = computed(() => props.personal ? [] : [
  { value: 'pending', label: t('hr.leave.scope.pending'), testId: 'hr-leave-scope-pending' },
  { value: 'cancellations', label: t('hr.leave.scope.cancellations'), testId: 'hr-leave-scope-cancellations' },
  { value: 'all', label: t('hr.leave.scope.all'), testId: 'hr-leave-scope-all' },
])

const columns = computed<TableColumn<HrLeave>[]>(() => [
  { accessorKey: 'id', header: () => recordNumberHeader(t), meta: { class: { th: 'w-[48px] min-w-[48px] px-2', td: 'w-[48px] min-w-[48px] px-2' } } },
  ...(scope.value === 'mine' ? [] : [{ accessorKey: 'employee', header: t('hr.leave.columns.employee'), meta: { title: true } }]),
  { accessorKey: 'leave_type', header: t('hr.leave.columns.type'), ...(scope.value === 'mine' ? { meta: { title: true } } : {}) },
  { accessorKey: 'date_from', header: t('hr.leave.columns.period') },
  { accessorKey: 'number_of_days', header: t('hr.leave.columns.days') },
  { accessorKey: 'state', header: t('hr.leave.columns.state') },
  { id: 'actions', header: () => h('span', { class: 'sr-only' }, t('app.actions')), meta: { class: { th: 'w-12', td: 'w-12 text-end' } } },
])

function writeQuery(next: { scope?: HrLeaveScope; offset?: number; cancellation?: boolean }) {
  const nextScope = next.scope ?? scope.value
  const nextOffset = next.offset ?? 0
  void router.replace({
    query: {
      ...route.query,
      scope: props.personal || nextScope === 'pending' ? undefined : nextScope,
      offset: nextOffset > 0 ? nextOffset : undefined,
      cancellation_state: (next.cancellation ?? cancellationFilter.value) ? 'pending' : undefined,
    },
    hash: route.hash,
  })
}
function setScope(value: string) {
  if (!hydrated.value) return
  writeQuery({ scope: scopeFrom(value), offset: 0, cancellation: value === 'cancellations' })
}
function setPage(next: number) {
  if (!hydrated.value || requests.isFetching.value || next < 1 || next > pages.value) return
  writeQuery({ offset: (next - 1) * LIMIT })
}

const decisionError = ref('')
// A pending row is withdrawn, a decided one is cancelled; each asks inline before acting.
const withdrawing = ref<HrLeave | null>(null)
const cancelling = ref<HrLeave | null>(null)
const refusing = ref<HrLeave | null>(null)
const cancellationReview = ref<{leave: HrLeave; kind: 'approveCancellation' | 'refuseCancellation'} | null>(null)
const writing = computed(() => decision.isPending.value || withdrawal.isPending.value || cancellationDecision.isPending.value)
async function decideCancellation(reason: string) {
  const current = cancellationReview.value
  if (!current?.leave.cancellation || !hydrated.value || writing.value || (current.kind === 'refuseCancellation' && !reason.trim())) return
  decisionError.value = ''
  try {
    await cancellationDecision.mutateAsync({ id: current.leave.id, revision: current.leave.cancellation.revision, decision: current.kind === 'approveCancellation' ? 'approve' : 'refuse', reason })
    cancellationReview.value = null
  } catch (cause) {
    decisionError.value = cause instanceof ApiError && cause.status === 409 ? t('hr.leave.cancellationConflict') : cause instanceof ApiError ? cause.message : t('errors.generic')
    if (cause instanceof ApiError && cause.status === 409) { cancellationReview.value = null; await requests.refetch() }
  }
}

async function decide(leave: HrLeave, kind: HrLeaveDecision, reason?: string) {
  if (!hydrated.value || writing.value) return
  decisionError.value = ''
  try {
    const updated = await decision.mutateAsync({ id: leave.id, decision: kind, state: leave.state, reason, mine: !!props.personal })
    cancelling.value = null
    refusing.value = null
    if (kind === 'approve' || kind === 'refuse') {
      const feedbackKey = hrLeaveDecisionFeedback(updated.state)
      if (feedbackKey) toast.add({ title: t(feedbackKey), color: 'success' })
    }
  } catch (cause) {
    decisionError.value = cause instanceof ApiError && cause.status === 409 ? t('hr.leave.cancellationConflict') : cause instanceof ApiError ? cause.message : t('errors.generic')
    if (cause instanceof ApiError && (cause.status === 409 || cause.status === 403)) { cancelling.value = null; refusing.value = null; await requests.refetch() }
  }
}

/** A request still waiting for a decision is withdrawn: the server deletes it. */
async function withdraw(leave: HrLeave) {
  if (!hydrated.value || writing.value) return
  decisionError.value = ''
  try {
    await withdrawal.mutateAsync({ id: leave.id, mine: !!props.personal })
    withdrawing.value = null
  } catch (cause) {
    decisionError.value = cause instanceof ApiError && cause.status === 409 ? t('hr.leave.cancellationConflict') : cause instanceof ApiError ? cause.message : t('errors.generic')
    if (cause instanceof ApiError && cause.status === 409) { withdrawing.value = null; await requests.refetch() }
  }
}
function rowActions(leave: HrLeave) {
  return [
    ...(!props.personal && leave.can_approve ? [{ label: t('hr.leave.approve'), icon: 'i-lucide-check' as const, onSelect: () => decide(leave, 'approve') }] : []),
    ...(!props.personal && leave.can_refuse ? [{ label: t('hr.leave.refuse'), icon: 'i-lucide-x' as const, onSelect: () => { refusing.value = leave } }] : []),
    ...(leave.can_withdraw
      ? [{ label: t('hr.leave.withdraw'), icon: 'i-lucide-undo-2' as const, destructive: true, onSelect: () => { withdrawing.value = leave } }]
      : []),
    ...(canApprove.value && leave.can_approve_cancellation ? [{ label: t('hr.leave.approveCancellation'), icon: 'i-lucide-check' as const, onSelect: () => { cancellationReview.value = { leave, kind: 'approveCancellation' } } }] : []),
    ...(canApprove.value && leave.can_refuse_cancellation ? [{ label: t('hr.leave.refuseCancellation'), icon: 'i-lucide-x' as const, onSelect: () => { cancellationReview.value = { leave, kind: 'refuseCancellation' } } }] : []),
    ...(leave.can_request_cancellation ? [{ label: t('hr.leave.requestCancellation'), icon: 'i-lucide-calendar-x' as const, onSelect: () => { cancelling.value = leave } }] : []),
    ...(leave.can_cancel
      ? [{ label: t(props.personal ? 'hr.leave.cancel' : 'hr.leave.managerCancel'), icon: 'i-lucide-ban' as const, destructive: true, onSelect: () => { cancelling.value = leave } }]
      : []),
  ]
}

function leaveTo(leave: HrLeave) {
  return { path: `${props.personal ? '/account/leave' : '/hr/leave'}/${leave.id}`, query: returnToQuery(route.fullPath) }
}

const listQuery = computed(() => {
  const { returnTo: _referrer, ...context } = route.query
  return context
})
const createTo = computed(() => canRequest.value ? { path: '/account/leave/new', query: listQuery.value, ...(route.hash ? { hash: route.hash } : {}) } : undefined)
const allocateTo = computed(() => ({ path: '/hr/leave/allocations/new', query: listQuery.value, ...(route.hash ? { hash: route.hash } : {}) }))
const allocationsTo = { path: '/hr/leave/allocations' }
</script>

<template>
  <SharedListPage
    v-if="isListRoute"
    :title="t(props.personal ? 'hr.self.leave' : 'nav.leave')"
    :back-to="props.personal ? '/account' : undefined"
    :back-label="props.personal ? t('nav.account') : undefined"
    :tags="countTags"
    :create-to="createTo"
    :create-label="t('hr.leave.new')"
    create-test-id="hr-leave-new"
    :kpi-toggle="props.personal && ready"
  >
    <template v-if="!props.personal" #kpis>
      <SharedKpiStrip :tiles="kpiTiles" :loading="kpiLoading" :label="t('hr.leave.kpi.label')" data-testid="hr-leave-kpi-strip" />
    </template>
    <template v-if="canAllocate" #actions>
      <UButton color="neutral" variant="ghost" icon="i-lucide-wallet" :to="allocationsTo" :disabled="!hydrated" :label="t('hr.leave.allocation.listTitle')" data-testid="hr-leave-allocations" />
      <UButton v-if="canGrant" color="neutral" variant="outline" icon="i-lucide-calendar-plus" :to="allocateTo" :disabled="!hydrated" :label="t('hr.leave.allocate')" data-testid="hr-leave-allocate" />
    </template>

    <div class="liwan-page-stack">
      <SharedPageState v-if="props.personal" :loading="profile.isLoading.value" :error="profile.error.value" @retry="profile.refetch">
        <SharedEmptyState icon="i-lucide-user-x" v-if="profile.data.value === null" bordered :title="t('hr.self.noEmployee')" :description="t('hr.self.noEmployeeHint')" />
      </SharedPageState>
      <section v-if="props.personal && ready" :aria-label="t('hr.leave.balancesTitle')" data-testid="hr-leave-balances">
        <!-- Hiding the figures hides the tiles only: a failed balance load still shows its error and retry. -->
        <SharedPageState :loading="hydrated && kpisShown && balances.isLoading.value" :error="balances.error.value" @retry="balances.refetch">
          <template v-if="hydrated && kpisShown">
            <div v-if="balanceItems.length" class="liwan-card-grid">
              <SharedMetricTile
                v-for="balance in balanceItems"
                :key="balance.leave_type.id"
                density="compact"
                icon="i-lucide-calendar-days"
                :label="balance.leave_type.name"
                :value="n(balance.remaining)"
                :unit="t('hr.leave.remainingUnit')"
                :hint="t('hr.leave.balanceHint', { allocated: n(balance.allocated), taken: n(balance.taken), pending: n(balance.pending) })"
                :tone="balance.remaining > 0 ? 'neutral' : 'warning'"
                :progress="balance.allocated > 0 ? Math.round((balance.remaining / balance.allocated) * 100) : undefined"
              />
            </div>
            <SharedEmptyState icon="i-lucide-calendar-days" v-else bordered :title="t('hr.leave.noBalances')" :description="t('hr.leave.noBalancesHint')" />
          </template>
        </SharedPageState>
      </section>

      <UAlert v-if="decisionError" role="alert" color="error" variant="subtle" :title="decisionError" data-testid="hr-leave-decision-error" />

      <HrLeaveDecisionConfirm v-if="refusing" kind="refuse" :leave="refusing" :pending="writing" @confirm="decide(refusing, 'refuse', $event)" @cancel="refusing = null" />
      <HrLeaveDecisionConfirm v-if="withdrawing" kind="withdraw" :leave="withdrawing" :pending="writing" @confirm="withdraw(withdrawing)" @cancel="withdrawing = null" />
      <HrLeaveDecisionConfirm v-if="cancellationReview" :kind="cancellationReview.kind" :leave="cancellationReview.leave" :pending="writing" @confirm="decideCancellation" @cancel="cancellationReview = null" />
      <HrLeaveDecisionConfirm v-if="cancelling" :kind="cancelling.can_request_cancellation ? 'requestCancellation' : props.personal ? 'cancel' : 'managerCancel'" :leave="cancelling" :pending="writing" @confirm="decide(cancelling, 'cancel', $event)" @cancel="cancelling = null" />

      <SharedListCard v-if="ready">
        <template v-if="scopeItems.length > 1" #filters>
          <SharedSegmentedControl
            :model-value="scopeSelection"
            :items="scopeItems"
            :label="t('hr.leave.scope.label')"
            :disabled="!hydrated"
            @update:model-value="setScope"
          />
        </template>
        <SharedPageState :error="requests.error.value" :keep-content="items.length > 0" @retry="requests.refetch">
          <SharedEmptyState icon="i-lucide-calendar-off" v-if="showEmpty" class="m-(--liwan-card-pad-dense)" :title="t(`hr.leave.empty.${scopeSelection}`)" />
          <SharedDataTable
            v-else
            bare
            :rows="items"
            :columns="columns"
            row-key="id"
            :row-to="leaveTo"
            :loading="requests.isLoading.value"
            :caption="t('hr.leave.requestsTitle')"
          >
            <template #id-cell="{ row }"><RecordNumber :value="row.original.id" :data-testid="`hr-leave-row-${row.original.id}`" /></template>
            <template #employee-cell="{ row }"><span class="block min-w-0 truncate font-semibold text-highlighted" :title="row.original.employee.name">{{ row.original.employee.name }}</span></template>
            <template #leave_type-cell="{ row }"><NuxtLink :to="leaveTo(row.original)" class="block min-w-0 truncate font-semibold text-highlighted hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" :title="row.original.leave_type.name" @click="!hydrated && $event.preventDefault()">{{ row.original.leave_type.name }}</NuxtLink></template>
            <template #date_from-cell="{ row }"><bdi>{{ period(row.original) }}</bdi></template>
            <template #number_of_days-cell="{ row }"><span class="tabular-nums">{{ days(row.original.number_of_days) }}</span></template>
            <template #state-cell="{ row }">
              <div class="flex flex-wrap items-center gap-1.5">
                <SharedStatusBadge size="sm" :tone="hrLeaveBadge(row.original.state).tone" :label="t(hrLeaveBadge(row.original.state).labelKey)" data-testid="hr-leave-state" />
                <SharedStatusBadge v-if="row.original.cancellation" size="sm" :tone="row.original.cancellation.state === 'refused' ? 'destructive' : row.original.cancellation.state === 'pending' ? 'warning' : 'success'" :label="t(`hr.leave.cancellationStates.${row.original.cancellation.state}`)" data-testid="hr-leave-cancellation-state" />
              </div>
              <p v-if="row.original.cancellation?.reason" class="mt-1 text-xs text-muted">{{ row.original.cancellation.reason }}</p>
              <p v-if="row.original.cancellation?.review_reason" class="text-xs text-muted">{{ row.original.cancellation.review_reason }}</p>
            </template>
            <template #actions-cell="{ row }">
              <SharedRowActions
                :actions="rowActions(row.original)"
                :label="t('hr.leave.actionsFor', { type: row.original.leave_type.name })"
                :disabled="writing"
              />
            </template>
            <template #mobile-row="{ row }">
              <div class="flex items-center justify-between gap-2">
                <bdi class="text-xs text-muted">#{{ row.id }}</bdi>
                <div class="flex flex-wrap items-center justify-end gap-1.5">
                  <SharedStatusBadge size="sm" :tone="hrLeaveBadge(row.state).tone" :label="t(hrLeaveBadge(row.state).labelKey)" />
                  <SharedStatusBadge v-if="row.cancellation" size="sm" :tone="row.cancellation.state === 'refused' ? 'destructive' : row.cancellation.state === 'pending' ? 'warning' : 'success'" :label="t(`hr.leave.cancellationStates.${row.cancellation.state}`)" />
                </div>
              </div>
              <p v-if="row.cancellation?.reason" class="mt-1 text-xs text-muted">{{ row.cancellation.reason }}</p>
              <p v-if="row.cancellation?.review_reason" class="text-xs text-muted">{{ row.cancellation.review_reason }}</p>
              <p v-if="scope !== 'mine'" class="mt-1 font-semibold text-highlighted">{{ row.employee.name }}</p>
              <p class="mt-1 text-sm"><NuxtLink :to="leaveTo(row)" class="font-semibold text-highlighted hover:underline" @click="!hydrated && $event.preventDefault()">{{ row.leave_type.name }}</NuxtLink> · <span class="tabular-nums">{{ days(row.number_of_days) }}</span></p>
              <bdi class="block text-xs text-muted">{{ period(row) }}</bdi>
              <div class="mt-2 flex justify-end">
                <SharedRowActions :actions="rowActions(row)" :label="t('hr.leave.actionsFor', { type: row.leave_type.name })" :disabled="writing" />
              </div>
            </template>
          </SharedDataTable>
        </SharedPageState>
        <template v-if="requests.data.value && !showEmpty" #footer>
          <SharedListFooter
            :count-label="t('hr.leave.footer', { shown: items.length, total }, total)"
            :page="page"
            :pages="pages"
            :disabled="requests.isFetching.value"
            count-test-id="hr-leave-count"
            @update:page="setPage"
          />
        </template>
      </SharedListCard>
    </div>
  </SharedListPage>
</template>
