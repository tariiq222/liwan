<script setup lang="ts">
import type { FinanceAccount, FinanceJournal } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import AccountPicker from '../AccountPicker.vue'
import { useCreateSetupJournal, usePatchSetupJournal } from '@/composables/finance/useFinanceRecords'
import { useTenantSections } from '@/composables/useTenantSections'
import { journalCreate, journalDraft, journalErrors, journalFieldRefusal, journalMethodAccountAllowed, journalPatch, journalValid, JOURNAL_TYPES, LIQUIDITY_JOURNAL_TYPES, type JournalMethodDraft, type JournalRefusalField } from './recordForms'

// The form of the journals: a new journal, or the name, code and default account of an existing one. The type is chosen
// once: it decides the numbering, the payment methods and the accounts of the journal. A bank journal also names its
// bank account and the transit account of each payment method, and (while the cheques section is open) its check numbering.
const props = defineProps<{ journal?: FinanceJournal }>()
const emit = defineEmits<{ done: []; cancel: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const sections = useTenantSections()
const draft = reactive(journalDraft(props.journal))
const initial = JSON.stringify(draft)
const submitted = ref(false)
const dirty = computed(() => !submitted.value && JSON.stringify(draft) !== initial)
const failure = ref<unknown>(null)
const { mutateAsync: create, isPending: creating } = useCreateSetupJournal()
const { mutateAsync: patch, isPending: patching } = usePatchSetupJournal()
const pending = computed(() => creating.value || patching.value)
const bank = computed(() => draft.type === 'bank')
const chequesOpen = computed(() => sections.value['finance.cheques'] !== false)
const errors = computed(() => journalErrors(draft))
const valid = computed(() => journalValid(draft))
const liquidity = computed(() => LIQUIDITY_JOURNAL_TYPES.includes(draft.type))
const typeItems = computed(() => JOURNAL_TYPES.map(type => ({ value: type, label: t(`financeRecords.journals.types.${type}`) })))
const cashAccount = (account: FinanceAccount) => account.account_type === 'asset_cash'
const methodAccount = journalMethodAccountAllowed(props.journal)
// A refusal the server words in English shows on the field it names instead, in the user's language.
const refusal = computed(() => journalFieldRefusal(failure.value))
const refusalText = (field: JournalRefusalField) => refusal.value?.field === field ? t(refusal.value.key, refusal.value.params ?? {}) : undefined

function methodHelp(method: JournalMethodDraft) {
  if (method.code === 'manual') return t('financeRecords.journals.form.methodManualHelp')
  if (method.code === 'check_printing') return t('financeRecords.journals.form.methodCheckPrintingHelp')
  return undefined
}

async function submit() {
  if (!hydrated.value || pending.value || !valid.value) return
  failure.value = null
  try {
    if (props.journal) {
      const changes = journalPatch(props.journal, draft)
      if (changes) await patch({ id: props.journal.id, patch: changes })
    } else {
      await create(journalCreate(draft))
    }
    submitted.value = true
    await nextTick()
    emit('done')
  } catch (error) { failure.value = error }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="draft" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="finance-record-journal-form" @submit="submit">
    <UAlert v-if="failure && !refusal" role="alert" color="error" variant="subtle" :title="t('financeRecords.saveError')" :description="saveErrorMessage(failure, t('errors.generic'), t('errors.saveUncertain'))" />
    <div class="liwan-auto-grid">
      <UFormField :label="t('financeRecords.journals.form.name')" name="finance-record-journal-name" required>
        <UInput id="finance-record-journal-name" v-model="draft.name" class="w-full" :disabled="!hydrated" required />
      </UFormField>
      <UFormField :label="t('financeRecords.journals.form.code')" name="finance-record-journal-code" :error="refusalText('code')" required>
        <UInput id="finance-record-journal-code" v-model="draft.code" dir="ltr" class="w-full" :disabled="!hydrated" required />
      </UFormField>
      <UFormField v-if="!journal" :label="t('financeRecords.journals.form.type')" name="finance-record-journal-type" required>
        <USelect id="finance-record-journal-type" v-model="draft.type" class="w-full" :items="typeItems" :disabled="!hydrated" />
      </UFormField>
      <UFormField v-if="!journal" :label="t('financeRecords.journals.form.currency')" name="finance-record-journal-currency" :help="t('financeRecords.journals.form.currencyHelp')" :error="refusalText('currency')">
        <UInput id="finance-record-journal-currency" v-model="draft.currency" dir="ltr" class="w-full" maxlength="8" :disabled="!hydrated" />
      </UFormField>
      <UFormField v-if="liquidity" :label="t('financeRecords.journals.form.defaultAccount')" name="finance-record-journal-account" :help="t('financeRecords.journals.form.defaultAccountHelp')" required>
        <AccountPicker id="finance-record-journal-account" v-model="draft.defaultAccountId" :allow="cashAccount" :aria-label="t('financeRecords.journals.form.defaultAccount')" />
      </UFormField>
    </div>
    <fieldset v-if="bank" class="grid gap-4" data-testid="finance-record-journal-bank">
      <legend class="text-sm font-semibold text-highlighted">{{ t('financeRecords.journals.form.bankSection') }}</legend>
      <div class="liwan-auto-grid">
        <UFormField :label="t('financeRecords.journals.form.bankAccNumber')" name="finance-record-journal-bank-acc" :help="t('financeRecords.journals.form.bankAccNumberHelp')" :error="errors.bankAccNumber ? t('financeRecords.journals.form.errors.bankAccountRequired') : refusalText('bankAccNumber')">
          <UInput id="finance-record-journal-bank-acc" v-model="draft.bankAccNumber" dir="ltr" class="w-full" :disabled="!hydrated" data-testid="finance-record-journal-bank-acc" />
        </UFormField>
        <UFormField :label="t('financeRecords.journals.form.bankName')" name="finance-record-journal-bank-name">
          <UInput id="finance-record-journal-bank-name" v-model="draft.bankName" class="w-full" :disabled="!hydrated" data-testid="finance-record-journal-bank-name" />
        </UFormField>
      </div>
      <div v-if="journal && (draft.inboundMethods.length || draft.outboundMethods.length)" class="grid gap-3" data-testid="finance-record-journal-methods">
        <p class="text-sm text-muted">{{ t('financeRecords.journals.form.methodsHelp') }}</p>
        <div class="liwan-auto-grid">
          <UFormField v-for="method in draft.inboundMethods" :key="`in-${method.code}`" :label="t('financeRecords.journals.form.methodAccount', { method: method.name || method.code })" :help="methodHelp(method)" :error="refusalText('inbound')">
            <AccountPicker :id="`finance-record-journal-in-${method.code}`" v-model="method.paymentAccountId" :allow="methodAccount" :selected-label="method.paymentAccountName ?? undefined" :aria-label="t('financeRecords.journals.form.methodAccount', { method: method.name || method.code })" />
          </UFormField>
          <UFormField v-for="method in draft.outboundMethods" :key="`out-${method.code}`" :label="t('financeRecords.journals.form.methodAccount', { method: method.name || method.code })" :help="methodHelp(method)" :error="refusalText('outbound')">
            <AccountPicker :id="`finance-record-journal-out-${method.code}`" v-model="method.paymentAccountId" :allow="methodAccount" :selected-label="method.paymentAccountName ?? undefined" :aria-label="t('financeRecords.journals.form.methodAccount', { method: method.name || method.code })" />
          </UFormField>
        </div>
      </div>
      <div v-if="chequesOpen" class="liwan-auto-grid" data-testid="finance-record-journal-cheques">
        <UFormField :help="t('financeRecords.journals.form.checkManualSequencingHelp')">
          <USwitch :model-value="draft.checkManualSequencing" :label="t('financeRecords.journals.form.checkManualSequencing')" :disabled="!hydrated" data-testid="finance-record-journal-check-manual" @update:model-value="value => { draft.checkManualSequencing = !!value }" />
        </UFormField>
        <UFormField :label="t('financeRecords.journals.form.checkNextNumber')" name="finance-record-journal-check-next" :help="t('financeRecords.journals.form.checkNextNumberHelp')" :error="errors.checkNextNumber ? t('financeRecords.journals.form.errors.checkNextNumber') : undefined">
          <UInput id="finance-record-journal-check-next" v-model="draft.checkNextNumber" dir="ltr" inputmode="numeric" maxlength="18" class="w-full tabular-nums" :disabled="!hydrated" data-testid="finance-record-journal-check-next" />
        </UFormField>
      </div>
    </fieldset>
    <SharedFormActions>
      <div class="ms-auto flex items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :disabled="pending" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton type="submit" color="primary" :disabled="!hydrated || !valid" :loading="pending" :label="t(props.journal ? 'app.saveChanges' : 'app.create')" data-testid="finance-record-journal-save" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
