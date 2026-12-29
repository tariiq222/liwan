<script setup lang="ts">
import { owningListBack, recordChildTo } from '@/utils/recordListOrigin'
import { EMPLOYEE_LIST_PATHS } from '@/modules/hr/navigation'
import EosSettlementSection from '@/components/hr/payroll/EosSettlementSection.vue'
import { useHrEmployeeDeparture } from '@/composables/useHrDepartures'
import { payrollErrorMessage } from '@/utils/payrollErrors'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import type { HrEosCase, HrSettlementWrite } from '@liwan/contracts'
import EmployeeCard from '@/components/hr/EmployeeCard.vue'
import EmployeeProperties from '@/components/hr/EmployeeProperties.vue'
import CompensationSection from '@/components/hr/payroll/CompensationSection.vue'
import { hrAccessBadge } from '@/utils/hrAccessBadge'
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import { useHrCompensation } from '@/composables/useHrPayrollCompensation'
import { useArchiveHrEmployee, useHrEmployee, useUnarchiveHrEmployee } from '@/composables/useHrEmployees'
import { useEmployeeAccountBridge } from '@/composables/useEmployeeAccounts'
const route = useRoute()
const sourcePaths = useRecordListPaths(EMPLOYEE_LIST_PATHS); const { t } = useI18n(); const { can, mayDecide } = useAccess(); const { me } = useMe(); const hydrated = useHydrated()
const employeeAccounts = useEmployeeAccountBridge()
const id = computed(() => Number(route.params.employeeId))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const isDetail = computed(() => route.path === `/hr/employees/${route.params.employeeId}`)
const query = useHrEmployee(computed(() => isDetail.value && validId.value ? id.value : null))
// Invalid ids have no record to load and use the same not-found state as an unknown positive id.
const pageError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
// Compensation is payroll data: it is neither fetched nor shown without `hr.payroll.read` (which carries the `hr.payroll` sub-feature gate).
const canReadCompensation = computed(() => can('hr.payroll.read'))
// The account status is shown (never changed: access is managed in settings) only to a reader who may see it.
const canSeeAccess = computed(() => can('hr.employees.access_status.read'))
const compensation = useHrCompensation(computed(() => isDetail.value && validId.value ? id.value : 0))
const canReadDeparture = computed(() => can('hr.employees.manage') || can('hr.offboarding.read') || can('hr.payroll.read'))
const departureQuery = useHrEmployeeDeparture(computed(() => isDetail.value && validId.value && canReadDeparture.value ? id.value : null))
const departure = computed(() => departureQuery.data.value)
// The end-of-service settlement is payroll data: it is neither fetched nor shown without `hr.payroll.read` (which
// carries the `hr.payroll` sub-feature gate). Until a settlement is saved the section shows the server's estimate for the
// departure date; the case the user picks (or the departure reason maps to) drives it.
const canReadPayroll = computed(() => can('hr.payroll.read'))
const settlementQuery = useHrSettlement(computed(() => isDetail.value && validId.value && !!departure.value?.departure_date ? id.value : 0))
const settlement = computed(() => settlementQuery.data.value ?? null)
const chosenCase = ref<HrEosCase | null>(null)
const estimateParams = computed(() => departure.value?.departure_date && settlementQuery.data.value === null
  ? { date: departure.value.departure_date, case: chosenCase.value ?? undefined }
  : null)
