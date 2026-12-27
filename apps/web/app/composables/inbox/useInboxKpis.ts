import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { InboxCampaignListSchema } from '@liwan/contracts'
import { useQuery } from '@tanstack/vue-query'
import {
  INBOX_CAMPAIGN_KPI_KEYS, INBOX_ORDER_KPI_KEYS,
  inboxCampaignKpiFilters, inboxCampaignKpiLinks, inboxCampaignTiles,
  inboxConversationCountsKey, inboxConversationCountsQuery, inboxConversationKpiLinks, inboxConversationTiles,
  inboxOrderKpiFilters, inboxOrderKpiLinks, inboxOrderTiles, loadInboxConversationCounts,
  type InboxCampaignKpiScope, type InboxConversationKpiScope, type InboxOrderKpiScope,
} from '../../utils/inboxKpis'
import type { KpiTile } from '@liwan/ui/app/utils/kpiTile'
import { useInboxOrders } from './useInboxOrders'

// Conversation tiles read all four counts from `/api/v1/inbox/conversations/counts` in one request (shared with the
// sidebar when no scope filter is set); order and campaign tiles ask their list endpoints for one row under the page's
// scope so every tile is the server's own total. Every key starts with 'inbox', so live events refresh them.

/** The four tiles of the conversations page (open, pending, unassigned, mine). */
export function useInboxConversationKpis(scope: MaybeRefOrGetter<InboxConversationKpiScope>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { t } = useI18n()
  const { $api } = useApi()
  const { me } = useMe()
  const query = computed(() => inboxConversationCountsQuery(toValue(scope)))
  const owner = computed(() => ({ companyId: me.value?.company.id ?? null, userId: me.value?.id ?? null }))
  const countsQuery = useQuery({
    queryKey: computed(() => [...inboxConversationCountsKey(query.value), owner.value] as const),
    enabled: computed(() => toValue(enabled)),
    retry: false,
    queryFn: ({ queryKey, signal }) => loadInboxConversationCounts($api, queryKey[3], signal),
  })
  const counts = computed<Partial<Record<'open' | 'pending' | 'unassigned' | 'mine', number>>>(() => ({
    open: countsQuery.data.value?.['inbox-open'],
    pending: countsQuery.data.value?.['inbox-pending'],
    unassigned: countsQuery.data.value?.['inbox-unassigned'],
    mine: countsQuery.data.value?.['inbox-mine'],
  }))
  const tiles = computed<KpiTile[]>(() => inboxConversationTiles(counts.value, inboxConversationKpiLinks(toValue(scope)), t))
  const loading = computed(() => countsQuery.isLoading.value)
  return { tiles, loading }
}

/** The four tiles of the orders list (total, carts, ordered, paid). */
export function useInboxOrderKpis(scope: MaybeRefOrGetter<InboxOrderKpiScope>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { t } = useI18n()
  const filters = computed(() => inboxOrderKpiFilters(toValue(scope)))
  const queries = Object.fromEntries(INBOX_ORDER_KPI_KEYS.map(key => [
    key, useInboxOrders(() => filters.value[key]!, enabled),
  ])) as Record<typeof INBOX_ORDER_KPI_KEYS[number], ReturnType<typeof useInboxOrders>>
  const tiles = computed<KpiTile[]>(() => inboxOrderTiles(
    Object.fromEntries(INBOX_ORDER_KPI_KEYS.map(key => [key, queries[key].data.value?.total])) as Partial<Record<typeof INBOX_ORDER_KPI_KEYS[number], number>>,
    inboxOrderKpiLinks(toValue(scope)),
    t,
  ))
  const loading = computed(() => Object.values(queries).some(query => query.isLoading.value))
  return { tiles, loading }
}

/** One `limit=1` count of the campaigns endpoint, under the tile's own state. */
function useInboxCampaignTotal(filters: MaybeRefOrGetter<Record<string, string | number>>, enabled: MaybeRefOrGetter<boolean>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => ['inbox', 'campaigns', 'kpi', toValue(filters)] as const),
    enabled: computed(() => toValue(enabled)),
    retry: false,
    queryFn: () => $api('/api/v1/inbox/campaigns', { query: toValue(filters), schema: InboxCampaignListSchema }),
  })
}

/** The five tiles of the campaigns list (total, draft, scheduled, running, paused). */
export function useInboxCampaignKpis(scope: MaybeRefOrGetter<InboxCampaignKpiScope>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { t } = useI18n()
  const filters = computed(() => inboxCampaignKpiFilters(toValue(scope)))
  const queries = Object.fromEntries(INBOX_CAMPAIGN_KPI_KEYS.map(key => [
    key, useInboxCampaignTotal(() => filters.value[key]!, enabled),
  ])) as Record<typeof INBOX_CAMPAIGN_KPI_KEYS[number], ReturnType<typeof useInboxCampaignTotal>>
  const tiles = computed<KpiTile[]>(() => inboxCampaignTiles(
    Object.fromEntries(INBOX_CAMPAIGN_KPI_KEYS.map(key => [key, queries[key].data.value?.total])) as Partial<Record<typeof INBOX_CAMPAIGN_KPI_KEYS[number], number>>,
    inboxCampaignKpiLinks(toValue(scope)),
    t,
  ))
  const loading = computed(() => Object.values(queries).some(query => query.isLoading.value))
  return { tiles, loading }
}
