<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import AppointmentTypeForm from '@/components/appointments/AppointmentTypeForm.vue'
import AppointmentTypesList from '@/components/appointments/AppointmentTypesList.vue'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const canManage = computed(() => can('appointments.bookings.manage'))
const backTo = computed(() => safeReturnTo(route.query.returnTo, '/appointments/types', ['/appointments/types', '/appointments']))
</script>

<template>
  <SharedListPage :title="t('appointments.types.title')" hide-header>
    <AppointmentTypesList background />
  </SharedListPage>
  <SharedCreatePanel :title="t('appointments.types.new')" :back-to="backTo">
    <SharedForbiddenState v-if="!canManage" :description="t('errors.pageForbidden')" />
    <AppointmentTypeForm v-else :back-to="backTo" />
  </SharedCreatePanel>
</template>
