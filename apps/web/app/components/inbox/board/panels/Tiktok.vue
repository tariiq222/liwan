<script setup lang="ts">
import type { InboxChannelAutomation } from '@liwan/contracts'
import InboxAutoContentEditor from '@/components/inbox/InboxAutoContentEditor.vue'
import InboxBoardPanelFrame from '@/components/inbox/board/InboxBoardPanelFrame.vue'
import InboxBoardTiktokShortcuts from '@/components/inbox/board/InboxBoardTiktokShortcuts.vue'
import { TIKTOK_WELCOME_MAX, automationBlockWrite, automationToDraft, type AutoContentMode } from '@/composables/inbox/inboxAutomation'
import { inboxModuleOpen } from '@/composables/inbox/inboxBoardNodes'
import { inboxTikTokErrorKey } from '@/composables/inbox/inboxTikTok'
import { useInboxChannelAutomation, useSaveInboxChannelAutomation } from '@/composables/inbox/useInboxAutomation'
import { useInboxBoardDraft } from '@/composables/inbox/useInboxBoardDraft'
import { useInboxBoardGate } from '@/composables/inbox/useInboxBoardGate'
import { useInboxChannel } from '@/composables/inbox/useInboxSettings'

// What TikTok shows when a chat opens. The welcome is LiwanOS's own automatic message pushed to TikTok, so it is one
// draft saved as its own block; the suggested questions and chat prompts save item by item. The two halves have their
// own capability and module.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ channelId: number | null; readonly: boolean }>()
const emit = defineEmits<{ 'update:dirty': [dirty: boolean]; 'close': [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { features, can } = useInboxBoardGate()

const messages = computed(() => inboxModuleOpen(features, 'inbox.automation'))
const readsWelcome = computed(() => messages.value && can('inbox.automation.manage'))
const welcomeReadonly = computed(() => props.readonly || !readsWelcome.value || !features('inbox.automation', true))
const automation = useInboxChannelAutomation(() => (readsWelcome.value ? props.channelId : null))
const { mutate: save, isPending } = useSaveInboxChannelAutomation(() => props.channelId!)
const { draft, dirty, reset } = useInboxBoardDraft(
  () => automation.data.value, (stored: InboxChannelAutomation) => automationToDraft(stored), () => welcomeReadonly.value,
)
const write = computed(() => (draft.value ? automationBlockWrite(draft.value, 'welcome', 'tiktok') : null))
const TEXT_ONLY: readonly AutoContentMode[] = ['text']
const off = computed(() => !hydrated.value || isPending.value || welcomeReadonly.value)

const readsShortcuts = computed(() => can('inbox.channels.manage'))
const shortcutsReadonly = computed(() => props.readonly || !readsShortcuts.value || !features('inbox.tiktok', true))
const channel = useInboxChannel(() => (readsShortcuts.value ? props.channelId : null))
const typing = ref(false)
watch(() => dirty.value || typing.value, value => emit('update:dirty', value), { flush: 'sync' })

function submit() {
  if (off.value || !dirty.value || !write.value) return
  save(write.value, {
    onSuccess: (saved) => {
      reset(saved)
      toast.add({ title: t('inbox.settings.saved'), color: 'success' })
    },
    onError: (e) => {
      const key = inboxTikTokErrorKey(e)
      toast.add({ title: key ? t(key) : e instanceof Error ? e.message : t('errors.generic'), color: 'error' })
    },
  })
}
function cancel() {
  reset()
  emit('close')
}
</script>

<template>
  <div class="flex flex-col gap-4">
    <InboxBoardPanelFrame
      :title="t('inboxBoard.units.tiktok.title')"
      :readonly="welcomeReadonly"
      :dirty="dirty"
      :pending="isPending"
      :can-save="write !== null"
      @save="submit"
      @cancel="cancel"
      @close="emit('close')"
    >
      <p v-if="messages && !readsWelcome" class="text-sm text-muted">{{ t('inboxBoard.tiktok.welcomeLocked') }}</p>
      <SharedPageState v-else-if="messages" :loading="!draft && !automation.error.value" :error="draft ? undefined : automation.error.value" @retry="automation.refetch()">
        <div v-if="draft" class="flex flex-col gap-3" data-testid="inbox-tiktok-welcome">
          <div>
            <h3 class="text-sm font-medium text-highlighted">{{ t('inboxBoard.tiktok.welcomeTitle') }}</h3>
            <p class="text-xs text-muted">{{ t('inboxBoard.tiktok.welcomeHint') }}</p>
          </div>
          <label class="flex items-center gap-3 text-sm font-medium text-highlighted">
            <USwitch v-model="draft.welcome.enabled" :disabled="off" data-testid="inbox-welcome-enabled" />{{ t('inbox.automation.enable') }}
          </label>
          <template v-if="draft.welcome.enabled">
            <fieldset class="min-w-0" :disabled="welcomeReadonly">
              <InboxAutoContentEditor
                v-model="draft.welcome.content"
                :label="t('inbox.automation.welcome.title')"
                :channel-id="props.channelId"
                kind="tiktok"
                :allowed="TEXT_ONLY"
                :text-max="TIKTOK_WELCOME_MAX"
              />
            </fieldset>
            <p v-if="!write && !welcomeReadonly" class="text-sm text-muted" role="status">{{ t('inbox.automation.contentRequired') }}</p>
          </template>
        </div>
      </SharedPageState>
    </InboxBoardPanelFrame>
    <p v-if="!readsShortcuts" class="text-sm text-muted">{{ t('inboxBoard.tiktok.shortcutsLocked') }}</p>
    <SharedPageState v-else :loading="!channel.data.value && !channel.error.value" :error="channel.data.value ? undefined : channel.error.value" @retry="channel.refetch()">
      <InboxBoardTiktokShortcuts
        v-if="channel.data.value && props.channelId"
        :channel-id="props.channelId"
        :readonly="shortcutsReadonly"
        :questions-enabled="channel.data.value.tiktok_questions_enabled"
        :prompts-enabled="channel.data.value.tiktok_prompts_enabled"
        @update:dirty="typing = $event"
      />
    </SharedPageState>
  </div>
</template>
