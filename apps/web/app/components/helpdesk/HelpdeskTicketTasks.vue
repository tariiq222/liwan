<script setup lang="ts">
import type { FollowUpTaskCreate } from '@liwan/contracts'
import type SharedFollowUpTasks from '@liwan/ui/app/components/shared/data/FollowUpTasks.vue'
import { FOLLOW_UP_TASK_ADDED } from '@liwan/ui/app/utils/followUpTask'
import { ticketBridgeErrorMessage, useCreateTicketTask, useTicketTaskAccess, useTicketTasks } from '@/composables/helpdesk/useTicketBridges'

// The follow-up tasks of one ticket (the desk's bridge to the tasks application), drawn by the shared follow-up tasks
// card. Both applications' read rights show the section; the ticket's write right and the tasks create right add a
// task, and a closed ticket takes none. The server assigns the ticket's agent when no assignee is chosen.
const props = defineProps<{ ticketId: number; closed: boolean }>()
const { t } = useI18n()
const toast = useToast()
const access = useTicketTaskAccess()
const list = useTicketTasks(() => props.ticketId, access.read)
const create = useCreateTicketTask()
const card = ref<InstanceType<typeof SharedFollowUpTasks>>()
const refused = computed(() => (list.error.value as { status?: number } | null)?.status === 403)
const visible = computed(() => access.read.value && !refused.value)
const failure = ref('')

async function add(body: FollowUpTaskCreate) {
  failure.value = ''
  try {
    await create.mutateAsync({ ticketId: props.ticketId, body })
    card.value?.reset()
    toast.add({ title: t(FOLLOW_UP_TASK_ADDED), color: 'success' })
  } catch (error) {
    failure.value = ticketBridgeErrorMessage(error, t)
  }
}
</script>

<template>
  <SharedFollowUpTasks
    v-if="visible"
    ref="card"
    test-id="helpdesk-task"
    :title="t('helpdeskLinks.tasks.title')"
    :empty-text="t('helpdeskLinks.tasks.empty')"
    :assignees-hint="t('helpdeskLinks.tasks.assigneesHint')"
    :tasks="list.data.value?.items ?? []"
    :total="list.data.value?.total ?? 0"
    :loading="list.isPending.value && list.isFetching.value"
    :error="list.error.value"
    :can-write="access.write.value && !closed"
    :pending="create.isPending.value"
    :form-error="failure"
    @create="add"
    @retry="list.refetch()"
  >
    <template #assignees="picker">
      <SharedPersonPicker :id="picker.id" :model-value="picker.modelValue" multiple value-key="user_id" :placeholder="picker.placeholder" :aria-label="picker.label" :disabled="picker.disabled" @update:model-value="picker.update" />
    </template>
  </SharedFollowUpTasks>
</template>
