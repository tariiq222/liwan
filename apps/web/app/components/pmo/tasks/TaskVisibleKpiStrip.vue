<script setup lang="ts">
import TaskKpiStrip from './TaskKpiStrip.vue'
import { kpiSharesApply } from './kpiShares'
import type { TaskListParams } from '@/composables/useTasks'

defineProps<{ params: TaskListParams }>()
// Keep visibility out of the list slot so toggling figures does not render the surrounding page again.
const { shown } = useKpiVisibility()
const hydrated = useHydrated()
const { t } = useI18n()
</script>

<template>
  <template v-if="shown">
    <!-- Stored filters settle on mount; reserve the same strip without querying unfiltered counts. -->
    <TaskKpiStrip v-if="hydrated" :params="params" />
    <SharedKpiStrip v-else loading :loading-layout="kpiSharesApply(params) ? 'progress' : 'figures'" :label="t('tasks.kpi.label')" data-testid="task-kpi-strip" />
  </template>
</template>
