import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  CardFinishAnswerSchema,
  CardSetupSchema,
  StatementCardRemovedSchema,
  StatementInvoiceListSchema,
  StatementPaymentListSchema,
  StatementSchema,
  StatementSettledSchema,
  type CardFinish,
} from '@liwan/contracts'
import { statementAddressOf, type StatementAddress } from './paymentPay'

export const STATEMENT_PAGE_SIZE = 20

const statementApiPath = (address: StatementAddress) => `/api/v1/public/payments/statements/${address.id}`

export const statementKeys = {
  all: (address: StatementAddress | null) => ['payments', 'statement', address?.id ?? 0, address?.token ?? ''] as const,
  invoices: (address: StatementAddress | null, open: boolean, page: number) => [...statementKeys.all(address), 'invoices', { open, page }] as const,
  payments: (address: StatementAddress | null, page: number) => [...statementKeys.all(address), 'payments', { page }] as const,
}

/** The statement a portal page's address names, or null when it is malformed (the page then makes no request). */
export function useStatementAddress() {
  const route = useRoute()
  return computed(() => statementAddressOf(route.params.id, route.query.access_token))
}

/** The portal's head: who is owed, what is owed and the saved cards. Read with the access token and no session. */
export function useStatement(address: MaybeRefOrGetter<StatementAddress | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => statementKeys.all(toValue(address))),
    enabled: computed(() => toValue(address) !== null),
    queryFn: () => {
      const current = toValue(address)!
      return $api(statementApiPath(current), { query: { access_token: current.token }, schema: StatementSchema })
    },
    retry: false,
  })
}

const pageQuery = (address: StatementAddress, page: number) => ({ access_token: address.token, limit: STATEMENT_PAGE_SIZE, offset: (page - 1) * STATEMENT_PAGE_SIZE })

export function useStatementInvoices(address: MaybeRefOrGetter<StatementAddress>, open: MaybeRefOrGetter<boolean>, page: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => statementKeys.invoices(toValue(address), toValue(open), toValue(page))),
    placeholderData: keepPreviousData,
    queryFn: () => $api(`${statementApiPath(toValue(address))}/invoices`, {
      query: { ...pageQuery(toValue(address), toValue(page)), open: toValue(open) },
      schema: StatementInvoiceListSchema,
    }),
    retry: false,
  })
}

export function useStatementPayments(address: MaybeRefOrGetter<StatementAddress>, page: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => statementKeys.payments(toValue(address), toValue(page))),
    placeholderData: keepPreviousData,
    queryFn: () => $api(`${statementApiPath(toValue(address))}/payments`, {
      query: pageQuery(toValue(address), toValue(page)),
      schema: StatementPaymentListSchema,
    }),
    retry: false,
  })
}

/** Remove a saved card; the statement is read again whatever the answer, so the list tells the truth. */
export function useRemoveStatementCard(address: MaybeRefOrGetter<StatementAddress>) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (cardId: number) => $api(`${statementApiPath(toValue(address))}/cards/${cardId}/remove`, {
      method: 'POST', body: { access_token: toValue(address).token }, schema: StatementCardRemovedSchema,
    }),
    onSettled: () => qc.invalidateQueries({ queryKey: statementKeys.all(toValue(address)) }),
  })
}

/** Close an invoice the customer's credit covers, with that credit; the statement is read again whatever the answer. */
export function useSettleByCredit(address: MaybeRefOrGetter<StatementAddress>) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (invoiceId: number) => $api(`${statementApiPath(toValue(address))}/invoices/${invoiceId}/settlement`, {
      method: 'POST', body: { access_token: toValue(address).token }, schema: StatementSettledSchema,
    }),
    onSettled: () => qc.invalidateQueries({ queryKey: statementKeys.all(toValue(address)) }),
  })
}

/** The two card calls LiwanOS answers. Neither carries card data: the browser sends that to the gateway only. */
export function useStatementCardSetup() {
  const { $api } = useApi()
  return {
    begin: (address: StatementAddress, providerId: number) => $api(`${statementApiPath(address)}/card-setups`, {
      method: 'POST', body: { access_token: address.token, provider_id: providerId, consent: true }, schema: CardSetupSchema,
    }),
    finish: (address: StatementAddress, setup: Omit<CardFinish, 'access_token'>) => $api(`${statementApiPath(address)}/cards`, {
      method: 'POST', body: { access_token: address.token, ...setup }, schema: CardFinishAnswerSchema,
    }),
  }
}
