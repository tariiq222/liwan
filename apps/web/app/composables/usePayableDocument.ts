import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useMutation, useQuery } from '@tanstack/vue-query'
import type { ZodType } from 'zod'
import { PayableInvoiceSchema, PayableOrderSchema, PaymentRedirectSchema, StatementPayableInvoiceSchema, type PayDocumentKind, type PaymentOption } from '@liwan/contracts'
import { PAY_POLL_WINDOW_MS, payKindOf, payLinkOf, pollDelay, startBody, type PayableDocument, type PayTarget } from './paymentPay'

/** Where each kind of document lives under the public payments namespace, and the contract its read answers with. */
const DOCUMENTS: Readonly<Record<PayDocumentKind, { segment: string; schema: ZodType<PayableDocument> }>> = {
  invoice: { segment: 'invoices', schema: PayableInvoiceSchema },
  order: { segment: 'orders', schema: PayableOrderSchema },
}

const documentPath = (link: PayTarget) => link.kind === 'statement'
  ? `/api/v1/public/payments/statements/${link.id}/invoices/${link.invoiceId}`
  : `/api/v1/public/payments/${DOCUMENTS[link.kind].segment}/${link.id}`
/** A statement's invoice is the invoice it is; its read also carries the customer's credit. */
const documentKind = (link: PayTarget): PayDocumentKind => (link.kind === 'statement' ? 'invoice' : link.kind)
const documentSchema = (link: PayTarget): ZodType<PayableDocument> => (link.kind === 'statement' ? StatementPayableInvoiceSchema : DOCUMENTS[link.kind].schema)

export const payableDocumentKeys = {
  record: (link: PayTarget | null) => ['payments', 'pay', link?.kind ?? '', link?.id ?? 0, link?.kind === 'statement' ? link.invoiceId : 0, link?.token ?? ''] as const,
}

/**
 * The invoice or order a pay-page address names, read with its access token and no session. A malformed address makes no
 * request (`link` is null; `kind` is still the address's kind when it names a known one). With `settle`, the document is
 * re-read every few seconds for one minute while its payment is still being confirmed (the status page); `windowOpen` says
 * whether that minute is still running. A page whose address is not `/pay/<kind>/<id>` names its document with `target`
 * (an invoice of a statement portal).
 */
export function usePayableDocument(options: { settle?: boolean; target?: () => PayTarget | null } = {}) {
  const route = useRoute()
  const { $api } = useApi()
  const link = computed<PayTarget | null>(() => options.target ? options.target() : payLinkOf(route.params.kind, route.params.id, route.query.access_token))
  const kind = computed(() => options.target ? (link.value ? documentKind(link.value) : null) : payKindOf(route.params.kind))
  const windowOpen = ref(options.settle === true)
  let closing: ReturnType<typeof setTimeout> | undefined
  if (options.settle) {
    onMounted(() => { closing = setTimeout(() => { windowOpen.value = false }, PAY_POLL_WINDOW_MS) })
    onBeforeUnmount(() => clearTimeout(closing))
  }
  const query = useQuery({
    queryKey: computed(() => payableDocumentKeys.record(link.value)),
    enabled: computed(() => link.value !== null),
    queryFn: () => $api(documentPath(link.value!), { query: { access_token: link.value!.token }, schema: documentSchema(link.value!) }),
    retry: false,
    refetchInterval: current => pollDelay(current.state.data?.status, windowOpen.value, current.state.data?.last_attempt_failed ?? false),
  })
  return { kind, link, windowOpen, ...query }
}

/** Start a payment: the answer is the gateway page to open. A start never retries on its own. */
export function useStartPayment() {
  const { $api } = useApi()
  return useMutation({
    mutationFn: ({ link, option }: { link: PayTarget; option: PaymentOption }) =>
      $api(`${documentPath(link)}/transactions`, { method: 'POST', body: startBody(link, option), schema: PaymentRedirectSchema }),
  })
}
