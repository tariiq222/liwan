<script setup lang="ts">
import ChequeDepositForm from '@/components/finance/cheques/ChequeDepositForm.vue'
import Money from '@/components/finance/invoices/Money.vue'
import { CHEQUES_PATH, chequeTitle } from '@/components/finance/cheques/chequeModel'
import { useChequeDepositRecord } from '@/components/finance/cheques/useChequeDepositRecord'

const { t } = useI18n()
const record = useChequeDepositRecord()
</script>

<template>
  <SharedRecordPage v-bind="record.header" @retry="record.retry">
    <template v-if="record.deposit && record.actions" #actions>
      <UButton v-if="record.actions.offers('validate')" color="primary" icon="i-lucide-check" :disabled="!record.hydrated || record.busy || !record.actions.can('validate')" :label="t('financeCheques.deposits.validate')" data-testid="finance-cheque-deposit-validate" @click="record.confirming = 'validate'" />
      <UButton v-if="record.actions.offers('edit') && !record.editing" color="neutral" variant="outline" icon="i-lucide-pencil" :disabled="!record.hydrated || record.busy || !record.actions.can('edit')" :label="t('app.edit')" @click="record.editing = true" />
      <UButton v-if="record.actions.can('pdf')" color="neutral" variant="outline" icon="i-lucide-download" :href="record.pdfHref" external :label="t('financeCheques.actions.pdf')" data-testid="finance-cheque-deposit-pdf" />
      <SharedRowActions v-if="record.menu.length" :actions="record.menu" :label="t('financeCheques.actionsFor', { name: record.title })" :disabled="record.busy" />
    </template>
    <UAlert v-if="record.actionError" role="alert" color="error" variant="subtle" :title="record.actionError" />
    <template v-if="record.deposit">
      <SharedInlineConfirm v-if="record.confirming === 'validate'" :title="t('financeCheques.deposits.validateConfirm')" :confirm-label="t('financeCheques.deposits.validate')" :pending="record.busy" @confirm="record.applyConfirmation()" @cancel="record.confirming = null" />
      <SharedInlineConfirm v-else-if="record.confirming === 'reset-to-draft'" color="warning" :title="t('financeCheques.confirm.reset', { name: record.title })" :confirm-label="t('financeCheques.actions.resetToDraft')" :pending="record.busy" @confirm="record.applyConfirmation()" @cancel="record.confirming = null" />
      <SharedInlineConfirm v-else-if="record.confirming === 'delete'" color="error" :title="t('financeCheques.deposits.deleteConfirm')" :confirm-label="t('financeCheques.deposits.delete')" :pending="record.busy" @confirm="record.applyConfirmation()" @cancel="record.confirming = null" />
      <ChequeDepositForm v-if="record.editing && record.actions?.can('edit')" :deposit="record.deposit" @saved="record.editing = false" @cancel="record.editing = false" />
      <SharedRecordSection variant="panel" :title="t('financeCheques.deposits.cheques')">
        <ul class="grid gap-2">
          <SharedSubCard v-for="cheque in record.deposit.cheques" :key="cheque.id" as="li" class="flex flex-wrap items-center justify-between gap-3 text-sm">
            <NuxtLink :to="{ path: `${CHEQUES_PATH}/${cheque.id}`, query: { returnTo: record.backTo } }" class="font-medium text-highlighted"><bdi>{{ chequeTitle(cheque, t('financeCheques.draftNumber')) }}</bdi></NuxtLink>
            <Money :amount="cheque.amount" :currency="cheque.currency" />
          </SharedSubCard>
        </ul>
      </SharedRecordSection>
    </template>
  </SharedRecordPage>
</template>
