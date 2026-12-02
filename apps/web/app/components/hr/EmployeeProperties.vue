<script setup lang="ts">
import type { HrEmployee } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'

// The employee record's facts as the aside PropertiesPanel. A missing value is the row's empty form
// (a dash, spoken as "no value"); email, phone, and dates read left to right inside the Arabic page.
defineProps<{ employee: HrEmployee }>()
const { t } = useI18n()
</script>

<template>
  <SharedPropertiesPanel>
    <SharedPropertyRow :label="t('hr.card.jobTitle')" :value="employee.job_title" />
    <SharedPropertyRow :label="t('hr.card.department')" :value="employee.department?.name" />
    <SharedPropertyRow v-if="employee.work_email" :label="t('hr.card.email')"><bdi dir="ltr">{{ employee.work_email }}</bdi></SharedPropertyRow>
    <SharedPropertyRow v-else :label="t('hr.card.email')" />
    <SharedPropertyRow v-if="employee.work_phone" :label="t('hr.card.phone')"><bdi dir="ltr">{{ employee.work_phone }}</bdi></SharedPropertyRow>
    <SharedPropertyRow v-else :label="t('hr.card.phone')" />
    <SharedPropertyRow :label="t('hr.card.manager')" :value="employee.manager?.name" />
    <template v-if="employee.contract">
      <SharedPropertyRow :label="t('hr.card.nationality')" :value="employee.nationality?.name" />
      <SharedPropertyRow v-if="employee.contract.start_date" :label="t('hr.employee.contract.start')"><bdi dir="ltr">{{ formatDate(employee.contract.start_date) }}</bdi></SharedPropertyRow>
      <SharedPropertyRow v-else :label="t('hr.employee.contract.start')" />
      <SharedPropertyRow v-if="employee.contract.end_date" :label="t('hr.employee.contract.end')"><bdi dir="ltr">{{ formatDate(employee.contract.end_date) }}</bdi></SharedPropertyRow>
      <SharedPropertyRow v-else :label="t('hr.employee.contract.end')" />
      <SharedPropertyRow v-if="employee.contract.probation_end_date" :label="t('hr.employee.contract.probationEnd')"><bdi dir="ltr">{{ formatDate(employee.contract.probation_end_date) }}</bdi></SharedPropertyRow>
      <SharedPropertyRow v-else :label="t('hr.employee.contract.probationEnd')" />
      <SharedPropertyRow v-if="employee.contract.identity_expiry_date" :label="t('hr.employee.contract.identityExpiry')"><bdi dir="ltr">{{ formatDate(employee.contract.identity_expiry_date) }}</bdi></SharedPropertyRow>
      <SharedPropertyRow v-else :label="t('hr.employee.contract.identityExpiry')" />
      <SharedPropertyRow
        :label="t('hr.employee.contract.noticePeriod')"
        :value="employee.contract.notice_period_days !== null && employee.contract.notice_period_days !== undefined ? t('hr.employee.contract.noticePeriodValue', { count: employee.contract.notice_period_days }, employee.contract.notice_period_days) : null"
      />
    </template>
  </SharedPropertiesPanel>
</template>
