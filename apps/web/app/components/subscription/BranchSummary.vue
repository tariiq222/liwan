<script setup lang="ts">
import type { BranchSummary } from '@liwan/commercial-contracts'
import { branchRoom, changeRequestTo } from '@/utils/subscription'

// `actions` is the root company's subscription manager. The places of the agreement are the tenant's own to fill, free and refill; more places
// are asked of the sales team through the request panel.
const props = defineProps<{ summary: BranchSummary; actions?: boolean }>()
const emit = defineEmits<{ archive: [branch: BranchSummary['items'][number]]; restore: [branch: BranchSummary['items'][number]] }>()
const { t } = useI18n()
const requestTo = changeRequestTo({ topic: 'branches' })
const canRestore = computed(() => branchRoom(props.summary) > 0)
</script>
<template>
  <div data-slot="branch-summary">
    <ul class="divide-y divide-default">
      <li class="flex items-center justify-between gap-3 px-(--liwan-card-pad) py-3"><span>{{ t('subscription.branches.hq') }}</span></li>
      <li v-for="b in summary.items.filter(i => i.kind === 'extra')" :key="b.id" class="flex flex-wrap items-center justify-between gap-3 px-(--liwan-card-pad) py-3" data-testid="branch-row">
        <span class="min-w-0 font-medium">{{ b.name }}</span>
        <span class="flex flex-wrap items-center gap-2"><SharedStatusBadge :tone="b.state === 'active' && b.read_only ? 'warning' : b.state === 'active' ? 'success' : b.state === 'failed' ? 'destructive' : 'neutral'" variant="subtle" :label="t(b.state === 'active' && b.read_only ? 'access.seats.readOnly' : `subscription.branches.state.${b.state}`)" />
          <UButton v-if="actions && b.state === 'active'" color="error" variant="ghost" size="sm" icon="i-lucide-archive" data-testid="branch-archive-open" @click="emit('archive', b)">{{ t('subscription.branches.archive.open') }}</UButton>
          <template v-else-if="actions && b.state === 'archived' && b.odoo_company_id !== null">
            <UButton v-if="canRestore" color="neutral" variant="ghost" size="sm" icon="i-lucide-archive-restore" data-testid="branch-restore-open" @click="emit('restore', b)">{{ t('subscription.branches.restore.open') }}</UButton>
            <UButton v-else :to="requestTo" color="neutral" variant="ghost" size="sm" icon="i-lucide-message-square-plus" data-testid="branch-restore-request">{{ t('subscription.branches.restore.ask') }}</UButton>
          </template>
        </span>
      </li>
    </ul>
    <p class="border-t border-default px-(--liwan-card-pad) py-3 text-sm text-muted tabular-nums" data-testid="branches-room">{{ t('subscription.branches.room', { room: branchRoom(summary), places: summary.places }, summary.places) }}</p>
  </div>
</template>
