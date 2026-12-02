<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { useCreateJournalEntry, useFinanceGeneralJournals, usePatchJournalEntry } from '@/composables/finance/useFinanceEntries'
import Money from '../invoices/Money.vue'
import PartnerPicker from '../invoices/PartnerPicker.vue'
import AccountPicker from '../AccountPicker.vue'
import { financeErrorMessage } from '../financeErrors'
import { entryErrorKey } from './entryErrors'
import {
  buildEntryCreate,
  buildEntryPatch,
  emptyEntryDraft,
  entryBalanced,
  entryDraftDirty,
  entryTotals,
  hasEntryErrors,
  newEntryLine,
  validateEntryDraft,
  type EntryFormDraft,
} from './entryLines'

// The editor of a manual entry: the create panel (a new draft) and the record page's edit mode (a draft's header and
// lines; changed lines replace the draft's lines). Amounts stay as typed until validated; the server has the last word
// on the period lock and the balance.
const props = defineProps<{
  backTo: RouteLocationRaw
  /** The draft being edited; omitted when a new entry is created. */
  recordId?: number
  initial?: EntryFormDraft
}>()
const emit = defineEmits<{ saved: [id: number]; cancel: [] }>()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const create = useCreateJournalEntry()
const patch = usePatchJournalEntry()
const journals = useFinanceGeneralJournals()

const baseline = props.initial ?? emptyEntryDraft()
const draft = reactive<EntryFormDraft>(structuredClone(toRaw(baseline)))
const attempted = ref(false)
const saved = ref(false)
const error = ref('')
const formHost = ref<HTMLElement | null>(null)
const summaryRef = ref<{ focus: () => void } | null>(null)
const dirty = computed(() => !saved.value && entryDraftDirty(draft, baseline))
const errors = computed(() => validateEntryDraft(draft))
const shown = computed(() => attempted.value ? errors.value : null)
const totals = computed(() => entryTotals(draft.lines))
const balanced = computed(() => entryBalanced(totals.value))
const journalItems = computed(() => (journals.data.value?.items ?? []).map(journal => ({ value: journal.id, label: journal.name })))
const noJournals = computed(() => !journals.isPending.value && !journals.error.value && Boolean(journals.data.value) && journalItems.value.length === 0)
const currency = computed(() => journals.data.value?.items.find(journal => journal.id === draft.journalId)?.currency)
const pending = computed(() => create.isPending.value || patch.isPending.value)

const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!shown.value) return []
  const list: ErrorSummaryItem[] = []
  if (shown.value.journal) list.push({ field: 'finance-entry-journal', message: t('financeAccounting.form.journalRequired') })
  if (shown.value.date) list.push({ field: 'finance-entry-date', message: t('financeAccounting.form.dateRequired') })
  shown.value.lines.forEach((lineErr, index) => {
    if (lineErr.account) list.push({ field: `finance-line-account-${index}`, message: t('financeAccounting.form.accountRequired') })
    if (lineErr.name) list.push({ field: `finance-line-name-${index}`, message: t('financeAccounting.form.lineNameRequired') })
    if (lineErr.amount) list.push({ field: `finance-line-debit-${index}`, message: t('financeAccounting.form.amountInvalid') })
  })
  if (shown.value.tooFewLines) list.push({ field: 'finance-entry-balance', message: t('financeAccounting.form.tooFewLines') })
  else if (shown.value.unbalanced) list.push({ field: 'finance-entry-balance', message: t('financeAccounting.form.unbalanced') })
  return list
})

function addLine() { draft.lines.push(newEntryLine()) }
function removeLine(index: number) { if (draft.lines.length > 2) draft.lines.splice(index, 1) }

