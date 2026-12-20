import type { RouteLocationRaw } from 'vue-router'
import { clientEndsFilters, clientSorts, clientStateFilters, clientTurnFilters, CLIENT_LIST_PAGE_SIZE, CLIENT_RENEWAL_DAYS, CLIENT_TRIAL_DAYS, type ClientFigures, type ClientRow, type ClientSort, type Money } from '@liwan/commercial-contracts'
import type { KpiTile } from '@liwan/ui/app/utils/kpiTile'

// ---- The tenants board (URL-backed filters) ----
export const CLIENT_STATE_FILTERS = ['all', ...clientStateFilters] as const
export type ClientStateFilter = (typeof CLIENT_STATE_FILTERS)[number]
export const isClientStateFilter = (v: unknown): v is ClientStateFilter => typeof v === 'string' && (CLIENT_STATE_FILTERS as readonly string[]).includes(v)
export const CLIENT_TURN_FILTERS = ['all', ...clientTurnFilters] as const
export type ClientTurnFilter = (typeof CLIENT_TURN_FILTERS)[number]
export const isClientTurnFilter = (v: unknown): v is ClientTurnFilter => typeof v === 'string' && (CLIENT_TURN_FILTERS as readonly string[]).includes(v)
export const CLIENT_ENDS_FILTERS = ['all', ...clientEndsFilters.map(String)] as const
export type ClientEndsFilter = (typeof CLIENT_ENDS_FILTERS)[number]
export const isClientEndsFilter = (v: unknown): v is ClientEndsFilter => typeof v === 'string' && (CLIENT_ENDS_FILTERS as readonly string[]).includes(v)
export const isClientSort = (v: unknown): v is ClientSort => typeof v === 'string' && (clientSorts as readonly string[]).includes(v)
export const CLIENT_PAGE_SIZE = CLIENT_LIST_PAGE_SIZE

/** What the URL asks the board for; a value the board does not know is as if it were not there. */
export type ClientFilters = { q: string; state: ClientStateFilter; turn: ClientTurnFilter; seller: string; app: string; ends: ClientEndsFilter; sort: ClientSort | null; page: number }

const first = (value: unknown) => (Array.isArray(value) ? value[0] : value)
/** What the reader may filter and sort by; a URL that asks for more is read as if it did not. */
export type ClientFilterGrants = { seller: boolean; amount: boolean; turn: boolean }
export function clientFilters(query: Record<string, unknown>, grants: ClientFilterGrants): ClientFilters {
  const [q, state, turn, seller, app, ends, sort] = ['q', 'state', 'turn', 'seller', 'app', 'ends', 'sort'].map(key => first(query[key]))
  return {
    q: typeof q === 'string' ? q : '',
    state: isClientStateFilter(state) ? state : 'all', turn: grants.turn && isClientTurnFilter(turn) ? turn : 'all',
    seller: grants.seller && typeof seller === 'string' && /^[1-9]\d{0,8}$/.test(seller) ? seller : '',
    app: typeof app === 'string' && /^[a-z][a-z0-9_]{0,63}$/.test(app) ? app : '',
    ends: isClientEndsFilter(ends) ? ends : 'all', sort: isClientSort(sort) && (grants.amount || !sort.endsWith('amount')) ? sort : null,
    page: Math.max(1, Number(first(query.page) ?? 1) || 1),
  }
}
/** How many of the filters narrow the list (the search text counts). */
export const clientFilterCount = (f: ClientFilters) => [f.q, f.state !== 'all', f.turn !== 'all', f.seller, f.app, f.ends !== 'all'].filter(Boolean).length

export function clientListQuery(p: Partial<ClientFilters> & { page: number }) {
  return {
    q: p.q || undefined, state: p.state && p.state !== 'all' ? p.state : undefined, turn: p.turn && p.turn !== 'all' ? p.turn : undefined,
    seller: p.seller || undefined, app: p.app || undefined, ends: p.ends && p.ends !== 'all' ? p.ends : undefined, sort: p.sort ?? undefined,
    page: p.page > 1 ? p.page : undefined,
  }
}

