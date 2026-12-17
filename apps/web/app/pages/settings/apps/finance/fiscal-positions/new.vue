<script setup lang="ts">
import { returnToQuery, safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import FiscalPositionEditor from '@/components/finance/records/FiscalPositionEditor.vue'
import FiscalPositionsSection from '@/components/finance/records/FiscalPositionsSection.vue'

const LIST_PATH = '/settings/apps/finance/fiscal-positions'
const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const router = useRouter()
const canRead = computed(() => can('finance.taxes.read'))
const canManage = computed(() => can('finance.taxes.manage'))
const backTo = computed(() => safeReturnTo(route.query.returnTo, LIST_PATH, [LIST_PATH]))
function created(id: number) {
  void router.replace({ path: `${LIST_PATH}/${id}`, query: returnToQuery(backTo.value) })
}
</script>

<template>
  <SharedListPage :title="t('financeRecords.fiscalPositions.title')" hide-header>
    <FiscalPositionsSection v-if="canRead" background />
  </SharedListPage>
  <SharedCreatePanel :title="t('financeRecords.fiscalPositions.new')" :back-to="backTo">
    <FiscalPositionEditor v-if="canManage" @done="created" @cancel="router.push(backTo)" />
    <SharedForbiddenState v-else :description="t('financeRecords.forbidden')" />
  </SharedCreatePanel>
</template>
