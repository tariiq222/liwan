import type { FinanceBankLine } from '@liwan/contracts'
import { useConfirmFinanceBankProposal, useConfirmFinanceBankProposals, useRejectFinanceBankProposal } from '@/composables/finance/useFinanceBank'
import { financeErrorMessage } from '../financeErrors'
import { bankErrorKey } from './bankErrors'
import { BATCH_CONFIRM_LIMIT, pendingProposals } from './bankModel'

export interface ProposalFailure {
  proposalId: number
  line: string
  message: string
}

/**
 * The decisions a person takes on the proposals of one statement: confirm or reject a line's proposal, or confirm every pending
 * one together. Each waits for the server's answer. A refusal is shown in the caller's language; the lines a batch could not
 * confirm are listed with the reason of each.
 */
export function useBankProposalDecisions(statementId: () => number, lines: () => readonly FinanceBankLine[]) {
  const { t } = useI18n()
  const hydrated = useHydrated()
  const confirmOne = useConfirmFinanceBankProposal()
  const rejectOne = useRejectFinanceBankProposal()
  const confirmMany = useConfirmFinanceBankProposals()

  const deciding = ref<{ mode: 'confirm' | 'reject'; line: FinanceBankLine } | null>(null)
  const confirmingAll = ref(false)
  const error = ref('')
  const failures = ref<ProposalFailure[]>([])
  const confirmedCount = ref<number | null>(null)

  const pending = computed(() => confirmOne.isPending.value || rejectOne.isPending.value || confirmMany.isPending.value)
  const proposals = computed(() => pendingProposals(lines()))
  // A proposal whose rule no longer clears its line cannot be confirmed, so the batch leaves it to the line's own page.
  const batchIds = computed(() => proposals.value.filter(item => item.proposal.balanced).slice(0, BATCH_CONFIRM_LIMIT).map(item => item.proposal.id))

  function reset() {
    error.value = ''
    failures.value = []
    confirmedCount.value = null
  }

  async function decide() {
    const current = deciding.value
    const proposal = current?.line.proposal
    if (!current || !proposal || !hydrated.value || pending.value) return
    reset()
    try {
      if (current.mode === 'confirm') await confirmOne.mutateAsync({ lineId: current.line.id, body: { proposal_id: proposal.id } })
      else await rejectOne.mutateAsync({ lineId: current.line.id, body: { proposal_id: proposal.id } })
    } catch (cause) {
      error.value = financeErrorMessage(cause, bankErrorKey, t)
    }
    deciding.value = null
  }

  async function confirmAll() {
    if (!hydrated.value || pending.value || !batchIds.value.length) return
    reset()
    try {
      const result = await confirmMany.mutateAsync({ id: statementId(), body: { proposal_ids: batchIds.value } })
      confirmedCount.value = result.confirmed.length
      failures.value = result.failed.map(item => ({
        proposalId: item.proposal_id,
        line: lines().find(line => line.id === item.line_id)?.payment_ref ?? String(item.line_id),
        message: bankErrorKey(item.code) ? t(bankErrorKey(item.code)!) : item.message,
      }))
    } catch (cause) {
      error.value = financeErrorMessage(cause, bankErrorKey, t)
    }
    confirmingAll.value = false
  }

  return reactive({ deciding, confirmingAll, error, failures, confirmedCount, pending, proposals, batchIds, hydrated, decide, confirmAll })
}

export type BankProposalDecisions = ReturnType<typeof useBankProposalDecisions>
