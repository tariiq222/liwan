<script setup lang="ts">
import { ApiError } from '@/composables/useApi'
import { useEmployeeAccountBridge, useEmployeeAccountCandidates } from '@/composables/useEmployeeAccounts'

const route = useRoute()
const { t } = useI18n()
const employeeId = computed(() => Number(route.params.employeeId))
const validId = computed(() => Number.isSafeInteger(employeeId.value) && employeeId.value > 0)
const employeeAccounts = useEmployeeAccountBridge()
// An edit form returns to the record it edits, not past it to the list: being
// thrown back to the list is exactly what the reader did not ask for. The
// target is fixed by this page's own route and carries the list state through,
// so the record's own back control still lands on a filtered list. A referrer's
// returnTo is dropped rather than forwarded: on the destination URL it would
// nest one level deeper on every round trip and redirect that page's controls.
const backTo = computed(() => {
  const { returnTo: _referrer, ...listQuery } = route.query
  return validId.value ? { path: `/hr/employees/${employeeId.value}`, query: listQuery } : '/hr'
})
const candidates = useEmployeeAccountCandidates(computed(() => ({ employee_id: validId.value ? employeeId.value : undefined, limit: 1 })), computed(() => validId.value && employeeAccounts.available.value))
const pageError = computed(() => candidates.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.notFound'))))
watch([candidates.data, employeeAccounts.available], ([data]) => {
  if (!validId.value || !employeeAccounts.available.value) return
  const employee = data?.items.find((item) => item.id === employeeId.value)
  if (!employee) return
  const target = employee.user_id
    ? `/settings/team/users/${employee.user_id}`
    : { path: '/settings/team/users/new', query: { employee_id: String(employee.id) } }
  void navigateTo(target, { replace: true })
}, { immediate: true })
</script>
<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('hr.employee.access')" :back-to="backTo" />
    <SharedForbiddenState v-if="!employeeAccounts.available.value" />
    <SharedPageState v-else empty-icon="i-lucide-users" :loading="candidates.isLoading.value" :error="pageError" :empty="validId && !candidates.data.value?.items.length" @retry="candidates.refetch" />
  </SharedPageContainer>
</template>
