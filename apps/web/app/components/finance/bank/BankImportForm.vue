<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { FinanceBankImportColumns, FinanceBankImportPreview } from '@liwan/contracts'
import {
  useFinanceBankImportRead,
  useFinanceBankImportPreview,
  useFinanceBankJournals,
  useImportFinanceBankStatement,
} from '@/composables/finance/useFinanceBank'
import { ApiError } from '@/composables/useApi'
import { financeErrorMessage } from '../financeErrors'
import { formatAmount } from '../invoices/formatAmount'
import Money from '../invoices/Money.vue'
import { bankErrorKey } from './bankErrors'
import {
  IMPORT_DATE_FORMATS,
  IMPORT_DELIMITERS,
  IMPORT_MAPPING_FIELDS,
  IMPORT_MAX_BYTES,
  IMPORT_SELECT_NONE,
  applySuggestedMapping,
  closingMatches,
  csvOptionsChosen,
  detectionBody,
  decodeStatementFile,
  emptyImportDraft,
  expectedClosing,
  fromSelectValue,
  importBody,
  importColumnOptions,
  importFileBody,
  importMapping,
  isStatementFile,
  readFoundLines,
  suggestedBalances,
  toSelectValue,
  type BankImportDraft,
  type ImportSelectOption,
} from './bankImportModel'

// Imports a CSV, OFX or CAMT statement in steps that write nothing until the last. The server reads the file and says
// which format it is: a CSV file answers its columns, to map and preview; an OFX or CAMT file answers every line the
// import would create (duplicates and unreadable rows are shown) and the balances it suggests. Then give the balances
// the bank printed. The server refuses the import unless opening balance + lines = closing balance.
defineProps<{ backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [id: number] }>()
const { me } = useMe()
const demo = computed(() => me.value?.platform?.is_demo === true)
const { t } = useI18n()
const hydrated = useHydrated()
const journals = useFinanceBankJournals()
const readCall = useFinanceBankImportRead()
const previewCall = useFinanceBankImportPreview()
const importCall = useImportFinanceBankStatement()

const draft = reactive<BankImportDraft>(emptyImportDraft())
const columns = ref<FinanceBankImportColumns | null>(null)
const balancesFromFile = ref(false)
const preview = ref<FinanceBankImportPreview | null>(null)
const error = ref('')
const saved = ref(false)
// Set when the company imports the open lines of a file that held locked ones: the person reads what was left out first.
const skipped = ref<{ id: number; count: number; total: number } | null>(null)
const journalItems = computed(() => (journals.data.value?.items ?? []).map(journal => ({ value: journal.id, label: `${journal.name} (${journal.currency})` })))
watch(journalItems, rows => { if (draft.journalId === null && rows.length) draft.journalId = rows[0]!.value }, { immediate: true })
const currency = computed(() => journals.data.value?.items.find(journal => journal.id === draft.journalId)?.currency)
const columnItems = computed(() => importColumnOptions(columns.value?.columns ?? [], draft.hasHeader, t('financeBank.import.notMapped')))
const delimiterItems: ImportSelectOption[] = [{ value: IMPORT_SELECT_NONE, label: t('financeBank.import.autoDelimiter') }, ...IMPORT_DELIMITERS.map(value => ({ value, label: t(`financeBank.import.delimiters.${value === '\t' ? 'tab' : value}`) }))]
const dateItems = IMPORT_DATE_FORMATS.map(value => ({ value, label: value }))
const decimalItems = [{ value: '.', label: '1234.56' }, { value: ',', label: '1234,56' }]
const mappingReady = computed(() => !!importMapping(draft))
const body = computed(() => importBody(draft))
const matches = computed(() => !!preview.value && closingMatches(draft, preview.value))
const expected = computed(() => preview.value ? expectedClosing(draft.balanceStart, preview.value) : null)
const pending = computed(() => readCall.isPending.value || previewCall.isPending.value || importCall.isPending.value)
const dirty = computed(() => !saved.value && !!draft.content)

const statementFile = computed(() => isStatementFile(draft.format))

