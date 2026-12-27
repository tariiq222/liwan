<script setup lang="ts">
import { firstAllowedReport } from '@/components/finance/reports/reportConfig'

// /finance/reports opens the first report the viewer's capabilities allow, or explains why none is available.
const { t } = useI18n()
const { can } = useAccess()
const sections = useTenantSections()
const firstAllowed = firstAllowedReport(can, sections.value)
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
