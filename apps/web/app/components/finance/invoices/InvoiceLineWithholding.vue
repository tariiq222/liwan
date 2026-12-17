<script setup lang="ts">
import type { FinanceInvoiceWithholdingOption, FinanceVendorWithholding, FinanceWithholdingCategory, FinanceWithholdingKind } from '@liwan/contracts'
import { WITHHOLDING_KINDS, withholdingCategories, withholdingOption, type WithholdingLineState } from './invoiceWithholding'

// The withholding prompt of one service line of a non-resident vendor's bill: the category, then who bears the tax. The
// chosen tax is a tax of the line (the parent writes it into the line's tax ids); no rate or amount is computed here.
const props = defineProps<{
  options: readonly FinanceInvoiceWithholdingOption[]
  mode: FinanceVendorWithholding
  state: WithholdingLineState
  /** The offered tax the line carries now; null for none. */
  selected: FinanceInvoiceWithholdingOption | null
  index: number
  disabled?: boolean
  /** Whether the caller can open the taxes list to activate an archived tax. */
  canReadTaxes: boolean
  /** The server's refusal of this line's taxes, shown at the control. */
  error?: string
  /**
   * True while the answer the control waits for has not arrived: it stays in place, keeps keyboard focus and is marked
   * `aria-disabled`, and input is ignored (a disabled control would drop focus while the user is on it).
   */
  updating?: boolean
}>()
const emit = defineEmits<{ select: [option: FinanceInvoiceWithholdingOption | null] }>()
const { t } = useI18n()
const NONE = 'none'

const categories = computed(() => withholdingCategories(props.options))
const category = ref<FinanceWithholdingCategory | null>(props.selected?.category ?? null)
watch(() => props.selected, (option) => {
  if (option) category.value = option.category
})

const categoryItems = computed(() => [
  { value: NONE, label: t('financeDocuments.withholding.none') },
  ...categories.value.map((value) => {
    const rate = props.options.find(option => option.category === value)?.rate
    return { value, label: `${t(`financeDocuments.withholding.categories.${value}`)}${rate === undefined ? '' : ` (${t('financeDocuments.withholding.rate', { rate })})`}` }
  }),
])

function pickCategory(value: unknown) {
  if (props.updating) return
  const next = value === NONE || !value ? null : value as FinanceWithholdingCategory
  category.value = next
  // The deducted tax is the default of a category; an unavailable one leaves the choice to the user.
  const deducted = next ? withholdingOption(props.options, next, 'D') : null
  emit('select', deducted?.active ? deducted : null)
}

const kindCards = computed(() => WITHHOLDING_KINDS.map((kind: FinanceWithholdingKind) => {
  const option = category.value ? withholdingOption(props.options, category.value, kind) : null
  const usable = !!option?.active || (!!option && option.tax.id === props.selected?.tax.id)
  return {
    value: kind,
    label: t(`financeDocuments.withholding.${kind === 'D' ? 'deducted' : 'gross'}`),
    description: t(`financeDocuments.withholding.${kind === 'D' ? 'deductedHint' : 'grossHint'}`),
    disabled: !usable,
    ...(usable ? {} : { disabledReason: t(props.canReadTaxes ? 'financeDocuments.withholding.unavailable' : 'financeDocuments.withholding.unavailableNoRight') }),
  }
}))

function pickKind(value: string) {
  if (!category.value) return
  emit('select', withholdingOption(props.options, category.value, value as FinanceWithholdingKind))
}

const hasUnavailable = computed(() => kindCards.value.some(card => card.disabled))
const markMessage = computed(() => props.state === 'missing'
  ? t(props.mode === 'enforce' ? 'financeDocuments.withholding.missingRequired' : 'financeDocuments.withholding.missingSuggested')
  : '')
</script>

<template>
  <fieldset class="grid min-w-0 gap-3 rounded-card border border-default p-3" :data-testid="`finance-line-withholding-${index}`" :data-state="state" :aria-busy="updating ? 'true' : undefined">
    <legend class="px-1 text-sm font-medium text-highlighted">{{ t('financeDocuments.withholding.title') }}</legend>
    <UAlert
      v-if="markMessage"
      :color="mode === 'enforce' ? 'error' : 'warning'"
      variant="subtle"
      icon="i-lucide-triangle-alert"
      :title="markMessage"
      :data-testid="`finance-line-withholding-missing-${index}`"
    />
    <p v-else-if="state === 'open'" class="text-sm text-muted">{{ t('financeDocuments.withholding.hint') }}</p>
    <UFormField :label="t('financeDocuments.withholding.category')" :name="`finance-line-withholding-category-${index}`" :error="error">
      <USelect
        :model-value="category ?? NONE"
        :items="categoryItems"
        class="w-full"
        :disabled="disabled"
        :aria-disabled="updating ? 'true' : undefined"
        :aria-label="t('sharedLines.aria', { number: index + 1, field: t('financeDocuments.withholding.category') })"
        :data-testid="`finance-line-withholding-category-${index}`"
        @update:model-value="pickCategory"
      />
    </UFormField>
    <template v-if="category">
      <SharedOptionCards
        :model-value="selected?.kind"
        :options="kindCards"
        :disabled="disabled"
        :busy="updating"
        :label="t('financeDocuments.withholding.kind')"
        :data-testid="`finance-line-withholding-kind-${index}`"
        @update:model-value="pickKind"
      />
      <p v-if="!selected" class="text-sm text-muted" :data-testid="`finance-line-withholding-pick-${index}`">{{ t('financeDocuments.withholding.pickKind') }}</p>
      <UButton
        v-if="hasUnavailable && canReadTaxes"
        type="button"
        color="neutral"
        variant="outline"
        size="lg"
        icon="i-lucide-archive-restore"
        class="w-fit"
        :to="{ path: '/settings/apps/finance/taxes', query: { kind: 'purchase', archived: 'true' } }"
        :label="t('financeDocuments.withholding.openTaxes')"
        :data-testid="`finance-line-withholding-open-taxes-${index}`"
      />
    </template>
  </fieldset>
</template>
