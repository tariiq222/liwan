<script setup lang="ts">
import type { InventoryProductPick } from '@liwan/contracts'
import { INVENTORY_LIMITS } from '@liwan/contracts'
import { addDraftLine, removeDraftLine, type DraftLine } from '@/composables/inventory/inventoryLines'

// The product lines of a transfer or a count: pick a product to add a line, type its number, remove it. `initial` is what a
// new line starts at (a transfer starts at 1; a count starts empty so every line is counted on purpose). `allowZero` says
// whether zero is a valid number (a count may find nothing left). `quantityLabel` names the number («الكمية» or «العدد»).
// A product appears once, and `maxLines` is the server's limit.
const props = defineProps<{ lines: DraftLine[]; initial: number | null; allowZero: boolean; quantityLabel: string; maxLines: number; disabled?: boolean; submitted?: boolean }>()
const emit = defineEmits<{ 'update:lines': [lines: DraftLine[]] }>()
const { t } = useI18n()
const picked = ref<number | null>(null)
const excluded = computed(() => props.lines.map(line => line.productId))
const full = computed(() => props.lines.length >= props.maxLines)

function onPick(product: InventoryProductPick | null) {
  if (!product || full.value) return
  emit('update:lines', addDraftLine(props.lines, { productId: product.id, name: product.name }, props.initial))
  picked.value = null
}
function setQuantity(productId: number, value: number | null | undefined) {
  emit('update:lines', props.lines.map(line => line.productId === productId ? { ...line, quantity: value ?? null } : line))
}
const invalid = (line: DraftLine) => props.submitted && (line.quantity === null || line.quantity < 0 || (!props.allowZero && line.quantity === 0))
</script>

<template>
  <div class="flex flex-col gap-4" data-testid="inventory-lines">
    <ul v-if="lines.length" class="flex flex-col divide-y divide-default rounded-control ring ring-default" :aria-label="t('inventory.lines.listLabel')">
      <li v-for="line in lines" :key="line.productId" class="flex min-w-0 flex-wrap items-center gap-3 px-3 py-2" :data-testid="`inventory-line-${line.productId}`">
        <span class="min-w-0 flex-1 truncate text-sm font-medium text-highlighted" :title="line.name">{{ line.name }}</span>
        <UFormField :error="invalid(line) ? t('inventory.lines.quantityInvalid') : undefined" class="w-36">
          <UInputNumber :model-value="line.quantity ?? undefined" class="w-full" :min="0" :max="INVENTORY_LIMITS.quantity" :step="1" :aria-label="`${quantityLabel}: ${line.name}`" :disabled="disabled" :data-testid="`inventory-line-quantity-${line.productId}`" @update:model-value="value => setQuantity(line.productId, value)" />
        </UFormField>
        <UButton type="button" color="neutral" variant="ghost" icon="i-lucide-x" :aria-label="t('inventory.lines.remove', { name: line.name })" :disabled="disabled" @click="emit('update:lines', removeDraftLine(lines, line.productId))" />
      </li>
    </ul>
    <p v-else class="text-sm text-muted" :class="{ 'text-error': submitted }">{{ t('inventory.lines.empty') }}</p>
    <UFormField :label="t('inventory.lines.add')" :help="full ? t('inventory.lines.full', { count: maxLines }) : t('inventory.lines.addHint')">
      <InventoryProductPicker v-model="picked" :exclude="excluded" :disabled="disabled || full" :aria-label="t('inventory.lines.add')" @resolve="onPick" />
    </UFormField>
  </div>
</template>
