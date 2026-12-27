<script setup lang="ts">
import type { FinanceCheque, FinanceInvoice, FinanceJournal, FinancePaymentRegister } from '@liwan/contracts'
import { refDebounced } from '@vueuse/core'
import { ApiError } from '@/composables/useApi'
import { useFinanceInvoicesByIds, useFinanceOpenInvoices } from '@/composables/finance/useFinanceInvoices'
import { useCreateFinanceCheque, useFinanceChequeSummary, usePatchFinanceCheque, useSetupChequeJournal } from '@/composables/finance/useFinanceCheques'
import { useFinancePaymentJournals, useFinancePaymentWithholdingCheck } from '@/composables/finance/useFinancePayments'
import { useFinanceSettings } from '@/composables/finance/useFinanceSettings'
import { financeErrorMessage } from '../financeErrors'
import { financeErrorKey } from '../invoices/invoiceErrors'
import PartnerPicker from '../invoices/PartnerPicker.vue'
import { invoiceTitle } from '../invoices/invoiceKinds'
import { formatAmount } from '../invoices/formatAmount'
import PaymentWithholdingPreview from '../payments/PaymentWithholdingPreview.vue'
import { buildPaymentRegister, firstBillOnly, paymentBatchProblem, paymentDirection, paymentDue, validatePaymentDraft } from '../payments/paymentModel'
import { buildChequeCreate, chequePatchFromDraft, type ChequeDraft, settlementBillsState, validateChequeDraft } from './chequeModel'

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
const selectedPartner = ref(props.cheque?.partner ?? null)
const knownPartner = computed(() => selectedPartner.value?.id === draft.partnerId ? selectedPartner.value : null)
const initial = JSON.stringify(draft)
const submitted = ref(false)
const dirty = computed(() => !submitted.value && JSON.stringify(draft) !== initial)
const failure = ref<unknown>(null)
const attempted = ref(false)
const amountTouched = ref(false)
const create = useCreateFinanceCheque()
const patch = usePatchFinanceCheque()
const setup = useSetupChequeJournal()
const summary = useFinanceChequeSummary({}, () => !props.cheque && can('finance.payments.read'))
// Post-dated cheques are a company setting: hide the maturity field when we know they are off (unless a draft already carries one).
// Callers without `finance.setup.read` (such as Finance Accountant) still see the optional field and the server enforces the policy.
const canReadSettings = computed(() => can('finance.setup.read'))
const settings = useFinanceSettings(canReadSettings)
const postdatedAllowed = computed(() => !canReadSettings.value || settings.data.value?.cheques_postdated === 'on')
const journals = useFinancePaymentJournals(() => can('finance.journals.read'))
const pending = computed(() => create.isPending.value || patch.isPending.value)

const settlement = computed(() => !props.cheque && draft.mode === 'settlement')
const invoiceQuery = ref('')
const openInvoices = useFinanceOpenInvoices(refDebounced(invoiceQuery, 250), () => settlement.value)
const pickedInvoices = useFinanceInvoicesByIds(computed(() => draft.invoiceIds))
// An invoice-linked cheque follows its documents: customer invoices are received, vendor bills are issued.
const direction = computed<FinanceCheque['payment_type'] | null>(() => (settlement.value ? paymentDirection(pickedInvoices.value.records) : draft.paymentType))
const incoming = computed(() => direction.value === 'inbound')
const due = computed(() => paymentDue(pickedInvoices.value.records))
// An advance and an invoice settlement do not share an amount: a switch starts the amount over (what is due for the invoices
// already picked, nothing for an advance) instead of carrying the other mode's figure.
watch(settlement, (value) => {
  amountTouched.value = false
  draft.amount = value && due.value > 0 ? String(due.value) : ''
})
watch(due, (value) => {
  if (!settlement.value || amountTouched.value) return
  draft.amount = value > 0 ? String(value) : ''
})

