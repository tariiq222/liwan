<script setup lang="ts">
import ChequeList from '@/components/finance/cheques/ChequeList.vue'
import { CHEQUE_DEPOSITS_PATH } from '@/components/finance/cheques/chequeModel'
import { useChequeListPage } from '@/components/finance/cheques/useChequeListPage'

const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const page = useChequeListPage()
const depositsTo = computed(() => can('finance.payments.read') ? CHEQUE_DEPOSITS_PATH : undefined)
</script>

<template>
  <SharedListPage v-bind="page">
    <template v-if="page.filters && can('finance.payments.read')" #kpis>
      <SharedKpiStrip v-if="page.kpis.shown && !page.kpis.error" :tiles="page.kpis.tiles" :loading="page.kpis.loading" :label="page.kpis.label" data-testid="finance-cheque-kpis" />
    </template>
    <template v-if="depositsTo" #actions>
      <UButton color="neutral" variant="outline" icon="i-lucide-layers" :to="depositsTo" :disabled="!hydrated" :label="t('financeCheques.deposits.link')" data-testid="finance-cheque-deposits" />
    </template>
    <ChequeList />
  </SharedListPage>
</template>
