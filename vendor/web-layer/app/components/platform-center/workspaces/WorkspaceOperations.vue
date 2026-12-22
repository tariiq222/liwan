<script setup lang="ts">
import type { PlatformWorkspaceState } from '@liwan/commercial-contracts/platform/read'
import { formatLiwanDateTime } from '@liwan/ui/app/composables/calendarDate'
import { OPERATIONS_PATH, operationStatusTone, operationTo } from '../operations/operationView'

// What the workspace's state allows and its newest operations. Reading only: nothing is started from here.
const props = defineProps<{ workspaceId: string; available: PlatformWorkspaceState['available_operations']; operations: PlatformWorkspaceState['recent_operations'] }>()
const { t } = useI18n()
const route = useRoute()
const typeText = (type: string) => t(`platformCenterOperations.types.${type}`, type)
const availableText = computed(() => props.available.map(typeText).join(t('platformCenterWorkspaces.operations.separator')))
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('platformCenterWorkspaces.operations.title')">
    <template #actions>
      <UButton :to="{ path: OPERATIONS_PATH, query: { workspace_id: props.workspaceId } }" color="neutral" variant="outline" size="sm">{{ t('platformCenterWorkspaces.operations.all') }}</UButton>
    </template>
    <p class="text-sm"><span class="text-muted">{{ t('platformCenterWorkspaces.operations.available') }}: </span>{{ availableText || t('platformCenterWorkspaces.operations.availableNone') }}</p>
    <p v-if="!props.operations.length" class="mt-3 text-sm text-muted">{{ t('platformCenterWorkspaces.operations.empty') }}</p>
    <ul v-else class="mt-3 divide-y divide-default" data-testid="workspace-recent-operations">
      <li v-for="operation in props.operations" :key="operation.id" class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-2.5 text-sm">
        <NuxtLink :to="operationTo(operation, route.fullPath)" class="font-medium text-highlighted hover:underline">{{ typeText(operation.type) }}</NuxtLink>
        <span class="text-muted">{{ formatLiwanDateTime(operation.last_event_at ?? operation.updated_at ?? operation.created_at) }}</span>
        <SharedStatusBadge :tone="operationStatusTone(operation.status)" :label="t(`platformCenterOperations.status.${operation.status}`)" />
      </li>
    </ul>
  </SharedRecordSection>
</template>
