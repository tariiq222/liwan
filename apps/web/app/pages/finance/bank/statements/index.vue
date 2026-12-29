<script setup lang="ts">
import BankStatementList from '@/components/finance/bank/BankStatementList.vue'
import { BANK_STATEMENTS_PATH } from '@/components/finance/bank/bankModel'
import { useBankListPage } from '@/components/finance/bank/useBankListPage'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const { me } = useMe()
const hydrated = useHydrated()
const page = useBankListPage()
const importTo = computed(() => !me.value?.platform?.is_demo && can('finance.bank.manage') ? { path: `${BANK_STATEMENTS_PATH}/new`, query: { kind: 'import', returnTo: route.fullPath } } : undefined)
</script>

<template>
  <SharedListPage v-bind="page.header">
    <template v-if="importTo" #actions>
      <UButton color="neutral" variant="outline" icon="i-lucide-file-up" :to="importTo" :disabled="!hydrated" :label="t('financeBank.import.link')" data-testid="finance-bank-import-link" />
    </template>
    <template v-if="page.allowed" #kpis>
      <SharedKpiStrip v-if="page.kpis.shown && !page.kpis.error" :tiles="page.kpis.tiles" :loading="page.kpis.loading" :label="page.kpis.label" data-testid="finance-bank-kpis" />
    </template>
    <BankStatementList />
  </SharedListPage>
</template>
