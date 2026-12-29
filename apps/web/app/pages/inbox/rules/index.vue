<script setup lang="ts">
import InboxBoard from '@/components/inbox/board/InboxBoard.vue'
import InboxRuleTester from '@/components/inbox/InboxRuleTester.vue'

// What happens to an incoming message, as one board, and the "try it" simulator of its rules under it.
const { t } = useI18n()
const { can } = useAccess()
</script>

<template>
  <SharedRecordPage :title="t('inbox.automation.rules.title')">
    <div class="flex flex-col gap-(--liwan-gap-card)">
      <InboxBoard />
      <InboxRuleTester v-if="can('inbox.automation.manage')" />
    </div>
  </SharedRecordPage>
</template>
