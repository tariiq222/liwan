<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { FinanceEntryTemplateDetail } from '@liwan/contracts'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { ApiError } from '@/composables/useApi'
import { useFinanceGeneralJournals } from '@/composables/finance/useFinanceEntries'
import { useCreateFinanceEntryTemplate, usePatchFinanceEntryTemplate } from '@/composables/finance/useFinanceRecurring'
import AccountPicker from '../AccountPicker.vue'
import PartnerPicker from '../invoices/PartnerPicker.vue'
import { financeErrorMessage } from '../financeErrors'
import {
  buildTemplateCreate,
  buildTemplatePatch,
  emptyTemplateDraft,
  hasTemplateErrors,
  newTemplateLine,
  nextTemplateSequence,
  TEMPLATE_FORMULA_MAX,
  TEMPLATE_MIN_LINES,
  templateDraftDirty,
  templateDraftFromRecord,
  templateErrorKey,
  validateTemplateDraft,
  type TemplateFormDraft,
  type TemplateLineDirection,
  type TemplateLineDraft,
  type TemplateLineKind,
} from './templateModel'

// Create (inside SharedCreatePanel) and edit (full page) form for a recurring entry template.
// Built on SharedLinesEditor with hide-price and hide-quantity.
const props = defineProps<{
  template?: FinanceEntryTemplateDetail | null
  backTo: RouteLocationRaw
}>()
const emit = defineEmits<{ saved: [id: number] }>()

const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const create = useCreateFinanceEntryTemplate()
const patch = usePatchFinanceEntryTemplate()
const journals = useFinanceGeneralJournals()

const baseline = ref<TemplateFormDraft>(props.template ? templateDraftFromRecord(props.template) : emptyTemplateDraft())
const draft = reactive<TemplateFormDraft>(structuredClone(toRaw(baseline.value)))
const attempted = ref(false)
const saved = ref(false)
const error = ref('')
const serverField = ref<string | null>(null)
const formHost = ref<HTMLElement | null>(null)
const summaryRef = ref<{ focus: () => void } | null>(null)

const dirty = computed(() => !saved.value && templateDraftDirty(draft, baseline.value))
const errors = computed(() => validateTemplateDraft(draft))
const shown = computed(() => attempted.value ? errors.value : null)
const pending = computed(() => create.isPending.value || patch.isPending.value)
const off = computed(() => !hydrated.value || pending.value)

const journalItems = computed(() => (journals.data.value?.items ?? []).map(journal => ({ value: journal.id, label: journal.name })))
const noJournals = computed(() => !journals.isPending.value && !journals.error.value && Boolean(journals.data.value) && journalItems.value.length === 0)
const directionItems = computed(() => [
  { value: 'debit', label: t('finance.recurring.templates.directions.debit') },
  { value: 'credit', label: t('finance.recurring.templates.directions.credit') },
])
const kindItems = computed(() => [
  { value: 'input', label: t('finance.recurring.templates.kinds.input') },
  { value: 'computed', label: t('finance.recurring.templates.kinds.computed') },
])

const addActions = computed(() => [{ kind: 'line', label: t('finance.recurring.templates.form.addLine') }])
const createLine = () => newTemplateLine(nextTemplateSequence(draft.lines), draft.lines.length % 2 === 0 ? 'debit' : 'credit')
const lineHeading = (line: TemplateLineDraft, index: number) => t('finance.recurring.templates.form.lineHeading', {
  number: index + 1,
  code: `L${line.sequence.trim() || index + 1}`,
})
const lineEditorErrors = computed(() => (shown.value?.lines ?? []).map(lineErr => ({
  ...(lineErr.name ? { name: t('financeAccounting.form.lineNameRequired') } : {}),
})))

const lineServerError = (index: number, field: string) => serverField.value === `lines[${index}].${field}` ? error.value : undefined
const headerServerError = (field: string) => serverField.value === field ? error.value : undefined

const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!shown.value) return []
  const list: ErrorSummaryItem[] = []
  if (shown.value.name) list.push({ field: 'finance-template-name', message: t('finance.recurring.templates.form.nameRequired') })
  if (shown.value.journal) list.push({ field: 'finance-template-journal', message: t('financeAccounting.form.journalRequired') })
  if (shown.value.tooFewLines) list.push({ field: 'finance-template-lines', message: t('financeAccounting.form.tooFewLines') })
  shown.value.lines.forEach((lineErr, index) => {
    if (lineErr.sequence) list.push({ field: `finance-template-line-sequence-${index}`, message: t('finance.recurring.templates.form.sequenceInvalid') })
    if (lineErr.name) list.push({ field: `finance-template-line-name-${index}`, message: t('financeAccounting.form.lineNameRequired') })
    if (lineErr.account) list.push({ field: `finance-template-line-account-${index}`, message: t('financeAccounting.form.accountRequired') })
    if (lineErr.formula) list.push({ field: `finance-template-line-formula-${index}`, message: t('finance.recurring.templates.form.formulaInvalid') })
  })
  return list
})

