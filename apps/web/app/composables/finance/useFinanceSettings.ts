import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue, watch } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  FINANCE_MODULE_KEYS,
  FinanceSectionsSchema,
  FinanceSettingsPresetListSchema,
  FinanceSettingsSchema,
  type FinanceChequesPostdated,
  type FinanceCreditLimitMode,
  type FinanceCreditOpenCheques,
  type FinanceModuleKey,
  type FinanceModules,
  type FinanceSections,
  type FinanceSegregationMode,
  type FinanceSettings,
  type FinanceSettingsPatch,
  type FinanceSettingsPreset,
} from '@liwan/contracts'
import { financeSetupScopeToken, type FinanceSetupScope } from './financeFiscalSetup'
import { financeBankKeys } from './useFinanceBank'
import { financeClosingKeys } from './useFinanceClosing'
import { financeEntryKeys } from './useFinanceEntries'
import { financeFxKeys } from './useFinanceFxRevaluations'
import { financeInvoiceKeys } from './useFinanceInvoices'
import { financePartnerCreditLimitKeys } from './useFinancePartnerCreditLimit'
import { financePaymentKeys } from './useFinancePayments'
import { financeRecordKeys } from './useFinanceRecords'
import { hasFeature } from '../../modules/registry'
import { useFinanceSetupScope } from './useFinanceSetup'
import { EXPECTED_COMPANY_HEADER } from '../useApi'
import { sectionsOwner, useTenantSectionsRecord } from '../useTenantSections'

export const financeSettingsKey = ['finance', 'settings'] as const
export const financePresetsKey = ['finance', 'settings-presets'] as const

const scopeLeaf = (prefix: readonly string[], scope: FinanceSetupScope | null) =>
  [...prefix, 'scope', scope ? financeSetupScopeToken(scope) : 'none']

/** The tenant's switches as the identity reads them: `finance.<module>` to on/off (see `useTenantSections`). */
export function financeSectionsOf(modules: FinanceModules): Record<string, boolean> {
  return Object.fromEntries(FINANCE_MODULE_KEYS.map(key => [`finance.${key}`, modules[key]]))
}

/** Hands the switches read for `owner` (see `sectionsOwner`) to the identity, so the navigation, the palette and the create buttons follow them at once. */
export function usePublishFinanceSections() {
  const { record } = useTenantSectionsRecord()
  return (owner: string, read: FinanceSections) => record(owner, financeSectionsOf(read.modules))
}

const scopeOwner = (scope: FinanceSetupScope | null) => scope && sectionsOwner(scope.userId, scope.companyId)

/** Finance settings require `finance.setup.read` (`can_manage` says who may write). Finance and payroll readers get the switches from `useLoadFinanceSections`. */
export function useFinanceSettings(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { scope } = useFinanceSetupScope()
  const publish = usePublishFinanceSections()
  const query = useQuery({
    queryKey: computed(() => scopeLeaf(financeSettingsKey, scope.value)),
    enabled: computed(() => toValue(enabled) && scope.value !== null),
    queryFn: () => $api('/api/v1/finance/settings', { schema: FinanceSettingsSchema }),
  })
  watch(query.data, (settings) => {
    const owner = scopeOwner(scope.value)
    if (settings && owner) publish(owner, settings)
  }, { immediate: true })
  return query
}

/** The sector presets; read by the settings manager only. */
export function useFinancePresets(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { scope } = useFinanceSetupScope()
  return useQuery({
    queryKey: computed(() => scopeLeaf(financePresetsKey, scope.value)),
    enabled: computed(() => toValue(enabled) && scope.value !== null),
    queryFn: () => $api('/api/v1/finance/settings/presets', { schema: FinanceSettingsPresetListSchema }),
  })
}

/**
 * One PATCH with the revision the screen read. The saved settings replace the cache and the identity's switches at once
 * (no reload), and the presets are read again because their `matches` follow the settings.
 */
