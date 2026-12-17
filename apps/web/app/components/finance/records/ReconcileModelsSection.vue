<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { FinanceReconcileModel } from '@liwan/contracts'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { h } from 'vue'
import { useFinanceSettings } from '@/composables/finance/useFinanceSettings'
import { useArchiveSetupReconcileModel, useSetupReconcileModels } from '@/composables/finance/useFinanceRecords'
import RecordArchiveConfirm from './RecordArchiveConfirm.vue'
import RecordsFilters from './RecordsFilters.vue'
import { ruleConditionParts } from './reconcileRuleForm'
import { useRecordList } from './useRecordList'

// The bank reconciliation rules: what each asks of a bank line and what it books. A rule is only ever proposed for a person
// to confirm; while the company matches certain items only, the rules are kept and none is proposed (the alert says so).
// An archived rule proposes nothing and its pending proposals are removed.
const props = defineProps<{ background?: boolean }>()
const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const canManage = computed(() => can('finance.bank.manage'))
const settings = useFinanceSettings(computed(() => can('finance.setup.read')))
const list = useRecordList<FinanceReconcileModel>({ fallbackPath: '/settings/apps/finance/reconcile-models', background: () => props.background, list: params => useSetupReconcileModels(params) })
const { mutateAsync: send, isPending: archiving } = useArchiveSetupReconcileModel()

const archivingItem = ref<FinanceReconcileModel | null>(null)

