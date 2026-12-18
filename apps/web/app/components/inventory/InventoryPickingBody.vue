<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { InventoryPickingLine } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { formatQuantity, formatQuantityWithUnit } from '@/composables/inventory/inventoryFormat'
import { pickingPath } from '@/composables/inventory/inventoryPaths'
import { titleMeta } from '@/composables/inventory/inventoryTable'
import type { InventoryPickingRecordState } from '@/composables/inventory/useInventoryPickingRecord'

// The body of a picking's record page: the refusal of the last action, the open confirmation (cancel, or validate with the
// done quantity of each line), the route and the lines. A line done for less than its demand leaves a backorder.
const props = defineProps<{ record: InventoryPickingRecordState }>()
const { t } = useI18n()
const dash = computed(() => t('app.notAvailable'))
const validating = computed(() => props.record.confirming === 'validate')
const columns = computed<TableColumn<InventoryPickingLine>[]>(() => [
  { id: 'product', header: t('inventory.pickings.lines.product'), meta: titleMeta<InventoryPickingLine>() },
  { id: 'demand', header: t('inventory.pickings.lines.demand'), meta: { class: { th: 'text-end', td: 'text-end' } } },
  { id: 'reserved', header: t('inventory.pickings.lines.reserved'), meta: { class: { th: 'text-end', td: 'text-end' } } },
  { id: 'done', header: t('inventory.pickings.lines.done'), meta: { class: { th: 'text-end', td: 'text-end' } } },
])
function setDone(lineId: number, value: number | null | undefined) { props.record.done[lineId] = value ?? null }
</script>

<template>
  <div v-if="record.picking" class="liwan-page-stack">
    <InventoryRefusal :error="record.error" :title="t('inventory.pickings.actionError')" />
    <SharedInlineConfirm
      v-if="record.confirming === 'cancel'"
      color="warning"
      :title="t('inventory.pickings.cancelTitle', { name: record.picking.name })"
      :description="t('inventory.pickings.cancelBody')"
      :confirm-label="t('inventory.actions.cancel')"
      :pending="record.busy"
      @cancel="record.confirming = null"
      @confirm="record.cancel()"
    />
    <SharedInlineConfirm
      v-if="validating"
      color="primary"
      :title="t('inventory.pickings.validateTitle', { name: record.picking.name })"
      :description="record.shortLines ? t('inventory.pickings.validateBackorder', { count: record.shortLines }, record.shortLines) : t('inventory.pickings.validateBody')"
      :confirm-label="t('inventory.actions.validate')"
      :pending="record.busy"
      :disabled="!record.canValidate"
      @cancel="record.confirming = null"
      @confirm="record.validate()"
    />
    <SharedRecordSection :title="t('inventory.pickings.details')">
      <dl class="grid gap-3 sm:grid-cols-2">
        <SharedPropertyRow :label="t('inventory.pickings.columns.route')" :value="t('inventory.route', { source: record.picking.source_location.name, destination: record.picking.destination_location.name })" />
        <SharedPropertyRow :label="t('inventory.pickings.columns.warehouse')" :value="record.picking.warehouse?.name ?? dash" />
        <SharedPropertyRow :label="t('inventory.pickings.columns.partner')" :value="record.picking.partner?.name ?? dash" />
        <SharedPropertyRow :label="t('inventory.pickings.columns.scheduled')" :value="record.picking.scheduled_date ? formatDateTime(record.picking.scheduled_date) : dash" />
        <SharedPropertyRow :label="t('inventory.pickings.sourceDocument')" :value="record.picking.source?.name ?? dash" />
        <SharedPropertyRow :label="t('inventory.pickings.backorderOf')">
          <NuxtLink v-if="record.picking.backorder_of" :to="pickingPath(record.picking.backorder_of.id)" class="font-medium hover:underline"><bdi>{{ record.picking.backorder_of.name }}</bdi></NuxtLink>
          <template v-else>{{ dash }}</template>
        </SharedPropertyRow>
      </dl>
      <p v-if="record.picking.note" class="mt-3 whitespace-pre-line text-sm text-muted">{{ record.picking.note }}</p>
    </SharedRecordSection>
    <SharedRecordSection :title="t('inventory.pickings.linesTitle')">
      <SharedDataTable :rows="record.picking.lines" :columns="columns" row-key="id" :caption="t('inventory.pickings.linesTitle')" data-testid="inventory-picking-lines">
        <template #product-cell="{ row }"><span class="block min-w-0 truncate font-semibold text-highlighted" :title="row.original.product.name">{{ row.original.product.name }}</span></template>
        <template #demand-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatQuantityWithUnit(row.original.demand, row.original.unit) }}</bdi></template>
        <template #reserved-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatQuantity(row.original.reserved) }}</bdi></template>
        <template #done-cell="{ row }">
          <UInputNumber v-if="validating" :model-value="record.done[row.original.id] ?? undefined" class="w-32" :min="0" :max="row.original.demand" :step="1" :aria-label="`${t('inventory.pickings.lines.done')}: ${row.original.product.name}`" :disabled="record.busy" :data-testid="`inventory-picking-done-${row.original.id}`" @update:model-value="value => setDone(row.original.id, value)" />
          <bdi v-else dir="ltr" class="tabular-nums">{{ formatQuantity(row.original.done) }}</bdi>
        </template>
      </SharedDataTable>
    </SharedRecordSection>
  </div>
</template>
