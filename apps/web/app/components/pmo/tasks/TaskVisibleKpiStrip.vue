<script setup lang="ts">
import TaskKpiStrip from './TaskKpiStrip.vue'
import type { TaskListParams } from '@/composables/useTasks'

defineProps<{ params: TaskListParams }>()
// Keep visibility out of the list slot so toggling figures does not render the surrounding page again.
const { shown } = useKpiVisibility()
</script>

<template>
  <TaskKpiStrip v-if="shown" :params="params" />
</template>
