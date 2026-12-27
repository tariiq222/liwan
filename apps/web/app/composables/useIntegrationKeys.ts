import type { MaybeRefOrGetter } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  IntegrationKeyBindingOptionListSchema,
  IntegrationKeyListSchema,
  IntegrationKeySchema,
  IntegrationKeyScopeListSchema,
  IntegrationKeyWithValueSchema,
  type IntegrationKey,
  type IntegrationKeyCreate,
  type IntegrationKeyList,
  type IntegrationKeyScope,
  type IntegrationKeyUpdate,
  type IntegrationKeyWithValue,
} from '@liwan/contracts'

export const integrationKeyKeys = {
  all: ['integrations', 'keys'] as const,
  scopes: ['integrations', 'key-scopes'] as const,
  bindings: (scope: IntegrationKeyScope | null) => ['integrations', 'key-scopes', scope, 'binding-options'] as const,
  customers: (scope: IntegrationKeyScope | null, q: string) => ['integrations', 'key-scopes', scope, 'customer-options', q] as const,
}

export function useIntegrationKeys(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: integrationKeyKeys.all,
    enabled,
    queryFn: () => $api('/api/v1/integrations/keys', { schema: IntegrationKeyListSchema }),
    retry: false,
  })
}

/** The scopes the installed applications register. The list is empty until an application registers one. */
export function useIntegrationKeyScopes(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: integrationKeyKeys.scopes,
    enabled,
    queryFn: () => $api('/api/v1/integrations/key-scopes', { schema: IntegrationKeyScopeListSchema }),
    retry: false,
  })
}

/** The records of the current company a key with `scope` can be bound to; `scope` is null while none is chosen. */
export function useIntegrationKeyBindingOptions(scope: MaybeRefOrGetter<IntegrationKeyScope | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => integrationKeyKeys.bindings(toValue(scope))),
    enabled: () => toValue(enabled) && toValue(scope) !== null,
    queryFn: () => $api(`/api/v1/integrations/key-scopes/${toValue(scope)}/binding-options`, { schema: IntegrationKeyBindingOptionListSchema }),
    retry: false,
  })
}

/** Scope-owned customer references for key managers; this grants no access to the customer directory. */
export function useIntegrationKeyCustomerOptions(scope: MaybeRefOrGetter<IntegrationKeyScope | null>, search: MaybeRefOrGetter<string>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => integrationKeyKeys.customers(toValue(scope), toValue(search).trim())),
    placeholderData: keepPreviousData,
    enabled: () => toValue(scope) !== null,
    queryFn: () => $api(`/api/v1/integrations/key-scopes/${toValue(scope)}/customer-options`, { query: { q: toValue(search).trim() || undefined }, schema: IntegrationKeyBindingOptionListSchema }),
    retry: false,
  })
}

// The server's answer replaces the cached key in the list. An older read still in flight is cancelled first, so it
// cannot bring the previous state back over the answer. The one-time value is never put in the cache: only `key` is.
function useStoreKey() {
  const qc = useQueryClient()
  return async (key: IntegrationKey) => {
    await qc.cancelQueries({ queryKey: integrationKeyKeys.all })
    qc.setQueryData<IntegrationKeyList | undefined>(integrationKeyKeys.all, (list) => {
      if (!list) return list
      const known = list.items.some(item => item.id === key.id)
      const items = known ? list.items.map(item => (item.id === key.id ? key : item)) : [key, ...list.items]
      return { items, total: known ? list.total : list.total + 1 }
    })
  }
}

/** Create a key. The answer is the only time its value travels: the caller shows it once and never stores it. */
export function useCreateIntegrationKey() {
  const { $api } = useApi()
  const store = useStoreKey()
  return useMutation({
    mutationFn: (body: IntegrationKeyCreate): Promise<IntegrationKeyWithValue> =>
      $api('/api/v1/integrations/keys', { method: 'POST', body, schema: IntegrationKeyWithValueSchema }),
    onSuccess: ({ key }) => store(key),
  })
}

/** Change the name, the rate limit, the origins or the active switch. */
export function useUpdateIntegrationKey() {
  const { $api } = useApi()
  const store = useStoreKey()
  return useMutation({
    mutationFn: ({ id, body }: { id: number; body: IntegrationKeyUpdate }): Promise<IntegrationKey> =>
      $api(`/api/v1/integrations/keys/${id}`, { method: 'PATCH', body, schema: IntegrationKeySchema }),
    onSuccess: store,
  })
}

/** Replace the value at once; the old one stops. The new value shows once, like at create. */
export function useRotateIntegrationKey() {
  const { $api } = useApi()
  const store = useStoreKey()
  return useMutation({
    mutationFn: (id: number): Promise<IntegrationKeyWithValue> =>
      $api(`/api/v1/integrations/keys/${id}/rotate`, { method: 'POST', body: {}, schema: IntegrationKeyWithValueSchema }),
    onSuccess: ({ key }) => store(key),
  })
}

export function useDeleteIntegrationKey() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api<void>(`/api/v1/integrations/keys/${id}`, { method: 'DELETE' }),
    onSuccess: (_result, id) => {
      qc.setQueryData<IntegrationKeyList | undefined>(integrationKeyKeys.all, list => (list ? { items: list.items.filter(item => item.id !== id), total: Math.max(0, list.total - 1) } : list))
    },
  })
}
