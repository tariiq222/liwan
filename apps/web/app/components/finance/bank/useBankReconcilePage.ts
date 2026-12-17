import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { ApiError } from '@/composables/useApi'
import { useConfirmFinanceBankProposal, useFinanceBankStatement, useFinanceReconcileProposals, useReconcileFinanceBankLine, useRejectFinanceBankProposal } from '@/composables/finance/useFinanceBank'
import { useSetupReconcileModels } from '@/composables/finance/useFinanceRecords'
import { financeErrorMessage } from '../financeErrors'
import { bankErrorKey } from './bankErrors'
import { BANK_STATEMENTS_PATH, sameMoney, statementPath } from './bankModel'
import { buildReconcileBody, remainingDifference, selectedTotal, type WriteOffMode } from './reconcileModel'

/**
 * The state of one statement line's reconciliation page: the line (read from its statement), the open items it can be
 * matched with, the ticked items, the difference that remains and the account that takes it. Reconciling waits for the
 * server's answer and returns to the statement; a refusal is shown inline in the caller's language. A rule's proposal on the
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
  // The rules that can book what is left of the line: the active ones that name an account on every line.
  const rulesQuery = useSetupReconcileModels({ archived: 'false', limit: 100, offset: 0 }, computed(() => open.value && allowed.value))
  const rules = computed(() => (rulesQuery.data.value?.items ?? []).filter(rule => rule.configured))
  const proposal = computed(() => (line.value && !line.value.is_reconciled ? line.value.proposal : null))

  const listLocation = computed(() => safeReturnTo(route.query.returnTo, BANK_STATEMENTS_PATH, [BANK_STATEMENTS_PATH]))
  const backTo = computed(() => ({ path: statementPath(statementId.value), query: { returnTo: listLocation.value } }))
  const notFound = computed(() => validIds.value ? !!statement.value && !line.value : true)
  const error = computed(() => statementQuery.error.value ?? (notFound.value ? new ApiError(404, 'not_found', t('errors.generic')) : null))

  const selected = ref<number[]>([])
  const writeOff = reactive({ mode: 'account' as WriteOffMode, accountId: null as number | null, label: '', ruleId: null as number | null })
  const confirming = ref(false)
  const actionError = ref('')
  const reconcile = useReconcileFinanceBankLine()
  const confirmProposal = useConfirmFinanceBankProposal()
  const rejectProposal = useRejectFinanceBankProposal()
  const deciding = ref<'confirm' | 'reject' | null>(null)
  const rejectReason = ref('')

  const selectedSum = computed(() => selectedTotal(proposals.value, selected.value))
  const difference = computed(() => remainingDifference(line.value?.amount_residual ?? 0, selectedSum.value))
  const balanced = computed(() => sameMoney(difference.value, 0))
  const body = computed(() => buildReconcileBody(selected.value, difference.value, writeOff))
  const pending = computed(() => reconcile.isPending.value || confirmProposal.isPending.value || rejectProposal.isPending.value)

  async function submit() {
    if (!hydrated.value || pending.value || !body.value) return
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
      actionError.value = financeErrorMessage(cause, bankErrorKey, t)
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
    open,
    proposalsQuery,
    proposals,
    rules,
    rulesQuery,
    proposal,
    deciding,
    rejectReason,
    decide,
    selected,
    selectedSum,
    difference,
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
