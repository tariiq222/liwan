import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { refDebounced } from '@vueuse/core'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  FinanceJournalListSchema,
  FinancePaymentDetailSchema,
  FinancePaymentListSchema,
  FinancePaymentTransferResultSchema,
  FinancePaymentWithholdingPreviewSchema,
  type FinancePaymentAllocate,
  type FinancePaymentDetail,
  type FinancePaymentPatch,
  type FinancePaymentRegister,
  type FinancePaymentStandalone,
  type FinancePaymentTransfer,
  type FinancePaymentWithholdingPreview,
} from '@liwan/contracts'
import { financeInvoiceKeys } from './useFinanceInvoices'

export const financePaymentKeys = {
  all: ['finance', 'payments'] as const,
  list: (params: Record<string, unknown>) => ['finance', 'payments', 'list', params] as const,
  record: (id: number) => ['finance', 'payments', 'record', id] as const,
  journals: ['finance', 'journals', 'payment'] as const,
}

export function useFinancePayments(params: MaybeRefOrGetter<Record<string, unknown>>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financePaymentKeys.list(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api('/api/v1/finance/payments', { query: toValue(params), schema: FinancePaymentListSchema }),
  })
}

export function useFinancePayment(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financePaymentKeys.record(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: ({ queryKey, signal }) => $api(`/api/v1/finance/payments/${queryKey[3]}`, { signal, schema: FinancePaymentDetailSchema }),
  })
}

const PAYMENT_JOURNAL_TYPES = ['bank', 'cash', 'credit']

/** Bank, cash and card journals: the only ones a payment can be registered in. */
export function useFinancePaymentJournals(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: financePaymentKeys.journals,
    enabled: computed(() => toValue(enabled)),
    queryFn: async () => {
      const journals = await $api('/api/v1/finance/journals', { query: { limit: 200 }, schema: FinanceJournalListSchema })
      return journals.items.filter(journal => PAYMENT_JOURNAL_TYPES.includes(journal.type))
    },
  })
}

/**
 * What registering these documents would withhold, as the server calculates it (nothing is saved and no number is used):
 * the amounts and rows to show and the refusals the registration would meet now. `null` while the form is incomplete.
 * An answer belongs to exactly the body it was asked for: nothing is kept from a previous body, and a cached answer
 * is never reused, so `data` is either the answer for this body or absent.
 */
export function useFinancePaymentWithholdingPreview(body: MaybeRefOrGetter<FinancePaymentRegister | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => [...financePaymentKeys.all, 'withholding-preview', toValue(body)] as const),
    enabled: computed(() => toValue(enabled) && toValue(body) !== null),
    retry: false,
    gcTime: 0,
    staleTime: Number.POSITIVE_INFINITY,
    refetchOnWindowFocus: false,
    queryFn: ({ signal }) => $api('/api/v1/finance/payments/withholding-preview', { method: 'POST', body: toValue(body)!, signal, schema: FinancePaymentWithholdingPreviewSchema }),
  })
}

export type PaymentWithholdingState = 'off' | 'idle' | 'checking' | 'failed' | 'ready'

export interface PaymentWithholdingCheck {
  /**
   * `off`: nothing to check (a receipt, or a caller who cannot register). `idle`: the form is incomplete, so there is no body.
   * `checking`: the answer for the body on screen has not arrived. `failed`: it failed and needs a retry. `ready`: settled.
   */
  state: PaymentWithholdingState
  /** The answer for exactly the body on screen; null in every state but `ready`. */
  preview: FinancePaymentWithholdingPreview | null
  error: unknown
  /** True while registering must wait: the check is running, failed, or found a refusal. */
  blocksRegistration: boolean
  retry: () => void
}

const PREVIEW_DEBOUNCE_MS = 300
const sameBody = (a: FinancePaymentRegister | null, b: FinancePaymentRegister | null) => JSON.stringify(a) === JSON.stringify(b)

/**
 * The withholding check of a payment form. An outbound payment can be registered only with a settled preview of exactly
 * the body being sent: a delayed, failed or older answer never counts, and a failure needs a retry.
 */
export function useFinancePaymentWithholdingCheck(
  body: MaybeRefOrGetter<FinancePaymentRegister | null>,
  applies: MaybeRefOrGetter<boolean>,
  ready: MaybeRefOrGetter<boolean> = true,
) {
  const debounced = refDebounced(computed(() => toValue(body)), PREVIEW_DEBOUNCE_MS)
  const query = useFinancePaymentWithholdingPreview(debounced, () => toValue(ready) && toValue(applies))
  return computed<PaymentWithholdingCheck>(() => {
    const retry = () => { void query.refetch() }
    const none = { preview: null, error: null, blocksRegistration: false, retry }
    const waiting = { ...none, state: 'checking' as const, blocksRegistration: true }
    if (!toValue(applies)) return { ...none, state: 'off' }
    const current = toValue(body)
    if (current === null) return { ...none, state: 'idle' }
    if (!sameBody(debounced.value, current)) return waiting
    if (query.isFetching.value) return waiting
    if (query.isError.value) return { ...none, state: 'failed', error: query.error.value, blocksRegistration: true }
    if (query.data.value === undefined) return waiting
    return { ...none, state: 'ready', preview: query.data.value, blocksRegistration: query.data.value.blockers.length > 0 }
  })
}

