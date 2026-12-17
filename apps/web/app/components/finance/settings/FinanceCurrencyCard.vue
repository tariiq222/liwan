<script setup lang="ts">
import { FinanceFxRevaluationMethodSchema, FinanceFxReversalSchema, type FinanceFxRevaluationMethod, type FinanceFxReversal, type FinanceSettings } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useSaveFinanceSettings } from '@/composables/finance/useFinanceSettings'
import { CURRENCIES_PATH, FISCAL_SETUP_TO, FX_REVALUATIONS_PATH } from '@/components/finance/currency/currencyModel'

// The company's revaluation policies (shown while the multi-currency section is on): which foreign amounts a run revalues
// and whether its entry is reversed the next day. Both apply to the next run only; posted runs keep their own snapshot.
const props = defineProps<{ settings: FinanceSettings; canEdit: boolean; reloadSettings: () => Promise<FinanceSettings> }>()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const { mutateAsync: save, isPending } = useSaveFinanceSettings()
const message = ref('')

const locked = computed(() => !hydrated.value || !props.canEdit || isPending.value)
const methodItems = computed(() => FinanceFxRevaluationMethodSchema.options.map(value => ({ value, label: t(`finance.sections.currency.method.options.${value}`) })))
const reversalItems = computed(() => FinanceFxReversalSchema.options.map(value => ({ value, label: t(`finance.sections.currency.reversal.options.${value}`) })))
const links = computed(() => [
  ...(can('finance.currency.read') ? [
    { value: 'rates', label: t('finance.sections.currency.links.rates'), to: CURRENCIES_PATH },
    { value: 'runs', label: t('finance.sections.currency.links.runs'), to: FX_REVALUATIONS_PATH },
  ] : []),
  { value: 'accounts', label: t('finance.sections.currency.links.accounts'), to: FISCAL_SETUP_TO },
])

// Each choice saves at the revision the page read; the saved value stays in view until the server confirms the write.
async function choose(change: { fx_revaluation_method: FinanceFxRevaluationMethod } | { fx_reversal: FinanceFxReversal }) {
  const unchanged = 'fx_revaluation_method' in change
    ? change.fx_revaluation_method === props.settings.fx_revaluation_method
    : change.fx_reversal === props.settings.fx_reversal
  if (locked.value || unchanged) return
  message.value = ''
  try {
    await save({ ...change, revision: props.settings.revision })
  } catch (error) {
    if (error instanceof ApiError && error.status === 409 && error.code === 'conflict') {
      message.value = t('app.settingsConflict')
      await props.reloadSettings().catch(() => { message.value = t('errors.generic') })
    } else {
      message.value = saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))
    }
  }
}
</script>

<template>
  <SharedSettingsList id="currency" :title="t('finance.sections.currency.title')" :description="t('finance.sections.currency.hint')" :can-edit="canEdit" :message="message" data-testid="finance-currency-settings">
    <li>
      <SharedSettingRow :label="t('finance.sections.currency.method.label')" :description="t(`finance.sections.currency.method.options.${settings.fx_revaluation_method}Hint`)">
        <USelect :model-value="settings.fx_revaluation_method" :items="methodItems" class="w-64 max-w-full" :disabled="locked" :loading="isPending" :aria-label="t('finance.sections.currency.method.label')" data-testid="finance-fx-method-select" @update:model-value="value => choose({ fx_revaluation_method: value })" />
      </SharedSettingRow>
    </li>
    <li>
      <SharedSettingRow :label="t('finance.sections.currency.reversal.label')" :description="t(`finance.sections.currency.reversal.options.${settings.fx_reversal}Hint`)">
        <USelect :model-value="settings.fx_reversal" :items="reversalItems" class="w-64 max-w-full" :disabled="locked" :loading="isPending" :aria-label="t('finance.sections.currency.reversal.label')" data-testid="finance-fx-reversal-select" @update:model-value="value => choose({ fx_reversal: value })" />
      </SharedSettingRow>
    </li>
    <li>
      <SharedSettingRow :label="t('finance.sections.currency.links.label')" :description="t('finance.sections.currency.links.hint')">
        <SharedSegmentedControl class="flex-wrap" mode="actions" :label="t('finance.sections.currency.links.label')" :items="links" />
      </SharedSettingRow>
    </li>
  </SharedSettingsList>
</template>
