<script setup lang="ts">
import { policyRows, type PolicyValue } from './workspaces'

const props = defineProps<{ desired: Record<string, PolicyValue> | null; observed: Record<string, PolicyValue> | null }>()
const { t } = useI18n()
const rows = computed(() => policyRows(props.desired, props.observed))
function valueText(value: PolicyValue | undefined) {
  if (value === undefined) return t('platformCenterWorkspaces.policy.notSet')
  if (value === null) return t('platformCenterWorkspaces.policy.unlimited')
  if (typeof value === 'boolean') return t(`platformCenterWorkspaces.policy.${value ? 'on' : 'off'}`)
  return String(value)
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('platformCenterWorkspaces.policy.title')" :description="t('platformCenterWorkspaces.policy.hint')">
    <p v-if="!rows.length" class="text-sm text-muted">{{ t('platformCenterWorkspaces.policy.none') }}</p>
    <ul v-else class="divide-y divide-default">
      <li v-for="row in rows" :key="row.key" class="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-2.5 text-sm">
        <bdi dir="ltr" class="min-w-0 break-all font-medium text-highlighted">{{ row.key }}</bdi>
        <span class="flex flex-wrap items-center gap-x-4 gap-y-1">
          <span><span class="text-muted">{{ t('platformCenterWorkspaces.policy.desired') }}: </span>{{ valueText(row.desired) }}</span>
          <span><span class="text-muted">{{ t('platformCenterWorkspaces.policy.observed') }}: </span>{{ valueText(row.observed) }}</span>
          <SharedStatusBadge v-if="row.differs" tone="warning" :label="t('platformCenterWorkspaces.policy.differs')" />
        </span>
      </li>
    </ul>
  </SharedRecordSection>
</template>
