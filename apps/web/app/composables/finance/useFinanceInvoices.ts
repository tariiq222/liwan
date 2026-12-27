import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { useMutation, useQueries, useQuery, useQueryClient, keepPreviousData } from '@tanstack/vue-query'
import {
  FinanceInvoiceDetailSchema,
  FinanceInvoiceListSchema,
  FinanceInvoicePostSchema,
  FinanceInvoiceTaxPreviewSchema,
  FinancePartnerListSchema,
  FinanceZatcaSubmissionSchema,
  type FinanceCreditNoteCreate,
  type FinanceDebitNoteCreate,
  type FinanceInvoiceCreate,
  type FinanceInvoiceDetail,
  type FinanceInvoicePatch,
  type FinanceInvoicePost,
  type FinanceInvoiceSend,
  type FinanceInvoiceTaxPreviewRequest,
} from '@liwan/contracts'
import type { InvoiceListParams } from '@/components/finance/invoices/invoiceListParams'
import { financeSetupScopeToken } from './financeFiscalSetup'
import { useFinanceSetupScope } from './useFinanceSetup'

export const financeInvoiceKeys = {
  all: ['finance', 'invoices'] as const,
  list: (params: InvoiceListParams) => ['finance', 'invoices', 'list', params] as const,
  record: (id: number) => ['finance', 'invoices', 'record', id] as const,
  partners: (kind: PartnerPickerKind, q: string) => ['finance', 'partners', 'picker', kind, q] as const,
  taxPreview: (scope: string, body: FinanceInvoiceTaxPreviewRequest | null) => ['finance', 'invoices', 'tax-preview', scope, body] as const,
}

export type PartnerPickerKind = 'customer' | 'vendor' | 'any'

/** One page of documents; the KPI counts come from the filtered summary endpoint. */
export function useFinanceInvoiceList(params: MaybeRefOrGetter<InvoiceListParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeInvoiceKeys.list(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: ({ queryKey, signal }) => $api('/api/v1/finance/invoices', { query: { ...queryKey[3] }, signal, schema: FinanceInvoiceListSchema }),
  })
}

export function useFinanceInvoice(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeInvoiceKeys.record(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: ({ queryKey, signal }) => $api(`/api/v1/finance/invoices/${queryKey[3]}`, { signal, schema: FinanceInvoiceDetailSchema }),
  })
}

/** Several documents by id (the register-payment link carries ids): each is its own cached record. */
export function useFinanceInvoicesByIds(ids: MaybeRefOrGetter<readonly number[]>) {
  const { $api } = useApi()
  return useQueries({
    queries: computed(() => toValue(ids).map(id => ({
      queryKey: financeInvoiceKeys.record(id),
      queryFn: ({ signal }: { signal: AbortSignal }) => $api(`/api/v1/finance/invoices/${id}`, { signal, schema: FinanceInvoiceDetailSchema }),
    }))),
    combine: results => ({
      records: results.flatMap(result => result.data ? [result.data] : []),
      pending: results.some(result => result.isPending),
      error: results.find(result => result.error)?.error ?? null,
      /** Asks again for the documents whose request failed. */
      retry: () => { for (const result of results) if (result.error) void result.refetch() },
    }),
  })
}

/** Partners for a picker: customers or vendors only, matched by the typed text. */
export function useFinancePartnerOptions(kind: MaybeRefOrGetter<PartnerPickerKind>, q: MaybeRefOrGetter<string>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeInvoiceKeys.partners(toValue(kind), toValue(q).trim())),
    placeholderData: keepPreviousData,
    queryFn: ({ queryKey, signal }) => {
      const partnerKind = queryKey[3]
      return $api('/api/v1/finance/partners', {
        query: { ...(partnerKind === 'any' ? {} : { kind: partnerKind }), q: queryKey[4] || undefined, limit: 50 },
        signal,
        schema: FinancePartnerListSchema,
      })
    },
  })
}

/** Posted documents with something left to pay, for the payment form's own picker. */
export function useFinanceOpenInvoices(q: MaybeRefOrGetter<string>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => ['finance', 'invoices', 'open', toValue(q).trim()] as const),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: ({ queryKey, signal }) => $api('/api/v1/finance/invoices', { query: { state: 'posted', q: queryKey[3] || undefined, limit: 50 }, signal, schema: FinanceInvoiceListSchema }),
  })
}

