<script setup lang="ts">
import type { InboxAgentShiftSource } from '@liwan/contracts'
import { formatLiwanDate } from '@liwan/ui/app/composables/calendarDate'
import { useHrAgentShiftsWritable, useRaiseInboxShiftRequest, useWithdrawInboxShiftRequest } from '@/composables/useInboxAgentHrShifts'
import { saveErrorMessage } from '@/utils/formFeedback'

// An agent whose working time HR owns: HR's week, read-only, and the change asked of HR. A request is sent on its own,
// outside the Save of the panel that shows it.
const props = defineProps<{ userId: number; source: InboxAgentShiftSource; disabled?: boolean }>()
const { t } = useI18n()
const hydrated = useHydrated()
const writable = useHrAgentShiftsWritable()
const raise = useRaiseInboxShiftRequest(() => props.userId)
const withdraw = useWithdrawInboxShiftRequest(() => props.userId)

/** The server numbers the weekdays from Monday. */
const weekdayOf = (date: string) => (new Date(`${date}T00:00:00Z`).getUTCDay() + 6) % 7
const request = computed(() => props.source.request)
const pending = computed(() => request.value?.state === 'pending')
const off = computed(() => !hydrated.value || props.disabled || raise.isPending.value || withdraw.isPending.value)

const from = ref<string | null>(null)
const to = ref<string | null>(null)
const note = ref('')
const sendable = computed(() => !!from.value && !!note.value.trim() && (!to.value || to.value >= from.value))

const failure = computed(() => {
  const error = raise.error.value ?? withdraw.error.value
  if (!error) return null
  if ((error as { code?: string }).code === 'shift_request_pending') return t('inboxBoard.team.hrHours.pendingElsewhere')
  return saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))
})

function send() {
  if (off.value || !sendable.value) return
  withdraw.reset()
  raise.mutate({ date_start: from.value!, ...(to.value ? { date_end: to.value } : {}), note: note.value.trim() }, {
    onSuccess: () => { from.value = null; to.value = null; note.value = '' },
  })
}
function takeBack() {
  if (off.value) return
  raise.reset()
  withdraw.mutate(request.value!.id)
}
</script>

<template>
  <div class="flex flex-col gap-3" data-testid="inbox-agent-hr-shifts">
    <p class="text-sm text-muted">{{ t('inboxBoard.team.hrHours.managed') }}</p>
    <ul class="flex flex-col divide-y divide-default">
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
    <div v-if="writable && !pending" class="flex flex-col gap-3">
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
