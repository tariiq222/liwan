<script setup lang="ts">
import BankStatementForm from '@/components/finance/bank/BankStatementForm.vue'
import BankImportForm from '@/components/finance/bank/BankImportForm.vue'
import BankStatementList from '@/components/finance/bank/BankStatementList.vue'
import { useBankCreatePage } from '@/components/finance/bank/useBankCreatePage'

const { t } = useI18n()
const page = useBankCreatePage()
</script>

<template>
  <SharedListPage v-bind="page.list.header">
    <template v-if="page.list.allowed" #kpis>
      <SharedKpiStrip v-if="page.list.kpis.shown && !page.list.kpis.error" :tiles="page.list.kpis.tiles" :loading="page.list.kpis.loading" :label="page.list.kpis.label" data-testid="finance-bank-kpis" />
    </template>
    <BankStatementList background />
  </SharedListPage>
  <SharedActionModal size="xl" :title="page.title" :back-to="page.backTo">
    <BankImportForm v-if="page.allowed && page.importing" :back-to="page.backTo" @saved="page.saved" />
    <BankStatementForm v-else-if="page.allowed" :back-to="page.backTo" @saved="page.saved" />
    <SharedForbiddenState v-else :description="t('financeBank.forbidden')" />
  </SharedActionModal>
</template>
