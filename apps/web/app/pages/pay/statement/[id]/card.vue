<script setup lang="ts">
import PayHeader from '@/components/payments/PayHeader.vue'
import StatementCardForm from '@/components/payments/StatementCardForm.vue'
import StatementLoadError from '@/components/payments/StatementLoadError.vue'
import { isInvalidLink, statementPagePath } from '@/composables/paymentPay'
import { useStatement, useStatementAddress } from '@/composables/useStatement'

// Saving a card from a statement portal. This page is always loaded as its own document: the edge lets it, and only it,
// call the card gateway.
definePageMeta({ layout: false, access: 'public' })

const { t } = useI18n()
const address = useStatementAddress()
const { data: statement, error, isError, isFetching, refetch } = useStatement(address)
const invalidLink = computed(() => !address.value || isInvalidLink(error.value))
</script>

<template>
  <SharedStandalonePage>
    <template #header><PayHeader :title="t('payments.statement.card.title')" :company="statement?.merchant ?? null" /></template>
    <StatementLoadError v-if="invalidLink" :error="null" />
    <div v-else-if="address && statement" class="grid gap-(--liwan-gap-card)">
      <StatementCardForm v-if="statement.card_provider_id !== null" :address="address" :provider-id="statement.card_provider_id" :merchant="statement.merchant" />
      <UAlert v-else role="status" color="warning" variant="subtle" icon="i-lucide-credit-card" :title="t('payments.statement.card.errors.unavailable')" data-testid="statement-card-unavailable" />
      <UButton :to="statementPagePath(address)" color="neutral" variant="ghost" class="w-full justify-center" :label="t('payments.statement.back')" data-testid="statement-back" />
    </div>
    <StatementLoadError v-else-if="isError" :error="error" :fetching="isFetching" @retry="() => refetch()" />
    <SharedLoadingSkeleton v-else />
  </SharedStandalonePage>
</template>
