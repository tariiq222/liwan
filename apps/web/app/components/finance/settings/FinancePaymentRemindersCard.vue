<script setup lang="ts">
import type { FinanceSettings } from '@liwan/contracts'
import { FINANCE_PAYMENT_REMINDER_MAX_COUNT, FINANCE_PAYMENT_REMINDER_OFFSET_MAX, FINANCE_PAYMENT_REMINDER_OFFSET_MIN } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useSaveFinanceSettings } from '@/composables/finance/useFinanceSettings'
import { paymentRemindersPatch, readReminderOffsets, reminderOffsetKind, sameOffsets, type ReminderOffsetIssue } from '../paymentReminderOffsets'

// Payment reminders for posted, unpaid customer invoices: on or off, and the schedule as day offsets from the due date
// (negative before, zero on the due date, positive after). `can_manage` alone governs editing. One save sends both keys.
const props = defineProps<{ settings: FinanceSettings; canEdit: boolean; reloadSettings: () => Promise<FinanceSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: save, isPending: saving } = useSaveFinanceSettings()

const ISSUE_KEYS: Record<ReminderOffsetIssue, string> = {
  required: 'finance.settings.paymentReminders.errors.required',
  invalid: 'finance.settings.paymentReminders.errors.invalid',
  range: 'finance.settings.paymentReminders.errors.range',
  count: 'finance.settings.paymentReminders.errors.count',
}

const enabled = ref(props.settings.payment_reminders_enabled)
const rows = ref<(number | null)[]>([...props.settings.payment_reminder_offsets])
// The values the draft was read from; a settings refresh that changed them locks the draft like a 409.
const baseline = ref({ enabled: props.settings.payment_reminders_enabled, offsets: [...props.settings.payment_reminder_offsets] })

const error = ref<unknown>(null)
const conflict = ref(false)
const reloading = ref(false)
const reloadFailed = ref(false)
const fieldError = ref('')

const locked = computed(() => !hydrated.value || !props.canEdit || saving.value || reloading.value)
const parsed = computed(() => readReminderOffsets(rows.value))
const dirty = computed(() => {
  if (!props.canEdit) return false
  if (typeof parsed.value === 'string') return true
  return enabled.value !== props.settings.payment_reminders_enabled || !sameOffsets(parsed.value, props.settings.payment_reminder_offsets) || rows.value.length !== props.settings.payment_reminder_offsets.length
})

function offsetLabel(value: number | null) {
  if (value === null || !Number.isInteger(value)) return ''
  return t(`finance.settings.paymentReminders.offset.${reminderOffsetKind(value)}`, { days: Math.abs(value) })
}

function syncFromSettings(next: FinanceSettings) {
  baseline.value = { enabled: next.payment_reminders_enabled, offsets: [...next.payment_reminder_offsets] }
  enabled.value = next.payment_reminders_enabled
  rows.value = [...next.payment_reminder_offsets]
  fieldError.value = ''
}

// A refetch (or another card's save) may bring newer settings: an untouched draft follows them, while a draft whose
// own fields changed elsewhere locks and asks to reload first so a stale value never overwrites the newer one.
watch(() => props.settings, (next) => {
  if (!next || saving.value || reloading.value) return
  if (!dirty.value) {
    syncFromSettings(next)
    conflict.value = false
    error.value = null
    return
  }
  if (next.payment_reminders_enabled !== baseline.value.enabled || !sameOffsets(next.payment_reminder_offsets, baseline.value.offsets)) {
    conflict.value = true
    error.value = new ApiError(409, 'conflict', t('app.settingsConflict'))
  }
})

const message = computed(() => {
  if (!error.value) return ''
  return conflict.value ? t('app.settingsConflict') : saveErrorMessage(error.value, t('errors.generic'), t('errors.saveUncertain'))
})

function setEnabled(value: boolean) {
  if (locked.value) return
  enabled.value = value
}

function setRow(index: number, value: number | null | undefined) {
  if (locked.value) return
  rows.value = rows.value.map((row, at) => (at === index ? (value ?? null) : row))
  fieldError.value = ''
}

function addRow() {
  if (locked.value || rows.value.length >= FINANCE_PAYMENT_REMINDER_MAX_COUNT) return
  rows.value = [...rows.value, 0]
  fieldError.value = ''
}

