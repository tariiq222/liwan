<script setup lang="ts">
import BranchStrictCard from '@/components/access/branches/BranchStrictCard.vue'
import SettingsPreviewCard from '@/components/settings/SettingsPreviewCard.vue'
import SetupChecklist from '@/components/finance/SetupChecklist.vue'
import AnalyticAccountsSection from '@/components/finance/analytic/AnalyticAccountsSection.vue'
import AnalyticPlansSection from '@/components/finance/analytic/AnalyticPlansSection.vue'
import AuditPreview from '@/components/finance/governance/AuditPreview.vue'
import ClosingView from '@/components/finance/governance/ClosingView.vue'
import ZatcaView from '@/components/finance/governance/ZatcaView.vue'
import { ZATCA_JOURNAL_TONE } from '@/components/finance/governance/zatcaOnboarding'
import FiscalHardLockCard from '@/components/finance/FiscalHardLockCard.vue'
import FiscalSetupCard from '@/components/finance/FiscalSetupCard.vue'
import FinanceModulesCard from '@/components/finance/settings/FinanceModulesCard.vue'
import FinancePresetsCard from '@/components/finance/settings/FinancePresetsCard.vue'
import FinanceApprovalPolicyCard from '@/components/finance/settings/FinanceApprovalPolicyCard.vue'
import FinanceBankReconcileCard from '@/components/finance/settings/FinanceBankReconcileCard.vue'
import FinanceBankImportCard from '@/components/finance/settings/FinanceBankImportCard.vue'
import FinanceChequesSettingsCard from '@/components/finance/settings/FinanceChequesSettingsCard.vue'
import FinancePaymentRemindersCard from '@/components/finance/settings/FinancePaymentRemindersCard.vue'
import FinanceVendorWithholdingCard from '@/components/finance/settings/FinanceVendorWithholdingCard.vue'
import FinanceCreditLimitCard from '@/components/finance/settings/FinanceCreditLimitCard.vue'
import FinanceLockedPeriodCard from '@/components/finance/settings/FinanceLockedPeriodCard.vue'
import FinanceCurrencyCard from '@/components/finance/settings/FinanceCurrencyCard.vue'
import { financeSetupProgress } from '@/composables/finance/financeSetupSteps'
import { financeSetupScopeToken } from '@/composables/finance/financeFiscalSetup'
import { useFinanceSetup } from '@/composables/finance/useFinanceSetup'
import { useFinancePresets, useFinanceSettings } from '@/composables/finance/useFinanceSettings'
import type { IconTint } from '@liwan/ui/app/types/shell'
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'

