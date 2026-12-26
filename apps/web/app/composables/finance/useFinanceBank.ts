import { useFinanceCreateRequest } from './useFinanceCreateRequest'
import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  FinanceBankAutoReconcileSchema,
  FinanceBankImportPreviewSchema,
  FinanceBankImportResultSchema,
  FinanceBankImportReadSchema,
  FinanceBankLineSchema,
  FinanceBankProposalsBatchConfirmResultSchema,
  FinanceBankReconcilePreviewSchema,
  FinanceBankStatementDetailSchema,
  FinanceBankStatementListSchema,
  FinanceJournalListSchema,
  FinanceReconcileProposalListSchema,
  type FinanceJournal,
  type FinanceBankImport,
  type FinanceBankProposalConfirm,
  type FinanceBankProposalReject,
  type FinanceBankProposalsBatchConfirm,
  type FinanceBankReconcile,
  type FinanceBankStatementPatch,
  type FinanceBankStatementCreate,
} from '@liwan/contracts'
import { ApiError } from '../useApi'
import type { BankListParams } from '@/components/finance/bank/bankListParams'
import { financeInvoiceKeys } from './useFinanceInvoices'
import { financePartnerCreditLimitKeys } from './useFinancePartnerCreditLimit'

export const financeBankKeys = {
  all: ['finance', 'bank'] as const,
  list: (params: BankListParams) => ['finance', 'bank', 'list', params] as const,
  record: (id: number) => ['finance', 'bank', 'record', id] as const,
  proposals: (lineId: number) => ['finance', 'bank', 'proposals', lineId] as const,
  preview: (lineId: number, body: FinanceBankReconcile | null) => ['finance', 'bank', 'preview', lineId, body] as const,
  journals: ['finance', 'bank', 'journals'] as const,
}

const PROPOSALS_LIMIT = 100

/** One page of statements; the KPI tiles ask for the same list with `limit=1` and read only its total. */
export function useFinanceBankStatements(params: MaybeRefOrGetter<BankListParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeBankKeys.list(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api('/api/v1/finance/bank-statements', { query: { ...toValue(params) }, schema: FinanceBankStatementListSchema }),
  })
}

export function useFinanceBankStatement(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeBankKeys.record(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: () => $api(`/api/v1/finance/bank-statements/${toValue(id)}`, { schema: FinanceBankStatementDetailSchema }),
  })
}

/** The open items a statement line could be matched with, exact matches first. */
export function useFinanceReconcileProposals(lineId: MaybeRefOrGetter<number | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeBankKeys.proposals(toValue(lineId) ?? 0)),
    enabled: computed(() => !!toValue(lineId) && toValue(enabled)),
    queryFn: () => $api(`/api/v1/finance/bank-statement-lines/${toValue(lineId)}/reconcile-proposals`, { query: { limit: PROPOSALS_LIMIT }, schema: FinanceReconcileProposalListSchema }),
  })
}

/**
 * What reconciling the line with `body` would book, as the server computes it with the booking's own code (it writes nothing).
 * One answer per body: an answer is never shown for another body, and every bank write refreshes it.
 */
export function useFinanceReconcilePreview(lineId: MaybeRefOrGetter<number | null>, body: MaybeRefOrGetter<FinanceBankReconcile | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeBankKeys.preview(toValue(lineId) ?? 0, toValue(body))),
    enabled: computed(() => !!toValue(lineId) && !!toValue(body) && toValue(enabled)),
    retry: false,
    queryFn: () => $api(`/api/v1/finance/bank-statement-lines/${toValue(lineId)}/reconcile-preview`, { method: 'POST', body: toValue(body)!, schema: FinanceBankReconcilePreviewSchema }),
  })
}

/** Statements record bank activity or a cash count, using every available journal of either type. */
export function useFinanceBankJournals(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: financeBankKeys.journals,
    enabled: computed(() => toValue(enabled)),
    queryFn: async ({ signal }) => {
      const groups = await Promise.all((['bank', 'cash'] as const).map(async type => {
        const items: FinanceJournal[] = []
        let total = 0
        do {
          const page = await $api('/api/v1/finance/journals', { query: { type, limit: 200, offset: items.length }, signal, schema: FinanceJournalListSchema })
          total = page.total
          items.push(...page.items)
          if (!page.items.length) break
        } while (items.length < total)
        return items
      }))
      const items = groups.flat()
      return { items, total: items.length }
    },
  })
}


/** Decisions on a proposal the rule may have outlived (the rule was edited or archived, which removes its proposals). */
const refusedAsStale = (error: unknown) => error instanceof ApiError && (error.status === 409 || error.status === 422)

function useBankWrite<T, R>(request: (input: T) => Promise<R>, options: { refreshOnRefusal?: boolean } = {}) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: request,
    // A refused decision shows the server's current proposals, so the dead one is not offered again.
    onError: (error) => options.refreshOnRefusal && refusedAsStale(error) ? qc.invalidateQueries({ queryKey: financeBankKeys.all }) : undefined,
    // A write waits for the server: every statement, proposal list and the open items of the documents refresh from the answer.
    onSuccess: () => Promise.all([
      qc.invalidateQueries({ queryKey: financeBankKeys.all }),
      qc.invalidateQueries({ queryKey: financeInvoiceKeys.all }),
      // Matching a deposit at the bank clears its cheques, which leave the credit exposure.
      qc.invalidateQueries({ queryKey: financePartnerCreditLimitKeys.all }),
    ]),
  })
}

