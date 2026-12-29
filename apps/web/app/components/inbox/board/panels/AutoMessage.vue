<script setup lang="ts">
import type { InboxChannelAutomation } from '@liwan/contracts'
import InboxAutoContentEditor from '@/components/inbox/InboxAutoContentEditor.vue'
import InboxBoardPanelFrame from '@/components/inbox/board/InboxBoardPanelFrame.vue'
import { automationBlockWrite, automationToDraft, type AutoContentMode } from '@/composables/inbox/inboxAutomation'
import { useInboxAutomationChannels, useInboxChannelAutomation, useSaveInboxChannelAutomation } from '@/composables/inbox/useInboxAutomation'
import { useInboxBoardDraft } from '@/composables/inbox/useInboxBoardDraft'

// The welcome or the away message of the picked channel, saved as its own block. A TikTok channel has no welcome here,
// and saving its away message sends the stored welcome back as it is.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ stop: string; channelId: number | null; readonly: boolean }>()
const emit = defineEmits<{ 'update:dirty': [dirty: boolean]; 'close': [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const block = computed(() => (props.stop === 'away' ? 'away' : 'welcome'))

const channels = useInboxAutomationChannels()
const channel = computed(() => channels.data.value?.items.find(({ id }) => id === props.channelId))
const query = useInboxChannelAutomation(() => props.channelId)
const { mutate: save, isPending } = useSaveInboxChannelAutomation(() => props.channelId!)
const { draft, dirty, reset } = useInboxBoardDraft(
  () => query.data.value, (automation: InboxChannelAutomation) => automationToDraft(automation), () => props.readonly, value => emit('update:dirty', value),
)

const tiktok = computed(() => channel.value?.kind === 'tiktok')
const twilio = computed(() => (query.data.value?.provider === 'twilio' ? { hasMeta: query.data.value.has_meta === true } : undefined))
const write = computed(() => (draft.value && channel.value ? automationBlockWrite(draft.value, block.value, channel.value.kind, twilio.value) : null))
// TikTok's away message is a text or a button card; the catalog's products are WhatsApp's alone (D3, D10).
const TEXT_OR_CARD: readonly AutoContentMode[] = ['text', 'interactive']
const off = computed(() => !hydrated.value || isPending.value || props.readonly)
const error = computed(() => channels.error.value ?? query.error.value)
const loaded = computed(() => !!draft.value && !!channel.value)

function submit() {
  if (off.value || !dirty.value || !write.value) return
  const body = tiktok.value ? { welcome: query.data.value!.welcome, ...write.value } : write.value
  save(body, {
    onSuccess: (saved) => {
      reset(saved)
      toast.add({ title: t('inbox.settings.saved'), color: 'success' })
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
    :title="t(`inbox.automation.${block}.title`)"
    :readonly="props.readonly"
    :dirty="dirty"
    :pending="isPending"
    :can-save="write !== null"
    @save="submit"
    @cancel="cancel"
    @close="emit('close')"
  >
    <SharedPageState :loading="!loaded && !error" :error="loaded ? undefined : error" @retry="channels.refetch(), query.refetch()">
      <div v-if="draft && channel" class="flex flex-col gap-4">
        <UAlert v-if="tiktok" color="info" variant="subtle" icon="i-lucide-info" :title="t('inbox.automation.tiktok.title')" :description="t('inbox.automation.tiktok.hint')" data-testid="inbox-automation-tiktok" />
        <p class="text-sm text-muted">{{ t(`inbox.automation.${block}.hint`) }}</p>
        <label class="flex items-center gap-3 text-sm font-medium text-highlighted">
          <USwitch v-model="draft[block].enabled" :disabled="off" :data-testid="`inbox-${block}-enabled`" />{{ t('inbox.automation.enable') }}
        </label>
        <template v-if="draft[block].enabled">
          <UFormField v-if="block === 'welcome'" :label="t('inbox.automation.welcome.idleDays')" :description="t('inbox.automation.welcome.idleDaysHint')">
            <UInputNumber v-model="draft.welcome.idleDays" class="w-40" :min="0" :max="365" :disabled="off" data-testid="inbox-welcome-idle" />
          </UFormField>
          <UFormField v-else :label="t('inbox.automation.away.repeatHours')" :description="t('inbox.automation.away.repeatHoursHint')">
            <UInputNumber v-model="draft.away.repeatHours" class="w-40" :min="1" :max="168" :disabled="off" data-testid="inbox-away-repeat" />
          </UFormField>
          <fieldset class="min-w-0" :disabled="props.readonly">
            <InboxAutoContentEditor
              v-model="draft[block].content"
              :label="t(`inbox.automation.${block}.title`)"
              :channel-id="props.channelId"
              :kind="channel.kind"
              :twilio="twilio"
              :allowed="tiktok ? TEXT_OR_CARD : undefined"
            />
          </fieldset>
          <p v-if="!write && !props.readonly" class="text-sm text-muted" role="status">{{ t('inbox.automation.contentRequired') }}</p>
        </template>
      </div>
    </SharedPageState>
  </InboxBoardPanelFrame>
</template>
