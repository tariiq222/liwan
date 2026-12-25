<script setup lang="ts">
import ChatSettingsCard from '@/components/chat/ChatSettingsCard.vue'
import { useChatSettings } from '@/composables/useChatSettings'

// The chat application's settings, one page of cards under Settings > Applications. Reading and changing them
// needs `chat.settings.manage`; a holder of it sees every part.
const { t } = useI18n()
const { can } = useAccess()
const { parts, shows } = useSettingsPage('chat')
const domain = useSettingsDomain('messaging')
const settings = useChatSettings(() => shows('messages'))
async function reloadSettings() {
  const result = await settings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader
      :title="t('nav.chat')"
      :back-to="domain.hasPage('messaging') ? { path: '/settings/messaging', query: { tab: 'settings' } } : undefined"
      :back-label="domain.hasPage('messaging') ? t('settings.domains.messaging.title') : undefined"
    />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <section v-if="shows('messages')" id="messages" class="liwan-settings-anchor">
        <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch()">
          <ChatSettingsCard v-if="settings.data.value" :settings="settings.data.value" :can-edit="can('chat.settings.manage')" :reload-settings="reloadSettings" />
        </SharedPageState>
      </section>
    </template>
  </SharedSettingsPage>
</template>
