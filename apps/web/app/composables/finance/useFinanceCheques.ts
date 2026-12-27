import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  FinanceChequeDepositDetailSchema,
  FinanceChequeDepositListSchema,
  FinanceChequeDetailSchema,
  FinanceChequeListSchema,
  FinanceChequeSummarySchema,
  FinanceJournalSchema,
  type FinanceChequeBounce,
  type FinanceChequeCreate,
  type FinanceChequeDepositCreate,
  type FinanceChequeDepositPatch,
  type FinanceChequeMarkPrinted,
  type FinanceChequePatch,
} from '@liwan/contracts'
import { financeInvoiceKeys } from './useFinanceInvoices'
import { financePartnerCreditLimitKeys } from './useFinancePartnerCreditLimit'
import { financePaymentKeys } from './useFinancePayments'
import { financeRecordKeys } from './useFinanceRecords'

export const financeChequeKeys = {
  all: ['finance', 'cheques'] as const,
  list: (params: Record<string, unknown>) => ['finance', 'cheques', 'list', params] as const,
  record: (id: number) => ['finance', 'cheques', 'record', id] as const,
  summary: (params: Record<string, unknown>) => ['finance', 'cheques', 'summary', params] as const,
  deposits: ['finance', 'cheques', 'deposits'] as const,
  depositList: (params: Record<string, unknown>) => ['finance', 'cheques', 'deposits', 'list', params] as const,
  deposit: (id: number) => ['finance', 'cheques', 'deposits', 'record', id] as const,
  eligible: (params: Record<string, unknown>) => ['finance', 'cheques', 'deposits', 'eligible', params] as const,
}

function refreshCheques(qc: ReturnType<typeof useQueryClient>, keep?: (key: readonly unknown[]) => boolean) {
  return Promise.all([
    qc.invalidateQueries({ queryKey: financeChequeKeys.all, ...(keep ? { predicate: q => !keep(q.queryKey) } : {}) }),
    qc.invalidateQueries({ queryKey: financePaymentKeys.all }),
    qc.invalidateQueries({ queryKey: financeInvoiceKeys.all }),
    // A received, deposited, returned or cancelled cheque moves the uncollected cheque amount a partner's credit page shows.
    qc.invalidateQueries({ queryKey: financePartnerCreditLimitKeys.all }),
  ])
}

export function useFinanceCheques(params: MaybeRefOrGetter<Record<string, unknown>>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeChequeKeys.list(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api('/api/v1/finance/cheques', { query: toValue(params), schema: FinanceChequeListSchema }),
  })
}

export function useFinanceCheque(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeChequeKeys.record(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: ({ queryKey, signal }) => $api(`/api/v1/finance/cheques/${queryKey[3]}`, { signal, schema: FinanceChequeDetailSchema }),
  })
}

export function useFinanceChequeSummary(params: MaybeRefOrGetter<Record<string, unknown>>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeChequeKeys.summary(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    queryFn: () => $api('/api/v1/finance/cheques/summary', { query: toValue(params), schema: FinanceChequeSummarySchema }),
  })
}

function useChequeWrite<T, R>(request: (input: T) => Promise<R>) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: request,
    onSuccess: (result) => {
      const updatedId = typeof result === 'object' && result !== null && 'id' in result && 'cheque_status' in result
        ? Number(result.id)
        : null
      if (updatedId !== null) {
        qc.setQueryData(financeChequeKeys.record(updatedId), result)
      }
      return refreshCheques(qc, updatedId !== null ? key => key[2] === 'record' && key[3] === updatedId : undefined)
    },
  })
}

export function useCreateFinanceCheque() {
  const { $api } = useApi()
  const key = crypto.randomUUID()
  return useChequeWrite((body: FinanceChequeCreate) =>
    $api('/api/v1/finance/cheques', { method: 'POST', body, headers: { 'Idempotency-Key': key }, schema: FinanceChequeDetailSchema }))
}

export function usePatchFinanceCheque() {
  const { $api } = useApi()
  return useChequeWrite(({ id, body }: { id: number; body: FinanceChequePatch }) =>
    $api(`/api/v1/finance/cheques/${id}`, { method: 'PATCH', body, schema: FinanceChequeDetailSchema }))
}

export function useFinanceChequeAction() {
  const { $api } = useApi()
  return useChequeWrite(({ id, action }: { id: number; action: 'post' | 'cancel' | 'reset-to-draft' }) =>
    $api(`/api/v1/finance/cheques/${id}/${action}`, { method: 'POST', body: {}, schema: FinanceChequeDetailSchema }))
}

