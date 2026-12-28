<script setup lang="ts">
import { HR_CUSTODY_MODES, HR_EXPENSE_CLAIM_APPROVALS, HR_EXPENSE_RECEIPT_POLICIES, type HrExpenseSettings, type HrExpenseSettingsPatch, type HrRef } from '@liwan/contracts'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { parseMoneyInput } from '@/utils/moneyInput'

// The expense policy of the company: who approves a claim and from which amount, whether a receipt is required, and
// whether custody is on with its limit per employee. It saves with the revision the manager read: a save after
// someone else's answers 409, keeps the draft and locks the card until the current policy is reloaded. Only the
// fields that apply to the chosen mode are shown, and an amount that is typed but not a positive amount is told at its
// field and not sent. A policy needing a missing process or finance setup is refused by the server and shown on the card.
const props = defineProps<{
  settings: HrExpenseSettings
  canEdit: boolean
  /** The published approval processes of the expense claim kind; null when the user cannot read processes. */
  processes: HrRef[] | null
  reloadSettings: () => Promise<HrExpenseSettings>
}>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const { mutateAsync: saveSettings } = usePatchHrExpenseSettings()

const NO_PROCESS = 'none'
interface Draft {
  claim_approval: HrExpenseSettings['claim_approval']
  claim_threshold: string
  process: string
  receipt_required: HrExpenseSettings['receipt_required']
  receipt_threshold: string
  custody: HrExpenseSettings['custody']
  custody_limit_per_employee: string
}
const amountText = (value: number | null) => value === null ? '' : String(value)
const amountValue = (text: string) => text.trim() ? (parseMoneyInput(text, 2) as { value: number }).value : null
const { draft, state, save, revert, reload } = useSettingsForm<HrExpenseSettings, Draft>({
  source: () => props.settings,
  read: settings => ({
    claim_approval: settings.claim_approval,
    claim_threshold: amountText(settings.claim_threshold),
    process: settings.process ? String(settings.process.id) : NO_PROCESS,
    receipt_required: settings.receipt_required,
    receipt_threshold: amountText(settings.receipt_threshold),
    custody: settings.custody,
    custody_limit_per_employee: amountText(settings.custody_limit_per_employee),
  }),
  save: (values, latest) => {
    const patch: HrExpenseSettingsPatch = {
      claim_approval: values.claim_approval,
      claim_threshold: values.claim_approval !== 'off' ? amountValue(values.claim_threshold) : latest.claim_threshold,
      receipt_required: values.receipt_required,
      receipt_threshold: values.receipt_required === 'above_amount' ? amountValue(values.receipt_threshold) : latest.receipt_threshold,
      custody: values.custody,
      custody_limit_per_employee: values.custody === 'on' ? amountValue(values.custody_limit_per_employee) : latest.custody_limit_per_employee,
      revision: latest.revision,
    }
    if (values.claim_approval === 'process') patch.process_id = values.process === NO_PROCESS ? null : Number(values.process)
    return saveSettings(patch)
  },
  reload: () => props.reloadSettings(),
})
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading || state.value.conflict)
// Custody on or off is an application switch and stays open; the approval rules, receipts and the custody limit do not.
const approvalLocked = computed(() => locked.value || supportLocked.value)

const approvalItems = computed(() => HR_EXPENSE_CLAIM_APPROVALS.map(value => ({ value, label: t(`hrExpenses.settings.approvalOption.${value}`) })))
const receiptItems = computed(() => HR_EXPENSE_RECEIPT_POLICIES.map(value => ({ value, label: t(`hrExpenses.settings.receiptOption.${value}`) })))
const custodyItems = computed(() => HR_CUSTODY_MODES.map(value => ({ value, label: t(`hrExpenses.settings.custodyOption.${value}`) })))
const processItems = computed(() => {
  const current = props.settings.process
  const listed = props.processes ?? []
  const named = current && !listed.some(process => process.id === current.id) ? [...listed, current] : listed
  return [{ value: NO_PROCESS, label: t('hrExpenses.settings.noProcess') }, ...named.map(process => ({ value: String(process.id), label: process.name }))]
})
const validAmount = (text: string) => !text.trim() || (() => { const parsed = parseMoneyInput(text, 2); return parsed.ok && parsed.value > 0 })()
const amountError = (text: string) => validAmount(text) ? false : t('hrExpenses.settings.amountInvalid')
const showThreshold = computed(() => draft.value.claim_approval !== 'off')
const showReceiptThreshold = computed(() => draft.value.receipt_required === 'above_amount')
const showCustodyLimit = computed(() => draft.value.custody === 'on')
const valid = computed(() => (!showThreshold.value || validAmount(draft.value.claim_threshold))
  && (!showReceiptThreshold.value || validAmount(draft.value.receipt_threshold))
  && (!showCustodyLimit.value || validAmount(draft.value.custody_limit_per_employee)))
async function submit() {
  if (!hydrated.value || !props.canEdit || !valid.value) return
  await save()
}
</script>

<template>
  <SharedSettingsCard id="expense-policy" v-bind="state" :title="t('hrExpenses.settings.title')" :description="t('hrExpenses.settings.hint')" :can-edit="canEdit" data-testid="hr-expense-settings" @save="submit" @revert="revert" @reload="reload">
    <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
      <UFormField :label="t('hrExpenses.settings.approval')" name="expense-approval" :help="supportReason ?? t('hrExpenses.settings.approvalHint')">
        <USelect id="expense-approval" v-model="draft.claim_approval" class="w-full" :items="approvalItems" :disabled="approvalLocked" data-testid="hr-expense-approval-mode" />
      </UFormField>
      <UFormField v-if="draft.claim_approval === 'process'" :label="t('hrExpenses.settings.process')" name="expense-process" :help="processes ? t('hrExpenses.settings.processHint') : t('hrExpenses.settings.processReadOnly')">
        <USelect id="expense-process" v-model="draft.process" class="w-full" :items="processItems" :disabled="approvalLocked || !processes" data-testid="hr-expense-process" />
      </UFormField>
      <SharedMoneyField v-if="showThreshold" v-model="draft.claim_threshold" name="expense-threshold" :label="t('hrExpenses.settings.threshold')" :unit="settings.currency" :help="t('hrExpenses.settings.thresholdHint')" :error="amountError(draft.claim_threshold)" :disabled="approvalLocked" />
      <UFormField :label="t('hrExpenses.settings.receipt')" name="expense-receipt">
        <USelect id="expense-receipt" v-model="draft.receipt_required" class="w-full" :items="receiptItems" :disabled="approvalLocked" data-testid="hr-expense-receipt" />
      </UFormField>
      <SharedMoneyField v-if="showReceiptThreshold" v-model="draft.receipt_threshold" name="expense-receipt-threshold" :label="t('hrExpenses.settings.receiptThreshold')" :unit="settings.currency" :error="amountError(draft.receipt_threshold)" :disabled="approvalLocked" />
      <UFormField :label="t('hrExpenses.settings.custody')" name="expense-custody" :help="t('hrExpenses.settings.custodyHint')">
        <USelect id="expense-custody" v-model="draft.custody" class="w-full" :items="custodyItems" :disabled="locked" data-testid="hr-expense-custody-mode" />
      </UFormField>
      <SharedMoneyField v-if="showCustodyLimit" v-model="draft.custody_limit_per_employee" name="expense-custody-limit" :label="t('hrExpenses.settings.custodyLimit')" :unit="settings.currency" :help="t('hrExpenses.settings.custodyLimitHint')" :error="amountError(draft.custody_limit_per_employee)" :disabled="approvalLocked" />
    </div>
  </SharedSettingsCard>
</template>
