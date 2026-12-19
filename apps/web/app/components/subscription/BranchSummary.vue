<script setup lang="ts">
import type { BranchSummary } from '@liwan/commercial-contracts'
import { archiveCovered, changeRequestTo, restoreCovered } from '@/utils/subscription'

// `actions` is the root company's subscription manager. A change the configuration covers is the tenant's own; one that would change
// what is paid is asked of the sales team through the request panel.
const props = defineProps<{ summary: BranchSummary; actions?: boolean }>()
const emit = defineEmits<{ archive: [branch: BranchSummary['items'][number]]; restore: [branch: BranchSummary['items'][number]] }>()
const { t } = useI18n()
const requestTo = changeRequestTo({ topic: 'branches' })
const canArchive = computed(() => archiveCovered(props.summary))
const canRestore = computed(() => restoreCovered(props.summary))
</script>
<template>
  <div data-slot="branch-summary">
    <ul class="divide-y divide-default">
      <li class="flex items-center justify-between gap-3 px-(--liwan-card-pad) py-3"><span>{{ t('subscription.branches.hq') }}</span><SharedStatusBadge tone="neutral" variant="subtle" :label="t('subscription.branches.billing.included')" /></li>
      <li v-for="b in summary.items.filter(i => i.kind === 'extra')" :key="b.id" class="flex flex-wrap items-center justify-between gap-3 px-(--liwan-card-pad) py-3" data-testid="branch-row">
        <span class="min-w-0 font-medium">{{ b.name }}</span>
        <span class="flex flex-wrap items-center gap-2"><SharedStatusBadge tone="neutral" variant="outline" :label="t(`subscription.branches.billing.${b.billing}`)" /><SharedStatusBadge :tone="b.state === 'active' && b.read_only ? 'warning' : b.state === 'active' ? 'success' : b.state === 'failed' ? 'destructive' : 'neutral'" variant="subtle" :label="t(b.state === 'active' && b.read_only ? 'access.seats.readOnly' : `subscription.branches.state.${b.state}`)" />
          <template v-if="actions && b.state === 'active'">
            <UButton v-if="canArchive" color="error" variant="ghost" size="sm" icon="i-lucide-archive" data-testid="branch-archive-open" @click="emit('archive', b)">{{ t('subscription.branches.archive.open') }}</UButton>
            <UButton v-else :to="requestTo" color="neutral" variant="ghost" size="sm" icon="i-lucide-message-square-plus" data-testid="branch-archive-request">{{ t('subscription.branches.archive.ask') }}</UButton>
          </template>
          <template v-else-if="actions && b.state === 'archived' && b.odoo_company_id !== null">
            <UButton v-if="canRestore" color="neutral" variant="ghost" size="sm" icon="i-lucide-archive-restore" data-testid="branch-restore-open" @click="emit('restore', b)">{{ t('subscription.branches.restore.open') }}</UButton>
            <UButton v-else :to="requestTo" color="neutral" variant="ghost" size="sm" icon="i-lucide-message-square-plus" data-testid="branch-restore-request">{{ t('subscription.branches.restore.ask') }}</UButton>
          </template>
        </span>
      </li>
    </ul>
    <p class="border-t border-default px-(--liwan-card-pad) py-3 text-sm text-muted tabular-nums">{{ t('subscription.branches.freeUsed', { used: summary.free_extra_used, allowed: summary.free_extra_allowed }, summary.free_extra_allowed) }} · {{ t('subscription.branches.paid', { count: summary.paid }, summary.paid) }}</p>
  </div>
</template>
