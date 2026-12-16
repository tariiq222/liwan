<script setup lang="ts">
import ChequeForm from '@/components/finance/cheques/ChequeForm.vue'
import ChequeList from '@/components/finance/cheques/ChequeList.vue'
import { useChequeCreatePage } from '@/components/finance/cheques/useChequeCreatePage'

const { t } = useI18n()
const page = useChequeCreatePage()
</script>

<template>
  <SharedListPage v-bind="page.list"><ChequeList background /></SharedListPage>
  <SharedCreatePanel :title="page.title" :back-to="page.backTo">
    <ChequeForm v-if="page.allowed" :back-to="page.backTo" @saved="page.saved" />
    <SharedForbiddenState v-else :description="t('financeCheques.forbidden')" />
  </SharedCreatePanel>
</template>
