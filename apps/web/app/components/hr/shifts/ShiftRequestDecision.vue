<script setup lang="ts">
import { ApiError } from '@/composables/useApi'
import { useApplyHrShiftRequest, useRejectHrShiftRequest, type HrShiftRequest } from '@/composables/useHrShiftRequests'
import { useAllHrShiftSchedules } from '@/composables/useHrShifts'

// The shift manager's decision on a waiting request: apply it with a schedule, or reject it with a reason. The refusal
// stays on screen after the form is gone, so a request someone else decided says why.
const props = defineProps<{ request: HrShiftRequest }>()
const emit = defineEmits<{ stale: [] }>()
const { t } = useI18n()
const { can, mayDecide } = useAccess()
const hydrated = useHydrated()
const { mutateAsync: apply, isPending: applying } = useApplyHrShiftRequest()
const { mutateAsync: reject, isPending: rejecting } = useRejectHrShiftRequest()
const schedules = useAllHrShiftSchedules()
const scheduleOptions = computed(() => (schedules.data.value?.items ?? []).map(schedule => ({ value: String(schedule.id), label: schedule.name })))

const scheduleId = ref<string>()
const reason = ref('')
const error = ref('')
const open = computed(() => can('hr.shifts.manage') && mayDecide.value && props.request.state === 'pending')
const locked = computed(() => !hydrated.value || applying.value || rejecting.value)
const dirty = computed(() => open.value && Boolean(scheduleId.value || reason.value.trim()))

const REFUSALS: Record<string, string> = {
  shift_request_decided: 'hrShifts.requests.decided',
  shift_request_own_decision: 'hrShifts.requests.ownRequest',
  shift_request_employee_unavailable: 'hrShifts.requests.employeeUnavailable',
  shift_request_schedule_unavailable: 'hrShifts.requests.scheduleUnavailable',
  assignment_overlap: 'hrShifts.requests.overlap',
}

function refusal(cause: unknown) {
  if (!(cause instanceof ApiError)) return t('errors.generic')
  const key = REFUSALS[cause.code]
  return key ? t(key) : cause.message
}

async function decide(send: () => Promise<unknown>) {
  if (locked.value) return
  error.value = ''
  try {
    await send()
  } catch (cause) {
    error.value = refusal(cause)
    if (!(cause instanceof ApiError)) return
    if (cause.code === 'shift_request_decided') emit('stale')
    if (cause.code === 'shift_request_schedule_unavailable') {
      scheduleId.value = undefined
      void schedules.refetch()
    }
  }
}

function applyRequest() {
  if (!scheduleId.value) return
  void decide(() => apply({ id: props.request.id, schedule_id: Number(scheduleId.value) }))
}

function rejectRequest() {
  const text = reason.value.trim()
  if (!text) return
  void decide(() => reject({ id: props.request.id, reason: text }))
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" guard-route-updates />
  <UAlert v-if="error" role="alert" color="error" variant="subtle" :title="error" data-testid="hr-shift-request-error" />
  <template v-if="open">
    <SharedPageState :loading="schedules.isLoading.value" :error="schedules.error.value" @retry="schedules.refetch()">
      <SharedFormSection panel :title="t('hrShifts.requests.apply')">
        <div class="grid justify-items-start gap-4">
          <UFormField class="w-full" :label="t('hrShifts.requests.schedule')" name="hr-shift-request-schedule">
            <USelectMenu
              id="hr-shift-request-schedule"
              v-model="scheduleId"
              class="w-full"
              value-key="value"
              :search-input="{ icon: 'i-lucide-search' }"
              :items="scheduleOptions"
              :disabled="locked"
              data-testid="hr-shift-request-schedule"
            />
          </UFormField>
          <UButton
            color="primary"
            :disabled="locked || !scheduleId"
            :loading="applying"
            :label="t('hrShifts.requests.apply')"
            data-testid="hr-shift-request-apply"
            @click="applyRequest"
          />
        </div>
      </SharedFormSection>
    </SharedPageState>
    <SharedFormSection panel :title="t('hrShifts.requests.reject')">
      <div class="grid justify-items-start gap-4">
        <UFormField class="w-full" :label="t('hrShifts.requests.reason')" name="hr-shift-request-reason">
          <UTextarea
            id="hr-shift-request-reason"
            v-model="reason"
            class="w-full"
            :rows="3"
            :maxlength="1000"
            :disabled="locked"
            data-testid="hr-shift-request-reason"
          />
        </UFormField>
        <UButton
          color="error"
          variant="outline"
          :disabled="locked || !reason.trim()"
          :loading="rejecting"
          :label="t('hrShifts.requests.reject')"
          data-testid="hr-shift-request-reject"
          @click="rejectRequest"
        />
      </div>
    </SharedFormSection>
  </template>
</template>