// Changing how the file is read invalidates what was previewed from it, and the balances the file suggested.
function reset() {
  columns.value = null
  preview.value = null
  draft.format = ''
  if (balancesFromFile.value) Object.assign(draft, { balanceStart: '', balanceEnd: '' })
  balancesFromFile.value = false
}
let filePick = 0
async function chooseFile(event: Event) {
  if (demo.value) return
  const pick = ++filePick
  const file = (event.target as HTMLInputElement).files?.[0]
  draft.fileName = ''
  draft.content = ''
  error.value = ''
  reset()
  if (!file) return
  if (file.size > IMPORT_MAX_BYTES) { error.value = t('financeBank.import.tooLarge'); return }
  let buffer: ArrayBuffer
  try {
    buffer = await file.arrayBuffer()
  } catch {
    if (pick === filePick) error.value = t('financeBank.import.unreadableText')
    return
  }
  if (pick !== filePick) return
  const decoded = decodeStatementFile(buffer)
  if (decoded.lossy) { error.value = t('financeBank.import.unreadableText'); return }
  draft.fileName = file.name
  draft.content = decoded.text
}
async function readFile() {
  if (demo.value) return
  if (!hydrated.value || pending.value || !draft.content || !draft.journalId) return
  error.value = ''
  reset()
  try {
    let read = await readCall.mutateAsync(detectionBody(draft))
    draft.format = read.format
    if (read.format === 'csv' && csvOptionsChosen(draft)) read = await readCall.mutateAsync(importFileBody(draft))
    if (readFoundLines(read)) {
      preview.value = read
      Object.assign(draft, suggestedBalances(read))
      balancesFromFile.value = true
    } else {
      columns.value = read
      applySuggestedMapping(draft, read.suggested_mapping)
    }
  } catch (cause) {
    error.value = financeErrorMessage(cause, bankErrorKey, t)
  }
}
async function runPreview() {
  const mapping = importMapping(draft)
  if (!hydrated.value || pending.value || !mapping) return
  error.value = ''
  try {
    preview.value = await previewCall.mutateAsync({ ...importFileBody(draft), mapping })
  } catch (cause) {
    error.value = financeErrorMessage(cause, bankErrorKey, t)
  }
}
// A refusal for a locked period names the rows of the file, so they can be corrected or the lock date lifted.
function importErrorMessage(cause: unknown): string {
  const rows = cause instanceof ApiError && cause.code === 'period_locked' ? cause.details?.rows : null
  return Array.isArray(rows) ? t('financeBank.import.lockedRows', { rows: rows.join(', ') }) : financeErrorMessage(cause, bankErrorKey, t)
}
async function submit() {
  if (demo.value) return
  if (!hydrated.value || pending.value || !body.value || !preview.value || !matches.value) return
  error.value = ''
  try {
    const record = await importCall.mutateAsync(body.value)
    saved.value = true
    if (record.skipped_locked.rows.length) {
      skipped.value = { id: record.id, count: record.skipped_locked.rows.length, total: record.skipped_locked.total }
      return
    }
    await nextTick()
    emit('saved', record.id)
  } catch (cause) {
    error.value = importErrorMessage(cause)
  }
}

