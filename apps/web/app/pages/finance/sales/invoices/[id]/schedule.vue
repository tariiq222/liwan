<script setup lang="ts">
import FinanceScheduleForm from '@/components/finance/schedule/FinanceScheduleForm.vue'
import { INVOICE_KINDS, invoiceRecordPath, invoiceTitle } from '@/components/finance/invoices/invoiceKinds'
import { readFinanceActions } from '@/components/finance/financeActions'
import { useFinanceInvoice } from '@/composables/finance/useFinanceInvoices'
import { recordParentTo } from '@/utils/recordListOrigin'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const kind = INVOICE_KINDS.out_invoice
const id = computed(() => Number(route.params.id))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const canPost = computed(() => can('finance.invoices.post'))
const query = useFinanceInvoice(computed(() => validId.value && canPost.value ? id.value : null))
const invoice = computed(() => query.data.value)
const actions = computed(() => invoice.value ? readFinanceActions(invoice.value) : null)
const allowsSchedule = computed(() => Boolean(invoice.value?.move_type === 'out_invoice' && actions.value?.can('schedule')))
const blockedReason = computed(() => actions.value?.blockedReason('schedule') ?? null)
const title = computed(() => invoice.value ? invoiceTitle(invoice.value, t('financeDocuments.draftNumber')) : undefined)
const backTo = computed(() => validId.value ? recordParentTo(invoiceRecordPath('out_invoice', id.value), {
  ...route.query, listOrigin: route.query.listOrigin ?? route.query.returnTo ?? null,
}, [kind.listPath], route.hash) : kind.listPath)
const saved = () => navigateTo(backTo.value, { replace: true })
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('finance.recurring.schedule.pageTitle')" :description="title" :back-to="backTo" />
    <SharedForbiddenState v-if="!canPost" :description="t('financeDocuments.forbidden')" />
    <SharedPageState v-else :loading="query.isLoading.value" :error="query.error.value" :empty="!invoice" :empty-text="t('errors.notFound')" @retry="query.refetch">
      <FinanceScheduleForm v-if="invoice && allowsSchedule" :key="invoice.id" family="invoices" :record-id="invoice.id" :record-date="invoice.invoice_date ?? invoice.date" :schedule="invoice.schedule" :back-to="backTo" @saved="saved" />
      <UAlert v-else color="warning" variant="subtle" :title="blockedReason ? t(`finance.actionBlocked.${blockedReason}`) : t('finance.recurring.errors.notSchedulable')" />
    </SharedPageState>
  </SharedPageContainer>
</template>
