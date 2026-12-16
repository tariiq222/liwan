<script setup lang="ts">
import type { FinanceCheque, FinanceInvoice, FinanceJournal } from '@liwan/contracts'
import { refDebounced } from '@vueuse/core'
import { ApiError } from '@/composables/useApi'
import { useFinanceInvoicesByIds, useFinanceOpenInvoices } from '@/composables/finance/useFinanceInvoices'
import { useCreateFinanceCheque, useFinanceChequeSummary, usePatchFinanceCheque, useSetupChequeJournal } from '@/composables/finance/useFinanceCheques'
import { useFinancePaymentJournals } from '@/composables/finance/useFinancePayments'
import { financeErrorMessage } from '../financeErrors'
import { financeErrorKey } from '../invoices/invoiceErrors'
import PartnerPicker from '../invoices/PartnerPicker.vue'
import { invoiceTitle } from '../invoices/invoiceKinds'
import { formatAmount } from '../invoices/formatAmount'
import { buildChequeCreate, chequePatchFromDraft, type ChequeDraft, validateChequeDraft } from './chequeModel'

const props = defineProps<{ cheque?: FinanceCheque; backTo?: string }>()
const emit = defineEmits<{ saved: [cheque: FinanceCheque]; cancel: [] }>()
const { t, locale } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const today = computed(() => new Date().toLocaleDateString('en-CA'))
const draft = reactive<ChequeDraft>({
  mode: 'standalone',
  invoiceIds: [],
  paymentType: props.cheque?.payment_type ?? 'inbound',
  partnerId: props.cheque?.partner?.id ?? null,
  amount: props.cheque ? String(props.cheque.amount) : '',
  paymentDate: props.cheque?.date ?? today.value,
  journalId: props.cheque?.journal.id ?? null,
  chequeNumber: props.cheque?.cheque_number ?? '',
  chequeBankName: props.cheque?.cheque_bank_name ?? '',
  maturityDate: props.cheque?.maturity_date ?? null,
  memo: props.cheque?.memo ?? '',
})
const initial = JSON.stringify(draft)
const submitted = ref(false)
const dirty = computed(() => !submitted.value && JSON.stringify(draft) !== initial)
const failure = ref<unknown>(null)
const attempted = ref(false)
const create = useCreateFinanceCheque()
const patch = usePatchFinanceCheque()
const setup = useSetupChequeJournal()
const summary = useFinanceChequeSummary({}, () => !props.cheque && can('finance.payments.read'))
const journals = useFinancePaymentJournals(() => can('finance.journals.read'))
const pending = computed(() => create.isPending.value || patch.isPending.value)
const errors = computed(() => attempted.value ? validateChequeDraft(draft) : {})
const incoming = computed(() => draft.paymentType === 'inbound')
const settlement = computed(() => !props.cheque && draft.mode === 'settlement')
const invoiceQuery = ref('')
const openInvoices = useFinanceOpenInvoices(refDebounced(invoiceQuery, 250), () => settlement.value)
const pickedInvoices = useFinanceInvoicesByIds(computed(() => draft.invoiceIds))
const invoiceItems = computed(() => {
  const label = (invoice: Pick<FinanceInvoice, 'id' | 'name' | 'partner' | 'currency' | 'amount_residual'>) => `${invoiceTitle(invoice, t('financeDocuments.draftNumber'))} · ${invoice.partner?.name ?? ''} · ${formatAmount(invoice.amount_residual)} ${invoice.currency}`
  const rows = new Map<number, { value: number; label: string }>()
  for (const invoice of pickedInvoices.value.records) rows.set(invoice.id, { value: invoice.id, label: label(invoice) })
  for (const invoice of openInvoices.data.value?.items ?? []) if (invoice.amount_residual > 0 && !rows.has(invoice.id)) rows.set(invoice.id, { value: invoice.id, label: label(invoice) })
  return [...rows.values()]
})
const directionItems = computed(() => (['inbound', 'outbound'] as const).map(value => ({ value, label: t(`financeCheques.directions.${value}`) })))
const journalItems = computed(() => (journals.data.value ?? []).map(journal => ({ value: journal.id, label: journalLabel(journal) })))
const needsSetup = computed(() => {
  const ready = summary.data.value?.setup
  if (!ready || props.cheque) return false
  return incoming.value ? !ready.incoming_ready : !ready.outgoing_ready
})
const canSetup = computed(() => can('finance.journals.manage') && can('finance.accounts.manage'))

function journalLabel(journal: FinanceJournal) {
  return journal.currency ? `${journal.name} · ${journal.currency}` : journal.name
}

async function submit() {
  if (!hydrated.value || pending.value) return
  attempted.value = true
  if (Object.keys(validateChequeDraft(draft)).length) return
  failure.value = null
  try {
    if (props.cheque) {
      const changes = chequePatchFromDraft(props.cheque, draft)
      const saved = changes ? await patch.mutateAsync({ id: props.cheque.id, body: changes }) : props.cheque
      submitted.value = true
      emit('saved', saved as FinanceCheque)
      return
    }
    const saved = await create.mutateAsync(buildChequeCreate(draft))
    submitted.value = true
    emit('saved', saved)
  } catch (cause) {
    failure.value = cause
  }
}

async function setupJournal() {
  if (!hydrated.value || setup.isPending.value || !canSetup.value) return
  failure.value = null
  try {
    const journal = await setup.mutateAsync()
    draft.journalId = journal.id
  } catch (cause) {
    failure.value = cause
  }
}

