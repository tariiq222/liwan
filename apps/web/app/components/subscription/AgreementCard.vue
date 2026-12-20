<script setup lang="ts">
import type { CustomerAgreement } from '@liwan/commercial-contracts'
import { payPath } from '@/utils/cardPayment'
import { customerFlowText, daysSince, limitFigures, riyadhDayText } from '@/utils/subscription'

// One agreement as the tenant reads it: what was agreed, and what its `flow` says. The card words the flow and works out no stage, turn or next action
// itself (a flow it does not know says nothing here); the one action is the next one, and who may not do it sees whose turn it is.
const props = defineProps<{
  agreement: CustomerAgreement
  /** An agreement that has not started yet: it names its start, and what an open order asks now. */
  waiting?: boolean
  firstDeal?: boolean
  /** The agreement runs a trial: its date is the trial's end, and the first invoice is not issued until the server says so. */
  trial?: boolean
  canPay: boolean
  statusOrderId?: string | null
}>()
const { t, te, locale } = useI18n(); const hydrated = useHydrated()
const flow = computed(() => props.agreement.flow)
const text = computed(() => customerFlowText(flow.value))
// Above usage the card names the one amount in force: the waiting agreement's own is left out.
const fitUsage = computed(() => flow.value.next === 'fit_usage')
const count = (n: number) => new Intl.NumberFormat(locale.value.startsWith('ar') ? 'ar-SA-u-nu-latn' : 'en-US').format(n)
const figures = computed(() => {
  const limit = flow.value.limit
  if (!limit) return null
  const f = limitFigures(limit)
  const key = `subscription.usage.keys.${limit.key.replace(/\./g, '_')}`
  const label = f.kind === 'other' ? (te(key) ? t(key) : limit.key) : ''
  const say = (n: number) => t(`subscription.agreement.limit.${f.kind}`, { count: count(n), label }, n)
  return { used: say(f.used), agreed: say(f.agreed) }
})
const preparing = computed(() => (flow.value.amount?.minor ? 'text' : props.firstDeal && props.agreement.trial_days ? 'textTrial' : 'textFree'))
const sentence = computed(() => {
  if (!text.value) return ''
  // Returned money leaves a running customer on the agreement in force.
  if (text.value === 'refunded') return t(`subscription.agreement.flow.refunded.${props.firstDeal ? 'text' : 'textChange'}`)
  // A running agreement words an open invoice and its end its own way, and preparing says what it follows: a payment, the start of a trial or neither.
  // A setup that takes longer names the day its money goes back once the server tells it.
  const variant = text.value === 'setup_delayed' ? (flow.value.on ? 'textOn' : 'text') : text.value === 'deferred' && figures.value ? 'textLimit' : text.value === 'preparing' ? preparing.value : !props.waiting && (text.value === 'pay' || text.value === 'ending') ? 'textActive' : 'text'
  return t(`subscription.agreement.flow.${text.value}.${variant}`, { date: riyadhDayText(flow.value.on), used: figures.value?.used ?? '', agreed: figures.value?.agreed ?? '' })
})
const turn = computed(() => {
  if (flow.value.turn === 'none') return ''
  const days = daysSince(flow.value.since)
  return days === 0 ? t(`subscription.agreement.turn.${flow.value.turn}Today`) : t(`subscription.agreement.turn.${flow.value.turn}`, { count: count(days) }, days)
})
</script>
<template>
  <div data-slot="agreement-card" :data-next="flow.next" :data-turn="flow.turn" :data-reason="flow.reason ?? undefined">
    <UAlert v-if="fitUsage" class="mb-3" color="warning" variant="subtle" icon="i-lucide-triangle-alert" role="status" data-testid="agreement-flow-warning" :description="sentence" />
    <p v-else-if="sentence" class="mb-3 text-sm text-muted" data-testid="agreement-flow-text">{{ sentence }}</p>
    <SubscriptionAgreement :agreement="agreement" :waiting="waiting" :first-deal="firstDeal" :without-amounts="fitUsage" :trial="trial" />
    <p v-if="trial && !flow.amount && flow.next === 'none'" class="mt-3 text-sm text-muted" data-testid="agreement-flow-first-invoice">{{ t('subscription.agreement.firstInvoiceComes') }}</p>
    <div v-if="turn || flow.next === 'pay' || fitUsage || statusOrderId" class="mt-3 flex flex-wrap items-center gap-3" data-testid="agreement-flow-next">
      <p v-if="turn" class="min-w-0 flex-1 basis-60 text-sm text-muted" data-testid="agreement-flow-turn">{{ turn }}</p>
      <UButton v-if="flow.next === 'pay' && canPay && flow.order_id" :to="payPath(flow.order_id)" icon="i-lucide-credit-card" :disabled="!hydrated" data-testid="agreement-flow-pay">{{ t('subscription.agreement.pay') }}</UButton>
      <p v-else-if="flow.next === 'pay'" class="text-sm text-muted" data-testid="agreement-flow-pay-by">{{ t('subscription.agreement.payBy') }}</p>
      <UButton v-else-if="fitUsage" to="#storage-usage" icon="i-lucide-gauge" data-testid="agreement-flow-usage">{{ t('subscription.agreement.viewUsage') }}</UButton>
      <UButton v-if="flow.reason === 'under_review' && canPay && flow.invoice_id" :to="`/subscription/invoices/${encodeURIComponent(flow.invoice_id)}`" color="neutral" variant="link" data-testid="agreement-flow-invoice">{{ t('subscription.agreement.viewInvoice') }}</UButton>
      <UButton v-if="statusOrderId" :to="{ path: '/subscription/status', query: { order: statusOrderId } }" color="neutral" variant="link" data-testid="agreement-flow-status">{{ t('subscription.summary.viewStatus') }}</UButton>
    </div>
  </div>
</template>
