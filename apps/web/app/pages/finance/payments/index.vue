<script setup lang="ts">
import PaymentList from '@/components/finance/payments/PaymentList.vue'
import { standalonePaymentLink, transferPaymentLink } from '@/components/finance/payments/paymentModel'
import { usePaymentListPage } from '@/components/finance/payments/usePaymentListPage'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const hydrated = useHydrated()
const page = usePaymentListPage()
const canManage = computed(() => can('finance.payments.manage'))
const transferTo = computed(() => canManage.value ? transferPaymentLink(route.fullPath) : undefined)
const standaloneTo = computed(() => canManage.value ? standalonePaymentLink(route.fullPath) : undefined)
</script>

<template>
  <SharedListPage v-bind="page">
    <template v-if="transferTo || standaloneTo" #actions>
      <UButton v-if="transferTo" color="neutral" variant="outline" icon="i-lucide-arrow-left-right" :to="transferTo" :disabled="!hydrated" :label="t('financeDocuments.payments.transfer.link')" data-testid="finance-payment-transfer-new" />
      <UButton v-if="standaloneTo" color="neutral" variant="outline" icon="i-lucide-banknote" :to="standaloneTo" :disabled="!hydrated" :label="t('financeDocuments.payments.standalone.link')" data-testid="finance-payment-standalone-new" />
    </template>
    <PaymentList />
  </SharedListPage>
</template>
