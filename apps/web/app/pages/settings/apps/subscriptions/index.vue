<script setup lang="ts">
import SubscriptionsDefaultsCard from '@/components/subscriptions/settings/SubscriptionsDefaultsCard.vue'
import SubscriptionsLifecycleCard from '@/components/subscriptions/settings/SubscriptionsLifecycleCard.vue'
import SubscriptionsNoticesCard from '@/components/subscriptions/settings/SubscriptionsNoticesCard.vue'
import { useSubscriptionsSettings } from '@/composables/subscriptions/useSubscriptionsSettings'

// The subscriptions settings under Settings > Applications: one card per group. Changing needs
// `subscriptions.settings.manage` in the main company, which the server reports as `can_manage`; without it the page is
// read-only and says why. Each card saves only its own fields with the revision it was made from, through the page's one
// save bar, and a settings change made elsewhere answers a conflict the card reloads from.
const { t } = useI18n()
const { parts, shows } = useSettingsPage('subscriptions')
const settings = useSubscriptionsSettings()
async function reloadSettings() {
  const result = await settings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('subscriptions.title')" />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedPageState empty-icon="i-lucide-settings" :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
        <template v-if="settings.data.value">
          <UAlert v-if="!settings.data.value.can_manage" color="info" variant="subtle" icon="i-lucide-lock" :title="t('subscriptions.settings.readOnlyTitle')" :description="t('subscriptions.settings.readOnly')" data-testid="subscriptions-settings-readonly" />
          <SubscriptionsDefaultsCard v-if="shows('defaults')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <SubscriptionsLifecycleCard v-if="shows('lifecycle')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
          <SubscriptionsNoticesCard v-if="shows('notices')" :settings="settings.data.value" :can-edit="settings.data.value.can_manage" :reload-settings="reloadSettings" />
        </template>
      </SharedPageState>
    </template>
  </SharedSettingsPage>
</template>
