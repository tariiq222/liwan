<script setup lang="ts">
import type { InventoryProductPick } from '@liwan/contracts'
import { useInventoryProductPick } from '@/composables/inventory/useInventoryProductPick'

// Inventory holds product.product variants. The priced shared catalog picker holds product.template ids.
const props = defineProps<{ modelValue: number | null; exclude?: number[]; disabled?: boolean; ariaLabel?: string }>()
const emit = defineEmits<{ 'update:modelValue': [value: number | null]; resolve: [product: InventoryProductPick | null] }>()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const search = ref('')
const off = computed(() => !hydrated.value || !!props.disabled)
const query = useInventoryProductPick(search, computed(() => !off.value))
const items = computed(() => {
  const excluded = new Set(props.exclude ?? [])
  return (query.data.value?.items ?? []).filter(product => !excluded.has(product.id))
})
</script>

<template>
  <SharedPickList
    :model-value="props.modelValue"
    :items="items"
    :loading="query.isLoading.value"
    :error="query.error.value"
    :disabled="off"
    test-id="inventory-product-picker"
    :search-label="t('inventory.productPicker.search')"
    :list-label="t('inventory.productPicker.listLabel')"
    :empty-text="t('inventory.productPicker.empty')"
    :aria-label="props.ariaLabel"
    :create-to="can('products.manage') ? '/products/new' : undefined"
    :create-label="t('app.productPicker.create')"
    @update:model-value="emit('update:modelValue', $event)"
    @resolve="emit('resolve', $event)"
    @update:search="search = $event"
    @retry="query.refetch()"
  >
    <template #row="{ item: product }">
      <span class="min-w-0 flex-1 truncate text-sm font-medium text-highlighted">{{ product.name }}</span>
    </template>
  </SharedPickList>
</template>
