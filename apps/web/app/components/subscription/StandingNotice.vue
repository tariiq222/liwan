<script setup lang="ts">
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { payPath } from '@/utils/cardPayment'
import { changeRequestTo, formatSubscriptionMoney } from '@/utils/subscription'
import { contactIsPrimary, type Standing } from '@/utils/subscriptionStanding'
const props = defineProps<{ standing: Standing; canPay: boolean; canRequest: boolean; canExport: boolean; hydrated?: boolean }>()
const emit = defineEmits<{ retry: [] }>()
const { t, locale } = useI18n()
const day = (value: string | null) => (value ? formatDate(value, 'Asia/Riyadh') : '')
const params = computed(() => ({
  end: day(props.standing.end), due: day(props.standing.due), voidOn: day(props.standing.voidOn),
  amount: props.standing.amount ? formatSubscriptionMoney(props.standing.amount, locale.value) : '',
}))
const wantsPay = computed(() => props.standing.actions.includes('pay'))
// Whoever cannot pay is told whom to ask, never shown a button that would be refused.
const askManager = computed(() => wantsPay.value && !props.canPay)
const invoiceTo = computed(() => (props.standing.invoice ? `/subscription/invoices/${encodeURIComponent(props.standing.invoice.id)}` : null))
const payTo = computed(() => (props.standing.invoice?.order_id ? payPath(props.standing.invoice.order_id) : invoiceTo.value))
const icon = computed(() => ({ trial: 'i-lucide-hourglass', trial_invoice: 'i-lucide-receipt', review: 'i-lucide-file-check', ended: 'i-lucide-circle-slash' } as Record<string, string>)[props.standing.kind] ?? 'i-lucide-lock')
</script>
<template>
  <UAlert :color="standing.tone" variant="subtle" :icon="icon" :title="t(`subscription.standing.${standing.group}.${standing.titleKey}`, params)" data-slot="standing-notice" :data-kind="standing.kind">
    <template #description>
      <span>{{ t(`subscription.standing.${standing.group}.${standing.bodyKey}`, params) }}</span>
      <span v-if="askManager" class="mt-1 block">{{ t('subscription.standing.askManager') }}</span>
    </template>
    <template #actions>
      <UButton v-if="standing.actions.includes('pay') && canPay && payTo" size="sm" :to="payTo" :disabled="hydrated === false" data-testid="standing-pay">{{ t('subscription.standing.actions.pay') }}</UButton>
      <UButton v-if="standing.actions.includes('invoice') && invoiceTo" size="sm" color="neutral" variant="outline" :to="invoiceTo" data-testid="standing-invoice">{{ t('subscription.standing.actions.invoice') }}</UButton>
      <UButton v-if="standing.actions.includes('export') && canExport" size="sm" color="neutral" variant="outline" to="/settings/system/export" data-testid="standing-export">{{ t('subscription.standing.actions.export') }}</UButton>
      <UButton v-if="standing.actions.includes('retry')" size="sm" color="neutral" variant="outline" :disabled="hydrated === false" data-testid="standing-retry" @click="emit('retry')">{{ t('subscription.standing.actions.retry') }}</UButton>
      <UButton v-if="standing.actions.includes('contact') && canRequest" size="sm" :color="contactIsPrimary(standing) ? 'primary' : 'neutral'" :variant="contactIsPrimary(standing) ? 'solid' : 'outline'" :to="changeRequestTo()" :disabled="hydrated === false" data-testid="standing-contact">{{ t('subscription.standing.actions.contact') }}</UButton>
    </template>
  </UAlert>
</template>
