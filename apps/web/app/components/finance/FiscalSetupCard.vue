<script setup lang="ts">
import type { FinanceAccount, FinanceSetup } from '@liwan/contracts'
import AccountPicker from '@/components/finance/AccountPicker.vue'
import { ApiError } from '@/composables/useApi'
import { useFinanceGeneralJournals } from '@/composables/finance/useFinanceEntries'
import { useFinanceSetupScope, useSaveFinanceFiscal } from '@/composables/finance/useFinanceSetup'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import {
  FINANCE_FISCAL_LOCK_FIELDS,
  financeFiscalDelta,
  financeFiscalDraftFromValues,
  financeFiscalFieldError,
  financeFiscalIssues,
  financeFiscalSaveMessage,
  isFinanceContextChanged,
  sameFinanceSetupScope,
  type FinanceFiscalDraft,
  type FinanceFiscalField,
  type FinanceSetupScope,
} from '@/composables/finance/financeFiscalSetup'

// The fiscal year and lock dates of the current company. `scope` is the identity the setup was read for: the write states
// it as a precondition, and the page mounts the card again for another identity, so a draft never moves to one. A draft that
// breaks a rule sends nothing and says which field; the server's refusal keeps the draft. `multiCurrency`: the tenant's
// multi-currency section is on, so the exchange journal and the gain and loss accounts are shown.
const props = defineProps<{ setup: FinanceSetup; scope: FinanceSetupScope; canEdit: boolean; contextChanged: boolean; multiCurrency: boolean; reloadSetup: () => Promise<FinanceSetup> }>()
// `contextChanged`: the server refused a write because the company or sign-in changed. The page owns the notice, since it
// mounts a new card for the new identity. `saved` clears it.
const emit = defineEmits<{ contextChanged: []; saved: [] }>()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
// The picker searches the chart of accounts; without that read the saved account is shown, not editable.
const canPickAccount = computed(() => can('finance.accounts.read'))
// The exchange journal is a general journal; without the journals read the saved one is shown, not editable.
const canPickJournal = computed(() => can('finance.journals.read'))
const journals = useFinanceGeneralJournals(() => props.multiCurrency && canPickJournal.value)
const NO_JOURNAL = 'none'
const journalItems = computed(() => {
  const saved = props.setup.fiscal.currency_exchange_journal
  const rows = (journals.data.value?.items ?? []).map(journal => ({ value: String(journal.id), label: journal.name }))
  const kept = saved && !rows.some(row => row.value === String(saved.id)) ? [{ value: String(saved.id), label: saved.name }] : []
  return [{ value: NO_JOURNAL, label: t('finance.setup.fiscal.exchangeNone') }, ...kept, ...rows]
})
const journalChoice = computed({
  get: () => draft.value.currency_exchange_journal_id === null ? NO_JOURNAL : String(draft.value.currency_exchange_journal_id),
  set: (value: string) => { draft.value.currency_exchange_journal_id = value === NO_JOURNAL ? null : Number(value) },
})
// The gain account is an income account and the loss account an expense account (the server checks the same groups).
const EXCHANGE_ACCOUNTS = {
  income_currency_exchange_account_id: { saved: 'income_currency_exchange_account', types: ['income', 'income_other'] },
  expense_currency_exchange_account_id: { saved: 'expense_currency_exchange_account', types: ['expense', 'expense_other'] },
} as const satisfies Record<string, { saved: keyof FinanceSetup['fiscal']; types: readonly FinanceAccount['account_type'][] }>
type ExchangeAccountField = keyof typeof EXCHANGE_ACCOUNTS
const exchangeAccountFields = Object.keys(EXCHANGE_ACCOUNTS) as ExchangeAccountField[]
const savedName = (field: ExchangeAccountField) => props.setup.fiscal[EXCHANGE_ACCOUNTS[field].saved]?.name
const allowAccount = (field: ExchangeAccountField) => (account: FinanceAccount) => (EXCHANGE_ACCOUNTS[field].types as readonly string[]).includes(account.account_type)
const toast = useToast()
const { mutateAsync: saveFiscal } = useSaveFinanceFiscal()
const { read: readScope } = useFinanceSetupScope()

const attempted = ref(false)
const refused = ref<unknown>(null)
let identityChanged = false

