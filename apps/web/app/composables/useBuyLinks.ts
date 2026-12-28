import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { BuyLinkIssuedSchema, BuyLinkListSchema, BuyLinkOptionsSchema, BuyLinkSchema, type BuyLinkCreate, type Me } from '@liwan/contracts'
import { canReach, mayDecide } from '../utils/accessPolicy'
import { hasFeature } from '../modules/registry'

/** Both rights are required; vendor support or an administrator label never substitutes for either. */
export function canManageBuyLinks(me: Me | null | undefined): boolean {
  return mayDecide(me) && canReach(me, 'payments.links.manage') && canReach(me, 'payments.settings.manage') && hasFeature(me, 'payments.enabled', true) && hasFeature(me, 'payments.buy_links', true)
}
const keys = { company: (companyId: number | undefined) => ['payments', 'buy-links', { companyId }] as const }
export function useBuyLinks(offset: MaybeRefOrGetter<number> = 0) {
  const { $api } = useApi()
  const { me } = useMe()
  const qc = useQueryClient()
  const writable = computed(() => canManageBuyLinks(me.value))
  const key = computed(() => keys.company(me.value?.company.id))
  const query = useQuery({
    queryKey: computed(() => [...key.value, { offset: toValue(offset) }]),
    enabled: writable,
    queryFn: () => $api('/api/v1/payments/buy-links', { query: { offset: toValue(offset), limit: 20 }, schema: BuyLinkListSchema }),
    retry: false,
  })
  const invalidate = () => qc.invalidateQueries({ queryKey: key.value })
  const revoke = useMutation({
    mutationFn: (id: number) => $api(`/api/v1/payments/buy-links/${id}/revoke`, { method: 'POST', body: {}, schema: BuyLinkSchema }),
    onSettled: invalidate,
  })
  // Issuance is deliberately outside a mutation cache: its one-time bearer address belongs only to the create form.
  async function issue(body: BuyLinkCreate) {
    const result = await $api('/api/v1/payments/buy-links', { method: 'POST', body, schema: BuyLinkIssuedSchema })
    await invalidate()
    return result
  }
  return { query, writable, revoke, issue }
}
export function useBuyLinkOptions(kind: 'product' | 'customer', q: MaybeRefOrGetter<string>) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => [...keys.company(me.value?.company.id), 'options', kind, toValue(q)]),
    enabled: computed(() => canManageBuyLinks(me.value)),
    queryFn: () => $api('/api/v1/payments/buy-links/options', { query: { kind, q: toValue(q), offset: 0, limit: 20 }, schema: BuyLinkOptionsSchema }),
    retry: false,
  })
}
