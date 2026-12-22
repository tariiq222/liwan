<script setup lang="ts">
import AuditEvents from '../../components/platform-center/audit/AuditEvents.vue'
import { AUDIT_PATH } from '../../components/platform-center/audit/auditView'
import PlatformCalls from '../../components/platform-center/audit/PlatformCalls.vue'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('platform_center.audit.read'))
const calls = computed(() => route.query.tab === 'calls')
// Each tab starts with its own filters and page.
const tabs = computed(() => [
  { key: 'audit-tab-events', label: t('platformCenterAudit.tabs.events'), to: { path: AUDIT_PATH }, active: !calls.value },
  { key: 'audit-tab-calls', label: t('platformCenterAudit.tabs.calls'), to: { path: AUDIT_PATH, query: { tab: 'calls' } }, active: calls.value },
])
</script>

<template>
  <SharedListPage :title="t('platformCenter.nav.audit')">
    <SharedForbiddenState v-if="!allowed" />
    <template v-else>
      <SharedRouteTabs :items="tabs" :aria-label="t('platformCenterAudit.tabs.label')" />
      <PlatformCalls v-if="calls" />
      <AuditEvents v-else />
    </template>
  </SharedListPage>
</template>
