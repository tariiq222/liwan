<script setup lang="ts">
import type { InboxAgentShiftSource } from '@liwan/contracts'
import { formatLiwanDate } from '@liwan/ui/app/composables/calendarDate'
import { emptyShiftRequest, shiftRequestTyped, useHrAgentShiftsWritable, useRaiseInboxShiftRequest, useWithdrawInboxShiftRequest, type ShiftRequestDraft } from '@/composables/useInboxAgentHrShifts'
import { saveErrorMessage } from '@/utils/formFeedback'

// An agent whose working time HR owns: HR's week, read-only, and the change asked of HR. A request is sent on its own,
// outside the Save of the panel that shows it; the panel keeps what is typed and guards it. A caller's request stays
// here, to read and withdraw, once HR no longer owns the person.
const props = defineProps<{
  userId: number
  source: InboxAgentShiftSource
  disabled?: boolean
  /** Forgets what was typed once it is sent. A callback and not an event: the card may be closed before the answer. */
  sent: () => void
}>()
/** What is typed, kept by the panel so that closing the person loses nothing. */
const draft = defineModel<ShiftRequestDraft>('draft', { required: true })
const { t } = useI18n()
const hydrated = useHydrated()
const writable = useHrAgentShiftsWritable()
const raise = useRaiseInboxShiftRequest(() => props.userId, props.sent)
const withdraw = useWithdrawInboxShiftRequest(() => props.userId)

/** The server numbers the weekdays from Monday. */
const weekdayOf = (date: string) => (new Date(`${date}T00:00:00Z`).getUTCDay() + 6) % 7
const request = computed(() => props.source.request)
const pending = computed(() => request.value?.state === 'pending')
const off = computed(() => !hydrated.value || props.disabled || raise.isPending.value || withdraw.isPending.value)

const field = <Key extends keyof ShiftRequestDraft>(key: Key) => computed({
  get: () => draft.value[key],
  set: (value: ShiftRequestDraft[Key]) => { draft.value = { ...draft.value, [key]: value } },
})
const from = field('from')
const to = field('to')
const note = field('note')
const sendable = computed(() => !!from.value && !!note.value.trim() && (!to.value || to.value >= from.value))
/** A request that waits for HR hides the form, so text typed before it was known is dropped with it. */
watch(pending, (waiting) => { if (waiting && shiftRequestTyped(draft.value)) draft.value = emptyShiftRequest() }, { immediate: true })

const failure = computed(() => {
  const error = raise.error.value ?? withdraw.error.value
  if (!error) return null
  if ((error as { code?: string }).code === 'shift_request_pending') return t('inboxBoard.team.hrHours.pendingElsewhere')
  return saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))
})

function send() {
  if (off.value || !sendable.value) return
  withdraw.reset()
  raise.mutate({ date_start: from.value!, ...(to.value ? { date_end: to.value } : {}), note: note.value.trim() })
}
function takeBack() {
  if (off.value) return
  raise.reset()
  withdraw.mutate(request.value!.id)
}
</script>

<template>
  <div class="flex flex-col gap-3" data-testid="inbox-agent-hr-shifts">
    <p v-if="props.source.managed_by === 'hr'" class="text-sm text-muted">{{ t('inboxBoard.team.hrHours.managed') }}</p>
    <ul v-if="props.source.week.length" class="flex flex-col divide-y divide-default">
      <li v-for="day in props.source.week" :key="day.date" class="flex flex-wrap items-center justify-between gap-2 py-1.5 text-sm">
        <span class="text-highlighted">{{ t(`inbox.automation.hours.weekdays.${weekdayOf(day.date)}`) }} <span class="text-muted" dir="ltr">{{ formatLiwanDate(day.date) }}</span></span>
        <span v-if="day.shifts.length" class="flex flex-wrap gap-2 tabular-nums">
          <span v-for="shift in day.shifts" :key="shift.from" dir="ltr">{{ shift.from }} – {{ shift.to }}</span>
        </span>
        <span v-else class="text-muted">{{ t('inboxBoard.team.hrHours.off') }}</span>
      </li>
    </ul>
    <div v-if="request" class="flex flex-wrap items-center justify-between gap-2">
      <p class="min-w-0 text-sm wrap-anywhere text-highlighted">{{ t(`inboxBoard.team.hrHours.state.${request.state}`, { reason: request.rejection_reason ?? '' }) }}</p>
      <UButton v-if="pending && request.can_withdraw && writable" type="button" color="neutral" variant="outline" size="sm" :disabled="off" :label="t('inboxBoard.team.hrHours.withdraw')" data-testid="inbox-shift-request-withdraw" @click="takeBack" />
    </div>
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="inbox-shift-request-error" />
    <div v-if="props.source.can_request && writable && !pending" class="flex flex-col gap-3">
      <p class="text-sm font-medium text-highlighted">{{ t('inboxBoard.team.hrHours.request') }}</p>
      <div class="grid gap-3 sm:grid-cols-2">
        <UFormField :label="t('inboxBoard.team.hrHours.from')" required>
          <SharedDateField v-model="from" :disabled="off" data-testid="inbox-shift-request-from" />
        </UFormField>
        <UFormField :label="t('inboxBoard.team.hrHours.to')">
          <SharedDateField v-model="to" :min-value="from" :disabled="off" data-testid="inbox-shift-request-to" />
        </UFormField>
      </div>
      <UFormField :label="t('inboxBoard.team.hrHours.note')" required>
        <UTextarea v-model="note" class="w-full" maxlength="1000" :disabled="off" data-testid="inbox-shift-request-note" />
      </UFormField>
      <UButton type="button" class="self-start" color="neutral" variant="outline" size="sm" :disabled="off || !sendable" :loading="raise.isPending.value" :label="t('inboxBoard.team.hrHours.send')" data-testid="inbox-shift-request-send" @click="send" />
    </div>
  </div>
</template>
