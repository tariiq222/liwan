<script setup lang="ts">
import ChequeDepositForm from '@/components/finance/cheques/ChequeDepositForm.vue'
import ChequeDepositList from '@/components/finance/cheques/ChequeDepositList.vue'
import { CHEQUE_DEPOSITS_PATH } from '@/components/finance/cheques/chequeModel'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const backTo = computed(() => safeReturnTo(route.query.returnTo, CHEQUE_DEPOSITS_PATH, ['/finance']))
function saved(created: { id: number }) {
  void navigateTo({ path: `${CHEQUE_DEPOSITS_PATH}/${created.id}`, query: { returnTo: backTo.value } }, { replace: true })
}
</script>

<template>
  <SharedListPage :title="t('financeCheques.deposits.title')" hide-header>
    <ChequeDepositList background />
  </SharedListPage>
  <SharedCreatePanel :title="t('financeCheques.deposits.new')" :back-to="backTo">
    <ChequeDepositForm v-if="can('finance.payments.manage')" :back-to="backTo" @saved="saved" />
    <SharedForbiddenState v-else :description="t('financeCheques.forbidden')" />
  </SharedCreatePanel>
</template>
