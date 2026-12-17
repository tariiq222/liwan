<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { FinancePartnerCreditLimit } from '@liwan/contracts'
import { useSaveFinancePartnerCreditLimit } from '@/composables/finance/useFinancePartnerCreditLimit'
import { formatAmount } from './invoices/formatAmount'
import {
  buildCreditLimitPatch,
  creditLimitDraftDirty,
  creditLimitDraftFromRecord,
  creditLimitDraftIssue,
  creditLimitIssueKey,
  isCreditLimitConflict,
  partnerCreditLimitFailure,
} from './partnerCreditLimit'

// The full-page editor of one partner's credit limit: follow the company default, or set a custom limit different
// from it (zero exempts a customer from a positive default). Every write carries both values the screen read, so a
// change made elsewhere answers 409 and keeps the draft while offering a reload; the server's `can_manage` alone
// decides whether the form is editable. No overlay: this is the record's child page.
const props = defineProps<{
  record: FinancePartnerCreditLimit
  backTo: RouteLocationRaw
  reloadRecord: () => Promise<FinancePartnerCreditLimit>
}>()
const emit = defineEmits<{ saved: [record: FinancePartnerCreditLimit] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: save, isPending: saving } = useSaveFinancePartnerCreditLimit()

const record = ref(props.record)
const draft = ref(creditLimitDraftFromRecord(props.record))
const attempted = ref(false)
const error = ref<unknown>(null)
const conflict = ref(false)
const reloading = ref(false)
const reloadFailed = ref(false)

const canEdit = computed(() => record.value.can_manage)
const locked = computed(() => !hydrated.value || !canEdit.value || saving.value || reloading.value || conflict.value)
const dirty = computed(() => creditLimitDraftDirty(draft.value, record.value))
const issue = computed(() => creditLimitDraftIssue(draft.value, record.value))
const refusal = computed(() => error.value && !conflict.value ? partnerCreditLimitFailure(error.value) : null)
const fieldError = computed(() => {
  if (refusal.value?.field === 'credit_limit') return t(refusal.value.key)
  return attempted.value && issue.value ? t(creditLimitIssueKey(issue.value)) : undefined
})
const generalError = computed(() => {
  if (!error.value || conflict.value || refusal.value?.field === 'credit_limit') return ''
  return refusal.value ? t(refusal.value.key) : ''
})

const modeOptions = computed(() => [
  {
    value: 'default',
    label: t('finance.partners.creditLimit.defaultOption', {
      amount: formatAmount(record.value.account_default_credit_limit),
      currency: record.value.currency,
    }),
    description: t('finance.partners.creditLimit.defaultOptionHint'),
  },
  {
    value: 'custom',
    label: t('finance.partners.creditLimit.customOption'),
    description: t('finance.partners.creditLimit.customOptionHint'),
  },
])

function syncFromRecord(next: FinancePartnerCreditLimit) {
  record.value = next
  draft.value = creditLimitDraftFromRecord(next)
  attempted.value = false
  error.value = null
  conflict.value = false
  reloadFailed.value = false
}

// Switching to another partner always resets the editor; a background read for the same partner updates only an
// untouched draft, so a dirty or conflicted draft keeps its values and older expectations until saved or reloaded.
watch(() => props.record, (next) => {
  if (!next) return
  if (next.partner_id !== record.value.partner_id) {
    syncFromRecord(next)
    return
  }
  if (saving.value || reloading.value || conflict.value || dirty.value) return
  syncFromRecord(next)
})

function chooseMode(value: string) {
  if (locked.value || value === draft.value.mode) return
  draft.value = { ...draft.value, mode: value as 'default' | 'custom' }
  error.value = null
}

function focusAmount() {
  document.querySelector<HTMLElement>('[data-testid="finance-partner-credit-limit-amount"] input')?.focus({ preventScroll: true })
  document.querySelector<HTMLElement>('[data-testid="finance-partner-credit-limit-amount"]')?.scrollIntoView({ block: 'center' })
}

async function reload() {
  if (reloading.value || saving.value) return
  const targetPartnerId = record.value.partner_id
  reloading.value = true
  reloadFailed.value = false
  try {
    const fresh = await props.reloadRecord()
    if (record.value.partner_id !== targetPartnerId) return
    syncFromRecord(fresh)
  } catch {
    if (record.value.partner_id === targetPartnerId) reloadFailed.value = true
  } finally {
    reloading.value = false
  }
}

