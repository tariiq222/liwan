<script setup lang="ts">
import type { FinanceMoveType } from './invoiceKinds'
import { invoiceDraftFromRecord } from './invoiceLines'
import InvoiceForm from './InvoiceForm.vue'
import FinanceApprovalPanel from '../FinanceApprovalPanel.vue'
import FinanceBlockedNotice from '../FinanceBlockedNotice.vue'
import InvoiceLinesPanel from './InvoiceLinesPanel.vue'
import type { InvoiceRecordState } from './useInvoiceRecord'

// The main column of a document's record page: the inline messages and confirmations of its actions, then the lines
// with their totals, or the draft's editor while it is being edited.
const props = defineProps<{ record: InvoiceRecordState; moveType: FinanceMoveType }>()
const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()

// A missing address is explained with the way to fix it, so it leaves the general list of reasons.
const sendNeedsAddress = computed(() => !!props.record.invoice?.partner && !!props.record.actions?.reasons.includes('customer_email_missing'))
const listedReasons = computed(() => (props.record.actions?.reasons ?? []).filter(reason => reason !== 'has_payments' && !(reason === 'customer_email_missing' && sendNeedsAddress.value)))

const hasImportedGoods = computed(() =>
  props.moveType === 'in_invoice'
  && !!props.record.invoice?.lines.some(line => line.purchase_nature === 'goods'),
)
const hasImportVatLine = computed(() =>
  (props.moveType === 'in_invoice' || props.moveType === 'in_refund')
  && !!props.record.invoice?.lines.some(line => line.purchase_nature !== null),
)
const customsBillTo = computed(() => {
  const inv = props.record.invoice
  if (!inv) return '/finance/purchases/bills/new'
  const ref = inv.name || inv.ref || ''
  return {
    path: '/finance/purchases/bills/new',
    query: {
      purchase_nature: 'customs_vat',
      ...(ref ? { ref } : {}),
      returnTo: route.fullPath,
    },
  }
})
const vatReturnTo = computed(() => {
  const day = props.record.invoice?.date || props.record.invoice?.invoice_date
  if (!day || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return '/finance/reports/vat-return'
  const [year, month] = day.split('-').map(Number)
  const lastDay = new Date(year!, month!, 0).getDate()
  return {
    path: '/finance/reports/vat-return',
    query: {
      date_from: `${year}-${String(month).padStart(2, '0')}-01`,
      date_to: `${year}-${String(month).padStart(2, '0')}-${String(lastDay).padStart(2, '0')}`,
    },
  }
})
</script>

<template>
  <UAlert v-if="record.actionError" role="alert" color="error" variant="subtle" :title="record.actionError" data-testid="finance-invoice-action-error">
    <template v-if="record.zatcaMessages && (record.zatcaMessages.errors.length || record.zatcaMessages.warnings.length)" #description>
      <ul class="list-disc ps-4"><li v-for="(item, index) in [...record.zatcaMessages.errors, ...record.zatcaMessages.warnings]" :key="index"><bdi v-if="item.code">{{ item.code }}</bdi> {{ item.message }}</li></ul>
    </template>
  </UAlert>
  <UAlert v-if="record.creditWarning" role="status" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('financeDocuments.record.creditWarningTitle')" :description="t('financeDocuments.record.creditWarningBody')" data-testid="finance-invoice-credit-warning" />

  <template v-if="record.invoice && record.actions">
    <UAlert v-if="record.invoice.reminder_email_missing && record.invoice.partner" role="status" color="warning" variant="subtle" icon="i-lucide-mail-warning" :title="t('financeDocuments.record.reminderEmailMissingTitle', { name: record.invoice.partner.name })" :description="t('financeDocuments.record.reminderEmailMissingBody')" data-testid="finance-invoice-reminder-email-missing">
      <template v-if="can('customers.read')" #actions>
        <UButton color="neutral" variant="outline" size="sm" icon="i-lucide-contact" :to="`/customers/${record.invoice.partner.id}`" :label="t('financeDocuments.record.openCustomer')" data-testid="finance-invoice-reminder-customer" />
      </template>
    </UAlert>

    <UAlert v-if="record.actions.reasons.includes('has_payments')" color="info" variant="subtle" icon="i-lucide-info" :title="t('financeDocuments.record.blockedByPayments')" :description="t('financeDocuments.record.blockedByPaymentsHint')" data-testid="finance-invoice-blocked">
      <template #actions>
        <UButton v-if="record.invoice.partner && can('finance.payments.read')" color="neutral" variant="outline" size="sm" :to="{ path: '/finance/payments', query: { partner_id: String(record.invoice.partner.id) } }" :label="t('financeDocuments.record.viewPayments')" />
      </template>
    </UAlert>

    <UAlert v-if="sendNeedsAddress && record.invoice.partner" role="status" color="warning" variant="subtle" icon="i-lucide-mail-x" :title="t('financeDocuments.record.sendEmailMissingTitle', { name: record.invoice.partner.name })" :description="t('finance.actionBlocked.customer_email_missing')" data-testid="finance-invoice-send-email-missing">
      <template v-if="can('customers.read')" #actions>
        <UButton color="neutral" variant="outline" size="sm" icon="i-lucide-contact" :to="`/customers/${record.invoice.partner.id}`" :label="t('financeDocuments.record.openCustomer')" data-testid="finance-invoice-send-customer" />
      </template>
    </UAlert>

    <FinanceBlockedNotice :reasons="listedReasons" />

    <UAlert
      v-if="hasImportedGoods && !record.editing"
      color="info"
      variant="subtle"
      icon="i-lucide-ship"
      :title="t('financeDocuments.importGuidance.goodsTitle')"
      :description="t('financeDocuments.importGuidance.goodsBody')"
      data-testid="finance-customs-followup"
    >
      <template v-if="can('finance.invoices.manage') || can('finance.reports.read')" #actions>
        <UButton
          v-if="can('finance.invoices.manage')"
          color="neutral"
          variant="outline"
          size="sm"
          icon="i-lucide-receipt"
          :to="customsBillTo"
          :label="t('financeDocuments.importGuidance.recordCustomsBill')"
          data-testid="finance-record-customs-bill"
        />
        <UButton
          v-if="can('finance.reports.read')"
          color="neutral"
          variant="outline"
          size="sm"
          icon="i-lucide-file-check"
          :to="vatReturnTo"
          :label="t('financeDocuments.importGuidance.viewVatReturn')"
          data-testid="finance-import-vat-return-link"
        />
      </template>
    </UAlert>

    <UAlert
      v-else-if="hasImportVatLine && record.invoice.state === 'posted' && can('finance.reports.read') && !record.editing"
      color="info"
      variant="subtle"
      icon="i-lucide-file-check"
      :title="t('financeDocuments.importGuidance.vatReturnTitle')"
      :description="t('financeDocuments.importGuidance.vatReturnBody')"
      data-testid="finance-import-vat-drilldown"
    >
      <template #actions>
        <UButton
          color="neutral"
          variant="outline"
          size="sm"
          icon="i-lucide-file-check"
          :to="vatReturnTo"
          :label="t('financeDocuments.importGuidance.viewVatReturn')"
          data-testid="finance-import-vat-return-link"
        />
      </template>
    </UAlert>

    <FinanceApprovalPanel
      family="invoices"
      :record-id="record.invoice.id"
      :approval="record.invoice.approval"
      :disabled="record.busy"
      @conflict="record.retry()"
    />

    <SharedInlineConfirm v-if="record.confirming === 'send'" :title="t(record.mailed ? 'financeDocuments.confirm.resend' : 'financeDocuments.confirm.send', { name: record.title })" :description="t(record.mailed ? 'financeDocuments.confirm.resendHint' : 'financeDocuments.confirm.sendHint')" :confirm-label="t(record.mailed ? 'financeDocuments.actions.resend' : 'financeDocuments.actions.send')" :pending="record.sending" :disabled="!record.hydrated || !record.actions.can('send')" color="primary" @confirm="record.send()" @cancel="record.confirming = null" />
    <SharedInlineConfirm v-if="record.confirming === 'delete'" :title="t('financeDocuments.confirm.delete', { name: record.title })" :description="t('financeDocuments.confirm.deleteHint')" :confirm-label="t('financeDocuments.actions.delete')" :pending="record.removing" :disabled="!record.hydrated" color="error" @confirm="record.remove()" @cancel="record.confirming = null" />
    <SharedInlineConfirm v-if="record.confirming === 'cancel'" :title="t('financeDocuments.confirm.cancel', { name: record.title })" :description="t('financeDocuments.confirm.cancelHint')" :confirm-label="t('financeDocuments.actions.cancel')" :pending="record.posting" :disabled="!record.hydrated" color="error" @confirm="record.change('cancel')" @cancel="record.confirming = null" />
    <SharedInlineConfirm v-if="record.confirming === 'reset'" :title="t('financeDocuments.confirm.reset', { name: record.title })" :description="t('financeDocuments.confirm.resetHint')" :confirm-label="t('financeDocuments.actions.resetToDraft')" :pending="record.posting" :disabled="!record.hydrated" color="warning" @confirm="record.change('reset-to-draft')" @cancel="record.confirming = null" />
    <SharedInlineConfirm v-if="record.confirming === 'debit'" :title="t('financeDocuments.confirm.debit', { name: record.title })" :confirm-label="t('financeDocuments.actions.debitNote')" :pending="record.creatingDebitNote" :disabled="!record.hydrated" color="primary" @confirm="record.createDebitNote()" @cancel="record.confirming = null">
      <div class="mt-3 grid gap-3">
        <UFormField :label="t('financeDocuments.confirm.debitReason')" name="finance-debit-reason"><UInput id="finance-debit-reason" v-model="record.debitReason" class="w-full" maxlength="255" /></UFormField>
        <USwitch v-model="record.debitCopyLines" :label="t('financeDocuments.confirm.debitCopyLines')" />
      </div>
    </SharedInlineConfirm>
    <SharedInlineConfirm v-if="record.confirming === 'credit'" :title="t('financeDocuments.confirm.credit', { name: record.title })" :description="t('financeDocuments.confirm.creditHint')" :confirm-label="t('financeDocuments.actions.creditNote')" :pending="record.creatingCreditNote" :disabled="!record.hydrated" color="primary" @confirm="record.createCreditNote()" @cancel="record.confirming = null">
      <div class="mt-3 grid gap-3">
        <UFormField :label="t('financeDocuments.confirm.creditReason')" name="finance-credit-reason"><UInput id="finance-credit-reason" v-model="record.creditReason" class="w-full" maxlength="255" /></UFormField>
      </div>
    </SharedInlineConfirm>

    <InvoiceForm
      v-if="record.editing && record.actions.can('edit') && !record.invoice.approval.frozen"
      :move-type="moveType"
      :record-id="record.invoice.id"
      :initial="invoiceDraftFromRecord(record.invoice)"
      :known-partner="record.invoice.partner"
      :back-to="record.backTo"
      @saved="record.editing = false"
      @cancel="record.editing = false"
    />
    <InvoiceLinesPanel v-else :invoice="record.invoice" />
  </template>
</template>