export function useSaveFinanceSettings() {
  const { $api } = useApi()
  const qc = useQueryClient()
  const { scope } = useFinanceSetupScope()
  const publish = usePublishFinanceSections()
  return useMutation({
    mutationFn: (body: FinanceSettingsPatch) => $api('/api/v1/finance/settings', { method: 'PATCH', body, schema: FinanceSettingsSchema }),
    // The switches belong to the identity that saved, which may have moved on when the answer arrives.
    onMutate: () => scope.value,
    onSuccess: async (saved, body, savedScope) => {
      qc.setQueryData(scopeLeaf(financeSettingsKey, savedScope ?? null), saved)
      const owner = scopeOwner(savedScope ?? null)
      if (owner) publish(owner, saved)
      const approvalChanged = body.modules?.approvals !== undefined
        || body.policy !== undefined
        || body.payment_posting_mode !== undefined
        || body.approved_invoice_max_age_days !== undefined
        || body.branch_policy !== undefined
      const recurringChanged = body.modules?.recurring !== undefined || body.recurring_on_lock !== undefined
      const chequesModuleChanged = body.modules?.cheques !== undefined
      const chequesChanged = body.cheques_postdated !== undefined || chequesModuleChanged
      const creditLimitChanged = body.credit_limit_mode !== undefined
        || body.credit_open_cheques !== undefined
        || body.account_default_credit_limit !== undefined
      // The withholding mode changes the prompt of every bill preview and what a payment is refused for.
      const withholdingChanged = body.vendor_withholding !== undefined
      await Promise.all([
        qc.invalidateQueries({ queryKey: financePresetsKey }),
        // A cheques or approval switch changes which cheque actions, approval state and postdated forms the pages offer.
        ...(chequesChanged || approvalChanged ? [qc.invalidateQueries({ queryKey: ['finance', 'cheques'] })] : []),
        // Toggling the cheques section shows or hides check sequencing and check_printing methods on bank journals.
        ...(chequesModuleChanged ? [
          qc.invalidateQueries({ queryKey: ['finance', 'journals'] }),
          qc.invalidateQueries({ queryKey: financeRecordKeys.resource('journals') }),
        ] : []),
        // The depreciation policy changes year-end blockers even before any assets are posted.
        ...(body.locked_depreciation !== undefined ? [qc.invalidateQueries({ queryKey: financeClosingKeys.all })] : []),
        // A revaluation policy change alters what a preview would post and its digest.
        ...(body.fx_revaluation_method !== undefined || body.fx_reversal !== undefined ? [qc.invalidateQueries({ queryKey: financeFxKeys.all })] : []),
        // The bill date, recurring, withholding or approval policies can change which actions cached drafts offer.
        ...(body.locked_bill_date !== undefined || approvalChanged || recurringChanged || withholdingChanged ? [qc.invalidateQueries({ queryKey: financeInvoiceKeys.all })] : []),
        ...(approvalChanged || recurringChanged ? [qc.invalidateQueries({ queryKey: financeEntryKeys.all })] : []),
        ...(recurringChanged ? [qc.invalidateQueries({ queryKey: ['finance', 'entry-templates'] })] : []),
        ...(withholdingChanged && !approvalChanged ? [qc.invalidateQueries({ queryKey: financePaymentKeys.all })] : []),
        ...(approvalChanged ? [
          qc.invalidateQueries({ queryKey: financePaymentKeys.all }),
          qc.invalidateQueries({ queryKey: ['finance', 'approvals'] }),
        ] : []),
        // Switching the matching scope clears or turns on the pending proposals of the statements.
        ...(body.auto_match_scope !== undefined ? [qc.invalidateQueries({ queryKey: financeBankKeys.all })] : []),
        // The partner editor shows the company default beside each override; a mode or default change is read there too.
        ...(creditLimitChanged ? [qc.invalidateQueries({ queryKey: financePartnerCreditLimitKeys.all })] : []),
      ])
    },
  })
}

export type FinancePresetChange =
  | { kind: 'module'; key: FinanceModuleKey; from: boolean; to: boolean }
  | { kind: 'cheques_postdated'; key: 'cheques_postdated'; from: FinanceChequesPostdated; to: FinanceChequesPostdated }
  | { kind: 'vendor_bill_segregation'; key: 'vendor_bill_segregation'; from: FinanceSegregationMode; to: 'off' | 'creator_cannot_post' }
  | { kind: 'credit_limit_mode'; key: 'credit_limit_mode'; from: FinanceCreditLimitMode; to: FinanceCreditLimitMode }
  | { kind: 'credit_open_cheques'; key: 'credit_open_cheques'; from: FinanceCreditOpenCheques; to: FinanceCreditOpenCheques }

/** What applying a preset writes: its module switches, post-dated cheques, credit-limit mode, open-cheque counting and (when editable locally) vendor bill segregation, at the screen's revision. */
export function financePresetPatch(preset: FinanceSettingsPreset, settings: FinanceSettings): FinanceSettingsPatch {
  const modules = preset.values.modules && Object.keys(preset.values.modules).length ? preset.values.modules : undefined
  const postdated = preset.values.cheques_postdated
  const creditLimitMode = preset.values.credit_limit_mode
  const creditOpenCheques = preset.values.credit_open_cheques
  const policy = !settings.policy_read_only && !settings.policy_inherited && preset.values.policy?.vendor_bill
    ? { vendor_bill: { segregation: preset.values.policy.vendor_bill.segregation } }
    : undefined
  return {
    ...(modules ? { modules } : {}),
    ...(postdated ? { cheques_postdated: postdated } : {}),
    ...(creditLimitMode !== undefined ? { credit_limit_mode: creditLimitMode } : {}),
    ...(creditOpenCheques !== undefined ? { credit_open_cheques: creditOpenCheques } : {}),
    ...(policy ? { policy } : {}),
    revision: settings.revision,
    effective_source_revision: settings.effective_source_revision,
  }
}

