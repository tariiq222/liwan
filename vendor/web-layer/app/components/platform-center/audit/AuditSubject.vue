<script setup lang="ts">
import type { PlatformAuditItem } from '@liwan/commercial-contracts/platform/read'
import { auditSubject } from './auditView'

const props = defineProps<{ item: Pick<PlatformAuditItem, 'subject' | 'subject_ref'> }>()
const { t } = useI18n()
const { can } = useAccess()
const view = computed(() => auditSubject(props.item, can('platform_center.workspaces.read')))
</script>

<template>
  <span class="inline-flex min-w-0 flex-wrap items-baseline gap-x-1.5">
    <span class="text-muted">{{ t(`platformCenterAudit.kinds.${props.item.subject_ref.kind}`) }}</span>
    <template v-if="view.name">
      <NuxtLink v-if="view.to" :to="view.to" class="break-all text-primary hover:underline" data-testid="audit-subject-link"><bdi>{{ view.name }}</bdi></NuxtLink>
      <bdi v-else class="break-all">{{ view.name }}</bdi>
    </template>
  </span>
</template>
