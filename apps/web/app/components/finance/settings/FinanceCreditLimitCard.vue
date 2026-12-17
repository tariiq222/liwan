<script setup lang="ts">
import { FinanceCreditLimitModeSchema, FinanceCreditOpenChequesSchema, type FinanceCreditLimitMode, type FinanceCreditOpenCheques, type FinanceSettings, type FinanceSettingsPatch } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useSaveFinanceSettings } from '@/composables/finance/useFinanceSettings'
import { formatCreditLimitInput, parseCreditLimitInput, type CreditLimitAmountIssue } from '../creditLimitAmount'

// The company's customer credit-limit policy: off, warn or block on sales-order confirmation (invoices only ever warn),
// whether a received cheque stays in the exposure until the bank collects it, and the fallback limit customers follow
// unless a partner overrides it. `can_manage` alone governs editing; the approval flow's inherited-policy controls do not
// apply here. Each setting belongs to the company that owns the document and a new branch starts with a copy of its
// parent's; the counted cheques themselves are the customer's across the main company and its branches.
const props = defineProps<{
  settings: FinanceSettings
  currency: string
  canEdit: boolean
  reloadSettings: () => Promise<FinanceSettings>
}>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: save, isPending: saving } = useSaveFinanceSettings()

const ISSUE_KEYS: Record<CreditLimitAmountIssue, string> = {
  required: 'finance.settings.creditLimits.errors.amountRequired',
  invalid: 'finance.settings.creditLimits.errors.amountInvalid',
  tooLarge: 'finance.settings.creditLimits.errors.amountTooLarge',
}

const mode = ref<FinanceCreditLimitMode>(props.settings.credit_limit_mode)
const openCheques = ref<FinanceCreditOpenCheques>(props.settings.credit_open_cheques)
const amountText = ref(formatCreditLimitInput(props.settings.account_default_credit_limit))
// The values the draft was read from; a settings refresh that changed them locks the draft like a 409.
const baseline = ref({
  mode: props.settings.credit_limit_mode,
  openCheques: props.settings.credit_open_cheques,
  amount: props.settings.account_default_credit_limit,
})

const error = ref<unknown>(null)
const conflict = ref(false)
const reloading = ref(false)
const reloadFailed = ref(false)
const attempted = ref(false)
const fieldErrors = ref<Partial<Record<'credit_limit_mode' | 'credit_open_cheques' | 'account_default_credit_limit', string>>>({})

const locked = computed(() => !hydrated.value || !props.canEdit || saving.value || reloading.value)

const modeOptions = computed(() => FinanceCreditLimitModeSchema.options.map(value => ({
  value,
  label: t(`finance.settings.creditLimits.mode.options.${value}`),
  description: t(`finance.settings.creditLimits.mode.options.${value}Hint`),
})))

const openChequesOptions = computed(() => FinanceCreditOpenChequesSchema.options.map(value => ({
  value,
  label: t(`finance.settings.creditLimits.openCheques.options.${value}`),
  description: t(`finance.settings.creditLimits.openCheques.options.${value}Hint`),
})))

function syncFromSettings(next: FinanceSettings) {
  baseline.value = { mode: next.credit_limit_mode, openCheques: next.credit_open_cheques, amount: next.account_default_credit_limit }
  mode.value = next.credit_limit_mode
  openCheques.value = next.credit_open_cheques
  amountText.value = formatCreditLimitInput(next.account_default_credit_limit)
  attempted.value = false
  fieldErrors.value = {}
}

const parsedAmount = computed(() => parseCreditLimitInput(amountText.value))
const dirty = computed(() => {
  if (!props.canEdit) return false
  if (typeof parsedAmount.value === 'string') return true
  return mode.value !== props.settings.credit_limit_mode
    || openCheques.value !== props.settings.credit_open_cheques
    || parsedAmount.value !== props.settings.account_default_credit_limit
})

// A refetch (or another card's save) may bring newer settings: an untouched draft follows them, while a draft whose
// own fields changed elsewhere locks and asks to reload first so a stale value never overwrites the newer one.
watch(() => props.settings, (next) => {
  if (!next || saving.value || reloading.value) return
  if (!dirty.value) {
    syncFromSettings(next)
    conflict.value = false
    error.value = null
    return
  }
  if (
    next.credit_limit_mode !== baseline.value.mode
    || next.credit_open_cheques !== baseline.value.openCheques
    || next.account_default_credit_limit !== baseline.value.amount
  ) {
    conflict.value = true
    error.value = new ApiError(409, 'conflict', t('app.settingsConflict'))
  }
})

const message = computed(() => {
  if (!error.value) return ''
  return conflict.value ? t('app.settingsConflict') : saveErrorMessage(error.value, t('errors.generic'), t('errors.saveUncertain'))
})

async function focusAmount() {
  await nextTick()
  document.querySelector<HTMLElement>('[data-testid="finance-credit-limit-default"] input')?.focus()
}

function chooseMode(value: string) {
  if (locked.value) return
  mode.value = value as FinanceCreditLimitMode
  delete fieldErrors.value.credit_limit_mode
}

function chooseOpenCheques(value: string) {
  if (locked.value) return
  openCheques.value = value as FinanceCreditOpenCheques
  delete fieldErrors.value.credit_open_cheques
}

