import { refDebounced } from '@vueuse/core'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { ApiError } from '@/composables/useApi'
import { useConfirmFinanceBankProposal, useFinanceBankStatement, useFinanceReconcilePreview, useFinanceReconcileProposals, useReconcileFinanceBankLine, useRejectFinanceBankProposal } from '@/composables/finance/useFinanceBank'
import { useSetupReconcileModels } from '@/composables/finance/useFinanceRecords'
import { financeErrorMessage } from '../financeErrors'
import { bankErrorKey, proposalErrorKey } from './bankErrors'
import { BANK_STATEMENTS_PATH, statementPath } from './bankModel'
import { buildReconcileBody, itemsLeftOpen, leavesSomething, lineCurrency, matchBody, settledTotal, type WriteOffMode } from './reconcileModel'

const RULES_LIMIT = 100

/**
 * The state of one statement line's reconciliation page: the line (read from its statement), the open items it can be
 * matched with, the ticked items, and the server's preview of what they settle, what stays open of each and what is left of
 * the line for an account or a rule (the page computes none of it). Reconciling is offered only with a preview of exactly the
 * body it sends that clears the line; it waits for the server's answer and returns to the statement; a refusal is shown inline in the caller's language. A rule's proposal on the
 * line is confirmed (the line is reconciled, back to the statement) or rejected (the line stays open) from the same page.
 */
