<script setup lang="ts">
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { formatDate, formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { formatCurrency } from '@/utils/formatCurrency'
import { isContractHiddenError, subscriptionContractPdfPath, useSubscriptionContract, useSubscriptionContractAccess } from '@/composables/subscriptions/useSubscriptionContract'

// The signed quotation behind a subscription, served by the Sales–Subscriptions bridge. Requested only when both
// applications are open to the caller; a 403 or 404 (a subscription created by hand) hides the card without an error.
const props = defineProps<{ subscriptionId: number }>()
const { t, locale } = useI18n()
const canRead = useSubscriptionContractAccess()
const query = useSubscriptionContract(() => props.subscriptionId, canRead)
const contract = computed(() => canRead.value ? (query.data.value ?? null) : null)
const failure = computed(() => canRead.value && query.error.value && !isContractHiddenError(query.error.value) ? query.error.value : null)
const pdfHref = computed(() => subscriptionContractPdfPath(props.subscriptionId))
const money = (amount: number) => contract.value ? formatCurrency(amount, contract.value.currency, locale.value) : ''
const answer = computed<'accepted' | 'declined' | 'none'>(() => contract.value?.answer ?? 'none')
const answerDate = computed(() => contract.value?.answered_at ?? contract.value?.signed_at ?? null)
const ANSWER_TONE: Record<'accepted' | 'declined' | 'none', StatusTone> = { accepted: 'success', declined: 'destructive', none: 'neutral' }
</script>

<template>
  <SharedRecordSection v-if="contract || failure" variant="panel" :title="t('subscriptions.contract.title')" data-testid="subscriptions-contract">
    <template v-if="contract" #actions>
      <UButton color="neutral" variant="outline" size="sm" icon="i-lucide-download" :href="pdfHref" external :label="t('subscriptions.contract.pdf')" data-testid="subscriptions-contract-pdf" />
    </template>
    <SharedPageState v-if="failure && !contract" :error="failure" @retry="query.refetch()" />
    <dl v-else-if="contract" class="divide-y divide-default">
      <SharedPropertyRow :label="t('subscriptions.contract.quotation')" data-testid="subscriptions-contract-quotation">
        <NuxtLink :to="`/sales/${contract.order.id}`" class="font-semibold text-primary hover:underline" data-testid="subscriptions-contract-order-link"><bdi dir="ltr">{{ contract.order.number }}</bdi></NuxtLink>
      </SharedPropertyRow>
      <SharedPropertyRow :label="t('subscriptions.contract.cycle')" :value="t(`subscriptions.cycle.${contract.cycle}`)" data-testid="subscriptions-contract-cycle" />
      <SharedPropertyRow :label="t('subscriptions.contract.firstBillingDay')" data-testid="subscriptions-contract-first-billing-day"><bdi dir="ltr" class="tabular-nums">{{ formatDate(contract.founding_ends_on) }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('subscriptions.contract.total')" data-testid="subscriptions-contract-total"><bdi dir="ltr" class="tabular-nums">{{ money(contract.amount_total) }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('subscriptions.contract.prepaid')" data-testid="subscriptions-contract-prepaid"><bdi dir="ltr" class="tabular-nums">{{ money(contract.prepaid) }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('subscriptions.contract.answer')">
        <SharedStatusBadge :tone="ANSWER_TONE[answer]" :label="t(`subscriptions.contract.answers.${answer}`)" size="sm" data-testid="subscriptions-contract-answer" />
      </SharedPropertyRow>
      <SharedPropertyRow v-if="answerDate" :label="t('subscriptions.contract.answeredAt')" data-testid="subscriptions-contract-answered-at"><bdi dir="ltr" class="tabular-nums">{{ formatDateTime(answerDate) }}</bdi></SharedPropertyRow>
      <SharedPropertyRow v-if="contract.signed_by" :label="t('subscriptions.contract.signedBy')" :value="contract.signed_by" data-testid="subscriptions-contract-signer" />
      <SharedPropertyRow v-if="contract.signature_method" :label="t('subscriptions.contract.signatureMethod')" :value="t(`subscriptions.contract.signatureMethods.${contract.signature_method}`)" data-testid="subscriptions-contract-signature-method" />
    </dl>
  </SharedRecordSection>
</template>
