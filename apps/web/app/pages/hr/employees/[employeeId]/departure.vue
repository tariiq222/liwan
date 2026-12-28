<script setup lang="ts">
import { recordParentTo } from '@/utils/recordListOrigin'
import { EMPLOYEE_LIST_PATHS } from '@/modules/hr/navigation'
import DepartureForm from '@/components/hr/DepartureForm.vue'
import { useHrEmployeeDeparture } from '@/composables/useHrDepartures'
import { ApiError } from '@/composables/useApi'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const sourcePaths = useRecordListPaths(EMPLOYEE_LIST_PATHS)
const id = computed(() => Number(route.params.employeeId))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const canManage = computed(() => can('hr.employees.manage'))
const query = useHrEmployeeDeparture(computed(() => validId.value && canManage.value ? id.value : null))
const backTo = computed(() => recordParentTo(`/hr/employees/${id.value}`, route.query, sourcePaths.value, route.hash))
const error = computed(() => query.error.value ?? (validId.value && query.data.value !== null ? null : new ApiError(404, 'not_found', t('errors.generic'))))
function saved() { void navigateTo(backTo.value) }
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('hr.departure.title')" :back-to="backTo" />
    <SharedForbiddenState v-if="!canManage" :description="t('hr.departure.forbidden')" />
    <SharedPageState v-else :loading="query.isLoading.value" :error="error" :keep-content="!!query.data.value" empty-icon="i-lucide-user-minus" @retry="query.refetch">
      <DepartureForm v-if="query.data.value" :departure="query.data.value" :back-to="backTo" @saved="saved" />
    </SharedPageState>
  </SharedPageContainer>
</template>