const { draft, state, save, revert, reload } = useSettingsForm<FinanceSetup, FinanceFiscalDraft>({
  source: () => props.setup,
  read: setup => financeFiscalDraftFromValues(setup.fiscal),
  save: async (values, latest) => {
    refused.value = null
    const delta = financeFiscalDelta(values, financeFiscalDraftFromValues(latest.fiscal))
    if (!delta) return latest
    try {
      const saved = await saveFiscal({ delta, scope: props.scope })
      // An answer for an identity the screen has left is another screen's outcome: it is not reported here.
      if (!sameFinanceSetupScope(props.scope, readScope())) return latest
      attempted.value = false
      emit('saved')
      toast.add({ title: t('finance.setup.fiscal.saved'), color: 'success' })
      return saved
    } catch (error) {
      refused.value = error
      identityChanged = isFinanceContextChanged(error)
      throw error instanceof ApiError ? new ApiError(error.status, error.code, financeFiscalSaveMessage(error, t), error.field, error.details) : error
    }
  },
  reload: () => props.reloadSetup(),
})

const baseline = computed(() => financeFiscalDraftFromValues(props.setup.fiscal))
const issues = computed(() => financeFiscalIssues(draft.value, baseline.value))
const issuesByField = computed(() => new Map(issues.value.map(issue => [issue.field, issue.code])))
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading)

/** The message under one field: what the server refused, or what this draft breaks once a save was tried. */
function fieldMessage(field: FinanceFiscalField) {
  const serverMessage = financeFiscalFieldError(refused.value, field, t)
  if (serverMessage) return serverMessage
  if (!attempted.value) return undefined
  const code = issuesByField.value.get(field)
  return code ? t(`finance.setup.fiscal.errors.${code}`) : undefined
}

const FIELD_LABELS: Partial<Record<FinanceFiscalField, string>> = { fiscalyear_last_day: 'yearEndDay', fiscalyear_last_month: 'yearEndMonth' }
const fieldLabel = (field: FinanceFiscalField) => t(`finance.setup.fiscal.${FIELD_LABELS[field] ?? field}`)

/** The summary of several broken rules: one linked line per invalid control, next to the field messages. */
const summary = computed(() => attempted.value && issues.value.length > 1
  ? issues.value.map(issue => ({ field: issue.field, label: fieldLabel(issue.field), message: t(`finance.setup.fiscal.errors.${issue.code}`) }))
  : [])

function focusField(field: FinanceFiscalField) {
  document.getElementById(`finance-fiscal-${field}`)?.focus()
}

async function submit() {
  attempted.value = true
  refused.value = null
  const first = issues.value[0]
  if (!first) {
    await save()
    // The draft belongs to an identity the server no longer accepts: drop it and read again under the current one.
    if (identityChanged) {
      identityChanged = false
      undo()
      emit('contextChanged')
    }
    return
  }
  await nextTick()
  focusField(first.field)
}

function undo() {
  attempted.value = false
  refused.value = null
  revert()
}

// A save in flight owns the screen: leaving now would abandon a request whose outcome is unknown, and the shared draft
// guard must not be taken as permission to walk away from it.
onBeforeRouteLeave(() => !state.value.saving)

const monthOptions = computed(() => Array.from({ length: 12 }, (_, index) => ({
  value: String(index + 1),
  label: new Intl.DateTimeFormat(locale.value, { month: 'long' }).format(new Date(2000, index, 1)),
})))
</script>

