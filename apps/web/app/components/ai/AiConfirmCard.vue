<script setup lang="ts">
// Only the newest pending card of a thread is the page's one `action` block; an older pending one is `tinted`.
const props = withDefaults(defineProps<{
  /** What Odoo says the action does; null when it could not describe it, and then the action cannot be approved. */
  summary: string | null
  /** An approval of a read says so: its summary is the tool's description, not a change. */
  read?: boolean
  state: 'pending' | 'approved' | 'rejected'
  latest?: boolean
  disabled?: boolean
  /** This card's own request is executing right now, so its button spins. `disabled` alone only greys it out: the two
   * were the same prop, which spun the approve button before anyone pressed it. */
  busy?: boolean
  /** Why the card cannot be answered now (an earlier request is still executing it). */
  note?: string
}>(), { latest: true, busy: false, read: false })
const emit = defineEmits<{ approve: []; reject: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
// The user's consent rests on this sentence, so a card without it is never approvable (rejecting stays possible).
const described = computed(() => props.summary !== null)
const sentence = computed(() => props.summary === null ? t('ai.confirm.unavailable') : props.read ? t('ai.confirm.read', { summary: props.summary }) : props.summary)
</script>

<template>
  <SharedRecordSection v-if="props.state === 'pending'" :variant="props.latest ? 'action' : 'tinted'" :title="t('ai.confirm.title')" role="alert" data-testid="ai-confirm">
    <p class="break-words text-sm text-highlighted">{{ props.note ? `${sentence} — ${props.note}` : sentence }}</p>
    <div class="mt-3 flex w-full flex-wrap justify-end gap-2">
      <UButton type="button" color="neutral" variant="outline" :disabled="!hydrated || props.disabled" :label="t('ai.confirm.reject')" data-testid="inline-confirm-cancel" @click="emit('reject')" />
      <UButton type="button" :disabled="!hydrated || props.disabled || !described" :loading="props.busy" :label="t('ai.confirm.approve')" data-testid="inline-confirm-action" @click="emit('approve')" />
    </div>
  </SharedRecordSection>
  <AiResolvedLine v-else :summary="props.summary === null ? null : sentence" :state="props.state" data-testid="ai-confirm" />
</template>
