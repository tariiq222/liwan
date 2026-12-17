<script setup lang="ts">
import type { FinanceCheque, FinanceChequeDepositDetail, FinanceJournal } from '@liwan/contracts'
import { useCreateFinanceChequeDeposit, useEligibleDepositCheques, usePatchFinanceChequeDeposit } from '@/composables/finance/useFinanceCheques'
import { useFinancePaymentJournals } from '@/composables/finance/useFinancePayments'
import { financeErrorMessage } from '../financeErrors'
import { financeErrorKey } from '../invoices/invoiceErrors'
import Money from '../invoices/Money.vue'
import { buildDepositCreate, depositPatchFromDraft, immatureCheques, type DepositDraft, validateDepositDraft } from './chequeDepositModel'
import { chequeTitle } from './chequeModel'

const props = defineProps<{ deposit?: FinanceChequeDepositDetail; backTo?: string }>()
const emit = defineEmits<{ saved: [deposit: FinanceChequeDepositDetail]; cancel: [] }>()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const today = computed(() => new Date().toLocaleDateString('en-CA'))
const draft = reactive<DepositDraft>({
  depositDate: props.deposit?.deposit_date ?? today.value,
  journalId: props.deposit?.journal.id ?? null,
  bankJournalId: props.deposit?.bank_journal.id ?? null,
  chequeIds: props.deposit?.cheques.map(cheque => cheque.id) ?? [],
})
const initial = JSON.stringify(draft)
const submitted = ref(false)
const dirty = computed(() => !submitted.value && JSON.stringify(draft) !== initial)
const failure = ref<unknown>(null)
const attempted = ref(false)
const create = useCreateFinanceChequeDeposit()
const patch = usePatchFinanceChequeDeposit()
const journals = useFinancePaymentJournals(() => can('finance.journals.read'))
// The eligible list follows the chosen check journal and deposit date; editing a draft asks for it too so more cheques can be added.
const eligible = useEligibleDepositCheques(() => ({ journal_id: draft.journalId, deposit_date: draft.depositDate }))
const pending = computed(() => create.isPending.value || patch.isPending.value)
const errors = computed(() => attempted.value ? validateDepositDraft(draft) : {})
// Received cheques are deposited from a check journal (a bank journal without a bank account) into a bank journal that has one.
const bankJournals = computed(() => (journals.data.value ?? []).filter(journal => journal.type === 'bank' && !!journal.bank_acc_number))
const checkJournals = computed(() => (journals.data.value ?? []).filter(journal => journal.type === 'bank' && !journal.bank_acc_number))
const journalItems = (rows: FinanceJournal[]) => rows.map(journal => ({ value: journal.id, label: journal.name }))
const choices = computed(() => {
  const live = eligible.data.value?.items ?? []
  const kept = props.deposit?.cheques ?? []
  const byId = new Map<number, FinanceCheque>()
  for (const cheque of [...kept, ...live]) byId.set(cheque.id, cheque)
  return [...byId.values()]
})
const tooYoung = computed(() => immatureCheques(choices.value, draft.depositDate, draft.chequeIds))
watch(() => eligible.data.value, (data) => {
  if (!data) return
  const available = new Set([...(props.deposit?.cheques ?? []).map(cheque => cheque.id), ...data.items.map(cheque => cheque.id)])
  draft.chequeIds = draft.chequeIds.filter(id => available.has(id))
})

async function submit() {
  if (!hydrated.value || pending.value) return
  attempted.value = true
  if (Object.keys(validateDepositDraft(draft)).length || tooYoung.value.length) return
  failure.value = null
  try {
    const saved = props.deposit
      ? await savePatch()
      : await create.mutateAsync(buildDepositCreate(draft))
    submitted.value = true
    emit('saved', saved)
  } catch (cause) {
    failure.value = cause
  }
}

async function savePatch() {
  const changes = depositPatchFromDraft(props.deposit!, draft)
  return changes ? await patch.mutateAsync({ id: props.deposit!.id, body: changes }) : props.deposit!
}

function toggle(id: number, on: boolean) {
  draft.chequeIds = on ? [...draft.chequeIds, id] : draft.chequeIds.filter(value => value !== id)
}
const fieldError = (key: 'depositDate' | 'journalId' | 'bankJournalId') => errors.value[key] ? t(`financeCheques.deposits.errors.${errors.value[key]}`) : undefined
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="draft" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="finance-cheque-deposit-form" @submit.prevent="submit">
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="financeErrorMessage(failure, financeErrorKey, t)" data-testid="finance-cheque-deposit-error" />
    <UAlert v-if="tooYoung.length" role="alert" color="warning" variant="subtle" :title="t('financeCheques.deposits.immature', { count: tooYoung.length }, tooYoung.length)" data-testid="finance-cheque-deposit-immature" />
    <SharedFormSection panel :title="t('financeCheques.deposits.form')">
      <div class="liwan-auto-grid">
        <UFormField :label="t('financeCheques.deposits.date')" required :error="fieldError('depositDate')">
          <SharedDateField id="finance-deposit-date" v-model="draft.depositDate" :disabled="!hydrated" />
        </UFormField>
        <UFormField :label="t('financeCheques.deposits.checkJournal')" required :error="fieldError('journalId')">
          <USelect id="finance-deposit-journal" :model-value="draft.journalId ?? undefined" class="w-full" :items="journalItems(checkJournals)" :disabled="!hydrated || !!deposit" @update:model-value="value => { draft.journalId = Number(value) }" />
        </UFormField>
        <UFormField :label="t('financeCheques.deposits.bankJournal')" required :error="fieldError('bankJournalId')" :help="t('financeCheques.deposits.bankHelp')">
          <USelect id="finance-deposit-bank" :model-value="draft.bankJournalId ?? undefined" class="w-full" :items="journalItems(bankJournals)" :disabled="!hydrated" @update:model-value="value => { draft.bankJournalId = Number(value) }" />
        </UFormField>
      </div>
      <fieldset class="grid gap-2">
        <legend class="text-sm font-medium text-highlighted">{{ t('financeCheques.deposits.cheques') }}</legend>
        <p v-if="!choices.length" class="text-sm text-muted">{{ t('financeCheques.deposits.noneEligible') }}</p>
        <label v-for="cheque in choices" :key="cheque.id" class="flex items-center justify-between gap-3 rounded-control border border-default px-3 py-2 text-sm">
          <span class="flex min-w-0 items-center gap-2">
            <UCheckbox :model-value="draft.chequeIds.includes(cheque.id)" :disabled="!hydrated" @update:model-value="value => toggle(cheque.id, !!value)" />
            <bdi class="truncate">{{ chequeTitle(cheque, t('financeCheques.draftNumber')) }}</bdi>
          </span>
          <span class="flex shrink-0 items-center gap-3">
            <bdi dir="ltr" class="tabular-nums text-muted">{{ cheque.maturity_date ?? cheque.date }}</bdi>
            <Money :amount="cheque.amount" :currency="cheque.currency" />
          </span>
        </label>
      </fieldset>
    </SharedFormSection>
    <SharedFormActions>
      <div class="ms-auto flex items-center gap-2">
        <UButton v-if="deposit" type="button" color="neutral" variant="outline" :disabled="pending" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton v-else type="button" color="neutral" variant="outline" :to="backTo" :disabled="pending" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :disabled="!hydrated || tooYoung.length > 0" :loading="pending" :label="t(deposit ? 'app.saveChanges' : 'app.create')" data-testid="finance-cheque-deposit-save" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