async function submit() {
  if (!hydrated.value || pending.value) return
  attempted.value = true
  error.value = ''
  if (hasEntryErrors(errors.value)) {
    await nextTick()
    const first = summaryErrors.value[0]
    if (formHost.value && first && focusFormField(formHost.value, first.field)) return
    summaryRef.value?.focus()
    return
  }
  if (props.recordId && !dirty.value) {
    emit('saved', props.recordId)
    return
  }
  try {
    const record = props.recordId
      ? await patch.mutateAsync({ id: props.recordId, body: buildEntryPatch(draft, baseline) })
      : await create.mutateAsync(buildEntryCreate(draft))
    saved.value = true
    await nextTick()
    emit('saved', record.id)
  } catch (cause) {
    error.value = financeErrorMessage(cause, entryErrorKey, t)
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <div ref="formHost">
    <UForm novalidate :state="draft" class="liwan-form" method="post" data-testid="finance-entry-form" @submit="submit">
      <SharedErrorSummary ref="summaryRef" :title="t('financeAccounting.form.errorSummary')" :errors="summaryErrors" />
      <UAlert
        v-if="noJournals"
        color="warning"
        variant="subtle"
        icon="i-lucide-book-open"
        :title="t('financeAccounting.form.noJournalsTitle')"
        :description="t('financeAccounting.form.noJournalsBody')"
        data-testid="finance-entry-no-journals"
      >
        <template v-if="can('finance.journals.read')" #actions>
          <UButton color="neutral" variant="outline" to="/settings/apps/finance/journals" :label="t('financeAccounting.form.manageJournals')" />
        </template>
      </UAlert>
      <UAlert v-if="error" role="alert" color="error" variant="subtle" :title="error" data-testid="finance-entry-form-error" />
      <SharedFormSection panel :title="t('financeAccounting.form.details')">
        <div class="grid gap-4">
          <div class="liwan-auto-grid gap-4">
            <UFormField data-field="finance-entry-journal" :label="t('financeAccounting.form.journal')" name="finance-entry-journal" required :error="shown?.journal ? t('financeAccounting.form.journalRequired') : undefined">
              <USelect id="finance-entry-journal" :model-value="draft.journalId ?? undefined" class="w-full" :items="journalItems" :loading="journals.isPending.value" :placeholder="t('financeAccounting.form.journalPlaceholder')" :color="shown?.journal ? 'error' : undefined" :disabled="!hydrated || pending" @update:model-value="draft.journalId = $event" />
            </UFormField>
            <UFormField data-field="finance-entry-date" :label="t('financeAccounting.form.date')" name="finance-entry-date" required :error="shown?.date ? t('financeAccounting.form.dateRequired') : undefined">
              <SharedDateField id="finance-entry-date" v-model="draft.date" :disabled="!hydrated || pending" />
            </UFormField>
          </div>
          <UFormField :label="t('financeAccounting.form.ref')" name="finance-entry-ref">
            <UInput id="finance-entry-ref" v-model="draft.ref" class="w-full" maxlength="255" :disabled="!hydrated || pending" />
          </UFormField>
        </div>
      </SharedFormSection>

      <SharedFormSection panel :title="t('financeAccounting.form.lines')" :description="t('financeAccounting.form.linesHint')">
        <ol class="grid gap-4" data-testid="finance-entry-lines">
          <li v-for="(line, index) in draft.lines" :key="line.key" :data-testid="`finance-entry-line-${index}`">
            <SharedSubCard>
              <div class="liwan-auto-grid gap-3">
                <UFormField :data-field="`finance-line-account-${index}`" :label="t('financeAccounting.form.account')" :name="`finance-line-account-${index}`" required :error="shown?.lines[index]?.account ? t('financeAccounting.form.accountRequired') : undefined">
                  <AccountPicker v-model="line.accountId" :disabled="!hydrated || pending" :invalid="!!shown?.lines[index]?.account" :aria-label="t('financeAccounting.form.lineAria', { number: index + 1, field: t('financeAccounting.form.account') })" />
                </UFormField>
                <UFormField :label="t('financeAccounting.form.partner')" :name="`finance-line-partner-${index}`">
                  <PartnerPicker v-model="line.partnerId" kind="any" :disabled="!hydrated || pending" :placeholder="t('financeAccounting.form.partnerPlaceholder')" :aria-label="t('financeAccounting.form.lineAria', { number: index + 1, field: t('financeAccounting.form.partner') })" />
                </UFormField>
                <UFormField :data-field="`finance-line-name-${index}`" :label="t('financeAccounting.form.lineName')" :name="`finance-line-name-${index}`" required :error="shown?.lines[index]?.name ? t('financeAccounting.form.lineNameRequired') : undefined" class="liwan-span-full">
                  <UInput v-model="line.name" class="w-full" maxlength="255" :disabled="!hydrated || pending" :aria-label="t('financeAccounting.form.lineAria', { number: index + 1, field: t('financeAccounting.form.lineName') })" />
                </UFormField>
                <div class="liwan-span-full grid gap-3 md:grid-cols-[1fr_1fr_auto] md:items-start">
                  <UFormField :data-field="`finance-line-debit-${index}`" :label="t('financeAccounting.form.debit')" :name="`finance-line-debit-${index}`" :error="shown?.lines[index]?.amount ? t('financeAccounting.form.amountInvalid') : undefined">
                    <UInput v-model="line.debit" dir="ltr" inputmode="decimal" class="w-full tabular-nums" :disabled="!hydrated || pending" :aria-label="t('financeAccounting.form.lineAria', { number: index + 1, field: t('financeAccounting.form.debit') })" />
                  </UFormField>
                  <UFormField :label="t('financeAccounting.form.credit')" :name="`finance-line-credit-${index}`">
                    <UInput v-model="line.credit" dir="ltr" inputmode="decimal" class="w-full tabular-nums" :disabled="!hydrated || pending" :aria-label="t('financeAccounting.form.lineAria', { number: index + 1, field: t('financeAccounting.form.credit') })" />
                  </UFormField>
                  <UButton type="button" color="error" variant="ghost" icon="i-lucide-trash-2" class="md:mt-6" :disabled="!hydrated || pending || draft.lines.length <= 2" :aria-label="t('financeAccounting.form.removeLine', { number: index + 1 })" @click="removeLine(index)" />
                </div>
              </div>
            </SharedSubCard>
          </li>
        </ol>
        <div class="mt-4 grid gap-4">
          <div>
            <UButton type="button" color="neutral" variant="outline" icon="i-lucide-plus" :disabled="!hydrated || pending" :label="t('financeAccounting.form.addLine')" data-testid="finance-entry-add-line" @click="addLine" />
          </div>
          <UFormField data-field="finance-entry-balance" name="finance-entry-balance" :error="shown && (shown.unbalanced || shown.tooFewLines) ? t(shown.tooFewLines ? 'financeAccounting.form.tooFewLines' : 'financeAccounting.form.unbalanced') : undefined">
            <dl class="liwan-auto-grid gap-2 text-sm" data-testid="finance-entry-totals">
              <div class="flex items-center justify-between gap-3 sm:block">
                <dt class="text-muted">{{ t('financeAccounting.form.totalDebit') }}</dt>
                <dd class="font-semibold text-highlighted"><Money :amount="totals.debit" :currency="currency" /></dd>
              </div>
              <div class="flex items-center justify-between gap-3 sm:block">
                <dt class="text-muted">{{ t('financeAccounting.form.totalCredit') }}</dt>
                <dd class="font-semibold text-highlighted"><Money :amount="totals.credit" :currency="currency" /></dd>
              </div>
              <div class="flex items-center justify-between gap-3 sm:block">
                <dt class="text-muted">{{ t('financeAccounting.form.difference') }}</dt>
                <dd class="font-semibold" :class="balanced ? 'text-success' : 'text-warning'"><Money :amount="totals.difference" :currency="currency" /></dd>
              </div>
            </dl>
          </UFormField>
        </div>
      </SharedFormSection>

      <SharedFormActions>
        <span class="text-xs text-muted">{{ t('financeAccounting.form.requiredHint') }}</span>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <UButton v-if="recordId" type="button" color="neutral" variant="outline" :disabled="pending" :label="t('app.cancel')" @click="emit('cancel')" />
          <UButton v-else type="button" color="neutral" variant="outline" :to="backTo" :label="t('app.cancel')" />
          <UButton type="submit" color="primary" :icon="recordId ? undefined : 'i-lucide-plus'" :disabled="!hydrated || pending" :loading="pending" :label="recordId ? t('app.save') : t('financeAccounting.form.createDraft')" data-testid="finance-entry-submit" />
        </div>
      </SharedFormActions>
    </UForm>
  </div>
</template>