/**
 * Every posted document of one partner, page after page until `total`: the list route filters by partner and state but
 * not by currency or by what is left to pay, so a caller that narrows by those needs all of them.
 */
export function useFinancePartnerPostedInvoices(partnerId: MaybeRefOrGetter<number | undefined>, q: MaybeRefOrGetter<string>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => ['finance', 'invoices', 'partner-posted', toValue(partnerId), toValue(q).trim()] as const),
    enabled: computed(() => !!toValue(partnerId)),
    queryFn: async ({ queryKey, signal }) => {
      const query = { partner_id: queryKey[3], state: 'posted', q: queryKey[4] || undefined, limit: 200 }
      let page = await $api('/api/v1/finance/invoices', { query: { ...query, offset: 0 }, signal, schema: FinanceInvoiceListSchema })
      const items = [...page.items]
      while (page.items.length && items.length < page.total) {
        page = await $api('/api/v1/finance/invoices', { query: { ...query, offset: items.length }, signal, schema: FinanceInvoiceListSchema })
        items.push(...page.items)
      }
      return { items, total: page.total }
    },
    // After queryFn on purpose: the data type is inferred from what queryFn returns, and these untyped parameters would fix it first.
    placeholderData: (previous, previousQuery) => previousQuery?.queryKey[3] === toValue(partnerId) ? previous : undefined,
  })
}

type InvoiceWriteAnswer = FinanceInvoiceDetail | FinanceInvoicePost

/** The detail alone: action-only warnings never enter the record cache, so a later read of the invoice cannot inherit them. */
function withoutWarnings(answer: InvoiceWriteAnswer): FinanceInvoiceDetail {
  if (!('warnings' in answer)) return answer
  const { warnings: _warnings, ...detail } = answer
  return detail
}

/** The company and user a write, or its retry key, belongs to. */
function identityKey(me: ReturnType<typeof useMe>['me']['value']): string {
  return me ? `${me.company.id}:${me.id}` : 'anonymous'
}

function useInvoiceWrite<T, Answer extends InvoiceWriteAnswer = FinanceInvoiceDetail>(request: (input: T) => Promise<Answer>, sourceId?: (input: T) => number) {
  const qc = useQueryClient()
  const { me } = useMe()
  return useMutation({
    mutationFn: request,
    onMutate: () => identityKey(me.value),
    onSuccess: (answer, input, owner) => {
      if (owner !== undefined && owner !== identityKey(me.value)) return
      const detail = withoutWarnings(answer)
      void qc.cancelQueries({ queryKey: financeInvoiceKeys.record(detail.id) })
      qc.setQueryData(financeInvoiceKeys.record(detail.id), detail)
      // Save completion follows the committed response; background reads cannot delay navigation.
      void qc.invalidateQueries({ queryKey: financeInvoiceKeys.all, predicate: q => q.queryKey[2] !== 'record' })
      const source = sourceId?.(input)
      if (source && source !== detail.id) void qc.invalidateQueries({ queryKey: financeInvoiceKeys.record(source) })
    },
  })
}

/**
 * Live non-persisting tax preview computed by the server's fiscal-position and Saudi import VAT resolver. `data` is the answer
 * for exactly this request or absent: a previous request's answer is never kept (the editor keeps its own prompt control).
 */
export function useFinanceInvoiceTaxPreview(
  body: MaybeRefOrGetter<FinanceInvoiceTaxPreviewRequest | null>,
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { $api } = useApi()
  const { scope } = useFinanceSetupScope()
  const payload = computed(() => toValue(body))
  const token = computed(() => (scope.value ? financeSetupScopeToken(scope.value) : 'none'))
  return useQuery({
    queryKey: computed(() => financeInvoiceKeys.taxPreview(token.value, payload.value)),
    enabled: computed(() => toValue(enabled) && scope.value !== null && payload.value !== null),
    retry: false,
    queryFn: ({ signal }) => $api('/api/v1/finance/invoices/tax-preview', {
      method: 'POST',
      body: payload.value!,
      signal,
      schema: FinanceInvoiceTaxPreviewSchema,
    }),
  })
}

export function useCreateFinanceInvoice() {
  const { $api } = useApi()
  return useInvoiceWrite((body: FinanceInvoiceCreate) => $api('/api/v1/finance/invoices', { method: 'POST', body, schema: FinanceInvoiceDetailSchema }))
}

