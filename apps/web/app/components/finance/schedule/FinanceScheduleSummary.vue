<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { FinanceActionBlockReason, FinanceSchedule } from '@liwan/contracts'
import { useClearFinanceSchedule, type FinanceScheduleFamily } from '@/composables/finance/useFinanceRecurring'
import { financeErrorMessage } from '../financeErrors'
import { holdNextStepKey, holdReasonKey, isPeriodicSchedule, isScheduled, scheduleErrorKey } from './scheduleModel'

// The schedule summary card inside a journal entry, customer invoice or vendor bill record aside.
// Shows the active recurrence state, scheduled date, end date, accountable author, series origin,
// held warning with its next step, link to the schedule page, and inline-confirmed stop action.
const props = defineProps<{
  family: FinanceScheduleFamily
  recordId: number
  recordDate: string | null
  schedule: FinanceSchedule
  scheduleTo?: RouteLocationRaw | null
  originTo?: RouteLocationRaw | null
  canSchedule?: boolean
  offersSchedule?: boolean
  scheduleBlockedReason?: FinanceActionBlockReason | null
  canUnschedule?: boolean
  offersUnschedule?: boolean
  disabled?: boolean
}>()

const { t } = useI18n()
const hydrated = useHydrated()
const clearSchedule = useClearFinanceSchedule(props.family)
const confirmingStop = ref(false)
const stopError = ref('')

const active = computed(() => isScheduled(props.schedule))
const periodic = computed(() => isPeriodicSchedule(props.schedule.auto_post))
const held = computed(() => props.schedule.held)
const hasOrigin = computed(() => Boolean(props.schedule.origin_id && props.schedule.origin_id !== props.recordId))
const visible = computed(() => Boolean(
  active.value || held.value || hasOrigin.value || props.offersSchedule || props.offersUnschedule,
))
const stateTone = computed<'warning' | 'info' | 'neutral'>(() => held.value ? 'warning' : active.value ? 'info' : 'neutral')
const stateLabel = computed(() => held.value
  ? t('finance.recurring.status.held')
  : active.value
    ? t('finance.recurring.status.scheduled')
    : t('finance.recurring.status.notScheduled'))
const busy = computed(() => Boolean(props.disabled) || clearSchedule.isPending.value)

async function stopSchedule() {
  if (!hydrated.value || busy.value || !props.canUnschedule) return
  stopError.value = ''
  try {
    await clearSchedule.mutateAsync(props.recordId)
    confirmingStop.value = false
  } catch (cause) {
    stopError.value = financeErrorMessage(cause, scheduleErrorKey, t)
  }
}
</script>

<template>
  <SharedRecordSection
    v-if="visible"
    variant="panel"
    :title="t('finance.recurring.schedule.title')"
    data-testid="finance-schedule-summary"
  >
    <div class="grid gap-3">
      <UAlert
        v-if="held"
        color="warning"
        variant="subtle"
        icon="i-lucide-triangle-alert"
        :title="t(holdReasonKey(held.reason))"
        :description="t(holdNextStepKey(held.reason))"
        data-testid="finance-schedule-held-banner"
      />
      <UAlert
        v-if="stopError"
        role="alert"
        color="error"
        variant="subtle"
        :title="stopError"
        data-testid="finance-schedule-stop-error"
      />
      <dl class="divide-y divide-default">
        <SharedPropertyRow :label="t('finance.recurring.schedule.state')">
          <SharedStatusBadge size="sm" :tone="stateTone" :label="stateLabel" data-testid="finance-schedule-state" />
        </SharedPropertyRow>
        <SharedPropertyRow v-if="active" :label="t('finance.recurring.schedule.frequency')" :value="t(`finance.recurring.frequency.${schedule.auto_post}`)" />
        <SharedPropertyRow v-if="active && recordDate" :label="t('finance.recurring.schedule.nextDate')">
          <bdi dir="ltr" class="tabular-nums">{{ recordDate }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow v-if="periodic" :label="t('finance.recurring.schedule.until')">
          <bdi v-if="schedule.until" dir="ltr" class="tabular-nums">{{ schedule.until }}</bdi>
          <span v-else class="text-muted">{{ t('finance.recurring.schedule.noEnd') }}</span>
        </SharedPropertyRow>
        <SharedPropertyRow v-if="schedule.author" :label="t('finance.recurring.schedule.author')" :value="schedule.author.name" />
        <SharedPropertyRow v-if="hasOrigin" :label="t('finance.recurring.schedule.origin')">
          <NuxtLink
            v-if="originTo"
            :to="originTo"
            class="font-semibold text-primary hover:underline"
            data-testid="finance-schedule-origin-link"
          >
            <bdi>#{{ schedule.origin_id }}</bdi>
          </NuxtLink>
          <bdi v-else>#{{ schedule.origin_id }}</bdi>
        </SharedPropertyRow>
      </dl>

      <div v-if="offersSchedule || offersUnschedule" class="flex flex-wrap items-center gap-2">
        <UButton
          v-if="offersSchedule && canSchedule && scheduleTo"
          color="neutral"
          variant="outline"
          size="sm"
          icon="i-lucide-calendar-clock"
          :to="scheduleTo"
          :disabled="!hydrated || busy"
          :label="t(active ? 'finance.recurring.schedule.edit' : 'finance.recurring.schedule.set')"
          data-testid="finance-schedule-edit-btn"
          @click="!hydrated && $event.preventDefault()"
        />
        <UButton
          v-else-if="offersSchedule"
          type="button"
          color="neutral"
          variant="outline"
          size="sm"
          icon="i-lucide-calendar-clock"
          disabled
          :label="t(active ? 'finance.recurring.schedule.edit' : 'finance.recurring.schedule.set')"
          data-testid="finance-schedule-edit-btn"
        />
        <UButton
          v-if="offersUnschedule"
          type="button"
          color="error"
          variant="ghost"
          size="sm"
          icon="i-lucide-calendar-x"
          :disabled="!hydrated || busy || !canUnschedule"
          :label="t('finance.recurring.schedule.stop')"
          data-testid="finance-schedule-stop-btn"
          @click="confirmingStop = true; stopError = ''"
        />
      </div>
      <p v-if="offersSchedule && !canSchedule && scheduleBlockedReason" class="text-xs text-muted" data-testid="finance-schedule-blocked-hint">
        {{ t(`finance.actionBlocked.${scheduleBlockedReason}`) }}
      </p>

      <SharedInlineConfirm
        v-if="confirmingStop"
        color="warning"
        :title="t('finance.recurring.schedule.stopConfirmTitle')"
        :description="t('finance.recurring.schedule.stopConfirmDescription')"
        :confirm-label="t('finance.recurring.schedule.stopConfirmAction')"
        :pending="clearSchedule.isPending.value"
        :disabled="!hydrated"
        data-testid="finance-schedule-stop-confirm"
        @confirm="stopSchedule"
        @cancel="confirmingStop = false; stopError = ''"
      />
    </div>
  </SharedRecordSection>
</template>
