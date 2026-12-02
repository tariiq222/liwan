<script setup lang="ts">
import type { TaskDetail } from '@liwan/contracts'
import { useQueryClient } from '@tanstack/vue-query'
import { ApiError } from '@/composables/useApi'
import {
  taskKeys,
  useAcceptTaskCompletion,
  useRequestTaskCompletion,
  useReturnTaskCompletion,
  useWithdrawTaskCompletion,
} from '@/composables/useTasks'

const props = defineProps<{ task: TaskDetail }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const qc = useQueryClient()
const note = ref('')
const noteError = ref('')
watch(note, () => { if (noteError.value && note.value.trim()) noteError.value = '' })
const { mutateAsync: requestCompletion, isPending: requesting } = useRequestTaskCompletion()
const { mutateAsync: acceptCompletion, isPending: accepting } = useAcceptTaskCompletion()
const { mutateAsync: returnCompletion, isPending: returning } = useReturnTaskCompletion()
const { mutateAsync: withdrawCompletion, isPending: withdrawing } = useWithdrawTaskCompletion()
const busy = computed(() => requesting.value || accepting.value || returning.value || withdrawing.value)
const canRequest = computed(() => props.task.allowed_actions.includes('request_completion'))
const canAccept = computed(() => props.task.allowed_actions.includes('accept_completion'))
const canReturn = computed(() => props.task.allowed_actions.includes('return_completion'))
const canWithdraw = computed(() => props.task.allowed_actions.includes('withdraw_completion'))
const sectionVariant = computed(() => (canRequest.value || canAccept.value || canReturn.value ? 'action' : 'tinted'))
const blockedReason = computed(() => props.task.completion_blocked_reason)
const showSection = computed(() => {
  if (!props.task.completion_policy || props.task.completion_policy === 'none') return false
  if (!props.task.is_closed) return true
  return Boolean(
    props.task.completion_pending
    || blockedReason.value
    || props.task.completion_return_note
    || canRequest.value
    || canAccept.value
    || canReturn.value
    || canWithdraw.value,
  )
})
const showHint = computed(() => (
  !props.task.is_closed
  && !props.task.completion_pending
  && !blockedReason.value
  && !props.task.completion_return_note
))

async function recover(error: unknown) {
  toast.add({ title: error instanceof ApiError ? error.message : t('errors.generic'), color: 'error' })
  await qc.invalidateQueries({ queryKey: taskKeys.detail(props.task.id) })
}

async function request() {
  if (busy.value || !hydrated.value) return
  try {
    await requestCompletion({ id: props.task.id })
    toast.add({ title: t('tasks.completion.done.requested'), color: 'success' })
  } catch (error) {
    await recover(error)
  }
}

async function accept() {
  if (busy.value || !hydrated.value) return
  try {
    await acceptCompletion({ id: props.task.id, revision: props.task.completion_revision ?? 0 })
    toast.add({ title: t('tasks.completion.done.accepted'), color: 'success' })
  } catch (error) {
    await recover(error)
  }
}

async function returnTask() {
  if (busy.value || !hydrated.value) return
  const trimmed = note.value.trim()
  if (!trimmed) {
    noteError.value = t('tasks.completion.noteRequired')
    if (typeof document !== 'undefined') document.getElementById('completion-note')?.focus()
    return
  }
  noteError.value = ''
  try {
    await returnCompletion({ id: props.task.id, revision: props.task.completion_revision ?? 0, note: trimmed })
    note.value = ''
    toast.add({ title: t('tasks.completion.done.returned'), color: 'success' })
  } catch (error) {
    await recover(error)
  }
}

async function withdraw() {
  if (busy.value || !hydrated.value) return
  try {
    await withdrawCompletion({ id: props.task.id, revision: props.task.completion_revision ?? 0 })
    toast.add({ title: t('tasks.completion.done.withdrawn'), color: 'success' })
  } catch (error) {
    await recover(error)
  }
}
</script>

<template>
  <SharedRecordSection v-if="showSection" :variant="sectionVariant" :title="t('tasks.completion.title')" data-testid="task-completion">
    <div class="grid gap-(--liwan-gap-card)">
      <UAlert
        v-if="blockedReason === 'no_reviewer'"
        color="error"
        variant="subtle"
        data-testid="task-completion-blocked"
        role="alert"
        :title="t('tasks.completion.noReviewer')"
      />
      <UAlert
        v-else-if="blockedReason === 'reviewer_ineligible'"
        color="error"
        variant="subtle"
        data-testid="task-completion-blocked"
        role="alert"
        :title="t('tasks.completion.reviewerIneligible')"
      />
      <p v-if="task.completion_pending" class="text-sm text-muted" data-testid="task-completion-pending">
        {{ t('tasks.completion.pending') }}
      </p>
      <p v-if="blockedReason && canWithdraw" class="text-sm text-muted">
        {{ t('tasks.completion.contactManager') }}
      </p>
      <p v-else-if="task.completion_return_note" class="text-sm text-muted">{{ t('tasks.completion.returned', { note: task.completion_return_note }) }}</p>
      <p v-else-if="showHint" class="text-sm text-muted">{{ t('tasks.completion.hint') }}</p>
      <div v-if="canRequest || canWithdraw || canAccept" class="flex flex-wrap items-center gap-2">
        <UButton
          v-if="canRequest"
          type="button"
          data-testid="task-completion-request"
          :loading="requesting"
          :disabled="!hydrated || busy"
          @click="request"
        >
          {{ t('tasks.completion.request') }}
        </UButton>
        <UButton
          v-if="canWithdraw"
          type="button"
          color="neutral"
          variant="outline"
          data-testid="task-completion-withdraw"
          :loading="withdrawing"
          :disabled="!hydrated || busy"
          @click="withdraw"
        >
          {{ t('tasks.completion.withdraw') }}
        </UButton>
        <UButton
          v-if="canAccept"
          type="button"
          data-testid="task-completion-accept"
          :loading="accepting"
          :disabled="!hydrated || busy"
          @click="accept"
        >
          {{ t('tasks.completion.accept') }}
        </UButton>
      </div>
      <div v-if="canReturn" class="grid gap-2">
        <UFormField :label="t('tasks.completion.note')" :error="noteError || undefined" required>
          <UTextarea
            id="completion-note"
            v-model="note"
            data-testid="task-completion-note"
            class="w-full"
            :rows="3"
            :disabled="!hydrated || busy"
          />
        </UFormField>
        <div>
          <UButton type="button" color="neutral" variant="outline" data-testid="task-completion-return" :loading="returning" :disabled="!hydrated || busy" @click="returnTask">
            {{ t('tasks.completion.return') }}
          </UButton>
        </div>
      </div>
    </div>
  </SharedRecordSection>
</template>
