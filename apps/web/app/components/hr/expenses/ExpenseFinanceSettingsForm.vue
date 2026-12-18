<script setup lang="ts">
import type { HrExpenseFinanceSettings, HrExpenseFinanceSettingsPatch } from '@liwan/contracts'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { NO_RECORD, withCurrent, type FinanceChoice } from '@/utils/payrollFinanceSettings'
import { hrExpenseErrorMessage } from '@/utils/hrExpenses'

// The accounting mapping of expenses: the journal the claim entries go to, the employee payable account the claimant
// is owed through, and the custody account the issued money sits in. It exists only when the finance bridge answers,
// saves only what changed, and only for `finance.setup.manage`; the pickers are filled from the finance lookups the user
// may read. It saves with the revision of the settings row the manager read, shared with the policy card: a save after
// someone else's answers 409, keeps the draft and locks the card until the mapping is reloaded.
const props = defineProps<{
  settings: HrExpenseFinanceSettings
  canEdit: boolean
  /** The general journals and the accounts, each null when the user cannot read them. */
  journals: FinanceChoice[] | null
  accounts: FinanceChoice[] | null
  reloadSettings: () => Promise<HrExpenseFinanceSettings>
}>()

const { t, te } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: saveSettings } = usePatchHrExpenseFinanceSettings()

interface Draft { journal: string; payable: string; custody: string }
const pickerValue = (record: { id: number } | null) => record ? String(record.id) : NO_RECORD
const recordId = (value: string) => value === NO_RECORD ? null : Number(value)
const read = (settings: HrExpenseFinanceSettings): Draft => ({
  journal: pickerValue(settings.journal),
  payable: pickerValue(settings.employee_payable_account),
  custody: pickerValue(settings.custody_account),
})
const refused = ref<unknown>(null)
const { draft, state, save, revert, reload } = useSettingsForm<HrExpenseFinanceSettings, Draft>({
  source: () => props.settings,
  read,
  save: async (values, latest) => {
    refused.value = null
    const before = read(latest)
    const changes: Partial<HrExpenseFinanceSettingsPatch> = {}
    if (values.journal !== before.journal) changes.journal_id = recordId(values.journal)
    if (values.payable !== before.payable) changes.employee_payable_account_id = recordId(values.payable)
    if (values.custody !== before.custody) changes.custody_account_id = recordId(values.custody)
    if (!Object.keys(changes).length) return latest
    try {
      return await saveSettings({ ...changes, revision: latest.revision })
    } catch (error) {
      refused.value = error
      throw error
    }
  },
  reload: () => props.reloadSettings(),
})
const disabled = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading || state.value.conflict)

const none = { value: NO_RECORD, label: t('hrExpenses.financeSettings.none') }
const items = (choices: FinanceChoice[], current: { id: number; name: string } | null) => [none, ...withCurrent(choices, current).map(choice => ({ value: String(choice.id), label: choice.code ? `${choice.code} ${choice.name}` : choice.name }))]
const readOnly = (record: { name: string } | null) => record?.name ?? t('hrExpenses.financeSettings.notSet')
const refusal = computed(() => refused.value && !state.value.conflict ? hrExpenseErrorMessage(refused.value, t, te) : undefined)
const submit = () => {
  if (disabled.value) return
  return save()
}
</script>

<template>
  <SharedSettingsCard id="expense-finance" v-bind="state" :title="t('hrExpenses.financeSettings.title')" :description="t('hrExpenses.financeSettings.hint')" :can-edit="canEdit" data-testid="hr-expense-finance-form" @save="submit" @revert="revert" @reload="reload">
    <UAlert v-if="refusal" role="alert" color="error" variant="subtle" :title="refusal" />
    <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
      <UFormField :label="t('hrExpenses.financeSettings.journal')" name="expense-finance-journal">
        <USelect v-if="journals" id="expense-finance-journal" v-model="draft.journal" class="w-full" :items="items(journals, settings.journal)" :disabled="disabled" data-testid="hr-expense-finance-journal" />
        <UInput v-else id="expense-finance-journal" class="w-full" :model-value="readOnly(settings.journal)" readonly disabled />
      </UFormField>
      <UFormField :label="t('hrExpenses.financeSettings.payable')" name="expense-finance-payable" :help="t('hrExpenses.financeSettings.payableHint')">
        <USelect v-if="accounts" id="expense-finance-payable" v-model="draft.payable" class="w-full" :items="items(accounts, settings.employee_payable_account)" :disabled="disabled" data-testid="hr-expense-finance-payable" />
        <UInput v-else id="expense-finance-payable" class="w-full" :model-value="readOnly(settings.employee_payable_account)" readonly disabled />
      </UFormField>
      <UFormField :label="t('hrExpenses.financeSettings.custody')" name="expense-finance-custody" :help="t('hrExpenses.financeSettings.custodyHint')">
        <USelect v-if="accounts" id="expense-finance-custody" v-model="draft.custody" class="w-full" :items="items(accounts, settings.custody_account)" :disabled="disabled" data-testid="hr-expense-finance-custody" />
        <UInput v-else id="expense-finance-custody" class="w-full" :model-value="readOnly(settings.custody_account)" readonly disabled />
      </UFormField>
    </div>
  </SharedSettingsCard>
</template>