export function useFinanceChequeBounce() {
  const { $api } = useApi()
  return useChequeWrite(({ id, body }: { id: number; body: FinanceChequeBounce }) =>
    $api(`/api/v1/finance/cheques/${id}/bounce`, { method: 'POST', body, schema: FinanceChequeDetailSchema }))
}

export function useFinanceChequeMarkPrinted() {
  const { $api } = useApi()
  return useChequeWrite(({ id, body }: { id: number; body: FinanceChequeMarkPrinted }) =>
    $api(`/api/v1/finance/cheques/${id}/mark-printed`, { method: 'POST', body, schema: FinanceChequeDetailSchema }))
}

export function useFinanceChequeDeposits(params: MaybeRefOrGetter<Record<string, unknown>>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeChequeKeys.depositList(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api('/api/v1/finance/cheques/deposits', { query: toValue(params), schema: FinanceChequeDepositListSchema }),
  })
}

export function useFinanceChequeDeposit(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeChequeKeys.deposit(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: ({ queryKey, signal }) => $api(`/api/v1/finance/cheques/deposits/${queryKey[4]}`, { signal, schema: FinanceChequeDepositDetailSchema }),
  })
}

export function useEligibleDepositCheques(params: MaybeRefOrGetter<{ journal_id: number | null; deposit_date: string | null }>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeChequeKeys.eligible(toValue(params))),
    enabled: computed(() => {
      const value = toValue(params)
      return toValue(enabled) && !!value.journal_id && !!value.deposit_date
    }),
    queryFn: async ({ queryKey, signal }) => {
      // Capture the selection before the first await: later pages must belong to this query's owner.
      const { journal_id, deposit_date } = queryKey[4]
      const page = (offset: number) => $api('/api/v1/finance/cheques/deposits/eligible', {
        query: { journal_id, deposit_date, limit: 200, offset },
        signal,
        schema: FinanceChequeListSchema,
      })
      let result = await page(0)
      const items = [...result.items]
      while (items.length < result.total && result.items.length > 0) {
        result = await page(items.length)
        items.push(...result.items)
      }
      return { items, total: result.total }
    },
  })
}

function useDepositWrite<T, R>(request: (input: T) => Promise<R>) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: request,
    onSuccess: (result) => {
      const updatedId = typeof result === 'object' && result !== null && 'id' in result && 'bank_journal' in result
        ? Number(result.id)
        : null
      if (updatedId !== null) {
        qc.setQueryData(financeChequeKeys.deposit(updatedId), result)
      }
      return refreshCheques(qc, updatedId !== null ? key => key[2] === 'deposits' && key[3] === 'record' && key[4] === updatedId : undefined)
    },
  })
}

export function useCreateFinanceChequeDeposit() {
  const { $api } = useApi()
  const key = crypto.randomUUID()
  return useDepositWrite((body: FinanceChequeDepositCreate) =>
    $api('/api/v1/finance/cheques/deposits', { method: 'POST', body, headers: { 'Idempotency-Key': key }, schema: FinanceChequeDepositDetailSchema }))
}

export function usePatchFinanceChequeDeposit() {
  const { $api } = useApi()
  return useDepositWrite(({ id, body }: { id: number; body: FinanceChequeDepositPatch }) =>
    $api(`/api/v1/finance/cheques/deposits/${id}`, { method: 'PATCH', body, schema: FinanceChequeDepositDetailSchema }))
}

export function useDeleteFinanceChequeDeposit() {
  const { $api } = useApi()
  return useDepositWrite((id: number) => $api(`/api/v1/finance/cheques/deposits/${id}`, { method: 'DELETE' }))
}

export function useFinanceChequeDepositAction() {
  const { $api } = useApi()
  return useDepositWrite(({ id, action }: { id: number; action: 'validate' | 'reset-to-draft' }) =>
    $api(`/api/v1/finance/cheques/deposits/${id}/${action}`, { method: 'POST', body: {}, schema: FinanceChequeDepositDetailSchema }))
}

export function useSetupChequeJournal() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => $api('/api/v1/finance/cheques/setup-journal', { method: 'POST', body: {}, schema: FinanceJournalSchema }),
    // The helper creates a transit account and a check journal: refresh the cheques screens, pickers and setup lists.
    onSuccess: () => Promise.all([
      qc.invalidateQueries({ queryKey: financeChequeKeys.all }),
      qc.invalidateQueries({ queryKey: ['finance', 'journals'] }),
      qc.invalidateQueries({ queryKey: ['finance', 'accounts'] }),
      qc.invalidateQueries({ queryKey: financeRecordKeys.resource('journals') }),
      qc.invalidateQueries({ queryKey: financeRecordKeys.resource('accounts') }),
    ]),
  })
}
