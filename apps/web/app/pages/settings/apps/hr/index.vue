<script setup lang="ts">
import { useVisitedSettingsParts } from '@/composables/settings/useVisitedSettingsParts'
import WorkWeekForm from '@/components/hr/WorkWeekForm.vue'
import { useHrWorkSchedule } from '@/composables/useHrWorkSchedule'
import LeaveApprovalCard from '@/components/hr/LeaveApprovalCard.vue'
import LeaveSettingsForm from '@/components/hr/LeaveSettingsForm.vue'
import ShiftSettingsForm from '@/components/hr/shifts/ShiftSettingsForm.vue'
import InsuranceProvidersCard from '@/components/hr/insurance/InsuranceProvidersCard.vue'
import InsuranceSettingsForm from '@/components/hr/insurance/InsuranceSettingsForm.vue'
import ExpenseCategoriesCard from '@/components/hr/expenses/ExpenseCategoriesCard.vue'
import ExpenseFinanceSettingsForm from '@/components/hr/expenses/ExpenseFinanceSettingsForm.vue'
import ExpenseSettingsForm from '@/components/hr/expenses/ExpenseSettingsForm.vue'
import WarningSettingsForm from '@/components/hr/warnings/WarningSettingsForm.vue'
import WarningTypesCard from '@/components/hr/warnings/WarningTypesCard.vue'
import EosCaseMapTable from '@/components/hr/payroll/EosCaseMapTable.vue'
import BranchStrictCard from '@/components/access/branches/BranchStrictCard.vue'
import PayrollCostCenterTable from '@/components/hr/payroll/PayrollCostCenterTable.vue'
import PayrollFinanceSettingsForm from '@/components/hr/payroll/PayrollFinanceSettingsForm.vue'
import BankProfileForm from '@/components/hr/payroll/BankProfileForm.vue'
import GosiRateTable from '@/components/hr/payroll/GosiRateTable.vue'
import PayrollGeneralSettingsForm from '@/components/hr/payroll/PayrollGeneralSettingsForm.vue'
import { ApiError } from '@/composables/useApi'
import { useOperationProcesses } from '@/composables/operations/useOperations'
import { isTruncated } from '@/utils/payrollFinanceSettings'
import type { HrEosCase } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import { isPayrollConflict } from '@/utils/payrollErrors'
import { hrSettingsTextKeys } from '@/modules/hr/settingsTabs'

