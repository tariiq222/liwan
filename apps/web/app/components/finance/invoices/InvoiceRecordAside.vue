<script setup lang="ts">
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import type { FinanceMoveType } from './invoiceKinds'
import InvoiceZatcaPanel from './InvoiceZatcaPanel.vue'
import Money from './Money.vue'
import FinanceScheduleSummary from '../schedule/FinanceScheduleSummary.vue'
import type { InvoiceRecordState } from './useInvoiceRecord'

// The aside of a document's record page: its properties, schedule summary, and the ZATCA standing of a Saudi sale document.
const props = defineProps<{ record: InvoiceRecordState; moveType: FinanceMoveType }>()
const { t } = useI18n()
const { can } = useAccess()
const purchase = computed(() => props.record.invoice?.move_type.startsWith('in_'))
const canReadTaxes = computed(() => can('finance.taxes.read'))
// The mail of a document to its customer: shown once a customer document is posted, or once a mail of it is on record.
const delivery = computed(() => {
  const invoice = props.record.invoice
  if (!invoice || invoice.move_type.startsWith('in_')) return null
  return invoice.state === 'posted' || invoice.delivery.status !== 'not_sent' ? invoice.delivery : null
})
const DELIVERY_TIME_LABEL = { not_sent: 'sentAt', waiting: 'plannedAt', sent: 'sentAt', failed: 'triedAt' } as const
</script>

<template>
  <template v-if="record.invoice">
    <SharedPropertiesPanel>
      <SharedPropertyRow :label="t(`financeDocuments.kinds.${moveType}.partner`)" :value="record.invoice.partner?.name ?? null" />
      <SharedPropertyRow :label="t('financeDocuments.columns.number')"><bdi>{{ record.invoice.name ?? t('financeDocuments.draftNumber') }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('financeDocuments.record.journal')" :value="record.invoice.journal?.name ?? null" />
      <SharedPropertyRow
        v-if="record.invoice.fiscal_position"
        :label="t('financeDocuments.record.fiscalPosition')"
        data-testid="finance-invoice-fiscal-position"
      >
        <NuxtLink
          v-if="canReadTaxes"
          :to="`/settings/apps/finance/fiscal-positions/${record.invoice.fiscal_position.id}`"
          class="font-medium text-primary hover:underline"
        >
          {{ record.invoice.fiscal_position.name }}
        </NuxtLink>
        <span v-else>{{ record.invoice.fiscal_position.name }}</span>
      </SharedPropertyRow>
      <SharedPropertyRow :label="t(purchase ? 'financeDocuments.record.documentDate' : 'financeDocuments.columns.date')"><bdi class="tabular-nums">{{ record.invoice.invoice_date ?? t('app.notAvailable') }}</bdi></SharedPropertyRow>
      <SharedPropertyRow v-if="purchase" :label="t('financeDocuments.record.accountingDate')" data-testid="finance-invoice-accounting-date"><bdi dir="ltr" class="tabular-nums">{{ record.invoice.date }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('financeDocuments.columns.dueDate')"><bdi class="tabular-nums">{{ record.invoice.invoice_date_due ?? t('app.notAvailable') }}</bdi></SharedPropertyRow>
      <SharedPropertyRow :label="t('financeDocuments.form.ref')" :value="record.invoice.ref || null" />
      <SharedPropertyRow :label="t('financeDocuments.record.currency')" :value="record.invoice.currency" />
      <SharedPropertyRow v-if="record.invoice.state === 'posted'" :label="t('financeDocuments.record.residual')"><Money :amount="record.invoice.amount_residual" :currency="record.invoice.currency" /></SharedPropertyRow>
      <SharedPropertyRow v-if="record.invoice.source_order && record.sourceOrderTo" :label="t('financeDocuments.record.sourceOrder')"><NuxtLink :to="record.sourceOrderTo" class="font-semibold text-primary hover:underline" data-testid="finance-invoice-source-order"><bdi>{{ record.invoice.source_order.number }}</bdi></NuxtLink></SharedPropertyRow>
      <SharedPropertyRow v-if="record.invoice.debit_origin && record.debitOriginTo" :label="t('financeDocuments.record.debitOrigin')"><NuxtLink :to="record.debitOriginTo" class="font-semibold text-primary hover:underline"><bdi>{{ record.invoice.debit_origin.name }}</bdi></NuxtLink></SharedPropertyRow>
      <SharedPropertyRow v-if="record.invoice.credit_origin && record.creditOriginTo" :label="t('financeDocuments.record.creditOrigin')"><NuxtLink :to="record.creditOriginTo" class="font-semibold text-primary hover:underline"><bdi>{{ record.invoice.credit_origin.name }}</bdi></NuxtLink></SharedPropertyRow>
    </SharedPropertiesPanel>
    <SharedPropertiesPanel v-if="delivery" :title="t('financeDocuments.delivery.title')" data-testid="finance-invoice-delivery">
      <SharedPropertyRow :label="t('financeDocuments.delivery.status')" :value="t(`financeDocuments.delivery.statuses.${delivery.status}`)" />
      <SharedPropertyRow v-if="delivery.to" :label="t('financeDocuments.delivery.to')"><bdi dir="ltr" class="break-all">{{ delivery.to }}</bdi></SharedPropertyRow>
      <SharedPropertyRow v-if="delivery.at" :label="t(`financeDocuments.delivery.${DELIVERY_TIME_LABEL[delivery.status]}`)"><bdi class="tabular-nums">{{ formatDateTime(delivery.at) }}</bdi></SharedPropertyRow>
      <SharedPropertyRow v-if="delivery.with_document === false" :label="t('financeDocuments.delivery.content')" :value="t('financeDocuments.delivery.asLink')" />
    </SharedPropertiesPanel>
    <FinanceScheduleSummary family="invoices" :record-id="record.invoice.id" :record-date="record.invoice.date" :schedule="record.invoice.schedule" :schedule-to="record.scheduleTo" :origin-to="record.scheduleOriginTo" :can-schedule="record.actions?.can('schedule')" :offers-schedule="record.actions?.offers('schedule')" :schedule-blocked-reason="record.actions?.blockedReason('schedule')" :can-unschedule="record.actions?.can('unschedule')" :offers-unschedule="record.actions?.offers('unschedule')" :disabled="record.busy" />
    <InvoiceZatcaPanel v-if="record.invoice.zatca" :zatca="record.invoice.zatca" />
  </template>
</template>
