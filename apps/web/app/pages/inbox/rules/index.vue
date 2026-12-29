<script setup lang="ts">
import InboxBoard from '@/components/inbox/board/InboxBoard.vue'

// What happens to an incoming message, as one board.
const { t } = useI18n()
</script>

<template>
  <SharedRecordPage :title="t('inbox.automation.rules.title')">
    <InboxBoard />
  </SharedRecordPage>
</template>