const estimate = useHrEosEstimate(computed(() => isDetail.value && validId.value && !!departure.value?.departure_date ? id.value : 0), estimateParams)
const eosCase = computed<HrEosCase | null>({
  get: () => chosenCase.value ?? settlement.value?.case ?? estimate.data.value?.case ?? null,
  set: (value) => { chosenCase.value = value },
})
const saveSettlement = useSaveHrSettlement(computed(() => id.value))
const confirmSettlement = useConfirmHrSettlement(computed(() => id.value))
// A 409 means the settlement changed after it was opened: the section keeps what was typed until the user reloads.
const { failure: eosFailure, conflict: eosConflict, reloading: eosReloading, reloadFailure: eosReloadFailure, reload: reloadEos } = usePayrollConflict(
  () => settlementQuery.refetch({ throwOnError: true }),
  () => { chosenCase.value = null },
)
// Confirming one's own settlement is refused with `transition_forbidden`: say that, not the payroll-run wording.
const eosConfirmRefused = ref(false)
const eosError = computed(() => {
  if (eosConflict.value) return t('hrPayroll.eos.conflict')
  const failure = eosFailure.value ?? settlementQuery.error.value ?? estimate.error.value
  if (!failure) return ''
  if (eosConfirmRefused.value && failure instanceof ApiError && failure.code === 'transition_forbidden') {
    // Only the own-record refusal names the employee; any other one means the settlement is already confirmed.
    return t(failure.details?.employee_id !== undefined ? 'hrPayroll.eos.ownRecordForbidden' : 'hrPayroll.eos.alreadyConfirmed')
  }
  return payrollErrorMessage(failure, t, new Map())
})
async function saveEos(body: HrSettlementWrite) {
  eosFailure.value = null
  eosConfirmRefused.value = false
  try { await saveSettlement.mutateAsync(body) } catch (error) { eosFailure.value = error }
}
async function confirmEos(revision: number) {
  eosFailure.value = null
  eosConfirmRefused.value = true
  try { await confirmSettlement.mutateAsync(revision) } catch (error) {
    eosFailure.value = error
    if (error instanceof ApiError && error.code === 'transition_forbidden' && error.details?.employee_id === undefined) void settlementQuery.refetch()
  }
}
const confirmArchive = ref(false)
// Vendor support archives without disabling the sign-in account, so its confirmation says the account stays open.
const archiveConfirmKey = computed(() => mayDecide.value ? 'hr.employee.archiveConfirm' : 'hr.employee.archiveConfirmSupport')
const { mutateAsync: archive, isPending: archiving, error: archiveError, reset: resetArchive } = useArchiveHrEmployee()
// The server names the first exit blocker (departure, custody, settlement); show it inline, never in a dialog.
const EXIT_BLOCKERS = new Set(['departure_missing', 'departure_future', 'custody_open', 'settlement_missing'])
const exitBlockerDate = computed(() => archiveError.value instanceof ApiError && typeof archiveError.value.details?.departure_date === 'string' ? archiveError.value.details.departure_date : '')
const exitBlocker = computed(() => archiveError.value instanceof ApiError && EXIT_BLOCKERS.has(archiveError.value.code) ? archiveError.value.code : null)
const { mutateAsync: unarchive, isPending: unarchiving } = useUnarchiveHrEmployee()
const archivePending = computed(() => archiving.value || unarchiving.value)
async function toggleArchive() {
  if (!query.data.value || !hydrated.value) return
  try {
    if (query.data.value.active) await archive(query.data.value.id)
    else await unarchive(query.data.value.id)
    confirmArchive.value = false
  } catch (error) {
    if (!exitBlocker.value) throw error
    confirmArchive.value = false
  }
}
const headerTags = computed(() => query.data.value
  ? [{ label: t(query.data.value.active ? 'hr.directory.status.active' : 'hr.directory.status.archived'), tone: query.data.value.active ? 'success' : 'neutral' } satisfies PageHeaderTag]
  : [])
