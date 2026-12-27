<script setup lang="ts">
import type { InboxRuleTestResult } from '@liwan/contracts'
import InboxRulesSection from '@/components/inbox/InboxRulesSection.vue'
import InboxRuleTester from '@/components/inbox/InboxRuleTester.vue'

// The automation rules flowchart and the "try it" simulator. Creating a rule is the route-backed panel at /rules/new over this page.
const { t } = useI18n()
const { can, canView } = useAccess()
const testResult = ref<InboxRuleTestResult | null>(null)
</script>

<template>
  <SharedRecordPage :title="t('inbox.automation.rules.title')">
    <div v-if="canView('inbox.automation.manage')" class="flex flex-col gap-(--liwan-gap-card)">
      <InboxRulesSection :test-result="testResult" @clear-test="testResult = null" />
      <InboxRuleTester v-if="can('inbox.automation.manage')" v-model:result="testResult" />
    </div>
    <SharedForbiddenState v-else />
  </SharedRecordPage>
</template>
