import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  FinanceCurrencyListSchema,
  FinanceCurrencyRateListSchema,
  FinanceCurrencyRateSchema,
  FinanceCurrencySchema,
  type CurrencyRateCreate,
  type CurrencyRateUpdate,
  type FinanceCurrencyPatch,
} from '@liwan/contracts'
import { financeFxKeys } from './useFinanceFxRevaluations'

/** The filters `GET /finance/currencies/<code>/rates` takes: an inclusive day range and one page. */
export interface CurrencyRateListParams {
  date_from?: string
  date_to?: string
  limit: number
  offset: number
}

export const financeCurrencyKeys = {
  all: ['finance', 'currency'] as const,
  list: (active: boolean | null) => ['finance', 'currency', 'list', active ?? 'all'] as const,
  rates: (code: string, params: CurrencyRateListParams) => ['finance', 'currency', 'rates', code, params] as const,
}

/** Every currency of the root company (`active` null), or only the active or inactive ones. Rates are root records. */
export function useFinanceCurrencies(active: MaybeRefOrGetter<boolean | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeCurrencyKeys.list(toValue(active))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => {
      const value = toValue(active)
      return $api('/api/v1/finance/currencies', { query: { active: value === null ? undefined : String(value) }, schema: FinanceCurrencyListSchema })
    },
  })
}

/** One page of a currency's rates, newest first; a rate without a company is global and read-only. */
export function useFinanceCurrencyRates(code: MaybeRefOrGetter<string | null>, params: MaybeRefOrGetter<CurrencyRateListParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeCurrencyKeys.rates(toValue(code) ?? '', toValue(params))),
    enabled: computed(() => !!toValue(code) && toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api(`/api/v1/finance/currencies/${toValue(code)}/rates`, { query: { ...toValue(params) }, schema: FinanceCurrencyRateListSchema }),
  })
}

/**
 * A rate or activation change waits for the server, then every currency list, every rate page and every revaluation read
 * again: a preview uses the latest rate on or before its date, and a changed rate can make a posted run stale.
 */
function useCurrencyWrite<T, R>(request: (input: T) => Promise<R>) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: request,
    onSuccess: () => Promise.all([
      qc.invalidateQueries({ queryKey: financeCurrencyKeys.all }),
      qc.invalidateQueries({ queryKey: financeFxKeys.all }),
    ]),
  })
}

export function usePatchFinanceCurrency() {
  const { $api } = useApi()
  return useCurrencyWrite(({ code, body }: { code: string; body: FinanceCurrencyPatch }) =>
    $api(`/api/v1/finance/currencies/${code}`, { method: 'PATCH', body, schema: FinanceCurrencySchema }))
}

export function useCreateCurrencyRate() {
  const { $api } = useApi()
  return useCurrencyWrite(({ code, body }: { code: string; body: CurrencyRateCreate }) =>
    $api(`/api/v1/finance/currencies/${code}/rates`, { method: 'POST', body, schema: FinanceCurrencyRateSchema }))
}

export function useUpdateCurrencyRate() {
  const { $api } = useApi()
  return useCurrencyWrite(({ id, body }: { id: number; body: CurrencyRateUpdate }) =>
    $api(`/api/v1/finance/currency-rates/${id}`, { method: 'PATCH', body, schema: FinanceCurrencyRateSchema }))
}

export function useDeleteCurrencyRate() {
  const { $api } = useApi()
  return useCurrencyWrite((id: number) => $api(`/api/v1/finance/currency-rates/${id}`, { method: 'DELETE' }))
}
