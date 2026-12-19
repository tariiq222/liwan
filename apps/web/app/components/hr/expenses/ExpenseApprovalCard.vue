<script setup lang="ts">
import type { HrExpenseApproval } from '@liwan/contracts'
import { joinList } from '@/utils/listFormat'

// How a submitted claim is approved: automatically, by the direct manager, or by the stages of a published approval
// process (shown with their reviewers and status). In process mode the decision is taken through the approval
// request, not through the direct approve and refuse buttons, and a reviewer is told so.
defineProps<{ approval: HrExpenseApproval }>()

const { t } = useI18n()
const TONE = { approved: 'success', pending: 'info', rejected: 'destructive', waiting: 'neutral', cancel: 'neutral', skipped: 'neutral' } as const
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('hrExpenses.approval.title')" :description="t(`hrExpenses.approval.mode.${approval.mode}`)" data-testid="hr-expense-approval">
    <UAlert v-if="approval.can_review" color="info" variant="subtle" icon="i-lucide-info" :title="t('hrExpenses.approval.reviewer')" :description="t('hrExpenses.approval.reviewerHint')" data-testid="hr-expense-approval-reviewer" />
    <ol v-if="approval.steps.length" class="mt-3 space-y-3">
      <SharedSubCard v-for="step in approval.steps" :key="step.sequence" as="li" class="flex flex-wrap items-center justify-between gap-3">
        <div class="min-w-0 flex-1">
          <h3 class="text-sm font-semibold text-highlighted">{{ step.sequence }}. {{ step.name }}</h3>
          <p class="mt-1 flex min-w-0 items-center gap-2 text-sm text-muted"><SharedPersonAvatar :people="step.reviewers" /><span class="min-w-0 truncate">{{ joinList(step.reviewers.map(person => person.name), t) }}</span></p>
        </div>
        <SharedStatusBadge :tone="TONE[step.status]" :label="t(`hrExpenses.approval.status.${step.status}`)" />
      </SharedSubCard>
    </ol>
  </SharedRecordSection>
</template>