const errorText = computed(() => failure.value ? financeErrorMessage(failure.value, financeErrorKey, t) : '')
const fieldError = (key: keyof ReturnType<typeof validateChequeDraft>) => errors.value[key] ? t(`financeCheques.form.errors.${errors.value[key]}`) : undefined
const setupRefused = computed(() => failure.value instanceof ApiError && failure.value.code === 'cheque_account_not_reconcilable')
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="draft" class="liwan-form" method="post" :loading-auto="false" novalidate :lang="locale" data-testid="finance-cheque-form" @submit.prevent="submit">
    <UAlert v-if="errorText" role="alert" color="error" variant="subtle" :title="errorText" :description="setupRefused ? t('financeCheques.errors.chequeAccountNotReconcilableHint') : undefined" data-testid="finance-cheque-form-error" />
    <UAlert v-if="needsSetup" color="warning" variant="subtle" icon="i-lucide-landmark" :title="t('financeCheques.setup.title')" :description="t(incoming ? 'financeCheques.setup.incoming' : 'financeCheques.setup.outgoing')" data-testid="finance-cheque-setup">
      <template v-if="canSetup" #actions>
        <UButton color="neutral" variant="outline" :loading="setup.isPending.value" :disabled="!hydrated" :label="t('financeCheques.setup.action')" data-testid="finance-cheque-setup-journal" @click="setupJournal" />
      </template>
    </UAlert>
    <SharedFormSection panel :title="t('financeCheques.form.section')">
      <div class="liwan-auto-grid">
        <UFormField v-if="!cheque" :label="t('financeCheques.form.mode')" name="mode" required>
          <USelect id="finance-cheque-mode" v-model="draft.mode" class="w-full" :items="[{ value: 'settlement', label: t('financeCheques.form.modes.settlement') }, { value: 'standalone', label: t('financeCheques.form.modes.standalone') }]" :disabled="!hydrated" />
        </UFormField>
        <UFormField v-if="settlement" :label="t('financeCheques.form.invoices')" name="invoiceIds" required :error="fieldError('invoiceIds')">
          <USelectMenu id="finance-cheque-invoices" v-model:search-term="invoiceQuery" :model-value="draft.invoiceIds" :items="invoiceItems" value-key="value" multiple :ignore-filter="true" :loading="openInvoices.isFetching.value" class="w-full" :disabled="!hydrated" :placeholder="t('financeCheques.form.invoicePlaceholder')" data-testid="finance-cheque-invoices" @update:model-value="value => { draft.invoiceIds = value as number[] }" />
        </UFormField>
        <UFormField v-if="!cheque && !settlement" :label="t('financeCheques.form.direction')" name="paymentType" required>
          <USelect id="finance-cheque-direction" v-model="draft.paymentType" class="w-full" :items="directionItems" :disabled="!hydrated" />
        </UFormField>
        <UFormField v-if="!settlement" :label="t('financeCheques.form.partner')" name="partnerId" required :error="fieldError('partnerId')">
          <PartnerPicker id="finance-cheque-partner" v-model="draft.partnerId" :kind="incoming ? 'customer' : 'vendor'" :disabled="!!cheque" :aria-label="t('financeCheques.form.partner')" />
        </UFormField>
        <UFormField :label="t('financeCheques.form.amount')" name="amount" required :error="fieldError('amount')">
          <UInput id="finance-cheque-amount" v-model="draft.amount" type="number" inputmode="decimal" min="0" step="0.01" dir="ltr" class="w-full" :disabled="!hydrated" required />
        </UFormField>
        <UFormField :label="t('financeCheques.form.paymentDate')" name="paymentDate" required :error="fieldError('paymentDate')">
          <SharedDateField id="finance-cheque-date" v-model="draft.paymentDate" :disabled="!hydrated" />
        </UFormField>
        <UFormField :label="t('financeCheques.form.journal')" name="journalId" required :error="fieldError('journalId')">
          <USelect id="finance-cheque-journal" :model-value="draft.journalId ?? undefined" class="w-full" :items="journalItems" :disabled="!hydrated" :placeholder="t('financeCheques.form.journalPlaceholder')" @update:model-value="value => { draft.journalId = Number(value) }" />
        </UFormField>
        <UFormField :label="t('financeCheques.form.number')" name="chequeNumber" :required="incoming" :error="fieldError('chequeNumber')" :help="incoming ? undefined : t('financeCheques.form.numberHelp')">
          <UInput id="finance-cheque-number" v-model="draft.chequeNumber" dir="ltr" class="w-full" maxlength="32" :disabled="!hydrated" :required="incoming" />
        </UFormField>
        <UFormField :label="t('financeCheques.form.bank')" name="chequeBankName" :required="incoming" :error="fieldError('chequeBankName')">
          <UInput id="finance-cheque-bank" v-model="draft.chequeBankName" class="w-full" maxlength="120" :disabled="!hydrated" :required="incoming" />
        </UFormField>
        <UFormField :label="t('financeCheques.form.maturity')" name="maturityDate" :error="fieldError('maturityDate')" :help="t('financeCheques.form.maturityHelp')">
          <SharedDateField id="finance-cheque-maturity" v-model="draft.maturityDate" :disabled="!hydrated" />
        </UFormField>
      </div>
      <UFormField :label="t('financeCheques.form.memo')" name="memo">
        <UTextarea id="finance-cheque-memo" v-model="draft.memo" class="w-full" :rows="2" :disabled="!hydrated" />
      </UFormField>
    </SharedFormSection>
    <SharedFormActions>
      <div class="ms-auto flex items-center gap-2">
        <UButton v-if="cheque" type="button" color="neutral" variant="outline" :disabled="pending" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton v-else type="button" color="neutral" variant="outline" :to="backTo" :disabled="pending" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :disabled="!hydrated" :loading="pending" :label="t(cheque ? 'app.saveChanges' : 'app.create')" data-testid="finance-cheque-save" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
