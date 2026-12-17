import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  FinanceFiscalPositionDetailSchema,
  FinanceFiscalPositionListSchema,
  type FinanceFiscalPositionCreate,
  type FinanceFiscalPositionDetail,
  type FinanceFiscalPositionPatch,
  type FinanceFiscalPositionTransition,
} from '@liwan/contracts'
import type { RecordParams } from '@/components/finance/records/recordParams'
import { financeSetupScopeToken } from './financeFiscalSetup'
import { financeInvoiceKeys } from './useFinanceInvoices'
import { financePartnerKeys } from './useFinancePartners'
import { useFinanceSetupScope } from './useFinanceSetup'

export const fiscalPositionKeys = {
  all: ['finance', 'fiscal-positions'] as const,
  list: (params: RecordParams, scope: string) => ['finance', 'fiscal-positions', 'list', scope, params] as const,
  detail: (id: number, scope: string) => ['finance', 'fiscal-positions', 'detail', scope, id] as const,
  picker: (scope: string) => ['finance', 'fiscal-positions', 'picker', scope] as const,
}

const scopeToken = (scope: ReturnType<typeof useFinanceSetupScope>['scope']) =>
  scope.value ? financeSetupScopeToken(scope.value) : 'none'

/** Company-visible fiscal positions for the settings list (requires `finance.taxes.read`). */
export function useFiscalPositions(params: MaybeRefOrGetter<RecordParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { scope } = useFinanceSetupScope()
  return useQuery({
    queryKey: computed(() => fiscalPositionKeys.list(toValue(params), scopeToken(scope))),
    enabled: computed(() => toValue(enabled) && scope.value !== null),
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) => $api('/api/v1/finance/fiscal-positions', {
      query: { ...toValue(params) },
      signal,
      schema: FinanceFiscalPositionListSchema,
    }),
  })
}

/** Active fiscal positions for pickers (such as the partner manual override field). */
export function useFiscalPositionOptions(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { scope } = useFinanceSetupScope()
  return useQuery({
    queryKey: computed(() => fiscalPositionKeys.picker(scopeToken(scope))),
    enabled: computed(() => toValue(enabled) && scope.value !== null),
    queryFn: ({ signal }) => $api('/api/v1/finance/fiscal-positions', {
      query: { archived: 'false', limit: 100, offset: 0 },
      signal,
      schema: FinanceFiscalPositionListSchema,
    }),
  })
}

/** Full detail of one fiscal position, including its expanded tax mappings and preserved member taxes. */
export function useFiscalPosition(id: MaybeRefOrGetter<number | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { scope } = useFinanceSetupScope()
  const itemId = computed(() => toValue(id))
  return useQuery({
    queryKey: computed(() => fiscalPositionKeys.detail(itemId.value ?? 0, scopeToken(scope))),
    enabled: computed(() => toValue(enabled) && scope.value !== null && itemId.value !== null && itemId.value > 0),
    queryFn: ({ signal }) => $api(`/api/v1/finance/fiscal-positions/${itemId.value}`, {
      signal,
      schema: FinanceFiscalPositionDetailSchema,
    }),
  })
}

function useFiscalPositionWrite<I>(request: (input: I) => Promise<FinanceFiscalPositionDetail>) {
  const qc = useQueryClient()
  const { scope, read } = useFinanceSetupScope()
  return useMutation({
    mutationFn: request,
    onMutate: () => scopeToken(scope),
    onSuccess: async (detail, _input, owner) => {
      const current = read() ? financeSetupScopeToken(read()!) : 'none'
      if (owner !== undefined && owner !== current) return
      const detailKey = fiscalPositionKeys.detail(detail.id, current)
      void qc.cancelQueries({ queryKey: detailKey })
      qc.setQueryData(detailKey, detail)
      await Promise.all([
        qc.invalidateQueries({ queryKey: fiscalPositionKeys.all, predicate: query => query.queryKey[2] !== 'detail' }),
        qc.invalidateQueries({ queryKey: financePartnerKeys.all }),
        qc.invalidateQueries({ queryKey: financeInvoiceKeys.all }),
        qc.invalidateQueries({ queryKey: ['finance', 'audit'] }),
      ])
    },
  })
}

export function useCreateFiscalPosition() {
  const { $api } = useApi()
  return useFiscalPositionWrite((body: FinanceFiscalPositionCreate) =>
    $api('/api/v1/finance/fiscal-positions', { method: 'POST', body, schema: FinanceFiscalPositionDetailSchema }))
}

export function usePatchFiscalPosition() {
  const { $api } = useApi()
  return useFiscalPositionWrite(({ id, patch }: { id: number; patch: FinanceFiscalPositionPatch }) =>
    $api(`/api/v1/finance/fiscal-positions/${id}`, { method: 'PATCH', body: patch, schema: FinanceFiscalPositionDetailSchema }))
}

export function useArchiveFiscalPosition() {
  const { $api } = useApi()
  return useFiscalPositionWrite(({ id, revision, archive }: { id: number; revision: number; archive: boolean }) =>
    $api(`/api/v1/finance/fiscal-positions/${id}/${archive ? 'archive' : 'unarchive'}`, {
      method: 'POST',
      body: { revision } satisfies FinanceFiscalPositionTransition,
      schema: FinanceFiscalPositionDetailSchema,
    }))
}