<template>
  <SharedSettingsCard
    id="setup-fiscal"
    v-bind="state"
    :title="t('finance.setup.fiscal.title')"
    :description="`${t('finance.setup.fiscal.scopeHint')} ${t('finance.setup.fiscal.locksHint')}`"
    :can-edit="canEdit"
    data-testid="finance-setup-fiscal"
    @save="submit"
    @revert="undo"
    @reload="reload"
  >
    <UAlert v-if="contextChanged" role="alert" color="error" variant="subtle" :description="t('finance.setup.fiscal.errors.request_context_changed')" />
    <UAlert v-if="summary.length" role="alert" color="error" variant="subtle" :title="t('finance.setup.fiscal.errorSummary')" data-testid="finance-fiscal-error-summary">
      <template #description>
        <ul class="grid gap-1">
          <li v-for="item in summary" :key="item.field">
            <a :href="`#finance-fiscal-${item.field}`" class="underline" @click.prevent="focusField(item.field)">{{ item.label }}: {{ item.message }}</a>
          </li>
        </ul>
      </template>
    </UAlert>
    <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
    <UFormField :label="t('finance.setup.fiscal.yearEndDay')" name="finance-fiscal-fiscalyear_last_day" :help="t('finance.setup.fiscal.yearEndHint')" :error="fieldMessage('fiscalyear_last_day')">
      <UInput id="finance-fiscal-fiscalyear_last_day" v-model="draft.fiscalyear_last_day" class="w-full" dir="ltr" inputmode="numeric" :disabled="locked" />
    </UFormField>
    <UFormField :label="t('finance.setup.fiscal.yearEndMonth')" name="finance-fiscal-fiscalyear_last_month" :error="fieldMessage('fiscalyear_last_month')">
      <USelect id="finance-fiscal-fiscalyear_last_month" v-model="draft.fiscalyear_last_month" class="w-full" :items="monthOptions" :disabled="locked" />
    </UFormField>
    <UFormField
      v-for="field in FINANCE_FISCAL_LOCK_FIELDS"
      :key="field"
      :label="t(`finance.setup.fiscal.${field}`)"
      :name="`finance-fiscal-${field}`"
      :error="fieldMessage(field)"
    >
      <SharedDateField
        :id="`finance-fiscal-${field}`"
        v-model="draft[field]"
        :disabled="locked"
        :aria-label="t(`finance.setup.fiscal.${field}`)"
      />
    </UFormField>
    <UFormField :label="t('finance.setup.fiscal.transfer_account_id')" name="finance-fiscal-transfer_account_id" :help="t(canPickAccount ? 'finance.setup.fiscal.transferAccountHint' : 'finance.setup.fiscal.transferAccountReadOnly')" :error="fieldMessage('transfer_account_id')">
      <UInput v-if="!canPickAccount" id="finance-fiscal-transfer_account_id" class="w-full" disabled :model-value="setup.fiscal.transfer_account?.name ?? ''" :aria-label="t('finance.setup.fiscal.transfer_account_id')" />
      <AccountPicker
        v-else
        id="finance-fiscal-transfer_account_id"
        v-model="draft.transfer_account_id"
        account-type="asset_current"
        reconcile
        :selected-label="setup.fiscal.transfer_account?.name"
        :placeholder="t('finance.setup.fiscal.transferAccountPlaceholder')"
        :invalid="!!fieldMessage('transfer_account_id')"
        :disabled="locked"
        :aria-label="t('finance.setup.fiscal.transfer_account_id')"
      />
    </UFormField>
    <template v-if="multiCurrency">
      <UFormField :label="t('finance.setup.fiscal.currency_exchange_journal_id')" name="finance-fiscal-currency_exchange_journal_id" :help="t(canPickJournal ? 'finance.setup.fiscal.exchangeHint' : 'finance.setup.fiscal.exchangeReadOnly')" :error="fieldMessage('currency_exchange_journal_id')">
        <UInput v-if="!canPickJournal" id="finance-fiscal-currency_exchange_journal_id" class="w-full" disabled :model-value="setup.fiscal.currency_exchange_journal?.name ?? ''" :aria-label="t('finance.setup.fiscal.currency_exchange_journal_id')" />
        <USelect v-else id="finance-fiscal-currency_exchange_journal_id" v-model="journalChoice" class="w-full" :items="journalItems" :loading="journals.isFetching.value" :disabled="locked" :aria-label="t('finance.setup.fiscal.currency_exchange_journal_id')" data-testid="finance-fiscal-exchange-journal" />
      </UFormField>
      <UFormField v-for="field in exchangeAccountFields" :key="field" :label="t(`finance.setup.fiscal.${field}`)" :name="`finance-fiscal-${field}`" :help="t(canPickAccount ? 'finance.setup.fiscal.exchangeHint' : 'finance.setup.fiscal.exchangeReadOnly')" :error="fieldMessage(field)">
        <UInput v-if="!canPickAccount" :id="`finance-fiscal-${field}`" class="w-full" disabled :model-value="savedName(field) ?? ''" :aria-label="t(`finance.setup.fiscal.${field}`)" />
        <AccountPicker
          v-else
          :id="`finance-fiscal-${field}`"
          v-model="draft[field]"
          :allow="allowAccount(field)"
          :selected-label="savedName(field)"
          :placeholder="t('finance.setup.fiscal.exchangeAccountPlaceholder')"
          :invalid="!!fieldMessage(field)"
          :disabled="locked"
          :aria-label="t(`finance.setup.fiscal.${field}`)"
        />
      </UFormField>
    </template>
    </div>
  </SharedSettingsCard>
</template>
