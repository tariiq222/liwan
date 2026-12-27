<script setup lang="ts">
import InboxCannedRepliesSection from '@/components/inbox/InboxCannedRepliesSection.vue'

// Canned replies of the company: shortcuts agents insert by typing "/" in the composer.
const { t } = useI18n()
const { canView } = useAccess()
</script>

<template>
  <SharedRecordPage :title="t('inbox.settings.canned.title')">
    <InboxCannedRepliesSection v-if="canView('inbox.settings.manage')" />
    <SharedForbiddenState v-else />
  </SharedRecordPage>
</template>
