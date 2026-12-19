<script setup lang="ts">
import PurchaseOrderDirectory from '@/components/purchase/PurchaseOrderDirectory.vue'
import PurchaseOrderForm from '@/components/purchase/PurchaseOrderForm.vue'
import { PURCHASE_LIST_PATH } from '@/composables/purchase/purchaseListParams'
import { safeListReturnTo } from '@/composables/useRouteListFilters'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const backTo = computed(() => safeListReturnTo(PURCHASE_LIST_PATH, route.query.returnTo))
function opened(id: number) { void navigateTo({ path: `${PURCHASE_LIST_PATH}/${id}`, query: { returnTo: backTo.value } }, { replace: true }) }
</script>

<template>
  <SharedListPage :title="t('purchase.title')" hide-header>
    <PurchaseOrderDirectory background />
  </SharedListPage>
  <SharedCreatePanel size="wide" :title="t('purchase.new')" :back-to="backTo">
    <SharedForbiddenState v-if="!can('purchase.orders.manage')" />
    <PurchaseOrderForm v-else :back-to="backTo" @saved="order => opened(order.id)" />
  </SharedCreatePanel>
</template>