async function submit() {
  if (off.value) return
  attempted.value = true
  error.value = ''
  serverField.value = null
  if (hasTemplateErrors(errors.value)) {
    await nextTick()
    const first = summaryErrors.value[0]
    if (formHost.value && first && focusFormField(formHost.value, first.field)) return
    summaryRef.value?.focus()
    return
  }
  if (props.template && !dirty.value) {
    emit('saved', props.template.id)
    return
  }
  try {
    const record = props.template
      ? await patch.mutateAsync({ id: props.template.id, body: buildTemplatePatch(draft, baseline.value) })
      : await create.mutateAsync(buildTemplateCreate(draft))
    saved.value = true
    await nextTick()
    emit('saved', record.id)
  } catch (cause) {
    error.value = financeErrorMessage(cause, templateErrorKey, t)
    serverField.value = cause instanceof ApiError && cause.field ? cause.field : null
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <div ref="formHost">
    <UForm novalidate :state="draft" class="liwan-form" method="post" data-testid="finance-template-form" @submit="submit">
      <SharedErrorSummary ref="summaryRef" :title="t('financeAccounting.form.errorSummary')" :errors="summaryErrors" />
      <UAlert
        v-if="noJournals"
        color="warning"
        variant="subtle"
        icon="i-lucide-book-open"
        :title="t('financeAccounting.form.noJournalsTitle')"
        :description="t('financeAccounting.form.noJournalsBody')"
      >
        <template v-if="can('finance.journals.read')" #actions>
          <UButton color="neutral" variant="outline" to="/settings/apps/finance/journals" :label="t('financeAccounting.form.manageJournals')" />
        </template>
      </UAlert>
      <UAlert v-if="error" role="alert" color="error" variant="subtle" :title="error" data-testid="finance-template-form-error" />

      <SharedFormSection panel :title="t('finance.recurring.templates.form.details')">
        <div class="grid gap-4">
          <div class="liwan-auto-grid gap-4">
            <UFormField data-field="finance-template-name" :label="t('finance.recurring.templates.form.name')" name="finance-template-name" required :error="shown?.name ? t('finance.recurring.templates.form.nameRequired') : headerServerError('name')">
              <UInput id="finance-template-name" v-model="draft.name" class="w-full" maxlength="255" :disabled="off" data-testid="finance-template-name" />
            </UFormField>
            <UFormField data-field="finance-template-journal" :label="t('financeAccounting.form.journal')" name="finance-template-journal" required :error="shown?.journal ? t('financeAccounting.form.journalRequired') : headerServerError('journal_id')">
              <USelect id="finance-template-journal" :model-value="draft.journalId ?? undefined" class="w-full" :items="journalItems" :loading="journals.isPending.value" :placeholder="t('financeAccounting.form.journalPlaceholder')" :disabled="off" data-testid="finance-template-journal" @update:model-value="draft.journalId = $event" />
            </UFormField>
          </div>
          <UFormField :label="t('financeAccounting.form.ref')" name="finance-template-ref" :error="headerServerError('ref')">
            <UInput id="finance-template-ref" v-model="draft.ref" class="w-full" maxlength="255" :disabled="off" data-testid="finance-template-ref" />
          </UFormField>
        </div>
      </SharedFormSection>

      <SharedFormSection panel :title="t('finance.recurring.templates.lines.title')" :description="t('finance.recurring.templates.form.linesHint')" data-field="finance-template-lines">
        <p v-if="shown?.tooFewLines" role="alert" class="mb-2 text-sm text-error">{{ t('financeAccounting.form.tooFewLines') }}</p>
        <SharedLinesEditor
          v-model="draft.lines"
          id-prefix="finance-template-line"
          product-mode="none"
          hide-price
          hide-quantity
          reorderable
          :min-lines="TEMPLATE_MIN_LINES"
          :heading="lineHeading"
          :errors="lineEditorErrors"
          :add-actions="addActions"
          :create-line="createLine"
          :format="String"
          :disabled="off"
        >
          <template #extra="{ line, index, disabled, patch: patchLine }">
            <div class="liwan-auto-grid gap-3">
              <UFormField
                :data-field="`finance-template-line-sequence-${index}`"
                :label="t('finance.recurring.templates.lines.sequence')"
                :name="`finance-template-line-sequence-${index}`"
                required
                :error="shown?.lines[index]?.sequence ? t('finance.recurring.templates.form.sequenceInvalid') : lineServerError(index, 'sequence')"
              >
                <UInput
                  :id="`finance-template-line-sequence-${index}`"
                  :model-value="line.sequence"
                  dir="ltr"
                  inputmode="numeric"
                  class="w-full tabular-nums"
                  :disabled="disabled"
                  :data-testid="`finance-template-line-sequence-${index}`"
                  @update:model-value="value => patchLine({ sequence: String(value) })"
                />
              </UFormField>
              <UFormField
                :data-field="`finance-template-line-account-${index}`"
                :label="t('financeAccounting.form.account')"
                :name="`finance-template-line-account-${index}`"
                required
                :error="shown?.lines[index]?.account ? t('financeAccounting.form.accountRequired') : lineServerError(index, 'account_id')"
              >
                <AccountPicker
                  :model-value="line.accountId"
                  :disabled="disabled"
                  :invalid="!!shown?.lines[index]?.account"
                  :aria-label="t('financeAccounting.form.lineAria', { number: index + 1, field: t('financeAccounting.form.account') })"
                  @update:model-value="value => patchLine({ accountId: value })"
                />
              </UFormField>
              <UFormField :label="t('financeAccounting.form.partner')" :name="`finance-template-line-partner-${index}`">
                <PartnerPicker
                  :model-value="line.partnerId"
                  kind="any"
                  :disabled="disabled"
                  :placeholder="t('financeAccounting.form.partnerPlaceholder')"
                  :aria-label="t('financeAccounting.form.lineAria', { number: index + 1, field: t('financeAccounting.form.partner') })"
                  @update:model-value="value => patchLine({ partnerId: value })"
                />
              </UFormField>
              <UFormField :label="t('finance.recurring.templates.lines.direction')" :name="`finance-template-line-direction-${index}`" required>
                <USelect
                  :model-value="line.direction"
                  :items="directionItems"
                  class="w-full"
                  :disabled="disabled"
                  :data-testid="`finance-template-line-direction-${index}`"
                  @update:model-value="value => patchLine({ direction: value as TemplateLineDirection })"
                />
              </UFormField>
              <UFormField :label="t('finance.recurring.templates.lines.kind')" :name="`finance-template-line-kind-${index}`" required>
                <USelect
                  :model-value="line.kind"
                  :items="kindItems"
                  class="w-full"
                  :disabled="disabled"
                  :data-testid="`finance-template-line-kind-${index}`"
                  @update:model-value="value => patchLine({ kind: value as TemplateLineKind, formula: value === 'computed' ? line.formula : '' })"
                />
              </UFormField>
              <UFormField
                v-if="line.kind === 'computed'"
                class="liwan-span-full"
                :data-field="`finance-template-line-formula-${index}`"
                :label="t('finance.recurring.templates.lines.formula')"
                :name="`finance-template-line-formula-${index}`"
                :help="t('finance.recurring.templates.form.formulaHint')"
                required
                :error="shown?.lines[index]?.formula ? t('finance.recurring.templates.form.formulaInvalid') : lineServerError(index, 'formula')"
              >
                <UInput
                  :id="`finance-template-line-formula-${index}`"
                  :model-value="line.formula"
                  dir="ltr"
                  class="w-full font-mono"
                  :maxlength="TEMPLATE_FORMULA_MAX"
                  placeholder="L1 * 0.15"
                  :disabled="disabled"
                  :data-testid="`finance-template-line-formula-${index}`"
                  @update:model-value="value => patchLine({ formula: String(value) })"
                />
              </UFormField>
            </div>
          </template>
        </SharedLinesEditor>
      </SharedFormSection>

      <SharedFormActions>
        <span class="text-xs text-muted">{{ t('financeAccounting.form.requiredHint') }}</span>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="pending" :label="t('app.cancel')" />
          <UButton type="submit" color="primary" :icon="template ? undefined : 'i-lucide-plus'" :disabled="off" :loading="pending" :label="t(template ? 'app.saveChanges' : 'finance.recurring.templates.form.create')" data-testid="finance-template-submit" />
        </div>
      </SharedFormActions>
    </UForm>
  </div>
</template>
