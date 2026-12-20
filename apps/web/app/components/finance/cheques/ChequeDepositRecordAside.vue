<script setup lang="ts">
import Money from '../invoices/Money.vue'
import type { ChequeDepositRecordState } from './useChequeDepositRecord'

// The aside properties of a deposit batch: journals, date, count, total, clearing state and the validated journal entry link.
defineProps<{ record: ChequeDepositRecordState }>()
const { t } = useI18n()
</script>

<template>
  <SharedPropertiesPanel v-if="record.deposit">
    <SharedPropertyRow :label="t('financeCheques.deposits.columns.name')"><bdi>{{ record.title }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeCheques.deposits.date')"><bdi dir="ltr" class="tabular-nums">{{ record.deposit.deposit_date }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeCheques.deposits.checkJournal')" :value="record.deposit.journal.name" />
    <SharedPropertyRow :label="t('financeCheques.deposits.bankJournal')" :value="record.deposit.bank_journal.name" />
    <SharedPropertyRow :label="t('financeCheques.deposits.columns.count')" :value="record.deposit.check_count" />
    <SharedPropertyRow :label="t('financeCheques.columns.amount')"><Money :amount="record.deposit.total_amount" :currency="record.deposit.currency" /></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeCheques.deposits.cleared')">
      <SharedStatusBadge size="sm" :tone="record.deposit.cleared ? 'success' : 'warning'" :label="t(record.deposit.cleared ? 'financeCheques.deposits.clearedYes' : 'financeCheques.deposits.clearedNo')" />
    </SharedPropertyRow>
    <SharedPropertyRow v-if="record.deposit.move" :label="t('financeCheques.deposits.entry')">
      <NuxtLink v-if="record.entryTo" :to="record.entryTo" class="font-semibold text-primary hover:underline" data-testid="finance-cheque-deposit-entry-link">
        <bdi>{{ record.deposit.move.name }}</bdi>
      </NuxtLink>
      <bdi v-else>{{ record.deposit.move.name }}</bdi>
    </SharedPropertyRow>
  </SharedPropertiesPanel>
</template>
