<script setup lang="ts">
import type { InboxChannel, InboxTikTokShortcutKind } from '@liwan/contracts'
import { useInboxModuleOff, useInboxModuleOpen } from '@/composables/inbox/inboxFeatures'
import { inboxTikTokErrorKey, useEnableInboxTikTokShortcuts } from '@/composables/inbox/inboxTikTok'
import { useInboxChannelAutomation, useSaveInboxChannelAutomation } from '@/composables/inbox/useInboxAutomation'

// TikTok sends the welcome, the suggested questions and the chat prompts by itself, so they go on after the TikTok module
// is switched off, when the auto-reply board no longer shows the channel. This lists the ones that are on and only
// switches them off, which is all the server takes then. It draws nothing while the module is on.
const props = defineProps<{ channel: Pick<InboxChannel, 'id' | 'tiktok_questions_enabled' | 'tiktok_prompts_enabled'> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { me } = useMe()
const { can, canView } = useAccess()
const tiktokOpen = useInboxModuleOpen('inbox.tiktok')
const automationOff = useInboxModuleOff(() => 'inbox.automation')

const automation = useInboxChannelAutomation(() => (!tiktokOpen.value && canView('inbox.automation.manage') ? props.channel.id : null))
const { mutate: save, isPending: saving } = useSaveInboxChannelAutomation(() => props.channel.id)
const { mutate: enable, isPending: switching } = useEnableInboxTikTokShortcuts(() => props.channel.id)
const busy = computed(() => !hydrated.value || saving.value || switching.value || me.value?.platform?.is_demo === true)

const settle = (name: string) => ({
  onSuccess: () => { toast.add({ title: t('inbox.tiktok.turnOff.done', { name }), color: 'success' }) },
  onError: (error: unknown) => {
    const key = inboxTikTokErrorKey(error)
    toast.add({ title: key ? t(key) : error instanceof Error ? error.message : t('errors.generic'), color: 'error' })
  },
})
const rows = computed(() => {
  const welcome = automation.data.value?.welcome
  const welcomeName = t('inbox.automation.welcome.title')
  const shortcut = (kind: InboxTikTokShortcutKind, on: boolean) => {
    const name = t(`inbox.tiktok.shortcuts.${kind}.title`)
    return on && canView('inbox.channels.manage')
      ? [{ id: kind, name, reason: undefined, allowed: can('inbox.channels.manage'), turnOff: () => enable({ kind, enabled: false }, settle(name)) }]
      : []
  }
  return [
    ...(welcome?.enabled
      ? [{
          id: 'welcome', name: welcomeName, reason: automationOff.value ? t('errors.codes.feature_not_included') : undefined, allowed: can('inbox.automation.manage'),
          // The server takes the stored values back, and refuses an edited one.
          turnOff: () => save({ welcome: { ...welcome, enabled: false } }, settle(welcomeName)),
        }]
      : []),
    ...shortcut('question', props.channel.tiktok_questions_enabled),
    ...shortcut('prompt', props.channel.tiktok_prompts_enabled),
  ]
})
</script>

<template>
  <SharedRecordSection v-if="!tiktokOpen && (rows.length || automation.error.value)" variant="panel" :title="t('inbox.tiktok.turnOff.title')" :description="t('inbox.tiktok.turnOff.hint')" data-testid="inbox-tiktok-turn-off">
    <SharedErrorState v-if="automation.error.value" :error="automation.error.value" @retry="automation.refetch()" />
    <SharedSettingRow v-for="row in rows" :key="row.id" :label="row.name" :disabled-reason="row.reason">
      <UButton type="button" color="neutral" variant="outline" :disabled="busy || !row.allowed" :label="t('inbox.tiktok.turnOff.action')" :aria-label="t('inbox.tiktok.turnOff.actionFor', { name: row.name })" :data-testid="`inbox-tiktok-off-${row.id}`" @click="row.turnOff" />
    </SharedSettingRow>
  </SharedRecordSection>
</template>