/** The settings a preset would change, with the current and target values. */
export function financePresetChanges(preset: FinanceSettingsPreset, settings: FinanceSettings): FinancePresetChange[] {
  const moduleChanges: FinancePresetChange[] = FINANCE_MODULE_KEYS.flatMap((key) => {
    const to = preset.values.modules?.[key as keyof NonNullable<FinanceSettingsPreset['values']['modules']>]
    return to === undefined || to === settings.modules[key] ? [] : [{ kind: 'module', key, from: settings.modules[key], to }]
  })
  const targetPostdated = preset.values.cheques_postdated
  const postdatedChange: FinancePresetChange[] = targetPostdated !== undefined && targetPostdated !== settings.cheques_postdated
    ? [{ kind: 'cheques_postdated', key: 'cheques_postdated', from: settings.cheques_postdated, to: targetPostdated }]
    : []
  const targetCreditLimitMode = preset.values.credit_limit_mode
  const creditLimitChange: FinancePresetChange[] = targetCreditLimitMode !== undefined && targetCreditLimitMode !== settings.credit_limit_mode
    ? [{ kind: 'credit_limit_mode', key: 'credit_limit_mode', from: settings.credit_limit_mode, to: targetCreditLimitMode }]
    : []
  const targetOpenCheques = preset.values.credit_open_cheques
  const openChequesChange: FinancePresetChange[] = targetOpenCheques !== undefined && targetOpenCheques !== settings.credit_open_cheques
    ? [{ kind: 'credit_open_cheques', key: 'credit_open_cheques', from: settings.credit_open_cheques, to: targetOpenCheques }]
    : []
  const targetSegregation = preset.values.policy?.vendor_bill?.segregation
  const segregationChange: FinancePresetChange[] = (
    targetSegregation !== undefined
    && !settings.policy_read_only
    && !settings.policy_inherited
    && targetSegregation !== settings.policy.vendor_bill.segregation
  )
    ? [{ kind: 'vendor_bill_segregation', key: 'vendor_bill_segregation', from: settings.policy.vendor_bill.segregation, to: targetSegregation }]
    : []
  return [...moduleChanges, ...postdatedChange, ...creditLimitChange, ...openChequesChange, ...segregationChange]
}

type SessionIdentity = { id: number; company: { id: number }; capabilities: readonly string[]; entitlements?: Record<string, boolean | number | null> }

/**
 * Reads the switches once per user and company, before the first page renders (the route middleware), so a direct link
 * to a switched-off section is judged on the server render too. Finance and payroll readers need these switches,
 * even when they cannot open Finance settings. The server enforces every switch itself: a read that fails leaves the
 * sections open, is logged once, and is not tried again until the user or the company changes.
 *
 * The route guard runs outside a component, where `useApi` (it needs the i18n instance of a component) cannot be
 * called, so this is a plain request that carries the visitor's session (`useRequestFetch`) and the company the
 * identity names. It is not retried: a guard that waits for a timeout twice would hold every navigation.
 */
export function useLoadFinanceSections() {
  const requestFetch = useRequestFetch()
  const publish = usePublishFinanceSections()
  const { isRecorded, record } = useTenantSectionsRecord()
  return async (me: SessionIdentity) => {
    if (!hasFeature(me, 'finance.enabled')) return
    const readsFinance = me.capabilities.some(capability => capability.startsWith('finance.'))
    const usesPayroll = me.capabilities.some(capability => capability.startsWith('hr.payroll.'))
      && hasFeature(me, 'hr.enabled') && hasFeature(me, 'hr.payroll')
    if (!readsFinance && !usesPayroll) return
    const owner = sectionsOwner(me.id, me.company.id)
    if (isRecorded(owner)) return
    try {
      const sections = await requestFetch('/api/v1/finance/sections', { retry: 0, headers: { [EXPECTED_COMPANY_HEADER]: String(me.company.id) } })
      publish(owner, FinanceSectionsSchema.parse(sections))
    } catch (error) {
      console.warn('[liwan] finance sections unavailable; sections stay open', error)
      record(owner, {})
    }
  }
}
