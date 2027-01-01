import type { MaybeRefOrGetter } from 'vue'
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  IntegrationSiteComponentDefinitionListSchema,
  IntegrationSiteListSchema,
  IntegrationSiteOptionListSchema,
  IntegrationSiteSchema,
  IntegrationSiteWithValueSchema,
  type IntegrationSite,
  type IntegrationSiteComponentUpdate,
  type IntegrationSiteCreate,
  type IntegrationSiteList,
  type IntegrationSiteUpdate,
  type IntegrationSiteWithValue,
} from '@liwan/contracts'

export const integrationSiteKeys = {
  all: ['integrations', 'sites'] as const,
  detail: (id: number) => ['integrations', 'sites', id] as const,
  /** Every write to an existing site. */
  write: ['integrations', 'sites', 'write'] as const,
  components: ['integrations', 'site-components'] as const,
  options: (componentKey: string, path: string) => ['integrations', 'site-components', componentKey, path] as const,
}

export function useIntegrationSites(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: integrationSiteKeys.all,
    enabled,
    queryFn: () => $api('/api/v1/integrations/sites', { schema: IntegrationSiteListSchema }),
    retry: false,
  })
}

/** One site; `id` is null while the route has no valid id. */
export function useIntegrationSite(id: MaybeRefOrGetter<number | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => integrationSiteKeys.detail(toValue(id) ?? 0)),
    enabled: () => toValue(enabled) && toValue(id) !== null,
    queryFn: () => $api(`/api/v1/integrations/sites/${toValue(id)}`, { schema: IntegrationSiteSchema }),
    retry: false,
  })
}

/** The components the installed applications offer to a website. */
export function useIntegrationSiteComponents(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: integrationSiteKeys.components,
    enabled,
    queryFn: () => $api('/api/v1/integrations/site-components', { schema: IntegrationSiteComponentDefinitionListSchema }),
    retry: false,
  })
}

/** What one component field (`field` or `field.column`) can be set to; `path` is null for a field that takes no option. */
export function useIntegrationSiteOptions(componentKey: MaybeRefOrGetter<string>, path: MaybeRefOrGetter<string | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => integrationSiteKeys.options(toValue(componentKey), toValue(path) ?? '')),
    enabled: () => toValue(enabled) && toValue(path) !== null,
    queryFn: () => $api(`/api/v1/integrations/site-components/${toValue(componentKey)}/options/${toValue(path)}`, { schema: IntegrationSiteOptionListSchema }),
    retry: false,
  })
}

// The server's answer replaces the cached site in the list and in its own entry. An older read still in flight is
// cancelled first, so it cannot bring the previous state back. The one-time value is never put in the cache: only `site` is.
function useStoreSite() {
  const qc = useQueryClient()
  return async (site: IntegrationSite) => {
    await qc.cancelQueries({ queryKey: integrationSiteKeys.all })
    qc.setQueryData<IntegrationSite>(integrationSiteKeys.detail(site.id), site)
    qc.setQueryData<IntegrationSiteList | undefined>(integrationSiteKeys.all, (list) => {
      if (!list) return list
      const known = list.items.some(item => item.id === site.id)
      const items = known ? list.items.map(item => (item.id === site.id ? site : item)) : [site, ...list.items]
      return { items, total: known ? list.total : list.total + 1 }
    }, { updatedAt: Date.now() })
  }
}

/**
 * Whether a write to a site is on its way. Each one raises the site's revision, so a second write sent meanwhile would
 * meet the first as a change made elsewhere.
 */
export function useIntegrationSiteWriting() {
  const writes = useIsMutating({ mutationKey: integrationSiteKeys.write })
  return computed(() => writes.value > 0)
}

/** Create a site. The answer is the only time its key value travels: the caller shows it once and never stores it. */
export function useCreateIntegrationSite() {
  const { $api } = useApi()
  const store = useStoreSite()
  return useMutation({
    mutationFn: (body: IntegrationSiteCreate): Promise<IntegrationSiteWithValue> =>
      $api('/api/v1/integrations/sites', { method: 'POST', body, schema: IntegrationSiteWithValueSchema }),
    onSuccess: ({ site }) => store(site),
  })
}

export function useUpdateIntegrationSite() {
  const { $api } = useApi()
  const store = useStoreSite()
  return useMutation({
    mutationKey: integrationSiteKeys.write,
    mutationFn: ({ id, body }: { id: number; body: IntegrationSiteUpdate }): Promise<IntegrationSite> =>
      $api(`/api/v1/integrations/sites/${id}`, { method: 'PATCH', body, schema: IntegrationSiteSchema }),
    onSuccess: store,
  })
}

/** Replace the key value at once; the old one stops. The new value shows once, like at create. */
export function useRotateIntegrationSite() {
  const { $api } = useApi()
  const store = useStoreSite()
  return useMutation({
    mutationKey: integrationSiteKeys.write,
    mutationFn: (id: number): Promise<IntegrationSiteWithValue> =>
      $api(`/api/v1/integrations/sites/${id}/rotate`, { method: 'POST', body: {}, schema: IntegrationSiteWithValueSchema }),
    onSuccess: ({ site }) => store(site),
  })
}

export function useDeleteIntegrationSite() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationKey: integrationSiteKeys.write,
    mutationFn: (id: number) => $api<void>(`/api/v1/integrations/sites/${id}`, { method: 'DELETE' }),
    onSuccess: (_result, id) => {
      qc.setQueryData<IntegrationSiteList | undefined>(integrationSiteKeys.all, list => (list ? { items: list.items.filter(item => item.id !== id), total: Math.max(0, list.total - 1) } : list))
      qc.removeQueries({ queryKey: integrationSiteKeys.detail(id) })
    },
  })
}

/** Switch one component of a site on or off and save its fields. */
export function useSetIntegrationSiteComponent() {
  const { $api } = useApi()
  const store = useStoreSite()
  return useMutation({
    mutationKey: integrationSiteKeys.write,
    mutationFn: ({ id, component, body }: { id: number; component: string; body: IntegrationSiteComponentUpdate }): Promise<IntegrationSite> =>
      $api(`/api/v1/integrations/sites/${id}/components/${component}`, { method: 'PUT', body, schema: IntegrationSiteSchema }),
    onSuccess: store,
  })
}
