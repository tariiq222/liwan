<script setup lang="ts">
import { formatQuantity } from '@/composables/inventory/inventoryFormat'
import type { NegativeStockItem } from '@/composables/inventory/inventoryErrors'

// The products and places a negative-stock refusal names, each with the balance it is (or would be left) at.
defineProps<{ items: NegativeStockItem[] }>()
const { t } = useI18n()
</script>

<template>
  <ul class="grid gap-1 rounded-control border border-default px-3 py-2" :aria-label="t('inventory.errors.itemsLabel')" data-testid="inventory-refusal-items">
    <li v-for="item in items" :key="`${item.product}-${item.location}`" class="flex min-w-0 items-center justify-between gap-4 text-sm">
      <span class="min-w-0 truncate text-highlighted">{{ item.product }} · {{ item.location }}</span>
      <bdi dir="ltr" class="shrink-0 font-medium tabular-nums text-error">{{ formatQuantity(item.quantity) }}</bdi>
    </li>
  </ul>
</template>
