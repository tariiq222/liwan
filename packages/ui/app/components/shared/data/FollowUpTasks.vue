<script setup lang="ts">
import { formatCalendarDate } from '../../../composables/calendarDate'
import type { FollowUpTask, FollowUpTaskDraft } from '../../../utils/followUpTask'
import { joinLocaleList } from '../../../utils/listJoin'

// The follow-up tasks of a record another application owns (an opportunity, a ticket): state, deadline and assignees of
// each, with a link to the task's own page, and an inline form that adds a task. The owner decides whether the section
// exists at all and names it; `canWrite` shows the add form's button. The form asks for a name and a deadline;
// description, priority and assignees are optional. The assignee picker belongs to the application, so it comes
// through the `assignees` slot, which receives the field's id, value, labels and the `update` function.
const props = defineProps<{
  title: string
  emptyText: string
  assigneesHint: string
  /** Prefix of the test ids: `<testId>s` on the section, `<testId>-add`, `-form`, `-error`, `-submit` and `-list` inside. */
  testId: string
  tasks: readonly FollowUpTask[]
  total: number
  loading?: boolean
  error?: unknown
  canWrite: boolean
  pending?: boolean
  formError?: string
}>()
const emit = defineEmits<{ create: [body: FollowUpTaskDraft]; retry: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const STATE_TONE = { open: 'info', done: 'success', cancelled: 'destructive' } as const
const STATE_LABEL = { open: 'followUpTasks.state.open', done: 'followUpTasks.state.done', cancelled: 'followUpTasks.state.cancelled' } as const
const PRIORITY_LABEL = { normal: 'followUpTasks.priority.normal', high: 'followUpTasks.priority.high' } as const
const adding = ref(false)
const attempted = ref(false)
const name = ref('')
const deadline = ref<string | null>(null)
const description = ref('')
const priority = ref<'normal' | 'high'>('normal')
const assignees = ref<number[]>([])
const priorityItems = computed(() => (['normal', 'high'] as const).map(value => ({ value, label: t(PRIORITY_LABEL[value]) })))
const locked = computed(() => !hydrated.value || props.pending)

function reset() {
  adding.value = false
  attempted.value = false
  name.value = ''
  deadline.value = null
  description.value = ''
  priority.value = 'normal'
  assignees.value = []
}

/** A people picker emits one id, several or none; the card keeps a list. */
function setAssignees(value: number | number[] | null) {
  assignees.value = Array.isArray(value) ? value : value === null ? [] : [value]
}

function submit() {
  attempted.value = true
  const trimmed = name.value.trim()
  if (!trimmed || !deadline.value) return
  const body: FollowUpTaskDraft = { name: trimmed, date_deadline: deadline.value, priority: priority.value }
  if (description.value.trim()) body.description = description.value.trim()
  if (assignees.value.length) body.assignees = [...assignees.value]
  emit('create', body)
}

defineExpose({ reset })
</script>

<template>
  <SharedRecordSection variant="panel" :title="title" :data-testid="`${testId}s`">
    <template v-if="canWrite && !adding" #actions>
      <UButton size="xs" color="neutral" variant="outline" icon="i-lucide-plus" :label="t('followUpTasks.add')" :disabled="!hydrated" :data-testid="`${testId}-add`" @click="adding = true" />
    </template>
    <div class="grid gap-4">
      <UForm v-if="canWrite && adding" novalidate :state="{}" class="liwan-form" :data-testid="`${testId}-form`" @submit="submit">
        <UFormField :label="t('followUpTasks.name')" name="task-name" required :error="attempted && !name.trim() ? t('followUpTasks.nameRequired') : undefined">
          <UInput :id="`${testId}-name`" v-model="name" class="w-full" :maxlength="255" :disabled="locked" />
        </UFormField>
        <div class="liwan-auto-grid gap-(--liwan-gap-card)">
          <UFormField :label="t('followUpTasks.deadline')" name="task-deadline" required :error="attempted && !deadline ? t('followUpTasks.deadlineRequired') : undefined">
            <SharedDateField :id="`${testId}-deadline`" v-model="deadline" :aria-label="t('followUpTasks.deadline')" :disabled="locked" />
          </UFormField>
          <UFormField :label="t('followUpTasks.priorityLabel')" name="task-priority">
            <USelect :id="`${testId}-priority`" v-model="priority" class="w-full" :items="priorityItems" :disabled="locked" />
          </UFormField>
        </div>
        <UFormField :label="t('followUpTasks.description')" name="task-description">
          <UTextarea :id="`${testId}-description`" v-model="description" class="w-full" :rows="3" :disabled="locked" />
        </UFormField>
        <UFormField :label="t('followUpTasks.assignees')" name="task-assignees" :description="assigneesHint">
          <slot name="assignees" :id="`${testId}-assignees`" :model-value="assignees" :label="t('followUpTasks.assignees')" :placeholder="t('followUpTasks.assigneesPlaceholder')" :disabled="Boolean(props.pending)" :update="setAssignees" />
        </UFormField>
        <UAlert v-if="formError" role="alert" color="error" variant="subtle" :description="formError" :data-testid="`${testId}-error`" />
        <div class="flex justify-end gap-2">
          <UButton type="button" color="neutral" variant="outline" :label="t('app.cancel')" :disabled="locked" @click="reset" />
          <UButton type="submit" :loading="props.pending" :disabled="locked" :label="t('followUpTasks.submit')" :data-testid="`${testId}-submit`" />
        </div>
      </UForm>
      <SharedPageState empty-icon="i-lucide-check-square" :loading="loading" :error="error" :empty="!tasks.length" :empty-text="emptyText" @retry="emit('retry')">
        <ul class="divide-y divide-default" :data-testid="`${testId}-list`">
          <li v-for="task in tasks" :key="task.id" class="grid gap-1 py-3 first:pt-0 last:pb-0">
            <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
              <NuxtLink :to="task.href" class="min-w-0 truncate font-semibold text-primary hover:underline">{{ task.name }}</NuxtLink>
              <SharedStatusBadge :tone="STATE_TONE[task.state]" :label="t(STATE_LABEL[task.state])" size="sm" />
              <span v-if="task.priority === 'high'" class="text-xs text-warning">{{ t(PRIORITY_LABEL.high) }}</span>
            </div>
            <p class="flex flex-wrap gap-x-3 text-sm text-muted">
              <span>{{ task.date_deadline ? t('followUpTasks.due', { date: formatCalendarDate(task.date_deadline) }) : t('followUpTasks.noDeadline') }}</span>
              <span v-if="task.assignees.length">{{ joinLocaleList(task.assignees.map(person => person.name), t) }}</span>
            </p>
          </li>
        </ul>
        <p v-if="total > tasks.length" class="mt-3 border-t border-default pt-3 text-sm text-muted">{{ t('followUpTasks.count', { shown: tasks.length, total }) }}</p>
      </SharedPageState>
    </div>
  </SharedRecordSection>
</template>
