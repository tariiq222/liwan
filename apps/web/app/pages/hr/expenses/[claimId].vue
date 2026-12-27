<script setup lang="ts">
import ExpenseApprovalCard from '@/components/hr/expenses/ExpenseApprovalCard.vue'
import ExpenseClaimActions from '@/components/hr/expenses/ExpenseClaimActions.vue'
import ExpenseClaimForm from '@/components/hr/expenses/ExpenseClaimForm.vue'
import ExpenseJournalConfirm, { type ExpenseJournalAnswer } from '@/components/hr/expenses/ExpenseJournalConfirm.vue'
import ExpenseLineReceipts from '@/components/hr/expenses/ExpenseLineReceipts.vue'
import ExpensePostingPreview from '@/components/hr/expenses/ExpensePostingPreview.vue'
import { statusTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { formatDate, formatDateTime, localIsoDay } from '@liwan/ui/app/utils/formatDate'
import { ApiError } from '@/composables/useApi'
import { hasFeature } from '@/modules/registry'
import { formatExpenseAmount, hrExpenseClaimBadge, hrExpenseErrorMessage } from '@/utils/hrExpenses'
import { owningListBack } from '@/utils/recordListOrigin'
import { parsePositiveId } from '@/utils/routeParams'

// One claim: its lines with their receipts, how it is approved, and the steps the caller may take (the claim's own
// `allowed_actions`). A draft of the claimant is edited in place (`?edit=1`), so leaving the form is a navigation that
// the unsaved-changes guard can stop. Posting and payment exist only with the finance bridge: the posting preview is read
// only while the post confirmation is open, and every step stays pending until the server answers.
const route = useRoute()
const router = useRouter()
const { t, te, locale } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const { me } = useMe()

const sourcePaths = useRecordListPaths(['/hr/expenses'])
const id = computed(() => parsePositiveId(route.params.claimId))
const query = useHrExpenseClaim(id)
const claim = computed(() => query.data.value)
const pageError = computed(() => query.error.value ?? (id.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
const editTo = computed(() => ({ path: route.path, query: { ...route.query, edit: '1' }, ...(route.hash ? { hash: route.hash } : {}) }))
const viewTo = computed(() => {
  const { edit: _edit, ...rest } = route.query
  return { path: route.path, query: rest, ...(route.hash ? { hash: route.hash } : {}) }
})
const editing = computed(() => route.query.edit === '1' && !!claim.value?.allowed_actions.includes('edit'))

const settings = useHrExpenseSettings(editing)
const categories = useHrExpenseCategories('true', editing)
const custodyOn = computed(() => editing.value && hasFeature(me.value, 'hr.custody') && settings.data.value?.custody === 'on')
const custodies = useHrCustodyList({ mine: true, state: 'issued', limit: 100 }, custodyOn)

function retryEditor() {
  void settings.refetch()
  void categories.refetch()
  if (custodyOn.value) void custodies.refetch()
}

const step = useStepHrExpenseClaim()
const refuse = useRefuseHrExpenseClaim()
const posting = usePostHrExpenseClaim()
const payment = usePayHrExpenseClaim()
const confirming = ref<'submit' | 'withdraw' | 'cancel' | 'approve' | 'refuse' | 'post' | 'pay' | null>(null)
const pendingAction = computed(() => {
  if (posting.isPending.value) return 'post'
  if (payment.isPending.value) return 'pay'
  if (refuse.isPending.value) return 'refuse'
  return step.isPending.value ? step.variables.value?.step ?? null : null
})
const failure = ref<unknown>(null)
const failureMessage = computed(() => failure.value ? hrExpenseErrorMessage(failure.value, t, te) : '')
watch(id, () => { confirming.value = null; failure.value = null })

const preview = useHrExpensePostingPreview(() => id.value ?? 0, computed(() => id.value !== null && confirming.value === 'post'))
const paymentJournals = usePaymentJournals(() => confirming.value === 'pay')
const previewMessage = computed(() => preview.error.value ? hrExpenseErrorMessage(preview.error.value, t, te) : '')

async function guarded(action: () => Promise<unknown>) {
  if (!hydrated.value || pendingAction.value) return
  failure.value = null
  try {
    await action()
  } catch (error) { failure.value = error }
}
const run = (name: 'submit' | 'withdraw' | 'cancel' | 'approve') => guarded(async () => {
  const current = claim.value
  if (current) await step.mutateAsync({ id: current.id, step: name, revision: current.revision })
})
const runRefuse = (reason: string) => guarded(async () => {
  const current = claim.value
  if (current) await refuse.mutateAsync({ id: current.id, revision: current.revision, reason })
})
const runPost = () => guarded(async () => {
  const current = claim.value
  if (!current) return
  await posting.mutateAsync({ id: current.id, revision: current.revision })
  confirming.value = null
})
const runPayment = (answer: ExpenseJournalAnswer) => guarded(async () => {
  const current = claim.value
  if (!current) return
  await payment.mutateAsync({ id: current.id, body: { revision: current.revision, journal_id: answer.journal_id, date: answer.date } })
  confirming.value = null
})
function onStep(name: 'submit' | 'withdraw' | 'cancel' | 'approve' | 'post') {
  return name === 'post' ? runPost() : run(name)
}

function saved() {
  void router.replace(viewTo.value)
}

const tags = computed(() => {
  if (!claim.value) return []
  const entry = hrExpenseClaimBadge(claim.value.state)
  return [statusTag({ tone: entry.tone, label: t(entry.labelKey) }, 'hr-expense-state')]
})
const money = (value: number) => formatExpenseAmount(value, claim.value?.currency ?? '', locale.value)
const canReceipts = computed(() => !!claim.value?.allowed_actions.includes('edit'))
const entryLinks = computed(() => {
  const finance = claim.value?.finance
  if (!finance) return []
  return [
    { id: 'entry', name: finance.entry_name, draft: finance.draft_entry_id, label: 'hrExpenses.finance.entry', draftLabel: 'hrExpenses.finance.draftEntry', to: '/finance/accounting/entries/', allowed: can('finance.entries.read') },
    { id: 'payment', name: finance.payment_name, draft: finance.draft_payment_id, label: 'hrExpenses.finance.payment', draftLabel: 'hrExpenses.finance.draftPayment', to: '/finance/payments/', allowed: can('finance.payments.read') },
  ]
})
</script>

<template>
  <SharedRecordPage
    :keep-content="!!claim"
    :title="claim ? t('hrExpenses.record.title', { name: claim.name }) : t('hrExpenses.title')"
    :tags="tags"
    :back-to="backTo"
    :loading="query.isLoading.value"
    :error="pageError"
    @retry="query.refetch"
  >
    <template v-if="claim && editing">
      <SharedPageState
        :loading="settings.isLoading.value || categories.isLoading.value || (custodyOn && custodies.isLoading.value)"
        :error="settings.error.value ?? categories.error.value ?? (custodyOn ? custodies.error.value : null)"
        @retry="retryEditor"
      >
        <ExpenseClaimForm
          v-if="settings.data.value && categories.data.value"
          :claim="claim"
          :categories="categories.data.value.items"
          :custodies="custodyOn ? custodies.data.value?.items ?? [] : []"
          :currency="settings.data.value.currency"
          :back-to="viewTo"
          @saved="saved"
        />
      </SharedPageState>
    </template>
    <template v-else-if="claim">
      <UAlert v-if="failureMessage" role="alert" color="error" variant="subtle" :title="failureMessage" data-testid="hr-expense-failure" />

      <ExpenseClaimActions
        v-model:confirming="confirming"
        :claim="claim"
        :edit-to="editTo"
        :pending="pendingAction"
        :post-ready="!!preview.data.value"
        @step="onStep"
        @refuse="runRefuse"
      >
        <template #post-preview>
          <UAlert v-if="previewMessage" role="alert" color="error" variant="subtle" :title="previewMessage" data-testid="hr-expense-preview-failure">
            <template #actions>
              <UButton type="button" color="neutral" variant="outline" :label="t('app.retry')" data-testid="hr-expense-preview-retry" @click="preview.refetch()" />
            </template>
          </UAlert>
          <SharedPageState v-else :loading="preview.isLoading.value">
            <ExpensePostingPreview v-if="preview.data.value" :preview="preview.data.value" :currency="claim.currency" />
          </SharedPageState>
        </template>
        <template #payment-form="{ close }">
          <ExpenseJournalConfirm
            :title="t('hrExpenses.actions.payTitle')"
            :description="t('hrExpenses.actions.payHint')"
            :confirm-label="t('hrExpenses.actions.pay')"
            :journals="paymentJournals"
            :pending="payment.isPending.value"
            :error="failure"
            :default-date="localIsoDay()"
            :currency="claim.currency"
            @submit="runPayment"
            @cancel="close"
          />
        </template>
      </ExpenseClaimActions>

      <SharedRecordSection v-if="claim.refusal_reason" variant="panel" :title="t('hrExpenses.record.refusalReason')">
        <p class="whitespace-pre-line" data-testid="hr-expense-refusal-reason">{{ claim.refusal_reason }}</p>
      </SharedRecordSection>

      <SharedRecordSection variant="panel" :title="t('hrExpenses.record.lines')">
        <p v-if="!claim.lines.length" class="text-sm text-muted" data-testid="hr-expense-no-lines">{{ t('hrExpenses.record.noLines') }}</p>
        <ol v-else class="grid gap-3" data-testid="hr-expense-lines">
          <SharedSubCard v-for="line in claim.lines" :key="line.id" as="li" class="grid gap-3" :data-testid="`hr-expense-line-${line.id}`">
            <div class="flex flex-wrap items-baseline justify-between gap-2">
              <p class="font-semibold text-highlighted">{{ line.description }}</p>
              <p class="font-semibold tabular-nums text-highlighted">{{ money(line.amount) }}</p>
            </div>
            <p class="text-sm text-muted">{{ line.category.name }} · <span class="tabular-nums">{{ formatDate(line.date) }}</span><template v-if="line.merchant"> · {{ line.merchant }}</template></p>
            <ExpenseLineReceipts :claim-id="claim.id" :line="line" :can-write="canReceipts" />
          </SharedSubCard>
        </ol>
        <p class="mt-3 flex flex-wrap justify-end gap-2 text-sm font-semibold text-highlighted">
          <span>{{ t('hrExpenses.record.total') }}</span>
          <span class="tabular-nums" data-testid="hr-expense-total">{{ money(claim.total) }}</span>
        </p>
      </SharedRecordSection>

      <ExpenseApprovalCard v-if="claim.approval" :approval="claim.approval" />

      <template v-for="link in entryLinks" :key="link.id">
        <p v-if="link.name" class="text-sm text-muted" :data-testid="`hr-expense-${link.id}`">{{ t(link.label, { name: link.name }) }}</p>
        <p v-else-if="link.draft" class="flex flex-wrap items-center gap-2 text-sm text-muted" :data-testid="`hr-expense-draft-${link.id}`">
          <span>{{ t(link.draftLabel, { id: link.draft }) }}</span>
          <NuxtLink v-if="link.allowed" :to="`${link.to}${link.draft}`" class="font-semibold text-primary hover:underline">{{ t('hrExpenses.finance.openDraft') }}</NuxtLink>
        </p>
      </template>
    </template>

    <template v-if="claim && !editing" #aside>
      <SharedPropertiesPanel>
        <SharedPropertyRow :label="t('hrExpenses.record.employee')" :value="claim.employee.name" />
        <SharedPropertyRow :label="t('hrExpenses.record.date')" :value="formatDate(claim.date)" />
        <SharedPropertyRow :label="t('hrExpenses.record.funding')" :value="t(`hrExpenses.funding.${claim.funding}`)" />
        <SharedPropertyRow v-if="claim.custody" :label="t('hrExpenses.record.custody')">
          <NuxtLink v-if="can('hr.custody.manage')" :to="`/hr/custody/${claim.custody.id}`" class="text-primary hover:underline">{{ claim.custody.name }}</NuxtLink>
          <span v-else>{{ claim.custody.name }}</span>
        </SharedPropertyRow>
        <SharedPropertyRow v-if="claim.submitted_at" :label="t('hrExpenses.record.submittedAt')" :value="formatDateTime(claim.submitted_at)" />
        <SharedPropertyRow v-if="claim.decided_by" :label="t('hrExpenses.record.decidedBy')" :value="claim.decided_by.name" />
        <SharedPropertyRow v-if="claim.decided_at" :label="t('hrExpenses.record.decidedAt')" :value="formatDateTime(claim.decided_at)" />
        <SharedPropertyRow v-if="claim.refused_by" :label="t('hrExpenses.record.refusedBy')" :value="claim.refused_by.name" />
        <SharedPropertyRow v-if="claim.refused_at" :label="t('hrExpenses.record.refusedAt')" :value="formatDateTime(claim.refused_at)" />
      </SharedPropertiesPanel>
    </template>
  </SharedRecordPage>
</template>
