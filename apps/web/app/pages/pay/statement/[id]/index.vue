<script setup lang="ts">
import PayCompanyContact from '@/components/payments/PayCompanyContact.vue'
import PayHeader from '@/components/payments/PayHeader.vue'
import StatementCards from '@/components/payments/StatementCards.vue'
import StatementInvoices from '@/components/payments/StatementInvoices.vue'
import StatementLoadError from '@/components/payments/StatementLoadError.vue'
import StatementPayments from '@/components/payments/StatementPayments.vue'
import { formatPayAmount, isInvalidLink } from '@/composables/paymentPay'
import { useStatement, useStatementAddress } from '@/composables/useStatement'

// A customer's statement portal, opened from its secret link: no account, no session. The access token in the address is
// the only credential.
definePageMeta({ layout: false, access: 'public' })

const { t } = useI18n()
const address = useStatementAddress()
const { data: statement, error, isError, isFetching, refetch } = useStatement(address)
const invalidLink = computed(() => !address.value || isInvalidLink(error.value))
const hasCredit = computed(() => statement.value?.balances.some(balance => balance.credit > 0) ?? false)
</script>

<template>
  <SharedStandalonePage>
    <template #header><PayHeader :title="t('payments.statement.title')" :company="statement?.merchant ?? null" /></template>
    <StatementLoadError v-if="invalidLink" :error="null" />
    <div v-else-if="address && statement" class="grid gap-(--liwan-gap-section)">
      <div class="grid gap-(--liwan-gap-card)">
        <SharedSubCard tone="tinted" class="grid gap-1 text-center" data-testid="statement-balance">
          <span class="text-sm text-muted">{{ t('payments.pay.amountDue') }}</span>
          <template v-for="balance in statement.balances" :key="balance.currency">
            <bdi dir="ltr" class="font-display text-2xl font-bold text-highlighted tabular-nums">{{ formatPayAmount(balance.amount_due, balance.currency) }} <span class="text-base font-normal text-muted">{{ balance.currency }}</span></bdi>
            <p v-if="balance.credit > 0" class="text-sm font-medium text-highlighted" data-testid="statement-credit">
              {{ t('payments.statement.credit') }} <bdi dir="ltr" class="tabular-nums">{{ formatPayAmount(balance.credit, balance.currency) }} {{ balance.currency }}</bdi>
            </p>
          </template>
          <p v-if="hasCredit" class="text-xs text-muted">{{ t('payments.statement.creditHint') }}</p>
          <p v-if="!statement.balances.length" class="font-medium text-highlighted">{{ t('payments.statement.nothingDue') }}</p>
        </SharedSubCard>
        <dl class="divide-y divide-default">
          <SharedPropertyRow :label="t('payments.statement.customer')" :value="statement.customer_name" />
          <SharedPropertyRow :label="t('payments.pay.merchant')" :value="statement.merchant" />
          <SharedPropertyRow v-if="statement.company_vat" :label="t('payments.pay.vatNumber')">
            <bdi dir="ltr" class="tabular-nums">{{ statement.company_vat }}</bdi>
          </SharedPropertyRow>
          <SharedPropertyRow v-if="statement.company_registry" :label="t('payments.pay.registryNumber')">
            <bdi dir="ltr" class="tabular-nums">{{ statement.company_registry }}</bdi>
          </SharedPropertyRow>
        </dl>
      </div>
      <StatementInvoices :address="address" open />
      <StatementInvoices :address="address" />
      <StatementPayments :address="address" />
      <StatementCards v-if="statement.cards.length || statement.card_provider_id !== null" :address="address" :cards="statement.cards" :can-add="statement.card_provider_id !== null" />
      <PayCompanyContact :contact="statement.company_contact" />
    </div>
    <StatementLoadError v-else-if="isError" :error="error" :fetching="isFetching" @retry="() => refetch()" />
    <SharedLoadingSkeleton v-else />
  </SharedStandalonePage>
</template>