export function useCreateFinanceBankStatement() {
  const { $api } = useApi()
  return useBankWrite(useFinanceCreateRequest((body: FinanceBankStatementCreate, key) =>
    $api('/api/v1/finance/bank-statements', { method: 'POST', body, headers: { 'Idempotency-Key': key }, schema: FinanceBankStatementDetailSchema })))
}

export function useReconcileFinanceBankLine() {
  const { $api } = useApi()
  return useBankWrite(({ lineId, body }: { lineId: number; body: FinanceBankReconcile }) =>
    $api(`/api/v1/finance/bank-statement-lines/${lineId}/reconcile`, { method: 'POST', body, schema: FinanceBankLineSchema }))
}

/** Reads the file and writes nothing: a CSV file answers its columns, an OFX or CAMT file the lines the import would create. */
export function useFinanceBankImportRead() {
  const { $api } = useApi()
  return useMutation({ mutationFn: (body: Record<string, unknown>) => $api('/api/v1/finance/bank-statements/import/preview', { method: 'POST', body, schema: FinanceBankImportReadSchema }) })
}

/** The lines a mapped CSV file would create. */
export function useFinanceBankImportPreview() {
  const { $api } = useApi()
  return useMutation({ mutationFn: (body: Record<string, unknown>) => $api('/api/v1/finance/bank-statements/import/preview', { method: 'POST', body, schema: FinanceBankImportPreviewSchema }) })
}

/** The key stays with the form instance: saving again after a lost answer replays the first import instead of doubling it. */
export function useImportFinanceBankStatement() {
  const { $api } = useApi()
  const key = crypto.randomUUID()
  return useBankWrite((body: FinanceBankImport) =>
    $api('/api/v1/finance/bank-statements/import', { method: 'POST', body, headers: { 'Idempotency-Key': key }, schema: FinanceBankImportResultSchema }))
}

export function useUnreconcileFinanceBankLine() {
  const { $api } = useApi()
  return useBankWrite((lineId: number) => $api(`/api/v1/finance/bank-statement-lines/${lineId}/unreconcile`, { method: 'POST', body: {}, schema: FinanceBankLineSchema }))
}

/** Without `apply` the answer is only what would be matched; with it the certain matches are written. */
export function useAutoReconcileFinanceBankStatement() {
  const { $api } = useApi()
  return useBankWrite(({ id, apply }: { id: number; apply: boolean }) =>
    $api(`/api/v1/finance/bank-statements/${id}/auto-reconcile`, { method: 'POST', body: { apply }, schema: FinanceBankAutoReconcileSchema }))
}

/** Books the rule proposed for a line and reconciles it; the answer is the line as it is now. */
export function useConfirmFinanceBankProposal() {
  const { $api } = useApi()
  return useBankWrite(({ lineId, body }: { lineId: number; body: FinanceBankProposalConfirm }) =>
    $api(`/api/v1/finance/bank-statement-lines/${lineId}/proposal/confirm`, { method: 'POST', body, schema: FinanceBankLineSchema }), { refreshOnRefusal: true })
}

/** Turns a proposal down: the rule is not proposed on that line again and the line stays open. */
export function useRejectFinanceBankProposal() {
  const { $api } = useApi()
  return useBankWrite(({ lineId, body }: { lineId: number; body: FinanceBankProposalReject }) =>
    $api(`/api/v1/finance/bank-statement-lines/${lineId}/proposal/reject`, { method: 'POST', body, schema: FinanceBankLineSchema }), { refreshOnRefusal: true })
}

/** Confirms up to 200 proposals of a statement, each in its own step: the answer names the lines booked and each refusal. */
export function useConfirmFinanceBankProposals() {
  const { $api } = useApi()
  return useBankWrite(({ id, body }: { id: number; body: FinanceBankProposalsBatchConfirm }) =>
    $api(`/api/v1/finance/bank-statements/${id}/proposals/confirm`, { method: 'POST', body, schema: FinanceBankProposalsBatchConfirmResultSchema }), { refreshOnRefusal: true })
}

/** Corrects the name and the balances of a statement; the lines are not edited here. */
export function usePatchFinanceBankStatement() {
  const { $api } = useApi()
  return useBankWrite(({ id, body }: { id: number; body: FinanceBankStatementPatch }) =>
    $api(`/api/v1/finance/bank-statements/${id}`, { method: 'PATCH', body, schema: FinanceBankStatementDetailSchema }))
}

/** Removes a statement none of whose lines is reconciled. */
export function useDeleteFinanceBankStatement() {
  const { $api } = useApi()
  return useBankWrite((id: number) => $api(`/api/v1/finance/bank-statements/${id}`, { method: 'DELETE' }))
}
