<script setup lang="ts">
import type { ConversationOpportunityMode, InboxChannelCrmSettings } from '@liwan/contracts'
import InboxBoardPanelFrame from '@/components/inbox/board/InboxBoardPanelFrame.vue'
import { useInboxBoardDraft } from '@/composables/inbox/useInboxBoardDraft'
import { useChannelOpportunityMode, usePatchChannelOpportunityMode } from '@/composables/useInboxChannelOpportunityMode'

// Whether the first message of a new conversation on the picked channel opens a sales opportunity without anyone's action.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ channelId: number | null; readonly: boolean }>()
const emit = defineEmits<{ 'update:dirty': [dirty: boolean]; 'close': [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const query = useChannelOpportunityMode(() => props.channelId ?? 0, true)
const { mutate: save, isPending } = usePatchChannelOpportunityMode(() => props.channelId ?? 0)
const { draft, dirty, reset } = useInboxBoardDraft(
  () => query.data.value, ({ opportunity_mode }: InboxChannelCrmSettings) => ({ opportunity_mode }), () => props.readonly, value => emit('update:dirty', value),
)
const off = computed(() => !hydrated.value || isPending.value || props.readonly)
const modes = computed(() => (['manual', 'auto_first_message'] as const).map(value => ({
  value,
  label: t(`inbox.opportunity.mode.${value}`),
  description: t(value === 'manual' ? 'inbox.opportunity.mode.manualHint' : 'inbox.opportunity.mode.autoHint'),
})))

function submit() {
  if (off.value || !dirty.value) return
  save(draft.value!.opportunity_mode, {
    onSuccess: (saved) => {
      reset(saved)
      toast.add({ title: t('inbox.opportunity.mode.saved'), color: 'success' })
    },
    onError: e => toast.add({ title: e instanceof Error ? e.message : t('errors.generic'), color: 'error' }),
  })
}
function cancel() {
  reset()
  emit('close')
}
</script>

<template>
  <InboxBoardPanelFrame
    :title="t('inbox.opportunity.mode.title')"
    :readonly="props.readonly"
    :dirty="dirty"
    :pending="isPending"
    @save="submit"
    @cancel="cancel"
    @close="emit('close')"
  >
    <p class="text-sm text-muted">{{ t('inbox.opportunity.mode.hint') }}</p>
    <SharedPageState :loading="!draft && !query.error.value" :error="draft ? undefined : query.error.value" @retry="query.refetch()">
      <SharedOptionCards
        v-if="draft"
        :model-value="draft.opportunity_mode"
        :options="modes"
        :label="t('inbox.opportunity.mode.label')"
        :disabled="off"
        data-testid="inbox-opportunity-mode"
        @update:model-value="draft.opportunity_mode = $event as ConversationOpportunityMode"
      />
    </SharedPageState>
  </InboxBoardPanelFrame>
</template>