// A cheque for vendor bills is a registration against them: the payment form's withholding preview and blockers, from
// the same server preview of the same body. It is not sent while the bills load or failed to load, while they cannot be paid
// together or the amount exceeds what is due, nor before the preview of exactly the body being sent has settled without a refusal.
// A received cheque (a customer invoice) is never previewed and goes as before.
const billsState = computed(() => settlementBillsState(draft.invoiceIds.length, pickedInvoices.value))
const billsReady = computed(() => billsState.value === 'ready')
const batchProblem = computed(() => billsReady.value && direction.value !== 'inbound' ? paymentBatchProblem(pickedInvoices.value.records) : null)
const previewable = computed(() => billsReady.value && direction.value === 'outbound' && !batchProblem.value)
const exceedsDue = computed(() => previewable.value && validatePaymentDraft(draft, due.value).amount === 'exceeds')
const registerBody = computed(() => previewable.value && !Object.keys(validatePaymentDraft(draft, due.value)).length ? buildPaymentRegister(draft.invoiceIds, draft) : null)
const withholding = useFinancePaymentWithholdingCheck(registerBody, () => previewable.value && can('finance.payments.manage'), hydrated)
const billsWaiting = computed(() => billsState.value === 'loading' || billsState.value === 'failed')
const saveHeld = computed(() => settlement.value && (billsWaiting.value || !!batchProblem.value || exceedsDue.value || (previewable.value && withholding.value.blocksRegistration)))

function keepFirstBill() {
  const kept = firstBillOnly(pickedInvoices.value.records, draft.invoiceIds)
  if (!kept) return
  draft.invoiceIds = kept.ids
  amountTouched.value = false
  draft.amount = kept.amount
}

function payInFull(amount: number) {
  draft.amount = String(amount)
  amountTouched.value = true
}

const bankJournals = computed(() => (journals.data.value ?? []).filter(journal => journal.type === 'bank'))
// Received cheques belong to a check journal (a bank journal without a bank account); issued cheques to any bank journal.
// The cheque's own journal stays in the list while a draft is edited even if it no longer matches the direction.
const journalChoices = computed(() => {
  const all = bankJournals.value
  const usable = incoming.value ? all.filter(journal => !journal.bank_acc_number) : all
  const current = props.cheque ? all.find(journal => journal.id === props.cheque!.journal.id) : undefined
  return current && !usable.some(journal => journal.id === current.id) ? [...usable, current] : usable
})
watch([journalChoices, () => journals.data.value], ([rows, loaded]) => {
  if (!loaded || draft.journalId === null || rows.some(journal => journal.id === draft.journalId)) return
  if (bankJournals.value.some(journal => journal.id === draft.journalId)) draft.journalId = null
})
const journalItems = computed(() => journalChoices.value.map(journal => ({ value: journal.id, label: journalLabel(journal) })))
const manualNumber = computed(() => direction.value === 'outbound' && journalChoices.value.find(journal => journal.id === draft.journalId)?.check_manual_sequencing === true)
const errors = computed(() => attempted.value ? validateChequeDraft(draft, { direction: direction.value, manualNumber: manualNumber.value }) : {})
const options = computed(() => ({ direction: direction.value, manualNumber: manualNumber.value }))

const invoiceItems = computed(() => {
  const label = (invoice: Pick<FinanceInvoice, 'id' | 'name' | 'partner' | 'currency' | 'amount_residual'>) => `${invoiceTitle(invoice, t('financeDocuments.draftNumber'))} · ${invoice.partner?.name ?? ''} · ${formatAmount(invoice.amount_residual)} ${invoice.currency}`
  const rows = new Map<number, { value: number; label: string }>()
  for (const invoice of pickedInvoices.value.records) rows.set(invoice.id, { value: invoice.id, label: label(invoice) })
  for (const invoice of openInvoices.data.value?.items ?? []) if (invoice.amount_residual > 0 && !rows.has(invoice.id)) rows.set(invoice.id, { value: invoice.id, label: label(invoice) })
  return [...rows.values()]
})
const directionItems = computed(() => (['inbound', 'outbound'] as const).map(value => ({ value, label: t(`financeCheques.directions.${value}`) })))
const needsSetup = computed(() => {
  const ready = summary.data.value?.setup
  if (!ready || props.cheque || !direction.value) return false
  return direction.value === 'inbound' ? !ready.incoming_ready : !ready.outgoing_ready
})
const canFixSetup = computed(() => incoming.value && summary.data.value?.setup.incoming_ready === false && can('finance.journals.manage') && can('finance.accounts.manage'))
const canOpenJournals = computed(() => can('finance.journals.read'))

function journalLabel(journal: FinanceJournal) {
  return journal.currency ? `${journal.name} · ${journal.currency}` : journal.name
}

