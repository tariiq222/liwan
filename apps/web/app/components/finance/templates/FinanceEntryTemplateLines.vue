<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceEntryTemplateLine } from '@liwan/contracts'

// Read-only lines table of an entry template: sequence (L<n>), label, account, partner, direction, kind and formula.
defineProps<{ lines: readonly FinanceEntryTemplateLine[] }>()
const { t } = useI18n()

const columns = computed<TableColumn<FinanceEntryTemplateLine>[]>(() => [
  { id: 'sequence', header: t('finance.recurring.templates.lines.sequence') },
  { id: 'name', header: t('finance.recurring.templates.lines.label') },
  { id: 'account', header: t('financeAccounting.form.account') },
  { id: 'partner', header: t('financeAccounting.form.partner') },
  { id: 'direction', header: t('finance.recurring.templates.lines.direction') },
  { id: 'kind', header: t('finance.recurring.templates.lines.kind') },
])
const dash = computed(() => t('app.notAvailable'))
</script>

<template>
  <SharedRecordSection variant="list" :title="t('finance.recurring.templates.lines.title')" data-testid="finance-template-lines">
    <SharedDataTable bare :rows="[...lines]" :columns="columns" row-key="id" :caption="t('finance.recurring.templates.lines.title')">
      <template #sequence-cell="{ row }">
        <bdi dir="ltr" class="font-mono text-xs font-semibold text-highlighted">L{{ row.original.sequence }}</bdi>
      </template>
      <template #name-cell="{ row }">{{ row.original.name }}</template>
      <template #account-cell="{ row }">{{ row.original.account.name }}</template>
      <template #partner-cell="{ row }">{{ row.original.partner?.name ?? dash }}</template>
      <template #direction-cell="{ row }">
        <SharedStatusBadge size="sm" :tone="row.original.direction === 'debit' ? 'info' : 'neutral'" :label="t(`finance.recurring.templates.directions.${row.original.direction}`)" />
      </template>
      <template #kind-cell="{ row }">
        <span class="flex flex-wrap items-center gap-1.5">
          <SharedStatusBadge size="sm" :tone="row.original.kind === 'computed' ? 'primary' : 'neutral'" :label="t(`finance.recurring.templates.kinds.${row.original.kind}`)" />
          <code v-if="row.original.formula" dir="ltr" class="rounded-inner bg-muted px-1.5 py-0.5 text-xs text-highlighted">{{ row.original.formula }}</code>
        </span>
      </template>
      <template #mobile-row="{ row }">
        <div class="flex flex-col gap-1.5">
          <div class="flex items-center justify-between gap-2">
            <span class="flex min-w-0 items-center gap-2">
              <bdi dir="ltr" class="font-mono text-xs font-semibold text-muted">L{{ row.sequence }}</bdi>
              <span class="min-w-0 truncate font-semibold text-highlighted">{{ row.name }}</span>
            </span>
            <SharedStatusBadge size="sm" :tone="row.direction === 'debit' ? 'info' : 'neutral'" :label="t(`finance.recurring.templates.directions.${row.direction}`)" />
          </div>
          <p class="truncate text-sm text-muted">{{ row.account.name }}<template v-if="row.partner"> · {{ row.partner.name }}</template></p>
          <div class="flex flex-wrap items-center gap-2">
            <SharedStatusBadge size="sm" :tone="row.kind === 'computed' ? 'primary' : 'neutral'" :label="t(`finance.recurring.templates.kinds.${row.kind}`)" />
            <code v-if="row.formula" dir="ltr" class="rounded-inner bg-muted px-1.5 py-0.5 text-xs text-highlighted">{{ row.formula }}</code>
          </div>
        </div>
      </template>
    </SharedDataTable>
  </SharedRecordSection>
</template>
