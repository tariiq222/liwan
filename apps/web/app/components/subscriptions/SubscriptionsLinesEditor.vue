<script setup lang="ts">
import { newSubscriptionLine, withPickedSubscriptionProduct, type SubscriptionLineDraft, type SubscriptionLineErrors } from '@/composables/subscriptions/subscriptionsDraft'
import type { LineEditorProduct } from '@/components/shared/form/lineEditor'
import { formatCurrency } from '@/utils/formatCurrency'

// The lines of a subscription: a product, a quantity, the agreed price per unit for one cycle (blank takes the product's
// own price) and, optionally, the last free day of a trial. It is the shared line editor with its price column left to
// this editor, because a line here has no discount and no tax of its own. The page owns the draft and its validation.
const lines = defineModel<SubscriptionLineDraft[]>({ required: true })
const props = defineProps<{ errors: SubscriptionLineErrors; disabled?: boolean }>()
const { t, locale } = useI18n()

const messages = computed(() => lines.value.map((_, index) => {
  const problems = props.errors[index] ?? {}
  return {
    ...(problems.product ? { product: t('subscriptions.lines.errors.product') } : {}),
    ...(problems.duplicate ? { product: t('subscriptions.lines.errors.duplicate') } : {}),
    ...(problems.quantity ? { quantity: t('subscriptions.lines.errors.quantity') } : {}),
  }
}))
const listPrice = (line: SubscriptionLineDraft) => line.listPrice !== null && line.currency ? formatCurrency(line.listPrice, line.currency, locale.value) : undefined
const pick = (index: number, product: LineEditorProduct | null) => { lines.value = lines.value.map((line, at) => at === index ? withPickedSubscriptionProduct(line, product) : line) }
</script>

<template>
  <SharedLinesEditor
    v-model="lines"
    id-prefix="subscriptions-line"
    product-mode="required"
    require-quantity
    hide-price
    :errors="messages"
    :disabled="props.disabled"
    :format="amount => String(amount)"
    :heading="(_line, index) => t('subscriptions.lines.heading', { number: index + 1 })"
    :add-actions="[{ kind: 'product', label: t('subscriptions.lines.add'), icon: 'i-lucide-plus' }]"
    :create-line="newSubscriptionLine"
    :min-lines="1"
    @pick="pick"
  >
    <template #extra="{ line, index, disabled, patch }">
      <div class="liwan-auto-grid [--liwan-auto-grid-min:12rem]">
        <UFormField :data-field="`subscriptions-line-price-${index}`" :label="t('subscriptions.lines.price')" :help="t('subscriptions.lines.priceHint')" :error="props.errors[index]?.price ? t('subscriptions.lines.errors.price') : undefined">
          <UInput :model-value="line.priceUnit" dir="ltr" inputmode="decimal" class="w-full tabular-nums" :placeholder="listPrice(line)" :disabled="disabled" :aria-label="t('subscriptions.lines.priceOf', { number: index + 1 })" :data-testid="`subscriptions-line-price-${index}`" @update:model-value="value => patch({ priceUnit: String(value) })" />
        </UFormField>
        <UFormField :data-field="`subscriptions-line-free-${index}`" :label="t('subscriptions.lines.freeUntil')" :help="t('subscriptions.lines.freeUntilHint')">
          <SharedDateField :model-value="line.freeUntil" :disabled="disabled" :aria-label="t('subscriptions.lines.freeUntilOf', { number: index + 1 })" :data-testid="`subscriptions-line-free-${index}`" @update:model-value="value => patch({ freeUntil: value })" />
        </UFormField>
      </div>
    </template>
  </SharedLinesEditor>
</template>
