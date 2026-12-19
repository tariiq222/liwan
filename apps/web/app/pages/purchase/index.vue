<script setup lang="ts">
import PurchaseOrderDirectory from '@/components/purchase/PurchaseOrderDirectory.vue'
import { PURCHASE_LIST_KEYS, PURCHASE_LIST_PATH } from '@/composables/purchase/purchaseListParams'
import { listLocation } from '@/composables/useRouteListFilters'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
// The create link carries the list's state as its returnTo, so closing the panel returns to the same list.
const createTo = computed(() => can('purchase.orders.manage')
  ? { path: '/purchase/new', query: { returnTo: listLocation(PURCHASE_LIST_PATH, PURCHASE_LIST_KEYS, route.query, route.hash) } }
  : undefined)
</script>

<template>
  <SharedListPage :title="t('purchase.title')" :create-to="createTo" :create-label="t('purchase.new')" create-test-id="purchase-new">
    <PurchaseOrderDirectory />
  </SharedListPage>
</template>
