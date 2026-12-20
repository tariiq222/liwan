<script setup lang="ts">
import Money from '../invoices/Money.vue'
import FinanceScheduleSummary from '../schedule/FinanceScheduleSummary.vue'
import type { EntryRecordState } from './useEntryRecord'

// The aside of an entry's record page: its properties and schedule summary.
defineProps<{ record: EntryRecordState }>()
const { t } = useI18n()
</script>

<template>
  <template v-if="record.entry">
    <SharedPropertiesPanel>
      <SharedPropertyRow :label="t('financeAccounting.columns.number')"><bdi>{{ record.entry.name ?? t('financeAccounting.draftNumber') }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('financeAccounting.columns.date')"><bdi class="tabular-nums">{{ record.entry.date }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('financeAccounting.columns.journal')" :value="record.entry.journal.name" />
      <SharedPropertyRow :label="t('financeAccounting.columns.ref')" :value="record.entry.ref || null" />
      <SharedPropertyRow :label="t('financeAccounting.record.currency')" :value="record.entry.currency" />
      <SharedPropertyRow :label="t('financeAccounting.columns.total')"><Money :amount="record.entry.amount_total" :currency="record.entry.currency" /></SharedPropertyRow>
    </SharedPropertiesPanel>
    <FinanceScheduleSummary family="entries" :record-id="record.entry.id" :record-date="record.entry.date" :schedule="record.entry.schedule" :schedule-to="record.scheduleTo" :origin-to="record.scheduleOriginTo" :can-schedule="record.actions?.can('schedule')" :offers-schedule="record.actions?.offers('schedule')" :schedule-blocked-reason="record.actions?.blockedReason('schedule')" :can-unschedule="record.actions?.can('unschedule')" :offers-unschedule="record.actions?.offers('unschedule')" :disabled="record.busy" />
  </template>
</template>
