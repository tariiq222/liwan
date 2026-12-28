<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import { owningListBack } from '@/utils/recordListOrigin'
import { EMPLOYEE_LIST_PATHS } from '@/modules/hr/navigation'
import EmployeeGeneralForm from '@/components/hr/EmployeeGeneralForm.vue'
import { useHrDepartments } from '@/composables/useHrDepartments'
import { useHrEmployees } from '@/composables/useHrEmployees'

type EmployeeStep = 'general' | 'assignment'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { can } = useAccess()
const sourcePaths = useRecordListPaths(EMPLOYEE_LIST_PATHS)
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
const departments = useHrDepartments()
const employees = useHrEmployees({ managers: true })
const canManage = computed(() => can('hr.employees.manage'))
const initialDataReady = computed(() => Boolean(departments.data.value && employees.data.value))
const dependencyError = computed(() => departments.error.value || employees.error.value)
const formVisible = computed(() => canManage.value && !departments.isLoading.value && !employees.isLoading.value && (initialDataReady.value || !dependencyError.value))
const step = ref<EmployeeStep>('general')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const formRef = ref<InstanceType<typeof EmployeeGeneralForm> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'general' || next === 'assignment') step.value = next
  },
})

const steps = computed<ActionStep[]>(() => [
  {
    id: 'general',
    title: t('hr.employee.general'),
    icon: 'i-lucide-user',
    validate: () => formRef.value?.validateStep('general') ?? true,
  },
  {
    id: 'assignment',
    title: t('hr.employee.assignment'),
    icon: 'i-lucide-building-2',
    validate: () => formRef.value?.validateStep('assignment') ?? true,
  },
])

function onErrorStep(target: EmployeeStep) {
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}

function retryDependencies() { void departments.refetch(); void employees.refetch() }
function created(employee: { id: number }) { void navigateTo({ path: `/hr/employees/${employee.id}`, query: { returnTo: router.resolve(backTo.value).fullPath } }, { replace: true }) }
</script>
<template>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    :title="t('hr.employee.createTitle')"
    :back-to="backTo"
    :steps="formVisible ? steps : undefined"
    :pending="formRef?.isPending"
  >
    <SharedForbiddenState v-if="!canManage" />
    <SharedPageState
      v-else
      :loading="departments.isLoading.value || employees.isLoading.value"
      :error="initialDataReady ? undefined : dependencyError"
      @retry="retryDependencies"
    >
      <EmployeeGeneralForm
        ref="formRef"
        :departments="departments.data.value?.items ?? []"
        :employees="employees.data.value?.items ?? []"
        :back-to="backTo"
        :active-step="step"
        @next="modalRef?.next()"
        @prev="modalRef?.prev()"
        @error-step="onErrorStep"
        @saved="created"
      />
    </SharedPageState>
    <SharedPageState v-if="canManage && initialDataReady && dependencyError" :error="dependencyError" @retry="retryDependencies" />
  </SharedActionModal>
</template>
