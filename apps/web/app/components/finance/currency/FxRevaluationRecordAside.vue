<script setup lang="ts">
import { entryPath } from './currencyModel'
import type { FxRevaluationRecordState } from './useFxRevaluationRecord'

// The aside of a revaluation: the policies it ran with and links to every entry it booked (the revaluation, its reversal,
// the releases at settlement and the cancellation entries).
const props = defineProps<{ record: FxRevaluationRecordState }>()
const { t } = useI18n()
const { can } = useAccess()
const canOpenEntries = computed(() => can('finance.entries.read'))
const entries = computed(() => {
  const run = props.record.run
  if (!run) return []
  return [
    ...(run.move_id ? [{ id: run.move_id, kind: 'revaluation' }] : []),
    ...(run.reversal_move_id ? [{ id: run.reversal_move_id, kind: 'reversal' }] : []),
    ...run.release_move_ids.map(id => ({ id, kind: 'release' })),
    ...run.cancel_move_ids.map(id => ({ id, kind: 'cancellation' })),
  ]
})
</script>

<template>
  <SharedPropertiesPanel v-if="record.run">
    <SharedPropertyRow :label="t('financeCurrency.fx.columns.date')"><bdi class="tabular-nums">{{ record.run.date }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('financeCurrency.fx.columns.method')" :value="t(`finance.sections.currency.method.options.${record.run.method}`)" />
    <SharedPropertyRow :label="t('financeCurrency.fx.columns.reversal')">
      <template v-if="record.run.reversal_date">{{ t('financeCurrency.fx.reversedOn') }} <bdi class="tabular-nums">{{ record.run.reversal_date }}</bdi></template>
      <template v-else>{{ t('finance.sections.currency.reversal.options.none') }}</template>
    </SharedPropertyRow>
    <SharedPropertyRow v-if="record.run.cancelled_by" :label="t('financeCurrency.fx.cancel.by')" :value="record.run.cancelled_by.name" />
    <SharedPropertyRow v-if="record.run.cancel_reason" :label="t('financeCurrency.fx.cancel.reason')" :value="record.run.cancel_reason" />
    <SharedPropertyRow :label="t('financeCurrency.fx.entries.title')">
      <span v-if="!entries.length" class="text-muted">{{ t('financeCurrency.fx.entries.none') }}</span>
      <ul v-else class="grid gap-1" data-testid="finance-fx-entries">
        <li v-for="entry in entries" :key="entry.id">
          <NuxtLink v-if="canOpenEntries" :to="entryPath(entry.id)" class="underline" :data-testid="`finance-fx-entry-${entry.kind}`">{{ t(`financeCurrency.fx.entries.${entry.kind}`) }} <bdi dir="ltr">#{{ entry.id }}</bdi></NuxtLink>
          <span v-else>{{ t(`financeCurrency.fx.entries.${entry.kind}`) }} <bdi dir="ltr">#{{ entry.id }}</bdi></span>
        </li>
      </ul>
    </SharedPropertyRow>
  </SharedPropertiesPanel>
</template>