const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const { parts, groups, activeTab: pageActiveTab, shows, tabItems: pageTabItems, inTab: pageInTab } = useSettingsPage('finance')
const domain = useSettingsDomain('finance')
const canManage = computed(() => can('finance.setup.manage'))
const setup = useFinanceSetup(computed(() => can('finance.setup.read')))
const data = computed(() => setup.data.value)
// The section switches and, for the manager only, the sector presets.
const settings = useFinanceSettings(computed(() => can('finance.setup.read')))
const presets = useFinancePresets(() => shows('presets'))
async function reloadSettings() {
  const result = await settings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
async function reloadPresets() {
  const result = await presets.refetch()
  if (result.isError) throw result.error
}

interface FinanceListRowMeta {
  id: 'accounts' | 'journals' | 'taxes' | 'fiscal-positions' | 'payment-terms' | 'asset-profiles' | 'reconcile-models' | 'currencies'
  icon: string
  tint: IconTint
  labelKey: string
  summaryKey: string
}

// Each CRUD list's route target comes from the finance manifest part so paths have one source of truth.
const FINANCE_LIST_ROWS: readonly FinanceListRowMeta[] = [
  { id: 'accounts', icon: 'i-lucide-book-open', tint: 'emerald', labelKey: 'financeRecords.accounts.title', summaryKey: 'financeRecords.accounts.description' },
  { id: 'journals', icon: 'i-lucide-notebook-text', tint: 'blue', labelKey: 'financeRecords.journals.title', summaryKey: 'financeRecords.journals.description' },
  { id: 'taxes', icon: 'i-lucide-percent', tint: 'amber', labelKey: 'financeRecords.taxes.title', summaryKey: 'financeRecords.taxes.description' },
  { id: 'fiscal-positions', icon: 'i-lucide-scale', tint: 'indigo', labelKey: 'financeRecords.fiscalPositions.title', summaryKey: 'financeRecords.fiscalPositions.description' },
  { id: 'payment-terms', icon: 'i-lucide-calendar-check', tint: 'teal', labelKey: 'financeRecords.paymentTerms.title', summaryKey: 'financeRecords.paymentTerms.description' },
  { id: 'asset-profiles', icon: 'i-lucide-building', tint: 'violet', labelKey: 'financeRecords.assetProfiles.title', summaryKey: 'financeRecords.assetProfiles.description' },
  { id: 'reconcile-models', icon: 'i-lucide-git-compare', tint: 'sky', labelKey: 'financeRecords.reconcileModels.title', summaryKey: 'financeRecords.reconcileModels.description' },
  { id: 'currencies', icon: 'i-lucide-coins', tint: 'emerald', labelKey: 'financeCurrency.title', summaryKey: 'financeCurrency.description' },
]

// Sub-cards rendered on this page under a parent manifest part (they own their own DOM id, while the parent manifest
// part id such as `#approvals` or `#modules` is already owned by a sibling card). Mapping each sub-card anchor to its
// owning manifest part lets both direct `#<card>` links and `SharedSettingsSaveBar` cross-tab failure reveal
// (`revealSettingsCard`) open the owning tab without introducing duplicate DOM ids.
const FINANCE_SUBCARD_PART: ReadonlyMap<string, string> = new Map([
  ['setup-fiscal', 'setup'],
  ['setup-hard-lock', 'setup'],
  ['vendor-withholding', 'approvals'],
  ['bank-import', 'approvals'],
  ['bank-reconcile', 'approvals'],
  ['locked-period', 'approvals'],
  ['cheques', 'approvals'],
  ['payment-reminders', 'approvals'],
  ['branch-strict-finance', 'modules'],
])

const visibleListRows = computed(() => FINANCE_LIST_ROWS.flatMap((row) => {
  if (!shows(row.id)) return []
  const part = parts.value.find(candidate => candidate.id === row.id)
  return part?.to ? [{ ...row, to: part.to }] : []
}))
const subCardTab = computed<string | null>(() => {
  if (!hydrated.value || !route.hash) return null
  const raw = route.hash.replace(/^#/, '')
  let id = raw
  try { id = decodeURIComponent(raw) } catch { /* malformed escape matches no card */ }
  const owningPart = FINANCE_SUBCARD_PART.get(id)
  if (!owningPart) return null
  return groups.value.find(group => group.parts.includes(owningPart))?.id ?? null
})
const activeTab = computed(() => subCardTab.value ?? pageActiveTab.value)
const tabItems = computed(() => !subCardTab.value
  ? pageTabItems.value
  : pageTabItems.value.map(item => ({ ...item, active: item.key === `settings-tab-${subCardTab.value}` })))
const inTab = (partId: string) => {
  if (!subCardTab.value) return pageInTab(partId)
  const group = groups.value.find(candidate => candidate.parts.includes(partId))
  return !group || group.id === subCardTab.value
}
const isTabActive = (tabId: 'accounts' | 'compliance' | 'settings') => !activeTab.value || activeTab.value === tabId
// Keep `query.tab` aligned when a sub-card hash switches tabs so `useSettingsScrollSpy` and reloads follow the open tab.
watch([subCardTab, () => route.query.tab, () => groups.value.length], ([target, currentTab, count]) => {
  if (!target || count < 2 || currentTab === target) return
  void router.replace({ query: { ...route.query, tab: target }, hash: route.hash })
}, { immediate: true, flush: 'post' })
const pageTitle = computed(() => domain.title.value || t('settings.domains.finance.title'))
const pageDescription = computed(() => domain.description.value || t('settings.domains.finance.description'))

// Finance settings across three tabs (accounts & lists, compliance & operations, settings); every tab stays mounted
// with `v-show` so unsaved drafts across cards survive tab switches and save together through SharedSettingsSaveBar.
const headerTags = computed<PageHeaderTag[]>(() => data.value
  ? [{ label: t(data.value.ready ? 'finance.setup.ready' : 'finance.setup.notReady'), tone: data.value.ready ? 'success' : 'warning', testId: 'finance-setup-state' }]
  : [])
const progress = computed(() => data.value ? financeSetupProgress(data.value) : null)

// The fiscal card belongs to one identity: another user or company mounts it again, so its draft never moves to it.
const fiscalScope = computed(() => (data.value ? setup.scope.value : null))
// Set when a write was refused because the company or sign-in changed; the setup is read again for the current identity.
const contextChanged = ref(false)
function onContextChanged() {
  contextChanged.value = true
  void setup.refetch()
}
async function reloadSetup() {
  const result = await setup.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="pageTitle" :description="pageDescription" :icon="domain.icon.value" :tags="headerTags" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedRouteTabs :items="tabItems" :ariaLabel="t('finance.settingsGroups.label')" />

      <!-- Tab 1: Accounts & Lists -->
      <SharedSettingsNavList
        v-if="visibleListRows.length"
        v-show="isTabActive('accounts')"
        id="finance-lists"
        :title="t('settings.domains.finance.tabs.accounts')"
        test-id="finance-lists-nav"
      >
        <SharedSettingsNavRow
          v-for="row in visibleListRows"
          :key="row.id"
          :label="t(row.labelKey)"
          :summary="t(row.summaryKey)"
          :icon="row.icon"
          :tint="row.tint"
          :to="row.to"
          :test-id="`finance-list-${row.id}`"
        />
      </SharedSettingsNavList>

      <section v-if="shows('setup')" v-show="inTab('setup')" id="setup" class="liwan-settings-anchor">
        <SharedPageState empty-icon="i-lucide-settings" :loading="setup.isLoading.value" :error="setup.error.value" :empty="!data" @retry="setup.refetch">
          <div v-if="data" class="grid gap-(--liwan-gap-card)">
            <SharedRecordSection variant="panel" :title="t('finance.setup.stepsTitle')" :description="progress ? t('finance.overview.setupProgress', { done: progress.done, total: progress.total }) : undefined" data-testid="finance-setup-steps">
              <SetupChecklist :setup="data" />
            </SharedRecordSection>

            <SharedRecordSection variant="panel" :title="t('finance.setup.company.title')" :description="t('finance.setup.company.hint')" data-testid="finance-setup-company">
              <SharedPropertiesPanel>
                <SharedPropertyRow :label="t('finance.setup.company.name')" :value="data.company.name" />
                <SharedPropertyRow v-if="data.company.vat" :label="t('finance.partners.form.vat')"><bdi dir="ltr">{{ data.company.vat }}</bdi></SharedPropertyRow>
                <SharedPropertyRow v-else :label="t('finance.partners.form.vat')" />
                <SharedPropertyRow v-if="data.company.company_registry" :label="t('finance.partners.form.companyRegistry')"><bdi dir="ltr">{{ data.company.company_registry }}</bdi></SharedPropertyRow>
                <SharedPropertyRow v-else :label="t('finance.partners.form.companyRegistry')" />
                <SharedPropertyRow :label="t('finance.partners.form.street')" :value="data.company.street" />
                <SharedPropertyRow :label="t('finance.partners.form.city')" :value="data.company.city" />
                <SharedPropertyRow :label="t('finance.partners.form.state')" :value="data.company.state?.name" />
                <SharedPropertyRow :label="t('finance.partners.form.country')" :value="data.company.country?.name" />
                <SharedPropertyRow :label="t('finance.setup.company.currency')"><bdi dir="ltr">{{ data.company.currency }}</bdi></SharedPropertyRow>
              </SharedPropertiesPanel>
            </SharedRecordSection>

            <FiscalSetupCard v-if="fiscalScope" :key="financeSetupScopeToken(fiscalScope)" :setup="data" :scope="fiscalScope" :can-edit="canManage" :context-changed="contextChanged" :multi-currency="settings.data.value?.modules.multi_currency ?? false" :reload-setup="reloadSetup" @context-changed="onContextChanged" @saved="contextChanged = false" />
            <FiscalHardLockCard v-if="fiscalScope" :key="`hard-lock-${financeSetupScopeToken(fiscalScope)}`" :setup="data" :scope="fiscalScope" :can-edit="canManage" @context-changed="onContextChanged" @saved="contextChanged = false" />

            <SharedRecordSection variant="panel" :title="t('finance.setup.chart.title')" :description="t('finance.setup.chart.hint')" data-testid="finance-setup-chart">
              <SharedPropertiesPanel>
                <SharedPropertyRow :label="t('finance.setup.chart.status')">
                  <SharedStatusBadge size="sm" :tone="data.chart.loaded ? 'success' : 'warning'" :label="t(data.chart.loaded ? 'finance.setup.chart.loaded' : 'finance.setup.chart.notLoaded')" />
                </SharedPropertyRow>
                <SharedPropertyRow :label="t('finance.setup.chart.template')" :value="data.chart.template" />
                <SharedPropertyRow :label="t('finance.setup.chart.accounts')" :value="data.chart.accounts_count" />
                <SharedPropertyRow :label="t('finance.setup.chart.journals')" :value="t('finance.setup.chart.journalsValue', { sale: data.journals.sale, purchase: data.journals.purchase, bank: data.journals.bank, cash: data.journals.cash })" />
                <SharedPropertyRow :label="t('finance.setup.chart.taxes')" :value="t('finance.setup.chart.taxesValue', { sale: data.taxes.sale_count, purchase: data.taxes.purchase_count })" />
                <SharedPropertyRow :label="t('finance.setup.chart.vat15')">
                  <SharedStatusBadge size="sm" :tone="data.taxes.vat_15_present ? 'success' : 'warning'" :label="t(data.taxes.vat_15_present ? 'finance.setup.yes' : 'finance.setup.no')" />
                </SharedPropertyRow>
              </SharedPropertiesPanel>
            </SharedRecordSection>

            <SharedRecordSection variant="panel" :title="t('finance.setup.zatca.title')" :description="t('finance.setup.zatca.hint')" data-testid="finance-setup-zatca">
              <SharedPropertiesPanel>
                <SharedPropertyRow :label="t('finance.setup.zatca.mode')" :value="t(`finance.setup.zatca.modes.${data.zatca.api_mode}`)" />
                <SharedPropertyRow :label="t('finance.setup.zatca.key')">
                  <SharedStatusBadge size="sm" :tone="data.zatca.private_key_present ? 'success' : 'neutral'" :label="t(data.zatca.private_key_present ? 'finance.setup.yes' : 'finance.setup.no')" />
                </SharedPropertyRow>
                <SharedPropertyRow :label="t('finance.setup.zatca.onboarded')">
                  <SharedStatusBadge size="sm" :tone="data.zatca.onboarded ? 'success' : 'warning'" :label="t(data.zatca.onboarded ? 'finance.setup.yes' : 'finance.setup.no')" />
                </SharedPropertyRow>
                <SharedPropertyRow v-for="journal in data.zatca.journals" :key="journal.journal.id" :label="journal.journal.name">
                  <SharedStatusBadge size="sm" :tone="ZATCA_JOURNAL_TONE[journal.state]" :label="t(`finance.setup.zatca.states.${journal.state}`)" />
                </SharedPropertyRow>
              </SharedPropertiesPanel>
            </SharedRecordSection>
          </div>
        </SharedPageState>
      </section>

      <section v-if="shows('analytic')" v-show="inTab('analytic')" id="analytic" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
        <AnalyticPlansSection />
        <AnalyticAccountsSection />
      </section>

      <!-- Tab 2: Compliance & Operations -->
      <section v-if="shows('zatca')" v-show="inTab('zatca')" id="zatca" class="liwan-settings-anchor"><ZatcaView /></section>
      <section v-if="shows('closing')" v-show="inTab('closing')" id="closing" class="liwan-settings-anchor"><ClosingView /></section>
      <section v-if="shows('audit')" v-show="inTab('audit')" id="audit" class="liwan-settings-anchor">
        <SettingsPreviewCard :title="t('financeGovernance.audit.title')" :all-label="t('settings.preview.allAudit')" all-to="/settings/apps/finance/audit" test-id="finance-audit-card">
          <AuditPreview />
        </SettingsPreviewCard>
      </section>

      <section v-if="shows('approvals') || shows('credit-limits')" v-show="isTabActive('compliance')" class="grid gap-(--liwan-gap-card)" data-testid="finance-compliance-policies">
        <SharedPageState empty-icon="i-lucide-shield-check" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
          <template v-if="settings.data.value">
            <template v-if="shows('approvals')">
              <!-- Amounts are in the company currency, which the setup read names: no card until it is known. -->
              <SharedPageState empty-icon="i-lucide-shield-check" :loading="setup.isLoading.value" :error="data ? null : setup.error.value" :empty="!data" @retry="setup.refetch">
                <FinanceApprovalPolicyCard v-if="data" :settings="settings.data.value" :currency="data.company.currency" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
              </SharedPageState>
              <FinanceVendorWithholdingCard :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :can-read-taxes="can('finance.taxes.read')" :reload-settings="reloadSettings" />
              <FinanceBankImportCard :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
              <FinanceBankReconcileCard :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
              <FinanceLockedPeriodCard :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
              <FinanceChequesSettingsCard :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
              <FinancePaymentRemindersCard :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
            </template>
            <SharedPageState v-if="shows('credit-limits')" empty-icon="i-lucide-shield-check" :loading="setup.isLoading.value" :error="data ? null : setup.error.value" :empty="!data" @retry="setup.refetch">
              <FinanceCreditLimitCard v-if="data" :settings="settings.data.value" :currency="data.company.currency" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
            </SharedPageState>
          </template>
        </SharedPageState>
      </section>

      <!-- Tab 3: Settings -->
      <section v-if="shows('modules') || shows('presets') || shows('currency')" v-show="isTabActive('settings')" class="grid gap-(--liwan-gap-card)" data-testid="finance-sections">
        <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
          <template v-if="settings.data.value">
            <UAlert v-if="!settings.data.value.can_manage" color="info" variant="subtle" icon="i-lucide-lock" :title="t('finance.sections.readOnlyTitle')" :description="t('finance.sections.readOnly')" data-testid="finance-sections-readonly" />
            <FinancePresetsCard v-if="shows('presets') && presets.data.value" :settings="settings.data.value" :presets="presets.data.value.items" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" :reload-presets="reloadPresets" />
            <FinanceModulesCard v-if="shows('modules')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
            <FinanceCurrencyCard v-if="shows('currency') && settings.data.value.modules.multi_currency" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          </template>
        </SharedPageState>
        <BranchStrictCard scope="finance" path="/api/v1/finance/branch-strictness" :can-read="can('finance.setup.read')" :can-edit="canManage" />
      </section>
    </template>
  </SharedSettingsPage>
</template>
