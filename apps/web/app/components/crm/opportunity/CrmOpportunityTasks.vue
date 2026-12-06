<script setup lang="ts">
import type { FollowUpTaskCreate, MyTaskListItem } from '@liwan/contracts'
import type SharedFollowUpTasks from '@liwan/ui/app/components/shared/data/FollowUpTasks.vue'

// The follow-up tasks of one opportunity (the CRM bridge to the tasks application), drawn by the shared follow-up tasks
// card. The page decides whether the section exists at all; `canWrite` shows the add form's button. The server assigns
// the opportunity's agent when no assignee is chosen.
defineProps<{
  tasks: MyTaskListItem[]
  total: number
  loading?: boolean
  error?: unknown
  canWrite: boolean
  pending?: boolean
  formError?: string
}>()
const emit = defineEmits<{ create: [body: FollowUpTaskCreate]; retry: [] }>()
const { t } = useI18n()
const card = ref<InstanceType<typeof SharedFollowUpTasks>>()

defineExpose({ reset: () => card.value?.reset() })
</script>

<template>
  <SharedFollowUpTasks
    ref="card"
    test-id="crm-task"
    :title="t('crm.opportunities.tasks.title')"
    :empty-text="t('crm.opportunities.tasks.empty')"
    :assignees-hint="t('crm.opportunities.tasks.assigneesHint')"
    :tasks="tasks"
    :total="total"
    :loading="loading"
    :error="error"
    :can-write="canWrite"
    :pending="pending"
    :form-error="formError"
    @create="emit('create', $event)"
    @retry="emit('retry')"
  >
    <template #assignees="picker">
      <SharedPersonPicker :id="picker.id" :model-value="picker.modelValue" multiple value-key="user_id" :placeholder="picker.placeholder" :aria-label="picker.label" :disabled="picker.disabled" @update:model-value="picker.update" />
    </template>
  </SharedFollowUpTasks>
</template>
