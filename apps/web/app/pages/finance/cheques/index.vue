<script setup lang="ts">
import ChequeList from '@/components/finance/cheques/ChequeList.vue'
import { CHEQUE_DEPOSITS_PATH } from '@/components/finance/cheques/chequeModel'
import { useChequeListPage } from '@/components/finance/cheques/useChequeListPage'

const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const page = useChequeListPage()
const depositsTo = computed(() => can('finance.payments.read') ? CHEQUE_DEPOSITS_PATH : undefined)
const setupDescription = computed(() => page.setup.problems.map(key => t(`financeCheques.setup.${key}`)).join(' '))
</script>

<template>
  <SharedListPage v-bind="page.header">
    <template v-if="page.allowed" #kpis>
      <SharedKpiStrip v-if="page.kpis.shown && !page.kpis.error" :tiles="page.kpis.tiles" :loading="page.kpis.loading" :label="page.kpis.label" data-testid="finance-cheque-kpis" />
    </template>
    <template v-if="page.allowed && depositsTo" #actions>
      <UButton color="neutral" variant="outline" icon="i-lucide-layers" :to="depositsTo" :disabled="!hydrated" :label="t('financeCheques.deposits.link')" data-testid="finance-cheque-deposits" />
    </template>
    <div v-if="page.allowed" class="grid gap-(--liwan-gap-card)">
      <UAlert v-if="page.setup.problems.length" color="warning" variant="subtle" icon="i-lucide-landmark" :title="t('financeCheques.setup.title')" :description="setupDescription" data-testid="finance-cheque-setup">
        <template v-if="page.setup.canFix || page.setup.canOpenJournals" #actions>
          <UButton v-if="page.setup.canFix" color="neutral" variant="outline" :loading="page.setup.busy" :disabled="!hydrated" :label="t('financeCheques.setup.action')" data-testid="finance-cheque-setup-journal" @click="page.setup.fix()" />
          <UButton v-else-if="page.setup.canOpenJournals" color="neutral" variant="outline" to="/settings/apps/finance/journals" :label="t('financeCheques.setup.journals')" data-testid="finance-cheque-setup-journals" />
        </template>
      </UAlert>
      <UAlert v-if="page.setup.error" role="alert" color="error" variant="subtle" :title="page.setup.error" data-testid="finance-cheque-setup-error" />
      <ChequeList />
    </div>
    <SharedForbiddenState v-else :description="t('financeCheques.forbidden')" />
  </SharedListPage>
</template>