export function useBankReconcilePage() {
  const route = useRoute()
  const { t } = useI18n()
  const { can } = useAccess()
  const hydrated = useHydrated()

  const statementId = computed(() => Number(route.params.id))
  const lineId = computed(() => Number(route.params.lineId))
  const validIds = computed(() => [statementId.value, lineId.value].every(value => Number.isSafeInteger(value) && value > 0))
  const allowed = computed(() => can('finance.bank.manage'))
  const statementQuery = useFinanceBankStatement(computed(() => validIds.value ? statementId.value : null))
  const statement = computed(() => statementQuery.data.value)
  const line = computed(() => statement.value?.lines.find(item => item.id === lineId.value) ?? null)
  const open = computed(() => !!line.value && !line.value.is_reconciled)
  const proposalsQuery = useFinanceReconcileProposals(computed(() => validIds.value ? lineId.value : null), computed(() => open.value && allowed.value))
  const proposals = computed(() => proposalsQuery.data.value?.items ?? [])
  // The rules that can book what is left of the line: the active ones that name an account on every line, found by the typed
  // text. The rule chosen stays in the list while the text changes, and a request that fails or is still running says so.
  const writeOff = reactive({ mode: 'account' as WriteOffMode, accountId: null as number | null, label: '', ruleId: null as number | null })
  const ruleSearch = ref('')
  const ruleQuery = refDebounced(ruleSearch, 250)
  const rulesQuery = useSetupReconcileModels(computed(() => ({ archived: 'false' as const, limit: RULES_LIMIT, offset: 0, ...(ruleQuery.value.trim() ? { q: ruleQuery.value.trim() } : {}) })), computed(() => open.value && allowed.value))
  const chosenRule = ref<{ id: number; name: string } | null>(null)
  const rules = computed(() => {
    const found = (rulesQuery.data.value?.items ?? []).filter(rule => rule.configured).map(rule => ({ id: rule.id, name: rule.name }))
    const kept = chosenRule.value && chosenRule.value.id === writeOff.ruleId && !found.some(rule => rule.id === chosenRule.value!.id) ? [chosenRule.value] : []
    return [...kept, ...found]
  })
  // More rules than one answer holds: the person is asked to search.
  const rulesTruncated = computed(() => (rulesQuery.data.value?.total ?? 0) > (rulesQuery.data.value?.items.length ?? 0))
  function chooseRule(id: number | null) {
    writeOff.ruleId = id
    chosenRule.value = rules.value.find(rule => rule.id === id) ?? null
  }
  const proposal = computed(() => (line.value && !line.value.is_reconciled ? line.value.proposal : null))

  const listLocation = computed(() => safeReturnTo(route.query.returnTo, BANK_STATEMENTS_PATH, [BANK_STATEMENTS_PATH]))
  const backTo = computed(() => ({ path: statementPath(statementId.value), query: { returnTo: listLocation.value } }))
  const notFound = computed(() => validIds.value ? !!statement.value && !line.value : true)
  const error = computed(() => statementQuery.error.value ?? (notFound.value ? new ApiError(404, 'not_found', t('errors.generic')) : null))

  const selected = ref<number[]>([])
  const confirming = ref(false)
  const actionError = ref('')
  const reconcile = useReconcileFinanceBankLine()
  const confirmProposal = useConfirmFinanceBankProposal()
  const rejectProposal = useRejectFinanceBankProposal()
  const deciding = ref<'confirm' | 'reject' | null>(null)
  const rejectReason = ref('')

  // The line's own figures and the preview's `left`/`settled` are in this currency, the one the line was paid in.
  const currency = computed(() => line.value && statement.value ? lineCurrency(line.value, statement.value) : '')
  const previewsOn = computed(() => open.value && allowed.value)
  // What the ticked items settle, in the order they were ticked. Without items the whole line is left.
  const matched = useFinanceReconcilePreview(lineId, computed(() => matchBody(selected.value)), previewsOn)
  const matchedAnswer = computed(() => selected.value.length ? matched.data.value ?? null : null)
  const leftover = computed(() => selected.value.length ? (matchedAnswer.value ? leavesSomething(matchedAnswer.value) : null) : true)
  const selectedSum = computed(() => matchedAnswer.value ? settledTotal(matchedAnswer.value) : 0)
  const difference = computed(() => matchedAnswer.value ? matchedAnswer.value.left : (line.value?.amount_residual ?? 0))
  const companyDifference = computed(() => matchedAnswer.value?.left_company ?? null)
  const companyCurrency = computed(() => matchedAnswer.value?.company_currency ?? '')
  const openItems = computed(() => matchedAnswer.value ? itemsLeftOpen(matchedAnswer.value) : [])
  const body = computed(() => leftover.value === null ? null : buildReconcileBody(selected.value, leftover.value, writeOff))
  // The answer for exactly the body that would be sent: the button waits for it and needs it to clear the line.
  const chosen = useFinanceReconcilePreview(lineId, body, previewsOn)
  const previewing = computed(() => (!!matchBody(selected.value) && matched.isFetching.value) || (!!body.value && chosen.isFetching.value))
  const previewError = computed(() => {
    const cause = (selected.value.length ? matched.error.value : null) ?? (body.value ? chosen.error.value : null)
    return cause ? financeErrorMessage(cause, bankErrorKey, t) : ''
  })
  const balanced = computed(() => !!body.value && !!chosen.data.value?.balanced && !chosen.isFetching.value)
  const pending = computed(() => reconcile.isPending.value || confirmProposal.isPending.value || rejectProposal.isPending.value)

  async function submit() {
    if (!hydrated.value || pending.value || !body.value || !balanced.value) return
    actionError.value = ''
    try {
      await reconcile.mutateAsync({ lineId: lineId.value, body: body.value })
      await navigateTo(backTo.value, { replace: true })
    } catch (cause) {
      confirming.value = false
      actionError.value = financeErrorMessage(cause, bankErrorKey, t)
    }
  }

  async function decide() {
    const current = proposal.value
    if (!hydrated.value || pending.value || !current || !deciding.value) return
    actionError.value = ''
    const mode = deciding.value
    try {
      if (mode === 'confirm') {
        await confirmProposal.mutateAsync({ lineId: lineId.value, body: { proposal_id: current.id } })
        await navigateTo(backTo.value, { replace: true })
      } else {
        const reason = rejectReason.value.trim()
        await rejectProposal.mutateAsync({ lineId: lineId.value, body: { proposal_id: current.id, ...(reason ? { reason } : {}) } })
        rejectReason.value = ''
      }
    } catch (cause) {
      actionError.value = financeErrorMessage(cause, proposalErrorKey, t)
    }
    deciding.value = null
  }

  return reactive({
    // SharedRecordPage heading props: `v-bind="page.header"`.
    header: reactive({
      keepContent: computed(() => !!line.value),
      title: computed(() => line.value?.payment_ref ?? t('financeBank.reconcile.title')),
      backTo,
      backLabel: t('financeBank.reconcile.backToStatement'),
      loading: statementQuery.isLoading,
      error,
    }),
    retry: () => { void statementQuery.refetch() },
    allowed,
    statement,
    line,
    currency,
    open,
    proposalsQuery,
    proposals,
    rules,
    rulesQuery,
    rulesTruncated,
    ruleSearch,
    chooseRule,
    proposal,
    deciding,
    rejectReason,
    decide,
    selected,
    selectedSum,
    difference,
    companyDifference,
    companyCurrency,
    openItems,
    leftover,
    previewing,
    previewError,
    balanced,
    writeOff,
    body,
    confirming,
    actionError,
    pending,
    hydrated,
    submit,
  })
}

export type BankReconcileState = ReturnType<typeof useBankReconcilePage>