// Edit is the page's one primary action; the account link and archive sit in the overflow menu, the destructive one last.
const menuActions = computed<RowAction[]>(() => {
  const employee = query.data.value
  if (!employee) return []
  return [
    ...(can('hr.employees.manage') && me.value?.capabilities?.includes('documents.items.read') ? [{ label: t('documents.title'), icon: 'i-lucide-files', to: `/hr/documents/employee-${employee.id}` } satisfies RowAction] : []),
    ...(employee.user_id && can('access.users.read') ? [{ label: t('hr.employee.manageAccount'), icon: 'i-lucide-user-cog', to: `/settings/team/users/${employee.user_id}` } satisfies RowAction] : []),
    ...(can('hr.employees.archive') ? [{
      label: employee.active ? t('hr.employee.archive') : t('hr.employee.unarchive'),
      icon: employee.active ? 'i-lucide-archive' : 'i-lucide-archive-restore',
      destructive: employee.active,
      onSelect: () => { resetArchive(); confirmArchive.value = !confirmArchive.value },
    } satisfies RowAction] : []),
  ]
})
</script>
<template>
  <SharedRecordPage :keep-content="!!query.data.value"
    v-if="isDetail"
    :title="query.data.value?.name || t('hr.employee.title')"
    :tags="headerTags"
    :back-to="backTo"
    :loading="query.isLoading.value"
    :error="pageError"
    @retry="query.refetch"
  >
    <template v-if="query.data.value" #actions>
      <UButton v-if="can('hr.employees.manage')" color="primary" icon="i-lucide-pencil" :disabled="!hydrated" :to="recordChildTo(`/hr/employees/${id}/edit`, route.query, sourcePaths, route.hash)" :label="t('app.edit')" @click="!hydrated && $event.preventDefault()" />
      <UButton v-if="!query.data.value.user_id && employeeAccounts.available.value" color="neutral" variant="outline" icon="i-lucide-key-round" :disabled="!hydrated" :to="recordChildTo(`/hr/employees/${id}/access`, route.query, sourcePaths, route.hash)" :label="t('hr.employee.grantAccess')" data-testid="hr-employee-grant-access" @click="!hydrated && $event.preventDefault()" />
      <SharedRowActions :actions="menuActions" :label="t('hr.directory.rowActions', { name: query.data.value.name })" :disabled="archivePending" />
    </template>
    <UAlert
      v-if="query.data.value && exitBlocker"
      role="alert"
      color="warning"
      variant="subtle"
      :title="t('hr.employee.exitBlocked.title')"
      :description="t(`hr.employee.exitBlocked.${exitBlocker}`, { date: exitBlockerDate })"
      data-testid="hr-employee-exit-blocker"
    />
    <SharedInlineConfirm
      v-if="query.data.value && confirmArchive"
      :color="query.data.value.active ? 'error' : 'primary'"
      :title="t(query.data.value.active ? archiveConfirmKey : 'hr.employee.unarchiveConfirm', { name: query.data.value.name })"
      :confirm-label="query.data.value.active ? t('hr.employee.archive') : t('hr.employee.unarchive')"
      :pending="archivePending"
      @confirm="toggleArchive"
      @cancel="confirmArchive = false"
    />
    <EmployeeCard v-if="query.data.value" :employee="query.data.value" />
    <SharedPageState v-if="query.data.value && canReadDeparture" :loading="departureQuery.isLoading.value" :error="departureQuery.error.value" :keep-content="!!departure" @retry="departureQuery.refetch">
      <SharedRecordSection v-if="departure" :title="t('hr.departure.title')">
        <template #actions>
          <UButton v-if="can('hr.employees.manage')" color="neutral" variant="outline" icon="i-lucide-user-minus" :to="recordChildTo(`/hr/employees/${id}/departure`, route.query, sourcePaths, route.hash)" :disabled="!hydrated" :label="t(departure.departure_date ? 'app.edit' : 'hr.departure.record')" />
        </template>
        <SharedPropertiesPanel v-if="departure.departure_date">
          <SharedPropertyRow :label="t('hr.departure.form.departureDate')"><bdi dir="ltr">{{ formatDate(departure.departure_date) }}</bdi></SharedPropertyRow>
          <SharedPropertyRow :label="t('hr.departure.form.departureReason')" :value="departure.reason?.name || t('hr.departure.noReason')" />
          <SharedPropertyRow v-if="departure.description !== null" :label="t('hr.departure.form.description')" :value="departure.description || '—'" />
        </SharedPropertiesPanel>
        <p v-else class="text-sm text-muted">{{ t('hr.departure.empty') }}</p>
      </SharedRecordSection>
    </SharedPageState>
    <EosSettlementSection
      v-if="query.data.value && departure?.departure_date && canReadPayroll && settlementQuery.data.value !== undefined"
      v-model:case="eosCase"
      :settlement="settlement"
      :estimate="estimate.data.value ?? null"
      :estimate-loading="estimate.isLoading.value"
      :can-manage="can('hr.payroll.manage')"
      :saving="saveSettlement.isPending.value"
      :confirming="confirmSettlement.isPending.value"
      :error="eosError"
      :conflict="eosConflict"
      :reloading="eosReloading"
      :reload-failed="!!eosReloadFailure"
      @save="saveEos"
      @confirm="confirmEos"
      @reload="reloadEos"
    />
    <template v-if="query.data.value" #aside>
      <EmployeeProperties :employee="query.data.value" />
      <SharedRecordSection v-if="canSeeAccess" variant="tinted" :title="t('hr.card.account')">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <p class="text-sm text-muted">{{ t('hr.employee.accessManagedInSettings') }}</p>
          <SharedStatusBadge data-testid="hr-access-badge" :tone="hrAccessBadge(query.data.value.access).tone" :label="t(hrAccessBadge(query.data.value.access).labelKey)" />
        </div>
      </SharedRecordSection>
      <SharedPageState v-if="canReadCompensation" :loading="compensation.isLoading.value" :error="compensation.error.value" :keep-content="compensation.data.value !== undefined" @retry="compensation.refetch">
        <CompensationSection :compensation="compensation.data.value ?? null" :can-manage="can('hr.payroll.manage')" :edit-to="recordChildTo(`/hr/employees/${id}/compensation`, route.query, sourcePaths, route.hash)" />
      </SharedPageState>
    </template>
  </SharedRecordPage>
  <NuxtPage v-else />
</template>
