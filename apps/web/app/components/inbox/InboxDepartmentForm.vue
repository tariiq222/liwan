<script setup lang="ts">
import { InboxDepartmentWriteSchema, type InboxAssignmentPolicy, type InboxDepartment } from '@liwan/contracts'
import { useInboxAutomationEnabled } from '@/composables/inbox/inboxFeatures'
import { useSaveInboxDepartment } from '@/composables/inbox/useInboxSettings'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { saveErrorMessage } from '@/utils/formFeedback'

// Form for creating a department or editing its name, members and optional assignment policy.
const props = defineProps<{ department?: InboxDepartment }>()
const emit = defineEmits<{ done: []; cancel: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const automationOn = useInboxAutomationEnabled()
const { mutateAsync: save, isPending: saving } = useSaveInboxDepartment()

const INHERIT = 'inherit'
const ASSIGNMENTS: readonly InboxAssignmentPolicy[] = ['manual', 'round_robin', 'least_open']

const name = ref(props.department?.name ?? '')
const memberIds = ref<number[]>(props.department?.members.map(member => member.id) ?? [])
const assignmentPolicy = ref<InboxAssignmentPolicy | null>(props.department?.assignment_policy ?? null)
const known = computed(() => props.department?.members ?? [])
const initialName = ref(name.value)
const initialMemberIds = ref([...memberIds.value])
const initialAssignmentPolicy = ref<InboxAssignmentPolicy | null>(assignmentPolicy.value)
const attempted = ref(false)
const submitted = ref(false)
const failure = ref<unknown>(null)

const locked = computed(() => !hydrated.value || saving.value)
const automationLimited = computed(() => !automationOn.value)
const automationReason = computed(() => (automationLimited.value ? t('inbox.settings.policy.automationLocked') : undefined))
const policyItems = computed(() => [
  { value: INHERIT, label: t('inbox.settings.departments.assignmentOptions.inherit'), disabled: false },
  ...ASSIGNMENTS.map(value => ({
    value,
    label: t(`inbox.settings.departments.assignmentOptions.${value}`),
    disabled: automationLimited.value && value !== 'manual' && value !== initialAssignmentPolicy.value,
  })),
])
const draft = computed(() => ({
  name: name.value.trim(),
  member_ids: memberIds.value,
  assignment_policy: assignmentPolicy.value,
}))
const nameError = computed(() => !draft.value.name ? t('inbox.settings.requiredName') : undefined)
const valid = computed(() => InboxDepartmentWriteSchema.safeParse(draft.value).success)
const sameIds = (a: readonly number[], b: readonly number[]) => a.length === b.length && a.every((id, index) => id === b[index])
const dirty = computed(() => !submitted.value && (
  name.value !== initialName.value
  || !sameIds(memberIds.value, initialMemberIds.value)
  || assignmentPolicy.value !== initialAssignmentPolicy.value
))

function setMembers(value: number | number[] | null) {
  memberIds.value = Array.isArray(value) ? value : []
}

function setAssignmentPolicy(value: string) {
  assignmentPolicy.value = value === INHERIT ? null : (value as InboxAssignmentPolicy)
}

async function submit() {
  attempted.value = true
  if (locked.value || !valid.value) return
  failure.value = null
  // A locked edit leaves the members out: a disabled member is not listed here, so sending the list would remove them.
  const { member_ids, ...unprotected } = draft.value
  const body = props.department && supportLocked.value ? unprotected : { ...unprotected, member_ids }
  try {
    await save({ id: props.department?.id, body })
    initialName.value = name.value
    initialMemberIds.value = [...memberIds.value]
    initialAssignmentPolicy.value = assignmentPolicy.value
    submitted.value = true
    emit('done')
  } catch (error) {
    failure.value = error
  }
}
</script>

<template>
  <UForm :state="{ name, memberIds, assignmentPolicy }" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="inbox-department-form" @submit="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="t('app.saveFailed')" :description="saveErrorMessage(failure, t('errors.generic'), t('errors.saveUncertain'))" />
    <UFormField :label="t('inbox.settings.name')" name="inbox-department-name" required :error="attempted ? nameError : undefined">
      <UInput id="inbox-department-name" v-model="name" class="w-full" maxlength="128" :disabled="locked" data-testid="inbox-department-name" />
    </UFormField>
    <UFormField :label="t('inbox.settings.departments.members')" name="inbox-department-members" :description="supportReason ?? t('inbox.settings.departments.membersHint')">
      <SharedPersonPicker :model-value="memberIds" multiple value-key="user_id" :known="known" :disabled="locked || supportLocked" :aria-label="t('inbox.settings.departments.members')" @update:model-value="setMembers" />
    </UFormField>
    <UFormField :label="t('inbox.settings.departments.assignmentPolicy')" name="inbox-department-assignment-policy" :description="automationReason ?? t('inbox.settings.departments.assignmentPolicyHint')">
      <USelect
        id="inbox-department-assignment-policy"
        :model-value="assignmentPolicy ?? INHERIT"
        :items="policyItems"
        class="w-full"
        :disabled="locked"
        data-testid="inbox-department-assignment-policy"
        @update:model-value="setAssignmentPolicy(String($event))"
      />
    </UFormField>
    <SharedFormActions>
      <div class="ms-auto flex items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :disabled="saving" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton type="submit" :disabled="locked" :loading="saving" :label="department ? t('app.saveChanges') : t('app.create')" data-testid="inbox-department-save" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