defineExpose({ isPending: pending })
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UAlert v-if="demo" color="info" :title="t('errors.codes.demo_upload_disabled')" />
  <UForm v-else novalidate :state="draft" class="liwan-form" method="post" data-testid="finance-bank-import-form" @submit="submit">
    <UAlert v-if="error" role="alert" color="error" variant="subtle" :title="error" data-testid="finance-bank-import-error" />
    <UAlert v-if="skipped" role="status" color="warning" variant="subtle" :title="t('financeBank.import.skippedLocked', { count: skipped.count, total: formatAmount(skipped.total) }, skipped.count)" data-testid="finance-bank-import-skipped">
      <template #actions>
        <UButton color="neutral" variant="outline" :label="t('financeBank.import.openStatement')" data-testid="finance-bank-import-open" @click="emit('saved', skipped.id)" />
      </template>
    </UAlert>

    <SharedFormSection panel :title="t('financeBank.import.fileSection')">
      <div class="liwan-auto-grid gap-4">
        <UFormField :label="t('financeBank.form.journal')" name="finance-bank-import-journal" required class="liwan-span-full">
          <SharedPageState empty-icon="i-lucide-notebook" :loading="journals.isLoading.value" :error="journals.error.value" :empty="!journals.isLoading.value && !journalItems.length" :empty-text="t('financeBank.form.noJournals')" @retry="journals.refetch">
            <USelect id="finance-bank-import-journal" :model-value="draft.journalId ?? undefined" :items="journalItems" class="w-full" :disabled="!hydrated || pending" @update:model-value="value => { draft.journalId = Number(value); reset() }" />
          </SharedPageState>
        </UFormField>
        <UFormField :label="t('financeBank.import.file')" name="finance-bank-import-file" required :hint="t('financeBank.import.fileHint')" class="liwan-span-full">
          <input id="finance-bank-import-file" type="file" accept=".csv,.txt,.ofx,.qfx,.xml,.camt,text/csv" class="block w-full text-sm" :disabled="!hydrated || pending" data-testid="finance-bank-import-file" @change="chooseFile">
        </UFormField>
        <template v-if="!statementFile">
          <UFormField :label="t('financeBank.import.delimiter')" name="finance-bank-import-delimiter">
            <USelect id="finance-bank-import-delimiter" :model-value="toSelectValue(draft.delimiter)" :items="delimiterItems" class="w-full" :disabled="!hydrated || pending" @update:model-value="value => { draft.delimiter = fromSelectValue(value); reset() }" />
          </UFormField>
          <UFormField :label="t('financeBank.import.dateFormat')" name="finance-bank-import-date-format">
            <USelect id="finance-bank-import-date-format" v-model="draft.dateFormat" :items="dateItems" class="w-full" :disabled="!hydrated || pending" @update:model-value="preview = null" />
          </UFormField>
          <UFormField :label="t('financeBank.import.decimal')" name="finance-bank-import-decimal">
            <USelect id="finance-bank-import-decimal" v-model="draft.decimalSeparator" :items="decimalItems" class="w-full" :disabled="!hydrated || pending" @update:model-value="preview = null" />
          </UFormField>
          <UFormField name="finance-bank-import-header">
            <UCheckbox v-model="draft.hasHeader" :label="t('financeBank.import.hasHeader')" :disabled="!hydrated || pending" @update:model-value="reset" />
          </UFormField>
        </template>
        <div class="liwan-span-full">
          <UButton type="button" color="neutral" variant="outline" :disabled="!hydrated || !draft.content || !draft.journalId" :loading="readCall.isPending.value" :label="t('financeBank.import.readFile')" data-testid="finance-bank-import-read" @click="readFile" />
          <p v-if="draft.format" class="mt-2 text-sm text-muted" data-testid="finance-bank-import-format">{{ t('financeBank.import.detected', { format: t(`financeBank.import.formats.${draft.format}`) }) }}</p>
        </div>
      </div>
    </SharedFormSection>

    <SharedFormSection v-if="columns" panel :title="t('financeBank.import.mappingSection')">
      <div class="liwan-auto-grid gap-4">
        <p class="text-sm text-muted liwan-span-full">{{ t('financeBank.import.rowCount', { count: columns.row_count }, columns.row_count) }}</p>
        <UFormField v-for="field in IMPORT_MAPPING_FIELDS" :key="field" :label="t(`financeBank.import.fields.${field}`)" :name="`finance-bank-import-map-${field}`" :required="field === 'date' || field === 'payment_ref'">
          <USelect :id="`finance-bank-import-map-${field}`" :model-value="toSelectValue(draft.mapping[field])" :items="columnItems" class="w-full" :disabled="!hydrated || pending" @update:model-value="value => { draft.mapping[field] = fromSelectValue(value); preview = null }" />
        </UFormField>
        <p v-if="!mappingReady" class="text-sm text-muted liwan-span-full">{{ t('financeBank.import.mappingHint') }}</p>
        <div class="liwan-span-full">
          <UButton type="button" color="neutral" variant="outline" :disabled="!hydrated || !mappingReady" :loading="previewCall.isPending.value" :label="t('financeBank.import.previewAction')" data-testid="finance-bank-import-preview" @click="runPreview" />
        </div>
      </div>
    </SharedFormSection>

    <SharedFormSection v-if="preview" panel :title="t('financeBank.import.previewSection')">
      <div class="grid gap-4">
        <p class="text-sm" data-testid="finance-bank-import-summary">
          {{ t('financeBank.import.summary', { lines: preview.summary.lines, duplicates: preview.summary.duplicates, from: preview.summary.date_from ?? '—', to: preview.summary.date_to ?? '—' }) }}
          · <Money :amount="preview.summary.total" :currency="currency" />
        </p>
        <UAlert v-if="preview.errors.length" role="alert" color="warning" variant="subtle" :title="t('financeBank.import.rowErrors', { count: preview.errors.length }, preview.errors.length)">
          <template #description>
            <ul class="list-disc ps-5">
              <li v-for="problem in preview.errors.slice(0, 10)" :key="`${problem.row}-${problem.field}`">{{ t('financeBank.import.rowError', { row: problem.row, field: t(`financeBank.import.fields.${problem.field}`), message: problem.message }) }}</li>
            </ul>
          </template>
        </UAlert>
        <div class="max-h-80 overflow-auto">
          <table class="w-full text-sm">
            <caption class="sr-only">{{ t('financeBank.import.previewSection') }}</caption>
            <thead><tr class="text-start text-muted"><th scope="col" class="p-1 text-start">#</th><th scope="col" class="p-1 text-start">{{ t('financeBank.columns.date') }}</th><th scope="col" class="p-1 text-start">{{ t('financeBank.columns.label') }}</th><th scope="col" class="p-1 text-end">{{ t('financeBank.columns.amount') }}</th><th scope="col" class="p-1" /></tr></thead>
            <tbody>
              <tr v-for="line in preview.lines.slice(0, 200)" :key="line.row" :class="line.duplicate ? 'text-muted' : ''">
                <td class="p-1 tabular-nums">{{ line.row }}</td>
                <td class="p-1"><bdi class="tabular-nums">{{ line.date }}</bdi></td>
                <td class="p-1">{{ line.payment_ref }}</td>
                <td class="p-1 text-end"><Money :amount="line.amount" :currency="currency" /></td>
                <td class="p-1"><SharedStatusBadge v-if="line.duplicate" size="sm" tone="warning" :label="t('financeBank.import.duplicate')" /></td>
              </tr>
            </tbody>
          </table>
        </div>
        <UCheckbox v-if="preview.summary.duplicates" v-model="draft.skipDuplicates" :label="t('financeBank.import.skipDuplicates')" :disabled="!hydrated || pending" />
      </div>
    </SharedFormSection>

    <SharedFormSection v-if="preview" panel :title="t('financeBank.form.balances')">
      <div class="liwan-auto-grid gap-4">
        <UFormField :label="t('financeBank.form.name')" name="finance-bank-import-name" class="liwan-span-full"><UInput id="finance-bank-import-name" v-model="draft.name" class="w-full" maxlength="120" :disabled="!hydrated || pending" /></UFormField>
        <UFormField :label="t('financeBank.form.balanceStart')" name="finance-bank-import-start" required><UInput id="finance-bank-import-start" v-model="draft.balanceStart" inputmode="decimal" class="w-full tabular-nums" :disabled="!hydrated || pending" /></UFormField>
        <UFormField :label="t('financeBank.form.balanceEndReal')" name="finance-bank-import-end" required><UInput id="finance-bank-import-end" v-model="draft.balanceEnd" inputmode="decimal" class="w-full tabular-nums" :disabled="!hydrated || pending" /></UFormField>
        <p v-if="expected !== null && draft.balanceEnd.trim() !== '' && !matches" class="text-sm text-warning liwan-span-full" role="alert" data-testid="finance-bank-import-mismatch">
          {{ t('financeBank.import.mismatch', { expected: formatAmount(expected) }) }}
        </p>
      </div>
    </SharedFormSection>

    <SharedFormActions>
      <span class="text-xs text-muted">{{ t('financeDocuments.form.requiredHint') }}</span>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :to="backTo" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :disabled="!hydrated || !preview || !body || !matches || pending || saved" :loading="importCall.isPending.value" :label="t('financeBank.import.submit')" data-testid="finance-bank-import-submit" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
