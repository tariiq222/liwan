<script setup lang="ts">
import BranchStrictCard from '@/components/access/branches/BranchStrictCard.vue'
import SettingsPreviewCard from '@/components/settings/SettingsPreviewCard.vue'
import SetupChecklist from '@/components/finance/SetupChecklist.vue'
import AnalyticAccountsSection from '@/components/finance/analytic/AnalyticAccountsSection.vue'
import AnalyticPlansSection from '@/components/finance/analytic/AnalyticPlansSection.vue'
import AuditPreview from '@/components/finance/governance/AuditPreview.vue'
import ClosingView from '@/components/finance/governance/ClosingView.vue'
import ZatcaView from '@/components/finance/governance/ZatcaView.vue'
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
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'

const { t } = useI18n()
const { can } = useAccess()
const { parts, shows, tabItems, inTab } = useSettingsPage('finance')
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

// The finance settings: one page of cards. Setup is the first; analytic accounting, fiscal closing and e-invoicing follow;
// the audit log is a preview with a link to its full page.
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
const ZATCA_TONE = { not_started: 'neutral', compliance_checked: 'info', onboarded: 'success' } as const
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('nav.finance')" :tags="headerTags" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
    <SharedRouteTabs :items="tabItems" :ariaLabel="t('finance.settingsGroups.label')" />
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

        <BranchStrictCard scope="finance" path="/api/v1/finance/branch-strictness" :can-read="can('finance.setup.read')" :can-edit="canManage" />

        <FiscalSetupCard v-if="fiscalScope" :key="financeSetupScopeToken(fiscalScope)" :setup="data" :scope="fiscalScope" :can-edit="canManage" :context-changed="contextChanged" :multi-currency="settings.data.value?.modules.multi_currency ?? false" :reload-setup="reloadSetup" @context-changed="onContextChanged" @saved="contextChanged = false" />
        <FiscalHardLockCard v-if="fiscalScope" :key="`hard-lock-${financeSetupScopeToken(fiscalScope)}`" :setup="data" :scope="fiscalScope" :can-edit="canManage" @context-changed="onContextChanged" @saved="contextChanged = false" />
        <FinanceVendorWithholdingCard v-if="settings.data.value" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :can-read-taxes="can('finance.taxes.read')" :reload-settings="reloadSettings" />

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
              <SharedStatusBadge size="sm" :tone="ZATCA_TONE[journal.state]" :label="t(`finance.setup.zatca.states.${journal.state}`)" />
            </SharedPropertyRow>
          </SharedPropertiesPanel>
        </SharedRecordSection>
      </div>
    </SharedPageState>
    </section>

    <section v-if="shows('modules')" v-show="inTab('modules')" class="grid gap-(--liwan-gap-card)" data-testid="finance-sections">
      <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
        <template v-if="settings.data.value">
          <UAlert v-if="!settings.data.value.can_manage" color="info" variant="subtle" icon="i-lucide-lock" :title="t('finance.sections.readOnlyTitle')" :description="t('finance.sections.readOnly')" data-testid="finance-sections-readonly" />
          <FinancePresetsCard v-if="shows('presets') && presets.data.value" :settings="settings.data.value" :presets="presets.data.value.items" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" :reload-presets="reloadPresets" />
          <FinanceModulesCard :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <FinanceApprovalPolicyCard :settings="settings.data.value" :currency="data?.company.currency ?? 'SAR'" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <FinanceBankImportCard :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <FinanceBankReconcileCard :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <FinanceLockedPeriodCard :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <FinanceChequesSettingsCard :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <FinancePaymentRemindersCard :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <FinanceCurrencyCard v-if="shows('currency') && settings.data.value.modules.multi_currency" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
        </template>
      </SharedPageState>
    </section>
    <section v-if="shows('analytic')" v-show="inTab('analytic')" id="analytic" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
      <AnalyticPlansSection />
      <AnalyticAccountsSection />
    </section>
    <section v-if="shows('credit-limits')" v-show="inTab('credit-limits')" class="grid gap-(--liwan-gap-card)">
      <SharedPageState empty-icon="i-lucide-gauge" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
        <template v-if="settings.data.value">
          <FinanceCreditLimitCard :settings="settings.data.value" :currency="data?.company.currency ?? 'SAR'" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
        </template>
      </SharedPageState>
    </section>
    <section v-if="shows('closing')" v-show="inTab('closing')" id="closing" class="liwan-settings-anchor"><ClosingView /></section>
    <section v-if="shows('zatca')" v-show="inTab('zatca')" id="zatca" class="liwan-settings-anchor"><ZatcaView /></section>
    <section v-if="shows('audit')" v-show="inTab('audit')" id="audit" class="liwan-settings-anchor">
      <SettingsPreviewCard :title="t('financeGovernance.audit.title')" :all-label="t('settings.preview.allAudit')" all-to="/settings/apps/finance/audit" test-id="finance-audit-card">
        <AuditPreview />
      </SettingsPreviewCard>
    </section>
    </template>
  </SharedSettingsPage>
</template>
