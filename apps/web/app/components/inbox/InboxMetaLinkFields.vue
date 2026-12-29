<script setup lang="ts">
import type { InboxChannelConnection } from '@liwan/contracts'
import { connectionOptionLabel } from '@/composables/inbox/inboxChannelConnection'

const props = defineProps<{
  accounts: readonly InboxChannelConnection[]
  disabled: boolean
  canOpenIntegrations: boolean
  connectionError?: string
  phoneError?: string
  /** The number of the chosen account cannot be set: only removing the link is allowed. */
  unlinkOnly?: boolean
}>()
const connection = defineModel<string>('connection', { required: true })
const phone = defineModel<string>('phone', { required: true })
const { t } = useI18n()

const items = computed(() => [
  { value: 'none', label: t('inbox.settings.channels.metaLink.none') },
  ...props.accounts.map(account => ({ value: String(account.id), label: connectionOptionLabel(account) })),
])

function select(value: string) {
  if (connection.value !== value) phone.value = ''
  connection.value = value
}
</script>

<template>
  <UFormField name="meta_connection_id" :label="t('inbox.settings.channels.metaLink.label')" :description="t('inbox.settings.channels.metaLink.hint')" :error="connectionError">
    <USelect :model-value="connection" :items="items" class="w-full" :disabled="disabled" data-testid="inbox-channel-meta-connection" @update:model-value="select" />
    <template v-if="!accounts.length" #help>
      <UButton v-if="canOpenIntegrations" to="/settings/integrations" :disabled="disabled" variant="link" color="primary" size="sm" class="p-0" :label="t('inbox.settings.channels.connectionEmptyLink')" />
      <span v-else>{{ t('inbox.settings.channels.connectionAskAdmin') }}</span>
    </template>
  </UFormField>
  <UFormField v-if="connection !== 'none'" name="meta_phone_number_id" :label="t('inbox.settings.channels.phoneNumberId')" :description="t('inbox.settings.channels.phoneNumberIdHint')" :error="phoneError" required>
    <UInput v-model="phone" class="w-full" dir="ltr" inputmode="numeric" maxlength="32" autocomplete="off" :disabled="disabled || unlinkOnly" data-testid="inbox-channel-meta-phone-id" />
  </UFormField>
</template>
