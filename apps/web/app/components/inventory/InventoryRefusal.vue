<script setup lang="ts">
import { negativeStockItems, inventoryErrorMessage } from '@/composables/inventory/inventoryErrors'
import { saveErrorMessage } from '@/utils/formFeedback'

// A refused inventory write, in words. A 422 `negative_stock` / `negative_stock_exists` lists the products and places it
// names (the server bounds the list) under the message; any other refusal reads as its own sentence or the server's text.
const props = defineProps<{ error: unknown; title: string }>()
const { t } = useI18n()
const items = computed(() => negativeStockItems(props.error))
const message = computed(() => inventoryErrorMessage(props.error, t, error => saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))))
</script>

<template>
  <div v-if="error" class="grid gap-2" data-testid="inventory-refusal">
    <UAlert role="alert" color="error" variant="subtle" :title="title" :description="message" />
    <InventoryNegativeItems v-if="items.length" :items="items" />
  </div>
</template>
