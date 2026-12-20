<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { InventoryClosingLine, InventoryClosingPreview } from '@liwan/contracts'
import { formatClosingAmount } from '@/composables/inventory/inventoryFormat'

// What the closing would post at the chosen day: the blockers that stop it, the two totals and one row per account. It is a
// read of the books against the stock, so nothing here is written until the actions below post exactly this preview.
const props = defineProps<{ preview: InventoryClosingPreview; loading?: boolean }>()
const { t } = useI18n()
const end = { class: { th: 'text-end', td: 'text-end' } }
const columns = computed<TableColumn<InventoryClosingLine>[]>(() => [
  { id: 'code', header: t('inventory.valuation.lines.code') },
  { id: 'account', header: t('inventory.valuation.lines.account'), meta: { title: true } as TableColumn<InventoryClosingLine>['meta'] },
  { id: 'debit', header: t('inventory.valuation.lines.debit'), meta: end },
  { id: 'credit', header: t('inventory.valuation.lines.credit'), meta: end },
])
const blocked = computed(() => props.preview.blockers.length > 0)
// With nothing to post the blocker alone says so; the empty table would repeat it.
const showEmpty = computed(() => !props.loading && props.preview.lines.length === 0 && !blocked.value)
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)" data-testid="inventory-closing-preview">
    <UAlert v-if="blocked" role="alert" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('inventory.valuation.blockedTitle')" data-testid="inventory-closing-blockers">
      <template #description>
        <ul class="grid gap-1">
          <li v-for="code in preview.blockers" :key="code" :data-testid="`inventory-closing-blocker-${code}`">{{ t(`inventory.valuation.blockers.${code}`) }}</li>
        </ul>
      </template>
    </UAlert>
    <div class="liwan-auto-grid gap-(--liwan-gap-card)">
      <SharedMetricTile density="compact" icon="i-lucide-arrow-down-to-line" :label="t('inventory.valuation.totals.debit')" :value="formatClosingAmount(preview.totals.debit)" value-dir="ltr" data-testid="inventory-closing-debit" />
      <SharedMetricTile density="compact" icon="i-lucide-arrow-up-from-line" :label="t('inventory.valuation.totals.credit')" :value="formatClosingAmount(preview.totals.credit)" value-dir="ltr" data-testid="inventory-closing-credit" />
    </div>
    <SharedListCard data-testid="inventory-closing-lines">
      <SharedEmptyState v-if="showEmpty" icon="i-lucide-circle-check" class="m-(--liwan-card-pad-dense)" :title="t('inventory.valuation.lines.empty')" />
      <div v-else-if="preview.lines.length" class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,560px)]">
        <SharedDataTable bare :rows="preview.lines" :columns="columns" :row-key="line => line.account.id" :loading="loading" :caption="t('inventory.valuation.lines.title')">
          <template #code-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ row.original.account.code }}</bdi></template>
          <template #account-cell="{ row }"><span class="block min-w-0 truncate font-semibold text-highlighted" :title="row.original.account.name">{{ row.original.account.name }}</span></template>
          <template #debit-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatClosingAmount(row.original.debit) }}</bdi></template>
          <template #credit-cell="{ row }"><bdi dir="ltr" class="tabular-nums">{{ formatClosingAmount(row.original.credit) }}</bdi></template>
          <template #mobile-row="{ row }">
            <div class="flex min-w-0 items-center justify-between gap-3">
              <span class="min-w-0 truncate font-semibold text-highlighted"><bdi dir="ltr" class="tabular-nums">{{ row.account.code }}</bdi> · {{ row.account.name }}</span>
              <bdi dir="ltr" class="shrink-0 tabular-nums">{{ formatClosingAmount(row.debit || row.credit) }}</bdi>
            </div>
          </template>
        </SharedDataTable>
      </div>
    </SharedListCard>
  </div>
</template>
