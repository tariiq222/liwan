<script setup lang="ts">
import { visibleSettingsDomains } from '@/composables/nav/shellModules'

// The settings entry address: it opens the first domain the user can reach, matching the 14-domain sidebar order.
const { t } = useI18n()
const { me, ready } = useMe()
await ready
const first = visibleSettingsDomains(me.value)[0]
if (first) await navigateTo(first.to, { replace: true })
</script>

<template>
  <SharedSettingsPage v-if="!first">
    <SharedPageHeader :title="t('settings.title')" />
    <SharedForbiddenState :description="t('settings.forbidden')" />
  </SharedSettingsPage>
</template>