function isPaymentDetail(value: unknown): value is FinancePaymentDetail {
  return typeof value === 'object' && value !== null && 'id' in value && 'intended_allocations' in value
}

function usePaymentWrite<T, R>(request: (input: T) => Promise<R>) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: request,
    // A payment changes the documents it pays: update cached record detail(s) and refresh lists from the server.
    onSuccess: (result) => {
      let pairedId: number | null = null
      let cheque = false
      if (isPaymentDetail(result)) {
        qc.setQueryData(financePaymentKeys.record(result.id), result)
        pairedId = result.paired_payment?.id ?? null
        cheque = result.is_cheque
      } else if (typeof result === 'object' && result !== null && 'outbound' in result && 'inbound' in result) {
        const pair = result as { outbound: FinancePaymentDetail; inbound: FinancePaymentDetail }
        qc.setQueryData(financePaymentKeys.record(pair.outbound.id), pair.outbound)
        qc.setQueryData(financePaymentKeys.record(pair.inbound.id), pair.inbound)
      }
      return Promise.all([
        qc.invalidateQueries({ queryKey: financePaymentKeys.all, predicate: q => q.queryKey[2] !== 'record' }),
        ...(pairedId !== null ? [qc.invalidateQueries({ queryKey: financePaymentKeys.record(pairedId) })] : []),
        ...(cheque ? [qc.invalidateQueries({ queryKey: ['finance', 'cheques'] })] : []),
        qc.invalidateQueries({ queryKey: financeInvoiceKeys.all }),
      ])
    },
  })
}

export function useRegisterFinancePayment() {
  const { $api } = useApi()
  return usePaymentWrite((body: FinancePaymentRegister) => $api('/api/v1/finance/payments', { method: 'POST', body, schema: FinancePaymentDetailSchema }))
}

export function useFinancePaymentTransition() {
  const { $api } = useApi()
  return usePaymentWrite(({ id, action }: { id: number; action: 'cancel' | 'reset-to-draft' }) =>
    $api(`/api/v1/finance/payments/${id}/${action}`, { method: 'POST', body: {}, schema: FinancePaymentDetailSchema }))
}

/** The key stays with the form instance, so a retry after a lost answer replays the first request instead of booking a second payment. */
export function useCreateStandalonePayment() {
  const { $api } = useApi()
  const key = crypto.randomUUID()
  return usePaymentWrite((body: FinancePaymentStandalone) =>
    $api('/api/v1/finance/payments/standalone', { method: 'POST', body, headers: { 'Idempotency-Key': key }, schema: FinancePaymentDetailSchema }))
}

/** Money between two bank or cash journals: the answer holds both legs in their actual state (draft or posted). */
export function useCreateFinanceTransfer() {
  const { $api } = useApi()
  const key = crypto.randomUUID()
  return usePaymentWrite((body: FinancePaymentTransfer) =>
    $api('/api/v1/finance/payments/transfer', { method: 'POST', body, headers: { 'Idempotency-Key': key }, schema: FinancePaymentTransferResultSchema }))
}

export function useFinancePaymentPost() {
  const { $api } = useApi()
  return usePaymentWrite((id: number) => $api(`/api/v1/finance/payments/${id}/post`, { method: 'POST', body: {}, schema: FinancePaymentDetailSchema }))
}

export function useFinancePaymentAllocate() {
  const { $api } = useApi()
  return usePaymentWrite(({ id, body }: { id: number; body: FinancePaymentAllocate }) =>
    $api(`/api/v1/finance/payments/${id}/allocate`, { method: 'POST', body, schema: FinancePaymentDetailSchema }))
}

export function useFinancePaymentUnallocate() {
  const { $api } = useApi()
  return usePaymentWrite((id: number) => $api(`/api/v1/finance/payments/${id}/unallocate`, { method: 'POST', body: {}, schema: FinancePaymentDetailSchema }))
}

/** Edits a draft payment (for example after a reset to draft): amount, date, journal and memo. */
export function usePatchFinancePayment() {
  const { $api } = useApi()
  return usePaymentWrite(({ id, body }: { id: number; body: FinancePaymentPatch }) =>
    $api(`/api/v1/finance/payments/${id}`, { method: 'PATCH', body, schema: FinancePaymentDetailSchema }))
}
