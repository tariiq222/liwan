<script setup lang="ts">
import { refDebounced } from '@vueuse/core'
import type { FinanceReconcileModel } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useFinancePartnerOptions } from '@/composables/finance/useFinanceInvoices'
import { useCreateSetupReconcileModel, usePatchSetupReconcileModel, useSetupJournals, useSetupTaxes } from '@/composables/finance/useFinanceRecords'
import AccountPicker from '../AccountPicker.vue'
import PartnerPicker from '../invoices/PartnerPicker.vue'
import { canBookRuleLineTo } from '../bank/reconcileModel'
import AssetAnalyticEditor from '../assets/AssetAnalyticEditor.vue'
import { needsMax, needsMin, newRuleLine, RULE_MAX_LINES, ruleCreate, ruleDraft, rulePatch, ruleLineFieldName, ruleProblem, ruleServerProblem, type RuleLineDraft, type RuleRef } from './reconcileRuleForm'

// The form of a bank reconciliation rule: when it fits a bank line (journals, partners, amount, label) and the entries it
// books. A rule is always proposed for a person to confirm, so there is no "automatic" switch. Saving the lines replaces
// them all, which the server does in one step.
const props = defineProps<{ rule?: FinanceReconcileModel }>()
const emit = defineEmits<{ done: []; cancel: [] }>()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const sections = useTenantSections()
const draft = reactive(ruleDraft(props.rule))
const initial = JSON.stringify(draft)
const submitted = ref(false)
const dirty = computed(() => !submitted.value && JSON.stringify(draft) !== initial)
const failure = ref<unknown>(null)
// The refusal of the server that names a field of this form: shown under that field, in the user's language.
const serverProblem = computed(() => (failure.value ? ruleServerProblem(failure.value, draft) : null))
const failureText = computed(() => {
  if (!failure.value) return ''
  const problem = serverProblem.value
  if (!problem) return saveErrorMessage(failure.value, t('errors.generic'), t('errors.saveUncertain'))
  return t(problem.target ? 'financeRecords.reconcileModels.form.server.seeField' : `financeRecords.reconcileModels.form.server.${problem.messageKey}`)
})
const fieldError = (name: string) => serverProblem.value?.target === name ? t(`financeRecords.reconcileModels.form.server.${serverProblem.value.messageKey}`) : undefined
const { mutateAsync: create, isPending: creating } = useCreateSetupReconcileModel()
const { mutateAsync: patch, isPending: patching } = usePatchSetupReconcileModel()
const pending = computed(() => creating.value || patching.value)
const problem = computed(() => ruleProblem(draft))
// An edit answers the refusal that was shown: the next save tells again.
watch(() => JSON.stringify(draft), () => { failure.value = null })
const analyticEnabled = computed(() => sections.value['finance.analytic'] !== false && (can('finance.analytic.read') || draft.lines.some(line => line.shares.length > 0)))

const amountModeItems = computed(() => (['any', 'lower', 'greater', 'between'] as const).map(value => ({ value, label: t(`financeRecords.reconcileModels.form.amountModes.${value}`) })))
const labelModeItems = computed(() => (['any', 'contains', 'not_contains', 'match_regex'] as const).map(value => ({ value, label: t(`financeRecords.reconcileModels.form.labelModes.${value}`) })))
const amountTypeItems = computed(() => (['percentage', 'percentage_st_line', 'fixed', 'regex'] as const).map(value => ({ value, label: t(`financeRecords.reconcileModels.amountTypes.${value}`) })))

// The journals a rule can name are the bank and cash ones; a journal already named stays in the list even when archived.
const journals = useSetupJournals({ archived: 'false', limit: 100, offset: 0 })
const journalItems = computed(() => withKnown(
  (journals.data.value?.items ?? []).filter(journal => journal.type === 'bank' || journal.type === 'cash').map(journal => ({ id: journal.id, name: `${journal.code} ${journal.name}` })),
  draft.journals,
))
const taxes = useSetupTaxes({ archived: 'false', limit: 100, offset: 0 })
const partnerQuery = ref('')
const partnerSearch = refDebounced(partnerQuery, 250)
const partners = useFinancePartnerOptions('any', partnerSearch)
const partnerItems = computed(() => withKnown((partners.data.value?.items ?? []).map(partner => ({ id: partner.id, name: partner.name })), draft.partners))

