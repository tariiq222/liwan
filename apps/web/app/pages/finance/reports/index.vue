<script setup lang="ts">
import { REPORT_SLUGS, REPORTS } from '@/components/finance/reports/reportConfig'

// /finance/reports opens the first report the viewer's capabilities allow, or explains why none is available.
const { t } = useI18n()
const { can } = useAccess()
const firstAllowed = REPORT_SLUGS.find(slug => can(REPORTS[slug].capability))
if (firstAllowed) {
  await navigateTo(`/finance/reports/${firstAllowed}`, { replace: true })
}
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('finance.nav.reports')" />
    <SharedForbiddenState :description="t('financeReports.forbidden')" />
  </SharedPageContainer>
</template>
