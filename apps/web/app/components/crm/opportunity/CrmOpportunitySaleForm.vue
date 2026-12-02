<script setup lang="ts">
import type { CrmPackage } from '@liwan/contracts'
import { derivedDiscountPercent, formatPrice } from '@/utils/crmOpportunity'
import { useCrmTerms } from '@/composables/crm/useCrmTerms'

export interface CrmSaleDraft { package_id: number | null; final_price: number | null }

// The sale fields shared by the call form (a sold outcome) and the sale action: the package, the final price
// (filled from the package price) and the discount, which is worked out from the two prices and only shown.
const props = defineProps<{ packages: CrmPackage[]; modelValue: CrmSaleDraft; disabled?: boolean; showErrors?: boolean; compact?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: CrmSaleDraft] }>()
const { t } = useI18n()
const { term } = useCrmTerms()
const selected = computed(() => props.packages.find(item => item.id === props.modelValue.package_id) ?? null)
const items = computed(() => props.packages.map(item => ({ value: item.id, label: `${item.name} (${item.price})` })))
const discount = computed(() => (selected.value && props.modelValue.final_price !== null ? derivedDiscountPercent(selected.value.price, props.modelValue.final_price) : 0))
const packageLabel = computed(() => term('package', 'one'))
// The company's words are lowercase in English («plan»); a label starts with a capital.
const packageTitle = computed(() => packageLabel.value.charAt(0).toLocaleUpperCase() + packageLabel.value.slice(1))

function parseMoney(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const value = Number(trimmed)
  return Number.isFinite(value) && value >= 0 ? value : null
}

const priceInput = ref(props.modelValue.final_price === null ? '' : String(props.modelValue.final_price))
watch(() => props.modelValue.final_price, (next) => {
  if (parseMoney(priceInput.value) === next) return
  priceInput.value = next === null ? '' : String(next)
})
const priceError = computed(() => (props.showErrors && props.modelValue.final_price === null ? t('crm.opportunities.sale.priceRequired') : undefined))

function choose(value: unknown) {
  const next = props.packages.find(item => item.id === value)
  priceInput.value = next ? String(next.price) : ''
  emit('update:modelValue', { package_id: next?.id ?? null, final_price: next?.price ?? null })
}
function onPriceInput(raw: string) {
  priceInput.value = raw
  emit('update:modelValue', { ...props.modelValue, final_price: parseMoney(raw) })
}
</script>

<template>
  <div class="grid gap-4" data-testid="crm-sale-form">
    <UFormField :label="packageTitle" name="sale-package" required :error="showErrors && !modelValue.package_id ? t('crm.opportunities.sale.packageRequired', { term: packageLabel }) : undefined">
      <USelect id="sale-package" class="w-full" :model-value="modelValue.package_id ?? undefined" :items="items" :placeholder="t('crm.opportunities.sale.packagePlaceholder')" :disabled="disabled" @update:model-value="choose" />
    </UFormField>
    <div v-if="compact" class="grid gap-1.5">
      <SharedMoneyField
        :model-value="priceInput"
        :label="t('crm.opportunities.sale.finalPrice')"
        name="sale-final-price"
        required
        :error="priceError"
        :submitted="showErrors"
        :disabled="disabled || !selected"
        @update:model-value="onPriceInput"
      />
      <p v-if="selected" class="text-xs text-muted tabular-nums" data-testid="crm-sale-summary">
        {{ t('crm.opportunities.sale.listPrice', { term: packageTitle }) }}: <bdi dir="ltr">{{ formatPrice(selected.price) }}</bdi> · {{ t('crm.opportunities.sale.discount') }}: <bdi dir="ltr">{{ discount }}%</bdi>
      </p>
    </div>
    <div v-else class="liwan-auto-grid gap-4">
      <UFormField :label="t('crm.opportunities.sale.listPrice', { term: packageTitle })" name="sale-list-price">
        <UInput id="sale-list-price" dir="ltr" class="w-full tabular-nums" :model-value="selected ? formatPrice(selected.price) : ''" readonly disabled />
      </UFormField>
      <SharedMoneyField
        :model-value="priceInput"
        :label="t('crm.opportunities.sale.finalPrice')"
        name="sale-final-price"
        required
        :error="priceError"
        :submitted="showErrors"
        :disabled="disabled || !selected"
        @update:model-value="onPriceInput"
      />
      <UFormField :label="t('crm.opportunities.sale.discount')" name="sale-discount" :help="t('crm.opportunities.sale.discountHint')">
        <UInput id="sale-discount" dir="ltr" class="w-full tabular-nums" :model-value="`${discount}%`" readonly disabled data-testid="crm-sale-discount" />
      </UFormField>
    </div>
  </div>
</template>
