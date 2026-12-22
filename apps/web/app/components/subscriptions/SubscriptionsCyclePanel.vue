<script setup lang="ts">
import { SubscriptionCycleSchema, type Subscription, type SubscriptionCycle } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import { SUBSCRIPTION_REASON_MAX, cyclePriceErrors, cyclePricesBody, cyclePricesDraft, type CyclePriceDraft } from '@/composables/subscriptions/subscriptionsDraft'
import { subscriptionFormField, subscriptionRefusalKey } from '@/composables/subscriptions/subscriptionsErrors'
import { useSubscriptionAction } from '@/composables/subscriptions/useSubscriptions'

// Changes the billing cycle while the subscription is founding. The prices are per unit for one cycle, so a new cycle needs
// the new price of every line, which start from the current ones; the server refuses a price missing or a product that is
// not on the subscription. The reason is kept in the activity log.
const props = defineProps<{ subscription: Subscription }>()
const emit = defineEmits<{ done: []; cancel: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: run, isPending } = useSubscriptionAction()
const cycle = ref<SubscriptionCycle | null>(null)
const prices = ref<CyclePriceDraft[]>(cyclePricesDraft(props.subscription))
const reason = ref('')
const failure = ref<unknown>(null)
const checked = ref(false)

const cycleItems = computed(() => SubscriptionCycleSchema.options.filter(value => value !== props.subscription.cycle).map(value => ({ value, label: t(`subscriptions.cycle.${value}`) })))
const priceErrors = computed(() => checked.value ? cyclePriceErrors(prices.value) : [])
const message = computed(() => {
  const key = subscriptionRefusalKey(failure.value)
  return key ? t(key) : saveErrorMessage(failure.value, t('errors.generic'), t('errors.saveUncertain'))
})
const refusedAt = computed(() => subscriptionFormField(failure.value))
const ready = computed(() => !!cycle.value && reason.value.trim().length > 0)
watch([cycle, prices, reason], () => { failure.value = null }, { deep: true })
function chooseCycle(value: string) {
  const parsed = SubscriptionCycleSchema.safeParse(value)
  if (parsed.success) cycle.value = parsed.data
}
function setPrice(index: number, value: string | number) {
  prices.value = prices.value.map((entry, at) => at === index ? { ...entry, price: String(value) } : entry)
}

async function save() {
  if (!hydrated.value || isPending.value || !cycle.value || !ready.value) return
  checked.value = true
  if (cyclePriceErrors(prices.value).length) return
  failure.value = null
  try {
    await run({ id: props.subscription.id, action: 'cycle', body: { reason: reason.value.trim(), cycle: cycle.value, prices: cyclePricesBody(prices.value) } })
    emit('done')
  } catch (error) { failure.value = error }
}
</script>

<template>
  <SharedSubCard data-testid="subscriptions-panel-cycle">
    <form class="grid gap-3" @submit.prevent="save">
      <p class="text-sm font-semibold text-highlighted">{{ t('subscriptions.panels.cycle.title') }}</p>
      <p class="text-sm text-muted">{{ t('subscriptions.panels.cycle.description') }}</p>
      <UFormField :label="t('subscriptions.panels.cycle.next')" :error="refusedAt === 'cycle' ? message : undefined" required>
        <SharedSegmentedControl :model-value="cycle ?? ''" :label="t('subscriptions.panels.cycle.next')" :items="cycleItems" :disabled="isPending" data-testid="subscriptions-panel-cycle-choice" @update:model-value="chooseCycle" />
      </UFormField>
      <div class="liwan-auto-grid [--liwan-auto-grid-min:14rem]">
        <UFormField v-for="(entry, index) in prices" :key="entry.productId" :label="t('subscriptions.panels.cycle.priceOf', { product: entry.productName })" :error="priceErrors.includes(index) ? t('subscriptions.lines.errors.price') : undefined" required>
          <UInput :model-value="entry.price" dir="ltr" inputmode="decimal" class="w-full tabular-nums" :disabled="isPending" :data-testid="`subscriptions-panel-cycle-price-${index}`" @update:model-value="value => setPrice(index, value)" />
        </UFormField>
      </div>
      <UFormField :label="t('subscriptions.panels.reason')" :help="t('subscriptions.panels.reasonHint')" :error="refusedAt === 'reason' ? message : undefined" required>
        <UTextarea v-model="reason" class="w-full" :rows="2" autoresize :maxlength="SUBSCRIPTION_REASON_MAX" :disabled="isPending" data-testid="subscriptions-panel-reason" />
      </UFormField>
      <p v-if="failure && refusedAt !== 'cycle' && refusedAt !== 'reason'" role="alert" class="text-sm text-error" data-testid="subscriptions-panel-error">{{ message }}</p>
      <SharedFormActions>
        <UButton type="button" color="neutral" variant="outline" :disabled="isPending" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton type="submit" color="primary" :loading="isPending" :disabled="!hydrated || !ready" :label="t('subscriptions.panels.cycle.confirm')" data-testid="subscriptions-panel-cycle-save" />
      </SharedFormActions>
    </form>
  </SharedSubCard>
</template>