function toItems(refs: readonly RuleRef[]) {
  return refs.map(item => ({ value: item.id, label: item.name }))
}
function withKnown(options: readonly RuleRef[], known: readonly RuleRef[]) {
  return toItems([...known, ...options.filter(option => !known.some(item => item.id === option.id))])
}
const taxItemsFor = (line: RuleLineDraft) => withKnown((taxes.data.value?.items ?? []).map(tax => ({ id: tax.id, name: tax.name })), line.taxes)
function pick(choices: readonly { value: number; label: string }[], ids: unknown): RuleRef[] {
  return (ids as number[]).flatMap(id => choices.filter(choice => choice.value === id).map(choice => ({ id, name: choice.label })))
}
const lineAccountName = (line: RuleLineDraft) => line.accountLabel || undefined

function addLine() {
  if (draft.lines.length < RULE_MAX_LINES) draft.lines.push(newRuleLine())
}
function removeLine(key: number) {
  draft.lines = draft.lines.filter(line => line.key !== key)
}

async function submit() {
  if (!hydrated.value || pending.value || problem.value) return
  failure.value = null
  try {
    if (props.rule) {
      const changes = rulePatch(props.rule, draft)
      if (changes) await patch({ id: props.rule.id, patch: changes })
    } else {
      await create(ruleCreate(draft))
    }
    submitted.value = true
    await nextTick()
    emit('done')
  } catch (error) { failure.value = error }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="draft" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="finance-record-reconcile-model-form" @submit="submit">
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="t('financeRecords.saveError')" :description="failureText" />
    <div class="liwan-auto-grid">
      <UFormField :label="t('financeRecords.reconcileModels.form.name')" name="finance-record-reconcile-model-name" :error="fieldError('finance-record-reconcile-model-name')" required class="liwan-span-full">
        <UInput id="finance-record-reconcile-model-name" v-model="draft.name" class="w-full" maxlength="255" :disabled="!hydrated" required />
      </UFormField>
      <UFormField :label="t('financeRecords.reconcileModels.form.sequence')" name="finance-record-reconcile-model-sequence" :error="fieldError('finance-record-reconcile-model-sequence')" :help="t('financeRecords.reconcileModels.form.sequenceHelp')">
        <UInput id="finance-record-reconcile-model-sequence" v-model.number="draft.sequence" type="number" dir="ltr" min="0" step="1" class="w-full tabular-nums" :disabled="!hydrated" />
      </UFormField>
    </div>

    <SharedFormSection :title="t('financeRecords.reconcileModels.form.conditionsTitle')" :description="t('financeRecords.reconcileModels.form.conditionsHint')">
        <UFormField :label="t('financeRecords.reconcileModels.form.journals')" name="finance-record-reconcile-model-journals" :error="fieldError('finance-record-reconcile-model-journals')">
          <USelectMenu
            id="finance-record-reconcile-model-journals"
            :model-value="draft.journals.map(journal => journal.id)"
            :items="journalItems"
            value-key="value"
            multiple
            :placeholder="t('financeRecords.reconcileModels.form.journalsPlaceholder')"
            :search-input="{ placeholder: t('app.search') }"
            :loading="journals.isFetching.value"
            :disabled="!hydrated || pending"
            class="w-full"
            @update:model-value="ids => { draft.journals = pick(journalItems, ids) }"
          />
        </UFormField>
        <UFormField :label="t('financeRecords.reconcileModels.form.partners')" name="finance-record-reconcile-model-partners" :error="fieldError('finance-record-reconcile-model-partners')">
          <USelectMenu
            id="finance-record-reconcile-model-partners"
            v-model:search-term="partnerQuery"
            :model-value="draft.partners.map(partner => partner.id)"
            :items="partnerItems"
            value-key="value"
            multiple
            :ignore-filter="true"
            :placeholder="t('financeRecords.reconcileModels.form.partnersPlaceholder')"
            :search-input="{ placeholder: t('app.search') }"
            :loading="partners.isFetching.value"
            :disabled="!hydrated || pending"
            class="w-full"
            @update:model-value="ids => { draft.partners = pick(partnerItems, ids) }"
          />
        </UFormField>
        <UFormField :label="t('financeRecords.reconcileModels.form.amountMode')" name="finance-record-reconcile-model-amount-mode" :error="fieldError('finance-record-reconcile-model-amount-mode')" :help="draft.amountMode === 'any' ? undefined : t('financeRecords.reconcileModels.form.amountHint')">
          <USelect id="finance-record-reconcile-model-amount-mode" v-model="draft.amountMode" class="w-full" :items="amountModeItems" :disabled="!hydrated" />
        </UFormField>
        <UFormField v-if="needsMin(draft.amountMode)" :label="t('financeRecords.reconcileModels.form.amountMin')" name="finance-record-reconcile-model-amount-min" :error="fieldError('finance-record-reconcile-model-amount-min')" required>
          <UInput id="finance-record-reconcile-model-amount-min" v-model="draft.amountMin" inputmode="decimal" dir="ltr" class="w-full tabular-nums" :disabled="!hydrated" />
        </UFormField>
        <UFormField v-if="needsMax(draft.amountMode)" :label="t('financeRecords.reconcileModels.form.amountMax')" name="finance-record-reconcile-model-amount-max" :error="fieldError('finance-record-reconcile-model-amount-max')" required>
          <UInput id="finance-record-reconcile-model-amount-max" v-model="draft.amountMax" inputmode="decimal" dir="ltr" class="w-full tabular-nums" :disabled="!hydrated" />
        </UFormField>
        <UFormField :label="t('financeRecords.reconcileModels.form.labelMode')" name="finance-record-reconcile-model-label-mode" :error="fieldError('finance-record-reconcile-model-label-mode')">
          <USelect id="finance-record-reconcile-model-label-mode" v-model="draft.labelMode" class="w-full" :items="labelModeItems" :disabled="!hydrated" />
        </UFormField>
        <UFormField v-if="draft.labelMode !== 'any'" :label="t('financeRecords.reconcileModels.form.labelParam')" name="finance-record-reconcile-model-label-param" :error="fieldError('finance-record-reconcile-model-label-param')" required>
          <UInput id="finance-record-reconcile-model-label-param" v-model="draft.labelParam" class="w-full" maxlength="255" :dir="draft.labelMode === 'match_regex' ? 'ltr' : undefined" :disabled="!hydrated" />
        </UFormField>
    </SharedFormSection>

    <SharedFormSection :title="t('financeRecords.reconcileModels.form.linesTitle')" :description="t('financeRecords.reconcileModels.form.linesHint')">
      <div class="liwan-span-full grid gap-6">
        <fieldset v-for="(line, index) in draft.lines" :key="line.key" class="grid gap-4 border-t border-default pt-4 first:border-t-0 first:pt-0" :data-testid="`finance-record-reconcile-model-line-${index}`">
          <legend class="mb-3 flex w-full items-center justify-between gap-2 text-sm font-semibold text-highlighted">
            <span>{{ t('financeRecords.reconcileModels.form.line', { number: index + 1 }) }}</span>
            <UButton v-if="draft.lines.length > 1" type="button" color="neutral" variant="ghost" size="sm" class="pointer-coarse:min-h-11" icon="i-lucide-trash-2" :disabled="!hydrated || pending" :label="t('financeRecords.reconcileModels.form.removeLine', { number: index + 1 })" :aria-label="t('financeRecords.reconcileModels.form.removeLine', { number: index + 1 })" @click="removeLine(line.key)" />
          </legend>
          <div class="liwan-auto-grid">
            <UFormField :label="t('financeRecords.reconcileModels.form.account')" :name="`finance-record-reconcile-model-account-${index}`" :error="fieldError(`finance-record-reconcile-model-account-${index}`)" required>
              <AccountPicker :id="`finance-record-reconcile-model-account-${index}`" v-model="line.accountId" :selected-label="lineAccountName(line)" :allow="canBookRuleLineTo" :aria-label="t('financeRecords.reconcileModels.form.account')" :invalid="!!fieldError(`finance-record-reconcile-model-account-${index}`)" :disabled="!hydrated || pending" />
            </UFormField>
            <UFormField :label="t('financeRecords.reconcileModels.form.amountType')" :name="`finance-record-reconcile-model-type-${index}`" :error="fieldError(`finance-record-reconcile-model-type-${index}`)" required>
              <USelect :id="`finance-record-reconcile-model-type-${index}`" v-model="line.amountType" class="w-full" :items="amountTypeItems" :disabled="!hydrated || pending" />
            </UFormField>
            <UFormField :label="t('financeRecords.reconcileModels.form.amountString')" :name="`finance-record-reconcile-model-value-${index}`" :error="fieldError(`finance-record-reconcile-model-value-${index}`)" :help="t(`financeRecords.reconcileModels.amountStringHints.${line.amountType}`)" required>
              <UInput :id="`finance-record-reconcile-model-value-${index}`" v-model="line.amountString" dir="ltr" class="w-full tabular-nums" maxlength="255" :disabled="!hydrated || pending" />
            </UFormField>
            <UFormField :label="t('financeRecords.reconcileModels.form.label')" :name="`finance-record-reconcile-model-line-label-${index}`" :error="fieldError(`finance-record-reconcile-model-line-label-${index}`)">
              <UInput :id="`finance-record-reconcile-model-line-label-${index}`" v-model="line.label" class="w-full" maxlength="255" :disabled="!hydrated || pending" />
            </UFormField>
            <UFormField :label="t('financeRecords.reconcileModels.form.partner')" :name="`finance-record-reconcile-model-partner-${index}`" :error="fieldError(`finance-record-reconcile-model-partner-${index}`)" :help="t('financeRecords.reconcileModels.form.partnerHelp')">
              <span class="flex items-center gap-2">
                <PartnerPicker :id="`finance-record-reconcile-model-partner-${index}`" :model-value="line.partner?.id ?? null" kind="any" :known="line.partner" :disabled="!hydrated || pending" :invalid="!!fieldError(`finance-record-reconcile-model-partner-${index}`)" :aria-label="t('financeRecords.reconcileModels.form.partner')" :placeholder="t('financeRecords.reconcileModels.form.partnerPlaceholder')" @choose="value => { line.partner = value }" />
                <UButton v-if="line.partner" type="button" color="neutral" variant="ghost" size="sm" class="pointer-coarse:min-h-11" icon="i-lucide-x" :disabled="!hydrated || pending" :aria-label="t('financeRecords.reconcileModels.form.clearPartner', { number: index + 1 })" :data-testid="`finance-record-reconcile-model-partner-clear-${index}`" @click="line.partner = null" />
              </span>
            </UFormField>
            <UFormField :label="t('financeRecords.reconcileModels.form.taxes')" :name="`finance-record-reconcile-model-taxes-${index}`" :error="fieldError(`finance-record-reconcile-model-taxes-${index}`)">
              <USelectMenu
                :id="`finance-record-reconcile-model-taxes-${index}`"
                :model-value="line.taxes.map(tax => tax.id)"
                :items="taxItemsFor(line)"
                value-key="value"
                multiple
                :placeholder="t('financeRecords.reconcileModels.form.taxesPlaceholder')"
                :search-input="{ placeholder: t('app.search') }"
                :loading="taxes.isFetching.value"
                :disabled="!hydrated || pending"
                class="w-full"
                @update:model-value="ids => { line.taxes = pick(taxItemsFor(line), ids) }"
              />
            </UFormField>
          </div>
          <AssetAnalyticEditor v-if="analyticEnabled" v-model="line.shares" :disabled="!hydrated || pending" :show-errors="true" />
        </fieldset>
        <div>
          <UButton type="button" color="neutral" variant="outline" class="pointer-coarse:min-h-11" icon="i-lucide-plus" :disabled="!hydrated || pending || draft.lines.length >= RULE_MAX_LINES" :label="t('financeRecords.reconcileModels.form.addLine')" data-testid="finance-record-reconcile-model-add-line" @click="addLine" />
        </div>
      </div>
    </SharedFormSection>

    <SharedFormActions>
      <p v-if="problem" class="text-sm text-muted" role="status" data-testid="finance-record-reconcile-model-problem">{{ t(`financeRecords.reconcileModels.form.problems.${problem}`) }}</p>
      <div class="ms-auto flex items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :disabled="pending" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton type="submit" color="primary" :disabled="!hydrated || !!problem" :loading="pending" :label="t(props.rule ? 'app.saveChanges' : 'app.create')" data-testid="finance-record-reconcile-model-save" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