function revert() {
  syncFromSettings(props.settings)
  error.value = null
  conflict.value = false
}

async function reload() {
  reloading.value = true
  reloadFailed.value = false
  try {
    const fresh = await props.reloadSettings()
    syncFromSettings(fresh)
    error.value = null
    conflict.value = false
  } catch {
    reloadFailed.value = true
  } finally {
    reloading.value = false
  }
}

function buildPatch(amount: number): FinanceSettingsPatch | null {
  const changed: {
    credit_limit_mode?: FinanceCreditLimitMode
    credit_open_cheques?: FinanceCreditOpenCheques
    account_default_credit_limit?: number
  } = {}
  if (mode.value !== props.settings.credit_limit_mode) changed.credit_limit_mode = mode.value
  if (openCheques.value !== props.settings.credit_open_cheques) changed.credit_open_cheques = openCheques.value
  if (amount !== props.settings.account_default_credit_limit) changed.account_default_credit_limit = amount
  if (Object.keys(changed).length === 0) return null
  return { ...changed, revision: props.settings.revision, effective_source_revision: props.settings.effective_source_revision }
}

async function saveChanges() {
  if (locked.value || !props.canEdit || saving.value || reloading.value) return
  attempted.value = true
  fieldErrors.value = {}
  error.value = null
  conflict.value = false
  if (typeof parsedAmount.value === 'string') {
    fieldErrors.value.account_default_credit_limit = t(ISSUE_KEYS[parsedAmount.value])
    await focusAmount()
    return
  }
  const patch = buildPatch(parsedAmount.value)
  if (!patch) return
  try {
    const saved = await save(patch)
    syncFromSettings(saved)
    error.value = null
    conflict.value = false
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 409 && cause.code === 'conflict') {
      conflict.value = true
      error.value = cause
      return
    }
    error.value = cause
    if (cause instanceof ApiError && cause.status === 422 && (cause.field === 'credit_limit_mode' || cause.field === 'credit_open_cheques' || cause.field === 'account_default_credit_limit')) {
      fieldErrors.value[cause.field] = t(cause.field === 'account_default_credit_limit'
        ? 'finance.settings.creditLimits.errors.amountInvalid'
        : 'finance.settings.creditLimits.errors.modeInvalid')
    }
  }
}
</script>

<template>
  <SharedSettingsCard
    id="credit-limits"
    :title="t('finance.settings.creditLimits.title')"
    :description="t('finance.settings.creditLimits.hint')"
    :can-edit="canEdit"
    :dirty="dirty"
    :saving="saving"
    :reloading="reloading"
    :conflict="conflict"
    :reload-failed="reloadFailed"
    :message="message"
    data-testid="finance-credit-limit-card"
    @save="saveChanges"
    @revert="revert"
    @reload="reload"
  >
    <UAlert
      v-if="!canEdit"
      color="info"
      variant="subtle"
      icon="i-lucide-lock"
      :title="t('finance.settings.creditLimits.readOnly')"
      data-testid="finance-credit-limit-readonly"
    />

    <UFormField
      name="credit_limit_mode"
      :label="t('finance.settings.creditLimits.mode.label')"
      :description="t('finance.settings.creditLimits.mode.hint')"
      :error="fieldErrors.credit_limit_mode"
    >
      <div data-testid="finance-credit-limit-mode">
        <SharedOptionCards
          :model-value="mode"
          :options="modeOptions"
          :disabled="locked"
          :label="t('finance.settings.creditLimits.mode.label')"
          @update:model-value="chooseMode"
        />
      </div>
    </UFormField>

    <UFormField
      name="credit_open_cheques"
      :label="t('finance.settings.creditLimits.openCheques.label')"
      :description="t('finance.settings.creditLimits.openCheques.hint')"
      :error="fieldErrors.credit_open_cheques"
    >
      <div data-testid="finance-credit-open-cheques">
        <SharedOptionCards
          :model-value="openCheques"
          :options="openChequesOptions"
          :disabled="locked"
          :label="t('finance.settings.creditLimits.openCheques.label')"
          @update:model-value="chooseOpenCheques"
        />
      </div>
    </UFormField>

    <div class="liwan-auto-grid" data-testid="finance-credit-limit-default">
      <SharedMoneyField
        v-model="amountText"
        name="account_default_credit_limit"
        :label="t('finance.settings.creditLimits.default.label')"
        :unit="currency"
        :help="t('finance.settings.creditLimits.default.hint')"
        :error="fieldErrors.account_default_credit_limit"
        :submitted="attempted"
        :disabled="locked"
        required
      />
    </div>

    <UAlert
      color="info"
      variant="subtle"
      icon="i-lucide-git-branch"
      :title="t('finance.settings.creditLimits.scopeNoteTitle')"
      :description="t('finance.settings.creditLimits.scopeNote')"
      data-testid="finance-credit-limit-scope-note"
    />
    <UAlert
      color="info"
      variant="subtle"
      icon="i-lucide-info"
      :title="t('finance.settings.creditLimits.documentsNoteTitle')"
      :description="t('finance.settings.creditLimits.documentsNote')"
      data-testid="finance-credit-limit-documents-note"
    />
  </SharedSettingsCard>
</template>
