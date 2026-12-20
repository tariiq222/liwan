<script setup lang="ts">
import type { HrRef } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { hrExpenseErrorMessage } from '@/utils/hrExpenses'
import { parseMoneyInput } from '@/utils/moneyInput'

// The inline confirmation of a step that moves money: the bank or cash journal and the day, and for a custody return
// also the amount handed back and a note. It is its own confirmation, so nothing is sent before the user confirms.
// The server's refusal (a locked period on the day, a journal it rejects, an amount above the balance) is shown under
// the field it names, or above the form.
export interface ExpenseJournalAnswer { journal_id: number; date: string; amount?: number; note?: string }
const props = defineProps<{
  title: string
  description: string
  confirmLabel: string
  /** The bank and cash journals; empty when the user cannot read journals. */
  journals: HrRef[]
  pending: boolean
  /** The refusal of the last attempt, or null. */
  error: unknown
  /** The day the field starts with (`YYYY-MM-DD`). */
  defaultDate: string
  currency: string
  /** A custody return: asks for the amount and a note as well. */
  returning?: boolean
}>()
const emit = defineEmits<{ submit: [answer: ExpenseJournalAnswer]; cancel: [] }>()

const { t, te } = useI18n()

const journal = ref<string | undefined>(undefined)
const date = ref<string | null>(props.defaultDate)
const amount = ref('')
const note = ref('')
const parsedAmount = computed(() => parseMoneyInput(amount.value, 2))
const amountValid = computed(() => !props.returning || (parsedAmount.value.ok && parsedAmount.value.value > 0))
const valid = computed(() => Boolean(journal.value) && Boolean(date.value) && amountValid.value)
const items = computed(() => props.journals.map(item => ({ value: String(item.id), label: item.name })))
const dirty = computed(() => Boolean(journal.value) || date.value !== props.defaultDate || Boolean(amount.value) || Boolean(note.value))

const serverField = computed(() => props.error instanceof ApiError ? props.error.field : undefined)
const refusal = computed(() => props.error ? hrExpenseErrorMessage(props.error, t, te) : undefined)
const fieldError = (field: string) => serverField.value === field ? refusal.value : undefined

function submit() {
  if (props.pending || !valid.value || !journal.value || !date.value) return
  emit('submit', {
    journal_id: Number(journal.value),
    date: date.value,
    ...(props.returning && parsedAmount.value.ok ? { amount: parsedAmount.value.value } : {}),
    ...(props.returning && note.value.trim() ? { note: note.value.trim() } : {}),
  })
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <SharedInlineConfirm
    color="primary"
    :title="props.title"
    :description="props.description"
    :confirm-label="props.confirmLabel"
    :pending="props.pending"
    :disabled="!valid"
    data-testid="hr-expense-journal-confirm"
    @confirm="submit"
    @cancel="emit('cancel')"
  >
    <p v-if="props.journals.length === 0" class="mt-2 text-sm" data-testid="hr-expense-no-journals">{{ t('hrExpenses.journal.noJournals') }}</p>
    <div v-else class="liwan-auto-grid mt-3">
      <UFormField :label="t('hrExpenses.journal.journal')" name="hr-expense-journal" required :error="fieldError('journal_id')">
        <USelect id="hr-expense-journal" v-model="journal" class="w-full" :items="items" :placeholder="t('hrExpenses.journal.journalPlaceholder')" :disabled="props.pending" data-testid="hr-expense-journal" />
      </UFormField>
      <UFormField :label="t('hrExpenses.journal.date')" name="hr-expense-journal-date" required :error="fieldError('date')">
        <SharedDateField id="hr-expense-journal-date" v-model="date" :disabled="props.pending" :aria-label="t('hrExpenses.journal.date')" data-testid="hr-expense-journal-date" />
      </UFormField>
      <SharedMoneyField
        v-if="props.returning"
        v-model="amount"
        name="hr-expense-return-amount"
        :label="t('hrExpenses.journal.amount')"
        :unit="props.currency"
        required
        :error="fieldError('amount') ?? false"
        :disabled="props.pending"
      />
      <UFormField v-if="props.returning" :label="t('hrExpenses.journal.note')" name="hr-expense-return-note">
        <UInput id="hr-expense-return-note" v-model="note" class="w-full" :disabled="props.pending" />
      </UFormField>
    </div>
    <p v-if="refusal && !serverField" class="mt-2 text-sm text-error" role="alert" data-testid="hr-expense-journal-error">{{ refusal }}</p>
  </SharedInlineConfirm>
</template>
