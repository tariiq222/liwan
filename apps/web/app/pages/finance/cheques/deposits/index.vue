<script setup lang="ts">
import ChequeDepositList from '@/components/finance/cheques/ChequeDepositList.vue'
import { CHEQUE_DEPOSITS_PATH } from '@/components/finance/cheques/chequeModel'
import { depositFiltersFromQuery, depositListParams } from '@/components/finance/cheques/chequeDepositModel'
import { useListFilterQuery, useListLocation } from '@/components/finance/invoices/listLocation'
import { useFinanceChequeDeposits } from '@/composables/finance/useFinanceCheques'

const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('finance.payments.read'))
const filterQuery = useListFilterQuery(CHEQUE_DEPOSITS_PATH, false)
const filters = computed(() => depositFiltersFromQuery(filterQuery.value))
const query = useFinanceChequeDeposits(() => depositListParams(filters.value), allowed)
const location = useListLocation(CHEQUE_DEPOSITS_PATH, false)
const total = computed(() => query.data.value?.total ?? 0)
const createTo = computed(() => can('finance.payments.manage') ? { path: `${CHEQUE_DEPOSITS_PATH}/new`, query: { returnTo: location.value } } : undefined)
const tags = computed(() => query.data.value ? [{ label: t('financeDocuments.countTag', { count: total.value }, total.value), kind: 'count' as const }] : [])
</script>

<template>
  <SharedListPage
    :title="t('financeCheques.deposits.title')"
    :back-to="'/finance/cheques'"
    :create-to="createTo"
    :create-label="t('financeCheques.deposits.new')"
    create-test-id="finance-cheque-deposit-new"
    :tags="tags"
  >
    <SharedForbiddenState v-if="!allowed" :description="t('financeCheques.forbidden')" />
    <ChequeDepositList v-else />
  </SharedListPage>
</template>