const columns = computed<TableColumn<FinanceReconcileModel>[]>(() => [
  { id: 'name', header: t('financeRecords.reconcileModels.columns.name') },
  { id: 'conditions', header: t('financeRecords.reconcileModels.columns.conditions') },
  { id: 'lines', header: t('financeRecords.reconcileModels.columns.lines') },
  { id: 'sequence', header: t('financeRecords.reconcileModels.columns.priority'), meta: { class: { th: 'w-0 text-end', td: 'w-0 text-end' } } },
  { id: 'state', header: t('financeRecords.columns.state') },
  ...(canManage.value ? [{ id: 'actions', header: () => h('span', { class: 'sr-only' }, t('app.actions')), meta: { class: { th: 'w-0', td: 'w-0 text-end' } } }] : []),
])
const conditionTexts = (rule: FinanceReconcileModel) => {
  const parts = ruleConditionParts(rule).map(part => t(`financeRecords.reconcileModels.conditions.${part.key}`, part.params))
  return parts.length ? parts : [t('financeRecords.reconcileModels.conditions.any')]
}
const lineText = (rule: FinanceReconcileModel) => rule.lines.map(line => line.account?.name ?? t('app.notAvailable')).join(' · ')
const stateTone = (rule: FinanceReconcileModel) => !rule.active ? 'neutral' : rule.configured ? 'success' : 'warning'
const stateLabel = (rule: FinanceReconcileModel) => !rule.active ? t('financeRecords.states.archived') : rule.configured ? t('financeRecords.states.active') : t('financeRecords.reconcileModels.incomplete')
const actions = (rule: FinanceReconcileModel): RowAction[] => [
  { label: t('financeRecords.actions.edit'), icon: 'i-lucide-pencil', to: { path: `/settings/apps/finance/reconcile-models/${rule.id}/edit`, query: returnToQuery(route.fullPath) } },
  { label: t(`financeRecords.actions.${rule.active ? 'archive' : 'unarchive'}`), icon: rule.active ? 'i-lucide-archive' : 'i-lucide-archive-restore', onSelect: () => { archivingItem.value = rule } },
]
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)">
    <UAlert v-if="settings.data.value?.auto_match_scope === 'certain_only'" color="info" variant="subtle" icon="i-lucide-info" :title="t('financeRecords.reconcileModels.scopeOff')" data-testid="finance-record-reconcile-models-scope-off" />
    <RecordArchiveConfirm
      v-if="archivingItem"
      :key="archivingItem.id"
      scope="reconcileModels"
      :name="archivingItem.name"
      :active="archivingItem.active"
      :pending="archiving"
      :send="archive => send({ id: archivingItem!.id, archive })"
      @done="archivingItem = null"
      @cancel="archivingItem = null"
    />
    <SharedListCard data-testid="finance-record-reconcile-models">
      <template #filters>
        <RecordsFilters
          id-prefix="finance-record-reconcile-models"
          :filters="list.filters.value"
          :active-count="list.activeCount.value"
          :hydrated="list.hydrated.value"
          :search="list.search.value"
          :search-placeholder="t('app.search')"
          @update:search="value => list.search.value = value"
          @submit="list.submitSearch"
          @clear="list.clearFilters"
          @kind="list.setKind"
          @state="list.setState"
        />
      </template>
      <SharedPageState :error="list.query.error.value" :keep-content="list.items.value.length > 0" @retry="list.query.refetch">
        <SharedEmptyState v-if="list.showEmpty.value" :icon="list.activeCount.value ? 'i-lucide-filter-x' : 'i-lucide-split'" class="m-(--liwan-card-pad-dense)" :title="t(list.activeCount.value ? 'app.noResults' : 'financeRecords.reconcileModels.empty')" />
        <div v-else class="min-w-0 [&_table]:w-full [&_table]:min-w-[max(100%,760px)]">
          <SharedDataTable bare :rows="list.items.value" :columns="columns" row-key="id" :loading="list.query.isPending.value" :caption="t('financeRecords.reconcileModels.title')">
            <template #name-cell="{ row }">
              <span class="flex min-w-0 flex-col">
                <span class="font-semibold text-highlighted" :data-testid="`finance-record-reconcile-model-${row.original.id}`">{{ row.original.name }}</span>
                <span v-if="row.original.active && !row.original.configured" class="text-xs text-muted" :data-testid="`finance-record-reconcile-model-incomplete-${row.original.id}`">{{ t('financeRecords.reconcileModels.incompleteHint') }}</span>
              </span>
            </template>
            <template #conditions-cell="{ row }">
              <ul class="grid gap-0.5 text-sm">
                <li v-for="text in conditionTexts(row.original)" :key="text">{{ text }}</li>
              </ul>
            </template>
            <template #lines-cell="{ row }"><span class="text-sm">{{ lineText(row.original) }}</span></template>
            <template #sequence-cell="{ row }"><bdi class="tabular-nums">{{ row.original.sequence }}</bdi></template>
            <template #state-cell="{ row }"><SharedStatusBadge size="sm" :tone="stateTone(row.original)" :label="stateLabel(row.original)" /></template>
            <template #actions-cell="{ row }">
              <SharedRowActions :actions="actions(row.original)" :label="t('financeRecords.reconcileModels.actionsNamed', { name: row.original.name })" :disabled="!list.hydrated.value || archivingItem !== null" />
            </template>
            <template #mobile-row="{ row }">
              <div class="flex min-w-0 items-start justify-between gap-2" :data-testid="`finance-record-reconcile-model-mobile-${row.id}`">
                <div class="flex min-w-0 flex-col gap-1">
                  <span class="truncate font-semibold text-highlighted">{{ row.name }}</span>
                  <span v-for="text in conditionTexts(row)" :key="text" class="text-sm text-muted">{{ text }}</span>
                  <span class="text-sm text-muted">{{ lineText(row) }}</span>
                  <span v-if="row.active && !row.configured" class="text-sm text-muted">{{ t('financeRecords.reconcileModels.incompleteHint') }}</span>
                  <SharedStatusBadge size="sm" class="w-fit" :tone="stateTone(row)" :label="stateLabel(row)" />
                </div>
                <SharedRowActions v-if="canManage" :actions="actions(row)" :label="t('financeRecords.reconcileModels.actionsNamed', { name: row.name })" :disabled="!list.hydrated.value || archivingItem !== null" />
              </div>
            </template>
          </SharedDataTable>
        </div>
      </SharedPageState>
      <template v-if="list.query.data.value && !list.showEmpty.value" #footer>
        <SharedListFooter :count-label="t('financeRecords.reconcileModels.footer', { shown: list.items.value.length, total: list.total.value }, list.total.value)" :page="list.filters.value.page" :pages="list.pages.value" :disabled="!list.hydrated.value || list.query.isFetching.value" count-test-id="finance-record-reconcile-model-count" @update:page="list.setPage" />
      </template>
    </SharedListCard>
  </div>
</template>
