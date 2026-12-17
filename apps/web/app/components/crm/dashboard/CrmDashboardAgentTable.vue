<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import type { CrmDashboardAgentRowSchema } from '@liwan/contracts'
import type { z } from 'zod'
import { agentListHref } from '@/utils/crmDashboard'

// One row per agent who holds records: open, due now and won. The server orders the rows.
type Row = z.infer<typeof CrmDashboardAgentRowSchema>
defineProps<{ agents: Row[] }>()
const { t } = useI18n()
const number = (id: string, header: string): TableColumn<Row> => ({ id, header, meta: { class: { th: 'text-start w-20', td: 'whitespace-nowrap tabular-nums' } } as TableColumn<Row>['meta'] })
const columns = computed<TableColumn<Row>[]>(() => [
  { id: 'agent', header: t('crm.dashboard.manager.agentCols.agent'), meta: { class: { th: 'text-start min-w-32', td: 'max-w-0' } } as TableColumn<Row>['meta'] },
  number('open', t('crm.dashboard.manager.agentCols.open')),
  number('due', t('crm.dashboard.manager.agentCols.due')),
  number('won', t('crm.dashboard.manager.agentCols.won')),
])
</script>

<template>
  <SharedRecordSection variant="list" :title="t('crm.dashboard.manager.agentsTitle')" data-testid="crm-agent-table">
    <SharedEmptyState icon="i-lucide-users" v-if="!agents.length" class="m-(--liwan-card-pad-dense)" :title="t('crm.dashboard.manager.agentsEmpty')" />
    <div v-else class="min-w-0 [&_:is(th,td)]:px-3">
      <SharedDataTable bare :stack="false" :rows="agents" :columns="columns" row-key="user_id" :caption="t('crm.dashboard.manager.agentsTitle')">
        <template #agent-cell="{ row }"><NuxtLink :to="agentListHref(row.original.user_id)" class="block truncate font-semibold text-highlighted hover:underline">{{ row.original.name }}</NuxtLink></template>
        <template #open-cell="{ row }">{{ row.original.open }}</template>
        <template #due-cell="{ row }"><NuxtLink :to="agentListHref(row.original.user_id, true)" class="hover:underline" :class="{ 'text-warning': row.original.due }">{{ row.original.due }}</NuxtLink></template>
        <template #won-cell="{ row }">{{ row.original.won }}</template>
        <template #mobile-row="{ row }">
          <div class="flex min-w-0 flex-col gap-1">
            <NuxtLink :to="agentListHref(row.user_id)" class="truncate font-semibold text-highlighted hover:underline">{{ row.name }}</NuxtLink>
            <span class="text-sm text-muted">{{ t('crm.dashboard.manager.agentCols.open') }} {{ row.open }} · {{ t('crm.dashboard.manager.agentCols.due') }} {{ row.due }} · {{ t('crm.dashboard.manager.agentCols.won') }} {{ row.won }}</span>
          </div>
        </template>
      </SharedDataTable>
    </div>
  </SharedRecordSection>
</template>