async function submit() {
  if (locked.value) return
  attempted.value = true
  error.value = null
  if (issue.value) {
    await nextTick()
    if (draft.value.mode === 'custom') focusAmount()
    return
  }
  const patch = buildCreditLimitPatch(draft.value, record.value)
  if (!patch) return
  const targetPartnerId = record.value.partner_id
  try {
    const saved = await save({ partnerId: targetPartnerId, patch })
    if (record.value.partner_id !== targetPartnerId) return
    syncFromRecord(saved)
    emit('saved', saved)
  } catch (cause) {
    if (record.value.partner_id !== targetPartnerId) return
    error.value = cause
    conflict.value = isCreditLimitConflict(cause)
    if (!conflict.value) {
      await nextTick()
      if (partnerCreditLimitFailure(cause).field === 'credit_limit' && draft.value.mode === 'custom') focusAmount()
    }
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="canEdit && dirty" />
  <UForm :state="draft" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="finance-partner-credit-limit-form" @submit="submit">
    <UAlert
      v-if="!canEdit"
      color="info"
      variant="subtle"
      icon="i-lucide-lock"
      :title="t('finance.partners.creditLimit.viewOnly')"
      data-testid="finance-partner-credit-limit-view-only"
    />
    <UAlert
      v-if="conflict"
      role="alert"
      color="warning"
      variant="subtle"
      icon="i-lucide-triangle-alert"
      :title="t('finance.partners.creditLimit.conflictTitle')"
      :description="t('finance.partners.creditLimit.conflictBody')"
      data-testid="finance-partner-credit-limit-conflict"
    >
      <template #actions>
        <UButton
          type="button"
          color="primary"
          size="sm"
          icon="i-lucide-refresh-cw"
          :loading="reloading"
          :disabled="!hydrated || saving"
          :label="t('finance.partners.creditLimit.reload')"
          data-testid="finance-partner-credit-limit-reload"
          @click="reload"
        />
      </template>
    </UAlert>
    <UAlert v-if="reloadFailed" role="alert" color="error" variant="subtle" :title="t('finance.partners.creditLimit.errors.reloadFailed')" data-testid="finance-partner-credit-limit-reload-failed" />
    <UAlert v-if="generalError" role="alert" color="error" variant="subtle" :title="t('app.saveFailed')" :description="generalError" data-testid="finance-partner-credit-limit-error" />

    <SharedFormSection panel :title="t('finance.partners.creditLimit.editorTitle')" :description="t('finance.partners.creditLimit.editorHint')">
      <p class="text-sm text-muted">{{ t('finance.partners.creditLimit.currencyNote', { currency: record.currency }) }}</p>
      <div class="grid gap-2">
        <p class="text-sm font-medium text-highlighted">{{ t('finance.partners.creditLimit.modeLabel') }}</p>
        <SharedOptionCards
          :model-value="draft.mode"
          :options="modeOptions"
          :disabled="locked"
          :label="t('finance.partners.creditLimit.modeLabel')"
          data-testid="finance-partner-credit-limit-mode"
          @update:model-value="chooseMode"
        />
      </div>
      <div v-if="draft.mode === 'custom'" data-testid="finance-partner-credit-limit-amount">
        <SharedMoneyField
          v-model="draft.amount"
          name="credit_limit"
          :label="t('finance.partners.creditLimit.amountLabel')"
          :unit="record.currency"
          :help="t('finance.partners.creditLimit.amountHint')"
          :error="fieldError"
          :submitted="attempted"
          :placeholder="t('finance.partners.creditLimit.amountPlaceholder')"
          :disabled="locked"
          required
        />
      </div>
    </SharedFormSection>

    <SharedFormActions>
      <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="saving || reloading" :label="t(canEdit ? 'app.cancel' : 'app.back')" data-testid="finance-partner-credit-limit-cancel" />
      <UButton
        v-if="canEdit"
        type="submit"
        color="primary"
        :disabled="!hydrated || locked || !dirty"
        :loading="saving"
        :label="t('finance.partners.creditLimit.save')"
        data-testid="finance-partner-credit-limit-save"
      />
    </SharedFormActions>
  </UForm>
</template>
