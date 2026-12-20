<script setup lang="ts">
import CustodyActions from '@/components/hr/expenses/CustodyActions.vue'
import CustodyForm from '@/components/hr/expenses/CustodyForm.vue'
import ExpenseJournalConfirm, { type ExpenseJournalAnswer } from '@/components/hr/expenses/ExpenseJournalConfirm.vue'
import { statusTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { formatDate, formatDateTime, localIsoDay } from '@liwan/ui/app/utils/formatDate'
import { ApiError } from '@/composables/useApi'
import { formatExpenseAmount, hrCustodyBadge, hrExpenseErrorMessage } from '@/utils/hrExpenses'
import { owningListBack } from '@/utils/recordListOrigin'
import { parsePositiveId } from '@/utils/routeParams'

// One custody: what was issued, what is still held, and the money that came back. The buttons are the custody's own
// `allowed_actions` (issue, return and close exist only with the finance bridge). A draft is edited in place
// (`?edit=1`), so leaving the form is a navigation that the unsaved-changes guard can stop. Issuing and returning ask
// for the journal and the day in their own confirmation; every step stays pending until the server answers.
const route = useRoute()
const router = useRouter()
const { t, te, locale } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()

const sourcePaths = useRecordListPaths(['/hr/custody'])
const id = computed(() => parsePositiveId(route.params.custodyId))
const query = useHrCustody(id)
const custody = computed(() => query.data.value)
const pageError = computed(() => query.error.value ?? (id.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
const editTo = computed(() => ({ path: route.path, query: { ...route.query, edit: '1' }, ...(route.hash ? { hash: route.hash } : {}) }))
const viewTo = computed(() => {
  const { edit: _edit, ...rest } = route.query
  return { path: route.path, query: rest, ...(route.hash ? { hash: route.hash } : {}) }
})
const editing = computed(() => route.query.edit === '1' && !!custody.value?.allowed_actions.includes('edit'))
const settings = useHrExpenseSettings()

const issue = useIssueHrCustody()
const giveBack = useReturnHrCustody()
const close = useCloseHrCustody()
const cancel = useCancelHrCustody()
const confirming = ref<'issue' | 'return' | 'close' | 'cancel' | null>(null)
const pendingAction = computed(() => {
  if (issue.isPending.value) return 'issue'
  if (giveBack.isPending.value) return 'return'
  if (close.isPending.value) return 'close'
  return cancel.isPending.value ? 'cancel' : null
})
const failure = ref<unknown>(null)
const failureMessage = computed(() => failure.value ? hrExpenseErrorMessage(failure.value, t, te) : '')
watch(id, () => { confirming.value = null; failure.value = null })

const journals = usePaymentJournals(() => confirming.value === 'issue' || confirming.value === 'return')

async function guarded(action: () => Promise<unknown>) {
  if (!hydrated.value || pendingAction.value) return
  failure.value = null
  try {
    await action()
  } catch (error) { failure.value = error }
}
const runIssue = (answer: ExpenseJournalAnswer) => guarded(async () => {
  const current = custody.value
  if (!current) return
  await issue.mutateAsync({ id: current.id, body: { revision: current.revision, journal_id: answer.journal_id, date: answer.date } })
  confirming.value = null
})
const runReturn = (answer: ExpenseJournalAnswer) => guarded(async () => {
  const current = custody.value
  if (!current || answer.amount === undefined) return
  await giveBack.mutateAsync({ id: current.id, body: { revision: current.revision, journal_id: answer.journal_id, date: answer.date, amount: answer.amount, ...(answer.note ? { note: answer.note } : {}) } })
  confirming.value = null
})
const runClose = () => guarded(async () => {
  const current = custody.value
  if (current) await close.mutateAsync({ id: current.id, revision: current.revision })
})
// A cancelled draft stays readable as cancelled.
const runCancel = () => guarded(async () => {
  const current = custody.value
  if (current) await cancel.mutateAsync({ id: current.id, revision: current.revision })
})

function saved() {
  void router.replace(viewTo.value)
}

const tags = computed(() => {
  if (!custody.value) return []
  const entry = hrCustodyBadge(custody.value.state)
  return [statusTag({ tone: entry.tone, label: t(entry.labelKey) }, 'hr-custody-state')]
})
const money = (value: number) => formatExpenseAmount(value, custody.value?.currency ?? '', locale.value)
// The issue payment: its posted name, or the draft the finance approval holds.
const payment = computed(() => custody.value?.finance ?? null)
</script>

<template>
  <SharedRecordPage
    :keep-content="!!custody"
    :title="custody ? t('hrExpenses.custody.record.title', { name: custody.name }) : t('hrExpenses.custody.title')"
    :tags="tags"
    :back-to="backTo"
    :loading="query.isLoading.value"
    :error="pageError"
    @retry="query.refetch"
  >
    <template v-if="custody && editing">
      <SharedPageState :loading="settings.isLoading.value" :error="settings.error.value" @retry="settings.refetch">
        <CustodyForm v-if="settings.data.value" :custody="custody" :currency="settings.data.value.currency" :back-to="viewTo" @saved="saved" />
      </SharedPageState>
    </template>
    <template v-else-if="custody">
      <UAlert v-if="failureMessage" role="alert" color="error" variant="subtle" :title="failureMessage" data-testid="hr-custody-failure" />

      <CustodyActions v-model:confirming="confirming" :custody="custody" :edit-to="editTo" :pending="pendingAction" @close="runClose" @cancel="runCancel">
        <template #issue-form="{ close: closeForm }">
          <ExpenseJournalConfirm
            :title="t('hrExpenses.custody.actions.issueTitle')"
            :description="t('hrExpenses.custody.actions.issueHint')"
            :confirm-label="t('hrExpenses.custody.actions.issue')"
            :journals="journals"
            :pending="issue.isPending.value"
            :error="failure"
            :default-date="localIsoDay()"
            :currency="custody.currency"
            @submit="runIssue"
            @cancel="closeForm"
          />
        </template>
        <template #return-form="{ close: closeForm }">
          <ExpenseJournalConfirm
            returning
            :title="t('hrExpenses.custody.actions.returnTitle')"
            :description="t('hrExpenses.custody.actions.returnHint')"
            :confirm-label="t('hrExpenses.custody.actions.return')"
            :journals="journals"
            :pending="giveBack.isPending.value"
            :error="failure"
            :default-date="localIsoDay()"
            :currency="custody.currency"
            @submit="runReturn"
            @cancel="closeForm"
          />
        </template>
      </CustodyActions>

      <SharedRecordSection variant="panel" :title="t('hrExpenses.custody.record.purpose')">
        <p class="whitespace-pre-line" data-testid="hr-custody-purpose-text">{{ custody.purpose }}</p>
      </SharedRecordSection>

      <SharedRecordSection variant="panel" :title="t('hrExpenses.custody.record.returns')">
        <p v-if="!custody.returns.length" class="text-sm text-muted" data-testid="hr-custody-no-returns">{{ t('hrExpenses.custody.record.noReturns') }}</p>
        <ol v-else class="grid gap-3" data-testid="hr-custody-returns">
          <SharedSubCard v-for="entry in custody.returns" :key="entry.id" as="li" class="flex flex-wrap items-baseline justify-between gap-2">
            <div>
              <p class="font-semibold tabular-nums text-highlighted">{{ money(entry.amount) }}</p>
              <p class="text-sm text-muted"><span class="tabular-nums">{{ formatDate(entry.date) }}</span><template v-if="entry.note"> · {{ entry.note }}</template></p>
            </div>
            <p v-if="entry.finance?.payment_name" class="text-sm text-muted">{{ t('hrExpenses.finance.payment', { name: entry.finance.payment_name }) }}</p>
          </SharedSubCard>
        </ol>
      </SharedRecordSection>

      <p v-if="payment?.payment_name" class="text-sm text-muted" data-testid="hr-custody-payment">{{ t('hrExpenses.finance.payment', { name: payment.payment_name }) }}</p>
      <p v-else-if="payment?.draft_payment_id" class="flex flex-wrap items-center gap-2 text-sm text-muted" data-testid="hr-custody-draft-payment">
        <span>{{ t('hrExpenses.finance.draftPayment', { id: payment.draft_payment_id }) }}</span>
        <NuxtLink v-if="can('finance.payments.read')" :to="`/finance/payments/${payment.draft_payment_id}`" class="font-semibold text-primary hover:underline">{{ t('hrExpenses.finance.openDraft') }}</NuxtLink>
      </p>
    </template>

    <template v-if="custody && !editing" #aside>
      <SharedPropertiesPanel>
        <SharedPropertyRow :label="t('hrExpenses.custody.record.employee')" :value="custody.employee.name" />
        <SharedPropertyRow :label="t('hrExpenses.custody.record.amount')" :value="money(custody.amount)" />
        <SharedPropertyRow :label="t('hrExpenses.custody.record.balance')" :value="money(custody.balance)" />
        <SharedPropertyRow v-if="custody.issued_at" :label="t('hrExpenses.custody.record.issuedAt')" :value="formatDateTime(custody.issued_at)" />
      </SharedPropertiesPanel>
    </template>
  </SharedRecordPage>
</template>
