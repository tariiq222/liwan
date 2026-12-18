<script setup lang="ts">
import ExpenseClaimForm from '@/components/hr/expenses/ExpenseClaimForm.vue'
import { owningListBack } from '@/utils/recordListOrigin'
import type { HrExpenseClaim } from '@liwan/contracts'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()

const sourcePaths = useRecordListPaths(['/hr/expenses'])
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
const settings = useHrExpenseSettings()
const categories = useHrExpenseCategories('true')
// Custody funding is offered only while the company has custody on, and only for the claimant's own issued custody.
const custodyOn = computed(() => settings.data.value?.custody === 'on')
const custodies = useHrCustodyList({ mine: true, state: 'issued', limit: 100 }, custodyOn)

function saved(claim: HrExpenseClaim) {
  void navigateTo({
    path: `/hr/expenses/${claim.id}`,
    query: { returnTo: router.resolve(backTo.value).fullPath },
  }, { replace: true })
}
</script>

<template>
  <SharedCreatePanel :title="t('hrExpenses.new')" :back-to="backTo">
    <SharedPageState
      :loading="settings.isLoading.value || categories.isLoading.value || (custodyOn && custodies.isLoading.value)"
      :error="settings.error.value ?? categories.error.value ?? custodies.error.value"
      @retry="settings.refetch(); categories.refetch(); custodies.refetch()"
    >
      <ExpenseClaimForm
        v-if="settings.data.value && categories.data.value"
        :categories="categories.data.value.items"
        :custodies="custodyOn ? custodies.data.value?.items ?? [] : []"
        :currency="settings.data.value.currency"
        :back-to="backTo"
        @saved="saved"
      />
    </SharedPageState>
  </SharedCreatePanel>
</template>
