<script setup lang="ts">
import type { CrmOpportunity } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'

// The external records an integration attached to the opportunity, read-only. Title and detail are the integration's own
// text and are shown as sent. A link is offered only for an http(s) address.
type Reference = CrmOpportunity['references'][number]
const props = defineProps<{ references: Reference[] }>()
const { t } = useI18n()
const TONE: Record<Reference['state'], StatusTone> = { pending: 'info', active: 'success', ended: 'neutral', failed: 'destructive', refused: 'warning' }
const linkOf = (url: string | null) => (url && /^https?:\/\//i.test(url) ? url : null)
</script>

<template>
  <SharedRecordSection v-if="props.references.length" variant="panel" :title="t('crm.opportunities.references.title')" data-testid="crm-references">
    <ul class="divide-y divide-default">
      <li v-for="reference in props.references" :key="`${reference.kind}:${reference.id}`" class="grid gap-1 py-3 first:pt-0 last:pb-0">
        <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          <p class="min-w-0 break-words font-semibold" dir="auto">{{ reference.title }}</p>
          <SharedStatusBadge :tone="TONE[reference.state]" :label="t(`crm.opportunities.references.state.${reference.state}`)" size="sm" />
        </div>
        <p v-if="reference.detail" class="whitespace-pre-line break-words text-sm text-muted" dir="auto">{{ reference.detail }}</p>
        <p v-if="reference.expires_at" class="text-sm text-muted">
          <time :datetime="reference.expires_at" class="tabular-nums">{{ t('crm.opportunities.references.expires', { date: formatDateTime(reference.expires_at) }) }}</time>
        </p>
        <a v-if="linkOf(reference.url)" :href="linkOf(reference.url)!" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-1.5 justify-self-start text-sm text-primary hover:underline">
          <UIcon name="i-lucide-external-link" class="size-4 shrink-0" aria-hidden="true" />
          <span>{{ t('crm.opportunities.references.open') }}</span>
          <span class="sr-only">{{ reference.title }}</span>
        </a>
      </li>
    </ul>
  </SharedRecordSection>
</template>
