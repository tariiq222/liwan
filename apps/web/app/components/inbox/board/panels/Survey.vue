<script setup lang="ts">
import InboxBoardPanelFrame from '@/components/inbox/board/InboxBoardPanelFrame.vue'
import { TIKTOK_SURVEY_QUESTION_MAX, automationBlockWrite } from '@/composables/inbox/inboxAutomation'
import { useInboxBoardAutomation } from '@/composables/inbox/useInboxBoardAutomation'

// The satisfaction survey of the picked channel: after an agent resolves a conversation, the customer picks good,
// neutral or bad. On TikTok it is a card, so its question is that card's title (D10).
defineOptions({ inheritAttrs: false })
const props = defineProps<{ channelId: number | null; readonly: boolean }>()
const emit = defineEmits<{ 'update:dirty': [dirty: boolean]; 'close': [] }>()
const { t } = useI18n()

const { channel, draft, dirty, isPending, off, error, loaded, retry, submit, cancel } = useInboxBoardAutomation(
  () => props.channelId, () => props.readonly, value => emit('update:dirty', value), () => emit('close'),
)

const tiktok = computed(() => channel.value?.kind === 'tiktok')
const questionMax = computed(() => (tiktok.value ? TIKTOK_SURVEY_QUESTION_MAX : 1024))
// The contract accepts a longer question, which TikTok would refuse on every send, so it blocks the save.
const tooLong = computed(() => tiktok.value && (draft.value?.csat.question.trim().length ?? 0) > TIKTOK_SURVEY_QUESTION_MAX)
const write = computed(() => (draft.value && channel.value && !tooLong.value ? automationBlockWrite(draft.value, 'csat', channel.value.kind) : null))
const SCORES = ['good', 'neutral', 'bad'] as const
</script>

<template>
  <InboxBoardPanelFrame
    :title="t('inbox.automation.csat.title')"
    :readonly="props.readonly"
    :dirty="dirty"
    :pending="isPending"
    :can-save="write !== null"
    @save="submit(write)"
    @cancel="cancel"
    @close="emit('close')"
  >
    <SharedPageState :loading="!loaded && !error" :error="loaded ? undefined : error" @retry="retry">
      <div v-if="draft && channel" class="flex flex-col gap-4">
        <UAlert v-if="tiktok" color="info" variant="subtle" icon="i-lucide-info" :title="t('inbox.automation.tiktok.title')" :description="t('inbox.automation.tiktok.hint')" data-testid="inbox-automation-tiktok" />
        <p class="text-sm text-muted">{{ t('inbox.automation.csat.hint') }}</p>
        <label class="flex items-center gap-3 text-sm font-medium text-highlighted">
          <USwitch v-model="draft.csat.enabled" :disabled="off" data-testid="inbox-csat-enabled" />{{ t('inbox.automation.enable') }}
        </label>
        <template v-if="draft.csat.enabled">
          <UFormField :label="t('inbox.automation.csat.question')" :hint="`${draft.csat.question.length}/${questionMax}`" required>
            <UTextarea v-model="draft.csat.question" class="w-full" :rows="2" autoresize :maxlength="questionMax" :disabled="off" data-testid="inbox-csat-question" />
          </UFormField>
          <UFormField v-for="score in SCORES" :key="score" :label="t(`inbox.automation.csat.options.${score}`)" :hint="`${draft.csat[score].length}/20`" required>
            <UInput v-model="draft.csat[score]" class="w-full" :maxlength="20" :disabled="off" :data-testid="`inbox-csat-${score}`" />
          </UFormField>
        </template>
        <p v-if="tooLong" class="text-sm text-error" role="alert" data-testid="inbox-csat-too-long">{{ t('inbox.automation.csat.tooLong', { max: TIKTOK_SURVEY_QUESTION_MAX }) }}</p>
        <p v-else-if="!write && !props.readonly" class="text-sm text-error" role="alert">{{ t('inbox.automation.invalid') }}</p>
      </div>
    </SharedPageState>
  </InboxBoardPanelFrame>
</template>