async function submit() {
  if (!hydrated.value || pending.value) return
  attempted.value = true
  if (Object.keys(validateChequeDraft(draft, options.value)).length) return
  // The body the preview answered, taken once: the cheque below is built from it, so the two cannot differ.
  let previewed: FinancePaymentRegister | undefined
  if (settlement.value) {
    if (billsState.value !== 'ready') return
    if (direction.value !== 'inbound') {
      const body = registerBody.value
      if (!body || batchProblem.value || exceedsDue.value || withholding.value.state !== 'ready' || withholding.value.blocksRegistration) return
      previewed = body
    }
  }
  failure.value = null
  try {
    if (props.cheque) {
      const changes = chequePatchFromDraft(props.cheque, draft, options.value)
      const saved = changes ? await patch.mutateAsync({ id: props.cheque.id, body: changes }) : props.cheque
      submitted.value = true
      emit('saved', saved as FinanceCheque)
      return
    }
    const saved = await create.mutateAsync(buildChequeCreate(draft, options.value, previewed))
    submitted.value = true
    emit('saved', saved)
  } catch (cause) {
    failure.value = cause
  }
}

async function setupJournal() {
  if (!hydrated.value || setup.isPending.value || !canFixSetup.value) return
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
const amountError = computed(() => exceedsDue.value ? t('financeDocuments.errors.amountExceedsResidual') : fieldError('amount'))
const setupRefused = computed(() => failure.value instanceof ApiError && failure.value.code === 'cheque_account_not_reconcilable')
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="draft" class="liwan-form" method="post" :loading-auto="false" novalidate :lang="locale" data-testid="finance-cheque-form" @submit.prevent="submit">
    <UAlert v-if="errorText" role="alert" color="error" variant="subtle" :title="errorText" :description="setupRefused ? t('financeCheques.errors.chequeAccountNotReconcilableHint') : undefined" data-testid="finance-cheque-form-error" />
    <UAlert v-if="needsSetup" color="warning" variant="subtle" icon="i-lucide-landmark" :title="t('financeCheques.setup.title')" :description="t(`financeCheques.setup.${incoming ? 'incoming' : 'outgoing'}`)" data-testid="finance-cheque-setup">
      <template v-if="canFixSetup || canOpenJournals" #actions>
        <UButton v-if="canFixSetup" color="neutral" variant="outline" :loading="setup.isPending.value" :disabled="!hydrated" :label="t('financeCheques.setup.action')" data-testid="finance-cheque-setup-journal" @click="setupJournal" />
        <UButton v-else-if="canOpenJournals" color="neutral" variant="outline" to="/settings/apps/finance/journals" :label="t('financeCheques.setup.journals')" data-testid="finance-cheque-setup-journals" />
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
        <div v-if="settlement && (billsState === 'failed' || batchProblem)" class="col-span-full grid gap-2">
          <UAlert
            v-if="billsState === 'failed'"
            role="alert"
            color="warning"
            variant="subtle"
            icon="i-lucide-triangle-alert"
            :title="t('financeCheques.form.billsError')"
            :description="pickedInvoices.error ? financeErrorMessage(pickedInvoices.error, financeErrorKey, t) : undefined"
            data-testid="finance-cheque-bills-error"
          >
            <template #actions>
              <UButton type="button" color="neutral" variant="outline" size="lg" :label="t('financeDocuments.payments.withholding.retry')" data-testid="finance-cheque-bills-retry" @click="pickedInvoices.retry()" />
            </template>
          </UAlert>
          <UAlert v-else-if="batchProblem" role="alert" color="warning" variant="subtle" :title="t(`financeDocuments.payments.form.problems.${batchProblem}`)" data-testid="finance-cheque-problem" />
        </div>
        <UFormField v-if="!cheque && !settlement" :label="t('financeCheques.form.direction')" name="paymentType" required>
          <USelect id="finance-cheque-direction" v-model="draft.paymentType" class="w-full" :items="directionItems" :disabled="!hydrated" />
        </UFormField>
        <UFormField v-if="!settlement" :label="t('financeCheques.form.partner')" name="partnerId" required :error="fieldError('partnerId')">
          <PartnerPicker id="finance-cheque-partner" v-model="draft.partnerId" :kind="incoming ? 'customer' : 'vendor'" :known="knownPartner" :disabled="!!cheque" :aria-label="t('financeCheques.form.partner')" @choose="selectedPartner = $event" />
        </UFormField>
        <UFormField :label="t('financeCheques.form.amount')" name="amount" required :error="amountError">
          <UInput id="finance-cheque-amount" inputmode="decimal" class="w-full tabular-nums" dir="ltr" :model-value="draft.amount" :disabled="!hydrated" @update:model-value="value => { draft.amount = String(value ?? ''); amountTouched = true }" />
        </UFormField>
        <UFormField :label="t('financeCheques.form.paymentDate')" name="paymentDate" required :error="fieldError('paymentDate')">
          <SharedDateField id="finance-cheque-date" v-model="draft.paymentDate" :disabled="!hydrated" />
        </UFormField>
        <UFormField :label="t('financeCheques.form.journal')" name="journalId" required :error="fieldError('journalId')">
          <USelect id="finance-cheque-journal" :model-value="draft.journalId ?? undefined" class="w-full" :items="journalItems" :disabled="!hydrated" :placeholder="t('financeCheques.form.journalPlaceholder')" @update:model-value="value => { draft.journalId = Number(value) }" />
        </UFormField>
        <UFormField v-if="!manualNumber" :label="t('financeCheques.form.number')" name="chequeNumber" :required="incoming" :error="fieldError('chequeNumber')" :help="incoming ? undefined : t('financeCheques.form.numberHelp')">
          <UInput id="finance-cheque-number" v-model="draft.chequeNumber" dir="ltr" class="w-full" :maxlength="incoming ? 32 : 18" :disabled="!hydrated" :required="incoming" />
        </UFormField>
        <UFormField v-else :label="t('financeCheques.form.number')" :help="t('financeCheques.form.manualNumberHelp')">
          <UInput id="finance-cheque-number" :model-value="draft.chequeNumber" dir="ltr" class="w-full" maxlength="18" disabled data-testid="finance-cheque-number-auto" />
        </UFormField>
        <UFormField :label="t('financeCheques.form.bank')" name="chequeBankName" :required="incoming" :error="fieldError('chequeBankName')">
          <UInput id="finance-cheque-bank" v-model="draft.chequeBankName" class="w-full" maxlength="120" :disabled="!hydrated" :required="incoming" />
        </UFormField>
        <UFormField v-if="postdatedAllowed || !!draft.maturityDate" :label="t('financeCheques.form.maturity')" name="maturityDate" :error="fieldError('maturityDate')" :help="t('financeCheques.form.maturityHelp')">
          <SharedDateField id="finance-cheque-maturity" v-model="draft.maturityDate" :disabled="!hydrated" />
        </UFormField>
      </div>
      <UFormField :label="t('financeCheques.form.memo')" name="memo">
        <UTextarea id="finance-cheque-memo" v-model="draft.memo" class="w-full" :rows="2" :disabled="!hydrated" />
      </UFormField>
    </SharedFormSection>
    <PaymentWithholdingPreview
      v-if="settlement"
      :state="withholding.state"
      :preview="withholding.preview"
      :error="withholding.error"
      :invoices="pickedInvoices.records"
      :can-manage-invoices="can('finance.invoices.manage')"
      :can-read-taxes="can('finance.taxes.read')"
      :can-manage-taxes="can('finance.taxes.manage')"
      @keep-first="keepFirstBill"
      @pay-in-full="payInFull"
      @retry="withholding.retry()"
    />
    <p v-if="withholding.state === 'ready' && withholding.preview?.withholding_lines.some(line => line.kind === 'D')" class="text-sm text-muted" data-testid="finance-cheque-net-note">{{ t('financeCheques.form.netNote') }}</p>
    <SharedFormActions>
      <span v-if="settlement && billsState === 'loading'" class="text-xs text-muted" role="status" data-testid="finance-cheque-bills-loading">{{ t('financeCheques.form.billsLoading') }}</span>
      <span v-else-if="settlement && withholding.state === 'checking'" class="text-xs text-muted" role="status" data-testid="finance-cheque-withholding-checking">{{ t('financeDocuments.payments.withholding.checking') }}</span>
      <div class="ms-auto flex items-center gap-2">
        <UButton v-if="cheque" type="button" color="neutral" variant="outline" :disabled="pending" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton v-else type="button" color="neutral" variant="outline" :to="backTo" :disabled="pending" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :disabled="!hydrated || saveHeld" :loading="pending" :label="t(cheque ? 'app.saveChanges' : 'app.create')" data-testid="finance-cheque-save" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
