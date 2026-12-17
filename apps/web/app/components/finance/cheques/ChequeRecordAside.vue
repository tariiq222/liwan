<script setup lang="ts">
import Money from '../invoices/Money.vue'
import { CHEQUE_DEPOSITS_PATH, chequeCarriedDeduction, chequeHasDeduction } from './chequeModel'
import type { ChequeRecordState } from './useChequeRecord'

defineProps<{ record: ChequeRecordState }>()
const { t } = useI18n()
</script>

<template>
  <SharedPropertiesPanel v-if="record.cheque">
    <SharedPropertyRow :label="t('financeCheques.columns.number')"><bdi dir="ltr">{{ record.cheque.cheque_number || '—' }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeCheques.form.bank')" :value="record.cheque.cheque_bank_name" />
    <SharedPropertyRow :label="t('financeCheques.columns.maturity')"><bdi dir="ltr" class="tabular-nums">{{ record.cheque.maturity_date || '—' }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t(chequeCarriedDeduction(record.cheque) ? 'financeCheques.grossAmount' : 'financeCheques.columns.amount')" data-testid="finance-cheque-amount"><Money :amount="record.cheque.amount" :currency="record.cheque.currency" /></SharedPropertyRow>
    <SharedPropertyRow v-if="chequeHasDeduction(record.cheque)" :label="t('financeCheques.writtenAmount')" data-testid="finance-cheque-written-amount"><Money :amount="record.cheque.net_amount" :currency="record.cheque.currency" /></SharedPropertyRow>
    <SharedPropertyRow :label="t(chequeCarriedDeduction(record.cheque) ? 'financeCheques.writtenInWords' : 'financeCheques.amountInWords')" :value="record.cheque.amount_in_words" data-testid="finance-cheque-amount-words" />
    <SharedPropertyRow :label="t('financeCheques.printed')">
      <SharedStatusBadge size="sm" :tone="record.cheque.is_sent ? 'success' : 'neutral'" :label="t(record.cheque.is_sent ? 'financeCheques.yes' : 'financeCheques.no')" />
    </SharedPropertyRow>
    <SharedPropertyRow v-if="record.cheque.deposit" :label="t('financeCheques.depositLink')">
      <NuxtLink :to="{ path: `${CHEQUE_DEPOSITS_PATH}/${record.cheque.deposit.id}`, query: { returnTo: record.backTo } }" class="font-semibold text-primary hover:underline" data-testid="finance-cheque-deposit-link">
        <bdi>{{ record.cheque.deposit.name }}</bdi>
      </NuxtLink>
    </SharedPropertyRow>
    <SharedPropertyRow v-if="record.cheque.bounced_move" :label="t('financeCheques.bouncedMove')">
      <NuxtLink v-if="record.bouncedMoveTo" :to="record.bouncedMoveTo" class="font-semibold text-primary hover:underline" data-testid="finance-cheque-bounced-move-link">
        <bdi>{{ record.cheque.bounced_move.name }}</bdi>
      </NuxtLink>
      <bdi v-else>{{ record.cheque.bounced_move.name }}</bdi>
    </SharedPropertyRow>
    <SharedPropertyRow v-if="record.cheque.bounce_date" :label="t('financeCheques.bounce.date')"><bdi dir="ltr" class="tabular-nums">{{ record.cheque.bounce_date }}</bdi></SharedPropertyRow>
    <SharedPropertyRow v-if="record.cheque.bounce_reason" :label="t('financeCheques.bounce.reason')" :value="record.cheque.bounce_reason" />
    <SharedPropertyRow :label="t('financeCheques.columns.partner')" :value="record.cheque.partner?.name ?? null" />
    <SharedPropertyRow :label="t('financeCheques.form.journal')" :value="record.cheque.journal.name" />
  </SharedPropertiesPanel>
</template>
