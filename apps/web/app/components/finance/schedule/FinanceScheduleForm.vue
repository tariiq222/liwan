<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { FinanceSchedule } from '@liwan/contracts'
import { useSetFinanceSchedule, type FinanceScheduleFamily } from '@/composables/finance/useFinanceRecurring'
import { financeErrorMessage } from '../financeErrors'
import {
  buildScheduleInput,
  FINANCE_SCHEDULE_FREQUENCIES,
  hasScheduleDraftErrors,
  isPeriodicSchedule,
  scheduleDraftDirty,
  scheduleDraftFromRecord,
  scheduleErrorKey,
  validateScheduleDraft,
  type FinanceScheduleDraft,
  type FinanceScheduleFrequency,
} from './scheduleModel'

// The full-page schedule editor for a draft entry, customer invoice or vendor bill.
const props = defineProps<{
  family: FinanceScheduleFamily
  recordId: number
  recordDate: string | null
  schedule: FinanceSchedule
  backTo: RouteLocationRaw
}>()
const emit = defineEmits<{ saved: [] }>()

const { t } = useI18n()
const hydrated = useHydrated()
const saveSchedule = useSetFinanceSchedule(props.family)

const baseline = computed(() => scheduleDraftFromRecord(props.schedule))
const draft = reactive<FinanceScheduleDraft>({ ...baseline.value })
const attempted = ref(false)
const saved = ref(false)
const error = ref('')

const periodic = computed(() => isPeriodicSchedule(draft.autoPost))
const dirty = computed(() => !saved.value && (props.schedule.auto_post === 'no' || scheduleDraftDirty(draft, baseline.value)))
const errors = computed(() => validateScheduleDraft(draft, props.recordDate))
const shown = computed(() => attempted.value ? errors.value : null)
const pending = computed(() => saveSchedule.isPending.value)

const frequencyItems = computed(() => FINANCE_SCHEDULE_FREQUENCIES.map(value => ({
  value,
  label: t(`finance.recurring.frequency.${value}`),
})))

function setFrequency(value: unknown) {
  const next = value as FinanceScheduleFrequency
  draft.autoPost = next
  if (!isPeriodicSchedule(next)) draft.until = null
  error.value = ''
}

async function submit() {
  if (!hydrated.value || pending.value) return
  attempted.value = true
  error.value = ''
  if (hasScheduleDraftErrors(errors.value)) return
  try {
    await saveSchedule.mutateAsync({ id: props.recordId, body: buildScheduleInput(draft) })
    saved.value = true
    await nextTick()
    emit('saved')
  } catch (cause) {
    error.value = financeErrorMessage(cause, scheduleErrorKey, t)
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm novalidate :state="draft" class="liwan-form" method="post" data-testid="finance-schedule-form" @submit="submit">
    <UAlert v-if="error" role="alert" color="error" variant="subtle" :title="error" data-testid="finance-schedule-form-error" />
    <SharedFormSection panel :title="t('finance.recurring.schedule.formTitle')" :description="t('finance.recurring.schedule.formHint')">
      <div class="liwan-auto-grid liwan-field-grid">
        <UFormField :label="t('finance.recurring.schedule.frequency')" name="finance-schedule-frequency" required>
          <USelect
            id="finance-schedule-frequency"
            :model-value="draft.autoPost"
            :items="frequencyItems"
            class="w-full"
            :disabled="!hydrated || pending"
            data-testid="finance-schedule-frequency"
            @update:model-value="setFrequency"
          />
        </UFormField>
        <UFormField
          v-if="periodic"
          :label="t('finance.recurring.schedule.until')"
          name="finance-schedule-until"
          :help="t('finance.recurring.schedule.untilHint')"
          :error="shown?.untilBeforeDate ? t('finance.recurring.schedule.untilBeforeDate') : undefined"
        >
          <SharedDateField
            id="finance-schedule-until"
            v-model="draft.until"
            :min-value="recordDate"
            :disabled="!hydrated || pending"
            data-testid="finance-schedule-until"
          />
        </UFormField>
      </div>
      <p v-if="recordDate" class="text-sm text-muted" data-testid="finance-schedule-starts-on">
        {{ t('finance.recurring.schedule.startsOn', { date: recordDate }) }}
      </p>
    </SharedFormSection>

    <SharedFormActions>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="pending" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" icon="i-lucide-calendar-check" :disabled="!hydrated || pending" :loading="pending" :label="t('finance.recurring.schedule.save')" data-testid="finance-schedule-submit" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