/** The sort the table shows for the URL's `sort`, and the `sort` value a click on a column asks for. */
export const tableSortOf = (sort: ClientSort | null) => (sort ? { column: sort.replace('-', ''), direction: sort.startsWith('-') ? 'desc' as const : 'asc' as const } : null)
export const sortOfTable = (table: { column: string; direction: 'asc' | 'desc' } | null): ClientSort | undefined =>
  table ? (`${table.direction === 'desc' ? '-' : ''}${table.column}` as ClientSort) : undefined

/** The figures above the list: each one links to the list it counts. Sums are the server's, one per currency. A figure the server did not send, because the reader is not its audience, has no tile. */
export function clientFigureTiles(figures: ClientFigures, text: { label: (key: string) => string; hint: (key: string, days: number) => string; money: (amount: Money) => string }): KpiTile[] {
  const to = (query: Record<string, string>) => `/customers?${new URLSearchParams(query)}`
  const { waiting_for_me: waiting, owing } = figures
  const owed = owing?.amounts?.map(text.money).join(' · ')
  const tiles: KpiTile[] = [
    ...(waiting === undefined ? [] : [{ id: 'waiting', label: text.label('waiting'), value: waiting, icon: 'i-lucide-hourglass', tone: waiting ? 'warning' : 'neutral', to: to({ turn: 'me' }) } as const]),
    ...(owing === undefined ? [] : [{ id: 'owing', label: text.label('owing'), value: owing.count, icon: 'i-lucide-wallet', tone: owing.count ? 'danger' : 'neutral', ...(owed ? { hint: owed } : {}), to: to({ turn: 'owing' }) } as const]),
    { id: 'trials', label: text.label('trials'), value: figures.trials_ending, hint: text.hint('trials', CLIENT_TRIAL_DAYS), icon: 'i-lucide-timer', to: to({ state: 'trial', ends: String(CLIENT_TRIAL_DAYS) }) },
    { id: 'renewals', label: text.label('renewals'), value: figures.renewals, hint: text.hint('renewals', CLIENT_RENEWAL_DAYS), icon: 'i-lucide-refresh-cw', to: to({ state: 'active', ends: String(CLIENT_RENEWAL_DAYS) }) },
  ]
  return tiles.map(tile => ({ ...tile, clearTo: '/customers' }))
}
/** A client opens on its customer page, or on its workspace page when it has no commercial record. */
export function clientTo(row: Pick<ClientRow, 'customer_id' | 'tenant_id'>, returnTo: string): RouteLocationRaw {
  return { path: row.customer_id ? `/customers/${encodeURIComponent(row.customer_id)}` : `/tenants/${encodeURIComponent(row.tenant_id!)}`, query: { returnTo } }
}

// ---- Record tabs (the `tab` query) ----
export const CUSTOMER_TABS = ['summary', 'subscription', 'invoices', 'workspace', 'operations', 'history'] as const
export const TENANT_TABS = ['summary', 'workspace', 'operations'] as const
export type ClientTab = (typeof CUSTOMER_TABS)[number]

/** The tab named by the URL when this page offers it, else the summary. */
export function clientTab(value: unknown, offered: readonly ClientTab[]): ClientTab {
  const raw = Array.isArray(value) ? value[0] : value
  return offered.find(tab => tab === raw) ?? 'summary'
}

/** Route-tab items: each keeps the other query keys (the return target) and sets `tab`; the summary carries none. */
export function clientTabItems(offered: readonly ClientTab[], active: ClientTab, route: { path: string; query: Record<string, unknown> }, label: (tab: ClientTab) => string, testIdPrefix: string) {
  return offered.map(tab => ({
    key: `${testIdPrefix}-${tab}`, label: label(tab), active: tab === active,
    to: { path: route.path, query: { ...route.query, tab: tab === 'summary' ? undefined : tab } },
  }))
}
