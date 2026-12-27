<script setup lang="ts">
import { focusFormField } from '@liwan/ui/app/utils/formErrors'
import { saveErrorMessage } from '@/utils/formFeedback'
import { ApiError } from '@/composables/useApi'
import { useCreateDepartment, useUpdateDepartment, type HrDepartment } from '@/composables/useHrDepartments'
import type { HrEmployee } from '@/composables/useHrEmployees'
import EmployeeSearchSelect from '@/components/hr/EmployeeSearchSelect.vue'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { getAllowedParentIds } from '@/lib/departmentTree'
import type { RouteLocationRaw } from 'vue-router'

const props = defineProps<{
  department?: HrDepartment | null
  departments: HrDepartment[]
  employees: HrEmployee[]
  backTo: RouteLocationRaw
  initialParentId?: number | null
}>()
const emit = defineEmits<{ saved: [department: HrDepartment] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const { can } = useAccess()
const toast = useToast()
const formError = ref<unknown>(null)
const errorMessage = computed(() => formError.value ? saveErrorMessage(formError.value, t('errors.generic'), t('errors.saveUncertain')) : undefined)
const nameError = ref<string>()
function fieldError(field: string) { if (field === 'name' && nameError.value) return nameError.value; return formError.value instanceof ApiError && formError.value.field === field ? formError.value.message : undefined }
const canManage = computed(() => can('hr.departments.manage'))
const parentOptions = computed(() => { const allowed = new Set(getAllowedParentIds(props.departments, props.department?.id ?? null)); return props.departments.filter(d => allowed.has(d.id)) })
const name = ref('')
watch(name, () => { nameError.value = undefined })
const parentId = ref<number | null>(null)
const managerId = ref<number | null>(null)
const parentSelectOptions = computed(() => [{ value: 'none', label: t('hr.depts.none') }, ...parentOptions.value.map(department => ({ value: String(department.id), label: department.name }))])
const savedState = ref('')
const { mutateAsync: create, isPending: creating } = useCreateDepartment()
const { mutateAsync: update, isPending: updating } = useUpdateDepartment()
const pending = computed(() => creating.value || updating.value)
function state() { return JSON.stringify([name.value, parentId.value, managerId.value]) }
const dirty = computed(() => savedState.value !== state())

watch(() => props.department, (department) => {
  name.value = department?.name ?? ''
  parentId.value = department?.parent_id ?? props.initialParentId ?? null
  managerId.value = department?.manager?.id ?? null
  savedState.value = state()
}, { immediate: true })

function idOrNull(value: unknown) { return !value || value === 'none' ? null : Number(value) }

let submitting = false
async function submit() {
  if (!canManage.value || !hydrated.value || pending.value || submitting) return
  const trimmed = name.value.trim()
  if (!trimmed) {
    nameError.value = t('hr.depts.nameRequired')
    await nextTick()
    if (typeof document !== 'undefined') focusFormField(document, 'name')
    return
  }
  submitting = true
  // A locked manager is left out, so a stale form never sends it as a change.
  const manager = supportLocked.value || !can('hr.employees.read') ? {} : { manager_id: managerId.value }
  try {
    const department = props.department
      ? await update({ id: props.department.id, patch: { name: trimmed, parent_id: parentId.value, ...manager } })
      : await create({ name: trimmed, parent_id: parentId.value, ...manager })
    savedState.value = state()
    formError.value = null
    emit('saved', department)
    toast.add({ title: t('hr.depts.saved'), color: 'success' })
  } catch (error) {
    formError.value = error
    if (error instanceof ApiError && error.field && typeof document !== 'undefined') {
      await nextTick()
      focusFormField(document, error.field)
    }
  } finally { submitting = false }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="{ name, parentId, managerId }" class="liwan-form" method="post" :loading-auto="false" novalidate @submit="submit">
    <UAlert v-if="formError" role="alert" color="error" variant="subtle" :title="t('hr.form.saveError')" :description="errorMessage" />
    <SharedFormSection panel :title="t('hr.depts.general')" :description="t('hr.depts.formDescription')">
      <div class="liwan-auto-grid">
        <UFormField :label="t('hr.depts.name')" name="hr-dept-name" data-field="name" required :error="fieldError('name')">
          <UInput id="hr-dept-name" v-model="name" class="w-full" :disabled="!canManage || !hydrated || pending" required />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('hr.depts.assignment')">
      <div class="liwan-auto-grid">
        <UFormField :label="t('hr.depts.parent')" name="hr-dept-parent" data-field="parent_id" :error="fieldError('parent_id')">
          <USelect id="hr-dept-parent" :model-value="parentId ? String(parentId) : 'none'" :items="parentSelectOptions" class="w-full" :disabled="!canManage || !hydrated || pending" @update:model-value="parentId = idOrNull($event)" />
        </UFormField>
        <UFormField v-if="can('hr.employees.read')" :label="t('hr.depts.manager')" name="hr-dept-manager" data-field="manager_id" class="min-w-0" :error="fieldError('manager_id')" :help="supportReason">
          <EmployeeSearchSelect
            id="hr-dept-manager"
            managers
            :model-value="managerId"
            :any-label="t('hr.depts.none')"
            :placeholder="t('hr.depts.none')"
            :initial-options="props.employees"
            :current-option="props.department?.manager"
            :disabled="!canManage || !hydrated || pending || supportLocked"
            test-id="hr-dept-manager"
            @update:model-value="managerId = $event"
          />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormActions>
      <span class="me-auto text-xs text-muted">{{ t('hr.depts.formHint') }}</span>
      <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
      <UButton type="submit" color="primary" :disabled="!canManage || !hydrated || pending" :loading="pending" :label="t(props.department ? 'app.saveChanges' : 'app.create')" />
    </SharedFormActions>
  </UForm>
</template>
