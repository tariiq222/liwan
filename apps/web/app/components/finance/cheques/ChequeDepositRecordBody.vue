<script setup lang="ts">
import FinanceBlockedNotice from '../FinanceBlockedNotice.vue'
import Money from '../invoices/Money.vue'
import ChequeDepositForm from './ChequeDepositForm.vue'
import { CHEQUES_PATH, CHEQUE_STATUS_TONE, chequeTitle } from './chequeModel'
import type { ChequeDepositRecordState } from './useChequeDepositRecord'

defineProps<{ record: ChequeDepositRecordState }>()
const { t } = useI18n()
</script>

<template>
  <UAlert v-if="record.actionError" role="alert" color="error" variant="subtle" :title="record.actionError" data-testid="finance-cheque-deposit-error" />
  <template v-if="record.deposit && record.actions">
    <FinanceBlockedNotice :reasons="record.actions.reasons" />
    <SharedInlineConfirm
      v-if="record.confirmation"
      :title="record.confirmation.title"
      :description="record.confirmation.description"
      :confirm-label="record.confirmation.confirmLabel"
      :color="record.confirmation.color"
      :pending="record.busy"
      :disabled="!record.hydrated"
      data-testid="finance-cheque-deposit-confirm"
      @confirm="record.applyConfirmation()"
      @cancel="record.confirming = null"
    />
    <ChequeDepositForm v-if="record.editing && record.actions.can('edit')" :key="record.deposit.id" :deposit="record.deposit" @saved="record.editing = false" @cancel="record.editing = false" />
    <SharedRecordSection variant="panel" :title="t('financeCheques.deposits.cheques')" data-testid="finance-cheque-deposit-cheques">
      <ul class="grid gap-2">
        <SharedSubCard v-for="cheque in record.deposit.cheques" :key="cheque.id" as="li" class="flex flex-wrap items-center justify-between gap-3 text-sm">
          <span class="flex min-w-0 flex-wrap items-center gap-2">
            <NuxtLink :to="{ path: `${CHEQUES_PATH}/${cheque.id}`, query: { returnTo: record.backTo } }" class="font-medium text-highlighted" :data-testid="`finance-cheque-deposit-cheque-${cheque.id}`"><bdi>{{ chequeTitle(cheque, t('financeCheques.draftNumber')) }}</bdi></NuxtLink>
            <SharedStatusBadge size="sm" :tone="CHEQUE_STATUS_TONE[cheque.cheque_status]" :label="t(`financeCheques.statuses.${cheque.cheque_status}`)" />
          </span>
          <span class="flex items-center gap-3">
            <bdi v-if="cheque.maturity_date" dir="ltr" class="tabular-nums text-muted">{{ cheque.maturity_date }}</bdi>
            <Money :amount="cheque.amount" :currency="cheque.currency" />
          </span>
        </SharedSubCard>
      </ul>
    </SharedRecordSection>
  </template>
</template>
