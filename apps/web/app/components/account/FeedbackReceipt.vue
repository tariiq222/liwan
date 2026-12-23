<script setup lang="ts">
import type { HelpdeskRequestAnswer } from '@liwan/contracts'

// What the user sees once the product team has the request: the ticket number, the page to follow it on and the
// tenant's own "what happens next" text. Every value is plain text from the server, never markup.
const props = defineProps<{ answer: HelpdeskRequestAnswer }>()
const emit = defineEmits<{ again: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('account.feedback.sentTitle')" data-testid="feedback-sent">
    <div class="grid gap-4">
      <dl class="grid gap-4">
        <div class="flex min-w-0 flex-col items-start gap-1.5">
          <dt class="text-xs font-medium text-muted">{{ t('account.feedback.ticketNumber') }}</dt>
          <dd class="min-w-0 max-w-full truncate text-sm font-medium text-highlighted"><bdi dir="ltr" data-testid="feedback-ticket">{{ props.answer.ticket_number }}</bdi></dd>
        </div>
        <div class="flex min-w-0 flex-col items-start gap-1.5">
          <dt class="text-xs font-medium text-muted">{{ t('account.feedback.nextStep') }}</dt>
          <dd class="max-w-prose whitespace-pre-line text-sm text-default" data-testid="feedback-next-step">{{ props.answer.next_step }}</dd>
        </div>
      </dl>
      <div class="flex flex-wrap items-center gap-2">
        <UButton :to="props.answer.follow_up_url" target="_self" rel="noopener" icon="i-lucide-external-link" :label="t('account.feedback.followUp')" data-testid="feedback-follow-up" />
        <UButton type="button" color="neutral" variant="outline" :disabled="!hydrated" :label="t('account.feedback.sendAnother')" data-testid="feedback-again" @click="emit('again')" />
      </div>
    </div>
  </SharedRecordSection>
</template>