// The HR domain settings under Settings > Applications (Domain #8: الموارد البشرية): three calm tabs —
// leave & shifts, payroll & benefits (payroll, medical insurance, expenses), and HR settings (warnings, branch
// access, payroll audit). Forms mount on first visit, then stay mounted via `v-show` so unsaved drafts survive tab switches
// and save through the single `SharedSettingsSaveBar`. The finance and leave-approval bridges hide silently on
// 403/404 with no guess about installed addons.
const { t } = useI18n()
const route = useRoute()
const hydrated = useHydrated()
const { can } = useAccess()
const { title: domainTitle, description: domainDescription, icon: domainIcon, tint: domainTint } = useSettingsDomain('hr')
const { parts, shows, activeTab, tabItems, inTab } = useSettingsPage('hr')
const readPart = useVisitedSettingsParts(parts, inTab)
const { me } = useMe()
// A tenant missing any module named in the full HR description reads a neutral description; the time tab still narrows for leave-only or shifts-only.
const textKeys = computed(() => hrSettingsTextKeys(me.value))
const tabs = computed(() => {
  const timeTab = textKeys.value?.timeTab
  return timeTab ? tabItems.value.map(tab => tab.key === 'settings-tab-leave' ? { ...tab, label: t(timeTab) } : tab) : tabItems.value
})
const payrollJumpItems = computed(() => {
  const query = { ...route.query, tab: 'payroll' }
  return [
    shows('payroll') && { id: 'payroll', label: t('hrPayroll.settings.title'), summary: t('hrPayroll.settings.generalHint'), icon: 'i-lucide-settings-2', to: { query, hash: '#payroll' }, testId: 'hr-settings-jump-payroll' },
    shows('insurance') && { id: 'insurance', label: t('hrInsurance.settings.title'), summary: t('hrInsurance.settings.hint'), icon: 'i-lucide-heart-pulse', to: { query, hash: '#insurance' }, testId: 'hr-settings-jump-insurance' },
    shows('expenses') && { id: 'expenses', label: t('hrExpenses.settings.title'), summary: t('hrExpenses.settings.hint'), icon: 'i-lucide-receipt', to: { query, hash: '#expenses' }, testId: 'hr-settings-jump-expenses' },
  ].filter((item): item is { id: string; label: string; summary: string; icon: string; to: { query: typeof query; hash: string }; testId: string } => Boolean(item))
})
const workSchedule = useHrWorkSchedule(() => readPart('work-week'))
async function reloadWorkSchedule() {
  const result = await workSchedule.refetch({ throwOnError: true })
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
const leaveSettings = useHrLeaveSettings(() => readPart('leave'))
async function reloadLeaveSettings() {
  const response = await leaveSettings.refetch({ throwOnError: true })
  if (!response.data) throw new Error(t('errors.generic'))
  return response.data
}
const canConfigLeave = computed(() => can('hr.leave.config'))
// The approval-stages card exists only when the HR-operations bridge answers: a 404 or 403 hides it, like the finance part below.
const leaveApproval = useHrLeaveApprovalProcess(() => readPart('leave') && canConfigLeave.value)
const leaveApprovalError = computed(() => {
  const failure = leaveApproval.error.value
  return failure instanceof ApiError && (failure.status === 403 || failure.status === 404) ? null : failure
})
const shiftSettings = useHrShiftSettings(() => readPart('shifts'))
async function reloadShiftSettings() {
  const result = await shiftSettings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error('Shift settings are unavailable')
  return result.data
}
const canManageShifts = computed(() => can('hr.shifts.manage'))
const warningSettings = useHrWarningSettings(() => readPart('warnings'))
const warningTypes = useHrWarningTypes('all', () => readPart('warnings'))
async function reloadWarningSettings() {
  const result = await warningSettings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
async function reloadWarningTypes() {
  const result = await warningTypes.refetch()
  if (result.isError) throw result.error
}
const canManageWarnings = computed(() => can('hr.warnings.manage'))
const canConfigExpenses = computed(() => can('hr.expenses.config'))
const expenseSettings = useHrExpenseSettings(() => readPart('expenses'))
const expenseCategories = useHrExpenseCategories('all', () => readPart('expenses'))
async function reloadExpenseSettings() {
  const result = await expenseSettings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
async function reloadExpenseCategories() {
  const result = await expenseCategories.refetch()
  if (result.isError) throw result.error
}
// The approval process of a claim is picked among the published operations processes of its kind; without the right to read processes the current one is shown as it is.
const canReadProcesses = computed(() => can('operations.requests.read'))
const operationProcesses = useOperationProcesses({ published: 1, limit: 100 }, () => readPart('expenses') && canReadProcesses.value)
const expenseProcesses = computed(() => canReadProcesses.value
  ? (operationProcesses.data.value?.items ?? []).filter(process => process.execution_kind === 'hr_expense_claim').map(({ id, name }) => ({ id, name }))
  : null)
const expenseFinance = useHrExpenseFinanceSettings(() => readPart('expenses'))
const expenseFinanceSettings = computed(() => expenseFinance.data.value)
async function reloadExpenseFinance() {
  const response = await expenseFinance.refetch({ throwOnError: true })
  if (!response.data) throw new Error(t('errors.generic'))
  return response.data
}
// A refusal (403) or a missing bridge (404) hides the accounting part; any other failure is shown with a retry.
const expenseFinanceError = computed(() => {
  const failure = expenseFinance.error.value
  return failure instanceof ApiError && (failure.status === 403 || failure.status === 404) ? null : failure
})
const insuranceSettings = useHrInsuranceSettings(() => readPart('insurance'))
const insuranceProviders = useHrInsuranceProviders('all', () => readPart('insurance'))
async function reloadInsuranceSettings() {
  const result = await insuranceSettings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
async function reloadInsuranceProviders() {
  const result = await insuranceProviders.refetch()
  if (result.isError) throw result.error
}
const canManageInsurance = computed(() => can('hr.insurance.manage'))
const canConfig = computed(() => can('hr.payroll.config'))
const settings = useHrPayrollSettings(() => readPart('payroll'))
const structures = useHrPayrollStructures(() => readPart('payroll'))
const rates = useHrGosiRates(() => readPart('payroll'))
const bankProfiles = useHrBankProfiles(() => readPart('payroll') && can('hr.payroll.read'))
// The explicit reload after a 409: the form gets the latest rows or the refetch's failure, never stale cached data.
async function refetched<T>(query: { refetch: () => Promise<{ isError: boolean; error: unknown; data: T | undefined }> }): Promise<T> {
  const result = await query.refetch()
  if (result.isError) throw result.error
  if (result.data === undefined) throw new Error(t('errors.generic'))
  return result.data
}
const reloadPayrollSettings = () => refetched(settings)
const reloadRates = async () => (await refetched(rates)).items
const reloadBankProfiles = async () => (await refetched(bankProfiles)).items
// The leave pickers need the leave catalog; without leave access they are empty and the rest of the page still works.
const leaveTypes = useHrLeaveTypes({ enabled: () => readPart('payroll') && can('hr.leave.read') })
const leaveTypeRefs = computed(() => (leaveTypes.data.value?.items ?? []).map(type => ({ id: type.id, name: type.name })))
const finance = useHrPayrollFinanceSettings(() => readPart('payroll'))
const financeSettings = computed(() => finance.data.value)
async function reloadFinanceSettings() {
  const response = await finance.refetch({ throwOnError: true })
  if (!response.data) throw new Error(t('errors.generic'))
  return response.data
}
// A refusal (403) or a missing bridge (404) hides the finance part; any other failure is shown with a retry.
const financeError = computed(() => {
  const failure = finance.error.value
  return failure instanceof ApiError && (failure.status === 403 || failure.status === 404) ? null : failure
})
// Each accounting mapping follows its own server route: payroll takes either finance grant, expenses `hr.expenses.config`.
const canMapPayroll = computed(() => can('hr.payroll.finance.manage') || can('finance.setup.manage'))
const canAnalytic = computed(() => can('finance.analytic.manage'))
// The expense categories pick their accounts from the same finance lookups, once the expense accounting part answers.
const lookups = useHrPayrollFinanceLookups({
  mapping: () => (readPart('payroll') && !!financeSettings.value && canMapPayroll.value) || (readPart('expenses') && !!expenseFinanceSettings.value),
  analytic: () => (readPart('payroll') && !!financeSettings.value && (canMapPayroll.value || canAnalytic.value)) || (readPart('expenses') && !!expenseFinanceSettings.value),
})
const truncated = computed(() => [lookups.accounts, lookups.journals, lookups.analyticAccounts].some(lookup => isTruncated(lookup.data.value)))
const centers = useHrPayrollCostCenters(() => readPart('payroll') && !!financeSettings.value)
const setCenter = useSetHrPayrollCostCenter()
const savingCenters = ref<number[]>([])
const centerFailure = ref<unknown>(null)
async function changeCenter(payload: { departmentId: number; analyticAccountId: number | null }) {
  centerFailure.value = null
  savingCenters.value = [...savingCenters.value, payload.departmentId]
  try { await setCenter.mutateAsync(payload) } catch (failure) { centerFailure.value = failure } finally {
    savingCenters.value = savingCenters.value.filter(id => id !== payload.departmentId)
  }
}
const centerFailureMessage = computed(() => centerFailure.value ? saveErrorMessage(centerFailure.value, t('errors.generic'), t('errors.saveUncertain')) : '')
// The end-of-service case of each departure reason: a choice saves at once with the row's revision and only its row
// waits. A stale choice (409) stays shown as a draft and locks the table until the mappings are reloaded.
const eosCases = useHrEosCases(() => readPart('payroll'))
const saveEosCase = useSaveHrEosCase()
const savingReasons = ref<number[]>([])
const eosDrafts = ref<Partial<Record<number, HrEosCase>>>({})
const { failure: eosFailure, conflict: eosConflict, reloading: eosReloading, reloadFailure: eosReloadFailure, reload: reloadEosCases } = usePayrollConflict(
  () => refetched(eosCases), () => { eosDrafts.value = {} },
)
async function changeEosCase(payload: { departureReasonId: number; case: HrEosCase; revision: number }) {
  eosFailure.value = null
  eosDrafts.value = { ...eosDrafts.value, [payload.departureReasonId]: payload.case }
  savingReasons.value = [...savingReasons.value, payload.departureReasonId]
  try {
    await saveEosCase.mutateAsync({ departure_reason_id: payload.departureReasonId, case: payload.case, revision: payload.revision })
    const { [payload.departureReasonId]: _saved, ...rest } = eosDrafts.value
    eosDrafts.value = rest
  } catch (failure) {
    eosFailure.value = failure
    if (!isPayrollConflict(failure)) {
      const { [payload.departureReasonId]: _refused, ...rest } = eosDrafts.value
      eosDrafts.value = rest
    }
  } finally {
    savingReasons.value = savingReasons.value.filter(id => id !== payload.departureReasonId)
  }
}
const eosFailureMessage = computed(() => {
  if (eosConflict.value) return t('hrPayroll.revision.conflict')
  return eosFailure.value ? saveErrorMessage(eosFailure.value, t('errors.generic'), t('errors.saveUncertain')) : ''
})
// Only a query that never loaded fails the card, like the shift settings below. A failed refetch of loaded data (a
// reload after a 409 included) must not switch the card to its error state: that would remount the editors and drop
// the draft, its conflict and the reload error the form shows itself.
const error = computed(() => [settings, rates, bankProfiles, eosCases].map(query => query.data.value ? null : query.error.value).find(Boolean) ?? null)
function retry() {
  void settings.refetch()
  void rates.refetch()
  void bankProfiles.refetch()
  void eosCases.refetch()
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader
      :title="domainTitle || t('settings.domains.hr.title')"
      :description="textKeys ? t(textKeys.description) : domainDescription || t('settings.domains.hr.description')"
      :icon="domainIcon"
    />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedRouteTabs :items="tabs" :ariaLabel="t('hr.settingsGroups.label')" />

      <!-- Tab 1: Leave & Shifts -->
      <section v-if="readPart('work-week')" v-show="inTab('work-week')" id="work-week" class="liwan-settings-anchor">
        <SharedPageState empty-icon="i-lucide-calendar-days" :loading="workSchedule.isLoading.value" :error="workSchedule.data.value ? null : workSchedule.error.value" :empty="!workSchedule.data.value" @retry="workSchedule.refetch">
          <WorkWeekForm v-if="workSchedule.data.value" :settings="workSchedule.data.value" :can-edit="can('hr.employees.manage')" :reload-settings="reloadWorkSchedule" />
        </SharedPageState>
      </section>
      <section v-if="readPart('leave')" v-show="inTab('leave')" id="leave" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
        <SharedPageState empty-icon="i-lucide-settings" :loading="leaveSettings.isLoading.value" :error="leaveSettings.error.value" :empty="!leaveSettings.data.value" :keep-content="!!leaveSettings.data.value" @retry="leaveSettings.refetch">
          <LeaveSettingsForm v-if="leaveSettings.data.value" :settings="leaveSettings.data.value" :can-edit="canConfigLeave" :reload-settings="reloadLeaveSettings" />
        </SharedPageState>
        <SharedPageState v-if="leaveApprovalError" :error="leaveApprovalError" @retry="leaveApproval.refetch" />
        <LeaveApprovalCard v-if="leaveApproval.data.value" :approval="leaveApproval.data.value" />
      </section>
      <section v-if="readPart('shifts')" v-show="inTab('shifts')" id="shifts" class="liwan-settings-anchor">
        <SharedPageState empty-icon="i-lucide-settings" :loading="shiftSettings.isLoading.value" :error="shiftSettings.data.value ? null : shiftSettings.error.value" :empty="!shiftSettings.data.value" @retry="shiftSettings.refetch">
          <ShiftSettingsForm v-if="shiftSettings.data.value" :settings="shiftSettings.data.value" :can-edit="canManageShifts" :reload-settings="reloadShiftSettings" />
        </SharedPageState>
      </section>

      <!-- Tab 2: Payroll & Benefits -->
      <SharedSettingsNavList v-if="payrollJumpItems.length > 1" v-show="activeTab === 'payroll'" test-id="hr-payroll-sections-nav">
        <SharedSettingsNavRow
          v-for="item in payrollJumpItems"
          :key="item.id"
          :label="item.label"
          :summary="item.summary"
          :icon="item.icon"
          :tint="domainTint"
          :to="item.to"
          :test-id="item.testId"
        />
      </SharedSettingsNavList>
      <section v-if="readPart('payroll')" v-show="inTab('payroll')" id="payroll" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
        <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value || rates.isLoading.value || bankProfiles.isLoading.value || eosCases.isLoading.value" :error="error" :empty="!settings.data.value" @retry="retry">
          <PayrollGeneralSettingsForm v-if="settings.data.value" :settings="settings.data.value" :leave-types="leaveTypeRefs" :structures="structures.data.value?.items ?? []" :can-edit="canConfig" :reload-settings="reloadPayrollSettings" />
          <BranchStrictCard scope="payroll" path="/api/v1/hr/payroll/branch-strictness" :can-read="can('hr.payroll.read')" :can-edit="canConfig" />
          <GosiRateTable :rates="rates.data.value?.items ?? []" :can-edit="canConfig" :reload-rates="reloadRates" />
          <BankProfileForm :profiles="bankProfiles.data.value?.items ?? []" :can-edit="canConfig" :reload-profiles="reloadBankProfiles" />
          <SharedRecordSection variant="panel" :title="t('hrPayroll.eosCases.title')" :description="t('hrPayroll.eosCases.hint')">
            <div class="grid gap-3">
              <UAlert v-if="eosFailureMessage" role="alert" color="error" variant="subtle" :title="t('hrPayroll.eosCases.saveError')" :description="eosFailureMessage" />
              <UButton v-if="eosConflict" class="justify-self-start" color="neutral" variant="outline" :label="t('hrPayroll.revision.reload')" :loading="eosReloading" :disabled="!hydrated || eosReloading" data-testid="hr-eos-cases-reload" @click="reloadEosCases" />
              <UAlert v-if="eosReloadFailure" role="alert" color="error" variant="subtle" :title="t('hrPayroll.revision.reloadError')" />
              <EosCaseMapTable :mappings="eosCases.data.value?.items ?? []" :can-edit="canConfig" :saving="savingReasons" :drafts="eosDrafts" :locked="eosConflict || eosReloading" @change="changeEosCase" />
            </div>
          </SharedRecordSection>
          <SharedPageState v-if="financeError" :error="financeError" @retry="finance.refetch" />
          <PayrollFinanceSettingsForm
            v-if="financeSettings"
            :settings="financeSettings"
            :can-edit="canMapPayroll"
            :truncated="truncated"
            :journals="lookups.journals.data.value?.items ?? null"
            :accounts="lookups.accounts.data.value?.items ?? null"
            :analytic-accounts="lookups.analyticAccounts.data.value?.items ?? null"
            :reload-settings="reloadFinanceSettings"
          />
          <SharedRecordSection v-if="financeSettings && centers.data.value" variant="panel" :title="t('hrPayroll.costCenters.title')" :description="t('hrPayroll.costCenters.hint')">
            <div class="grid gap-3">
              <UAlert v-if="centerFailureMessage" role="alert" color="error" variant="subtle" :title="t('hrPayroll.costCenters.saveError')" :description="centerFailureMessage" />
              <PayrollCostCenterTable
                :centers="centers.data.value.items"
                :analytic-accounts="lookups.analyticAccounts.data.value?.items ?? null"
                :truncated="isTruncated(lookups.analyticAccounts.data.value)"
                :can-edit="canAnalytic"
                :saving="savingCenters"
                @change="changeCenter"
              />
            </div>
          </SharedRecordSection>
        </SharedPageState>
      </section>
      <section v-if="readPart('insurance')" v-show="inTab('insurance')" id="insurance" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
        <SharedPageState empty-icon="i-lucide-settings" :loading="insuranceSettings.isLoading.value" :error="insuranceSettings.data.value ? null : insuranceSettings.error.value" :empty="!insuranceSettings.data.value" @retry="insuranceSettings.refetch">
          <InsuranceSettingsForm v-if="insuranceSettings.data.value" :settings="insuranceSettings.data.value" :can-edit="canManageInsurance" :reload-settings="reloadInsuranceSettings" />
        </SharedPageState>
        <SharedPageState empty-icon="i-lucide-settings" :loading="insuranceProviders.isLoading.value" :error="insuranceProviders.data.value ? null : insuranceProviders.error.value" :empty="!insuranceProviders.data.value" @retry="insuranceProviders.refetch">
          <InsuranceProvidersCard v-if="insuranceProviders.data.value" :providers="insuranceProviders.data.value.items" :can-edit="canManageInsurance" :reload-providers="reloadInsuranceProviders" />
        </SharedPageState>
      </section>
      <section v-if="readPart('expenses')" v-show="inTab('expenses')" id="expenses" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
        <SharedPageState empty-icon="i-lucide-settings" :loading="expenseSettings.isLoading.value" :error="expenseSettings.data.value ? null : expenseSettings.error.value" :empty="!expenseSettings.data.value" @retry="expenseSettings.refetch">
          <ExpenseSettingsForm v-if="expenseSettings.data.value" :settings="expenseSettings.data.value" :can-edit="canConfigExpenses" :processes="expenseProcesses" :reload-settings="reloadExpenseSettings" />
        </SharedPageState>
        <SharedPageState empty-icon="i-lucide-settings" :loading="expenseCategories.isLoading.value" :error="expenseCategories.data.value ? null : expenseCategories.error.value" :empty="!expenseCategories.data.value" @retry="expenseCategories.refetch">
          <ExpenseCategoriesCard
            v-if="expenseCategories.data.value"
            :categories="expenseCategories.data.value.items"
            :can-edit="canConfigExpenses"
            :accounts="expenseFinanceSettings ? lookups.accounts.data.value?.items ?? null : null"
            :analytic-accounts="expenseFinanceSettings ? lookups.analyticAccounts.data.value?.items ?? null : null"
            :reload-categories="reloadExpenseCategories"
          />
        </SharedPageState>
        <SharedPageState v-if="expenseFinanceError" :error="expenseFinanceError" @retry="expenseFinance.refetch" />
        <ExpenseFinanceSettingsForm
          v-if="expenseFinanceSettings"
          :settings="expenseFinanceSettings"
          :can-edit="canConfigExpenses"
          :journals="lookups.journals.data.value?.items ?? null"
          :accounts="lookups.accounts.data.value?.items ?? null"
          :reload-settings="reloadExpenseFinance"
        />
      </section>

      <!-- Tab 3: Settings -->
      <section v-if="readPart('warnings')" v-show="inTab('warnings')" id="warnings" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
        <SharedPageState empty-icon="i-lucide-settings" :loading="warningSettings.isLoading.value" :error="warningSettings.data.value ? null : warningSettings.error.value" :empty="!warningSettings.data.value" @retry="warningSettings.refetch">
          <WarningSettingsForm v-if="warningSettings.data.value" :settings="warningSettings.data.value" :can-edit="canManageWarnings" :reload-settings="reloadWarningSettings" />
        </SharedPageState>
        <SharedPageState empty-icon="i-lucide-settings" :loading="warningTypes.isLoading.value" :error="warningTypes.data.value ? null : warningTypes.error.value" :empty="!warningTypes.data.value" @retry="warningTypes.refetch">
          <WarningTypesCard v-if="warningTypes.data.value" :types="warningTypes.data.value.items" :can-edit="canManageWarnings" :reload-types="reloadWarningTypes" />
        </SharedPageState>
      </section>
      <section v-if="readPart('branch-access')" v-show="inTab('branch-access')" id="branch-access" class="liwan-settings-anchor">
        <BranchStrictCard scope="hr" path="/api/v1/hr/branch-strictness" :can-read="can('hr.employees.manage')" :can-edit="can('hr.employees.manage')" />
      </section>
      <SharedSettingsNavList v-if="shows('audit')" v-show="inTab('audit')" id="audit" :title="t('settings.domains.system.tabs.audit')">
        <SharedSettingsNavRow
          :label="t('hrPayroll.audit.title')"
          :summary="t('settings.domains.system.auditRows.hrAudit.summary')"
          icon="i-lucide-history"
          tint="coral"
          to="/settings/apps/hr/audit"
          test-id="hr-settings-audit-link"
        />
      </SharedSettingsNavList>
    </template>
  </SharedSettingsPage>
</template>
