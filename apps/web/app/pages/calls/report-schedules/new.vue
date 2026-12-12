<script setup lang="ts">
import TelephonyReportScheduleForm from '@/components/telephony/TelephonyReportScheduleForm.vue'
import { useReportScheduleAccess } from '@/composables/telephony/useReportSchedules'
const { t } = useI18n()
const route = useRoute()
const allowed = useReportScheduleAccess()
const router = useRouter()
const backTo = computed(() => router.resolve({ path: '/calls/reports', query: route.query, hash: '#schedules' }).href)
function onSaved() { void navigateTo(backTo.value, { replace: true }) }
</script>

<template>
  <SharedCreatePanel :title="t('telephony.schedules.create')" :description="t('telephony.schedules.description')" :back-to="backTo">
    <TelephonyReportScheduleForm v-if="allowed" :back-to="backTo" @saved="onSaved" />
    <SharedForbiddenState v-else :description="t('telephony.reports.forbidden')" />
  </SharedCreatePanel>
</template>
