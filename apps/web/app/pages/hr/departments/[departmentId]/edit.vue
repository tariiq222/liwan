<script setup lang="ts">
import { hrDepartmentContext } from '@/utils/hrReturnTo'
import DepartmentForm from '@/components/hr/DepartmentForm.vue'
import { useHrDepartment, useHrDepartments } from '@/composables/useHrDepartments'
import { useHrEmployees } from '@/composables/useHrEmployees'
const route = useRoute()
const sourcePaths = useRecordListPaths(['/hr/departments']); const { t } = useI18n(); const { can } = useAccess(); const departments = useHrDepartments(); const employees = useHrEmployees({ managers: true }, computed(() => can('hr.employees.read'))); const id = computed(() => Number(route.params.departmentId)); const query = useHrDepartment(id); const department = computed(() => query.data.value)
const canManage = computed(() => can('hr.departments.manage'))
const initialDataReady = computed(() => Boolean(query.data.value && departments.data.value && (!can('hr.employees.read') || employees.data.value)))
const dependencyError = computed(() => query.error.value || departments.error.value || employees.error.value)
function retryDependencies() { void query.refetch(); void departments.refetch(); if (can('hr.employees.read')) void employees.refetch() }
const backTo = computed(() => ({ path: `/hr/departments/${id.value}`, query: hrDepartmentContext(route.query, sourcePaths.value), ...(route.hash ? { hash: route.hash } : {}) }))
function saved() { void navigateTo(backTo.value) }
</script>
<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('hr.depts.edit')" :back-to="backTo" />
    <SharedForbiddenState v-if="!canManage" />
    <SharedPageState empty-icon="i-lucide-network" v-else :loading="query.isLoading.value || departments.isLoading.value || employees.isLoading.value" :error="initialDataReady ? undefined : dependencyError" :empty="!department" @retry="retryDependencies">
      <DepartmentForm v-if="department" :department="department" :departments="departments.data.value?.items ?? []" :employees="employees.data.value?.items ?? []" :back-to="backTo" @saved="saved" />
    </SharedPageState>
    <SharedPageState v-if="canManage && initialDataReady && dependencyError" :error="dependencyError" @retry="retryDependencies" />
  </SharedPageContainer>
</template>
