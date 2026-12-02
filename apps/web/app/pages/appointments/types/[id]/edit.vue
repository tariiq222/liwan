<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import AppointmentTypeForm from '@/components/appointments/AppointmentTypeForm.vue'
import { ApiError } from '@/composables/useApi'
import { useAppointmentType } from '@/composables/appointments/useAppointmentTypes'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const hydrated = useHydrated()
const canManage = computed(() => can('appointments.bookings.manage'))

const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const backTo = computed(() => safeReturnTo(route.query.returnTo, '/appointments/types', ['/appointments/types', '/appointments']))
const typeQuery = useAppointmentType(id, computed(() => hydrated.value && canManage.value))
const pageError = computed(() => typeQuery.error.value ?? (id.value === null ? new ApiError(404, 'not_found', t('appointments.types.notFound')) : null))
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('appointments.types.edit')" :back-to="backTo" :back-label="t('appointments.types.title')" />
    <SharedForbiddenState v-if="!canManage" :description="t('errors.pageForbidden')" />
    <SharedPageState
      v-else
      :loading="typeQuery.isLoading.value"
      :error="pageError"
      :empty="!typeQuery.data.value && !typeQuery.isLoading.value && !pageError"
      :empty-text="t('appointments.types.notFound')"
      @retry="typeQuery.refetch()"
    >
      <AppointmentTypeForm v-if="typeQuery.data.value" :type="typeQuery.data.value" :back-to="backTo" panel />
    </SharedPageState>
  </SharedPageContainer>
</template>
