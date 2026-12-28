<script setup lang="ts">
import CustodyForm from '@/components/hr/expenses/CustodyForm.vue'
import { owningListBack } from '@/utils/recordListOrigin'
import type { HrCustody } from '@liwan/contracts'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()

const sourcePaths = useRecordListPaths(['/hr/custody'])
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
const settings = useHrExpenseSettings()

function saved(custody: HrCustody) {
  void navigateTo({
    path: `/hr/custody/${custody.id}`,
    query: { returnTo: router.resolve(backTo.value).fullPath },
  }, { replace: true })
}
</script>

<template>
  <SharedActionModal size="md" :title="t('hrExpenses.custody.new')" :back-to="backTo">
    <SharedPageState :loading="settings.isLoading.value" :error="settings.error.value" @retry="settings.refetch">
      <CustodyForm v-if="settings.data.value" :currency="settings.data.value.currency" :back-to="backTo" @saved="saved" />
    </SharedPageState>
  </SharedActionModal>
</template>