function removeRow(index: number) {
  if (locked.value || rows.value.length <= 1) return
  rows.value = rows.value.filter((_, at) => at !== index)
  fieldError.value = ''
}

function revert() {
  syncFromSettings(props.settings)
  error.value = null
  conflict.value = false
}

async function reload() {
  reloading.value = true
  reloadFailed.value = false
  try {
    syncFromSettings(await props.reloadSettings())
    error.value = null
    conflict.value = false
  } catch {
    reloadFailed.value = true
  } finally {
    reloading.value = false
  }
}

async function saveChanges() {
  if (locked.value) return
  fieldError.value = ''
  error.value = null
  conflict.value = false
  if (typeof parsed.value === 'string') {
    fieldError.value = t(ISSUE_KEYS[parsed.value])
    return
  }
  const patch = paymentRemindersPatch(props.settings, enabled.value, parsed.value)
  if (!patch) {
    syncFromSettings(props.settings)
    return
  }
  try {
    syncFromSettings(await save(patch))
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 409 && cause.code === 'conflict') {
      conflict.value = true
      error.value = cause
      return
    }
    error.value = cause
    if (cause instanceof ApiError && cause.status === 422 && cause.field === 'payment_reminder_offsets') fieldError.value = t(ISSUE_KEYS.invalid)
  }
}
</script>

<template>
  <SharedSettingsCard
    id="payment-reminders"
    :title="t('finance.settings.paymentReminders.title')"
    :description="t('finance.settings.paymentReminders.hint')"
    :can-edit="canEdit"
    :dirty="dirty"
    :saving="saving"
    :reloading="reloading"
    :conflict="conflict"
    :reload-failed="reloadFailed"
    :message="message"
    data-testid="finance-payment-reminders-card"
    @save="saveChanges"
    @revert="revert"
    @reload="reload"
  >
    <UAlert
      v-if="!canEdit"
      color="info"
      variant="subtle"
      icon="i-lucide-lock"
      :title="t('finance.settings.paymentReminders.readOnly')"
      data-testid="finance-payment-reminders-readonly"
    />

    <UFormField name="payment_reminders_enabled" :label="t('finance.settings.paymentReminders.enabled.label')" :description="t('finance.settings.paymentReminders.enabled.hint')">
      <USwitch
        :model-value="enabled"
        :disabled="locked"
        :aria-label="t('finance.settings.paymentReminders.enabled.label')"
        data-testid="finance-payment-reminders-enabled"
        @update:model-value="setEnabled"
      />
    </UFormField>

    <UFormField name="payment_reminder_offsets" :label="t('finance.settings.paymentReminders.schedule.label')" :description="t('finance.settings.paymentReminders.schedule.hint')" :error="fieldError">
      <ul class="grid gap-2" data-testid="finance-payment-reminders-offsets">
        <li v-for="(row, index) in rows" :key="index" class="flex flex-wrap items-center gap-2" data-testid="finance-payment-reminder-row">
          <UInputNumber
            :model-value="row ?? undefined"
            :min="FINANCE_PAYMENT_REMINDER_OFFSET_MIN"
            :max="FINANCE_PAYMENT_REMINDER_OFFSET_MAX"
            :step="1"
            :disabled="locked"
            :aria-label="t('finance.settings.paymentReminders.schedule.rowAria', { n: index + 1 })"
            @update:model-value="setRow(index, $event)"
          />
          <span class="text-sm text-muted" data-testid="finance-payment-reminder-label">{{ offsetLabel(row) }}</span>
          <UButton
            color="neutral"
            variant="ghost"
            icon="i-lucide-trash-2"
            :disabled="locked || rows.length <= 1"
            :aria-label="t('finance.settings.paymentReminders.schedule.remove', { n: index + 1 })"
            data-testid="finance-payment-reminder-remove"
            @click="removeRow(index)"
          />
        </li>
      </ul>
      <UButton
        class="mt-2"
        color="neutral"
        variant="soft"
        icon="i-lucide-plus"
        :disabled="locked || rows.length >= FINANCE_PAYMENT_REMINDER_MAX_COUNT"
        data-testid="finance-payment-reminder-add"
        @click="addRow"
      >
        {{ t('finance.settings.paymentReminders.schedule.add') }}
      </UButton>
    </UFormField>
  </SharedSettingsCard>
</template>