export function usePatchFinanceInvoice() {
  const { $api } = useApi()
  return useInvoiceWrite(({ id, body }: { id: number; body: FinanceInvoicePatch }) => $api(`/api/v1/finance/invoices/${id}`, { method: 'PATCH', body, schema: FinanceInvoiceDetailSchema }))
}

export function useDeleteFinanceInvoice() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api(`/api/v1/finance/invoices/${id}`, { method: 'DELETE' }),
    onSuccess: (_answer, id) => {
      qc.removeQueries({ queryKey: financeInvoiceKeys.record(id) })
      void qc.invalidateQueries({ queryKey: financeInvoiceKeys.all, predicate: q => q.queryKey[2] !== 'record' })
    },
  })
}

/** Mails the document to its customer; the answer is the record with the mail's new state. */
export function useSendFinanceInvoice() {
  const { $api } = useApi()
  return useInvoiceWrite(({ id, resend }: { id: number; resend: boolean }) => {
    const body: FinanceInvoiceSend = resend ? { resend } : {}
    return $api(`/api/v1/finance/invoices/${id}/send`, { method: 'POST', body, schema: FinanceInvoiceDetailSchema })
  })
}

export type FinanceInvoiceTransition = 'post' | 'cancel' | 'reset-to-draft'

export function useFinanceInvoiceTransition() {
  const { $api } = useApi()
  // Only posting a customer invoice carries an action warning (`warnings: ['credit_limit_exceeded']` when the
  // credit limit is exceeded); credit notes, cancels and resets return the plain detail.
  return useInvoiceWrite<{ id: number; action: FinanceInvoiceTransition }, FinanceInvoicePost>(async ({ id, action }) => {
    if (action === 'post') {
      return $api(`/api/v1/finance/invoices/${id}/post`, { method: 'POST', body: {}, schema: FinanceInvoicePostSchema })
    }
    const detail = await $api(`/api/v1/finance/invoices/${id}/${action}`, { method: 'POST', body: {}, schema: FinanceInvoiceDetailSchema })
    return { ...detail, warnings: [] }
  })
}

/** A reused record page retains retries only for the same source, body and identity. */
function useNoteRetryKey() {
  const { me } = useMe()
  let intent = ''
  let key = ''
  return (id: number, body: FinanceCreditNoteCreate | FinanceDebitNoteCreate) => {
    const next = JSON.stringify([identityKey(me.value), id, Object.entries(body).sort(([a], [b]) => a.localeCompare(b))])
    if (next !== intent) {
      intent = next
      key = crypto.randomUUID()
    }
    return key
  }
}

export function useCreateFinanceDebitNote() {
  const { $api } = useApi()
  const retryKey = useNoteRetryKey()
  return useInvoiceWrite(({ id, body }: { id: number; body: FinanceDebitNoteCreate }) =>
    $api(`/api/v1/finance/invoices/${id}/debit-note`, { method: 'POST', body, headers: { 'Idempotency-Key': retryKey(id, body) }, schema: FinanceInvoiceDetailSchema }), input => input.id)
}

export function useCreateFinanceCreditNote() {
  const { $api } = useApi()
  const retryKey = useNoteRetryKey()
  return useInvoiceWrite(({ id, body }: { id: number; body: FinanceCreditNoteCreate }) =>
    $api(`/api/v1/finance/invoices/${id}/credit-note`, { method: 'POST', body, headers: { 'Idempotency-Key': retryKey(id, body) }, schema: FinanceInvoiceDetailSchema }), input => input.id)
}

/**
 * The submission answer is a committed state even when ZATCA says no: the caller reads the record again either way. A retry
 * carries a key naming the invoice and the retries already made, so a press repeated after a lost answer replays the first
 * answer while the next real retry (a higher count) is a new request.
 */
export function useFinanceZatcaSubmit() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, retry, retryCount }: { id: number; retry: boolean; retryCount: number }) =>
      $api(`/api/v1/finance/invoices/${id}/zatca/${retry ? 'retry' : 'submit'}`, {
        method: 'POST',
        body: {},
        ...(retry ? { headers: { 'Idempotency-Key': `zatca-retry-${id}-${retryCount}` } } : {}),
        schema: FinanceZatcaSubmissionSchema,
      }),
    onSettled: () => qc.invalidateQueries({ queryKey: financeInvoiceKeys.all }),
  })
}
