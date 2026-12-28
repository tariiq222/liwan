export const CUSTOMERS_PATH = '/platform-center/customers'
export const PROFILE_PAGE_SIZE = 50

/** One canonical positive integer; aliases must never select a different record. */
export function profileId(value: unknown): number | null {
  if (typeof value !== 'string' || !/^[1-9]\d*$/.test(value)) return null
  const id = Number(value)
  return Number.isSafeInteger(id) ? id : null
}

export function profileFilters(query: Record<string, unknown>, ownerSupported: boolean) {
  return {
    q: typeof query.q === 'string' ? query.q.trim().slice(0, 100) || undefined : undefined,
    owner_id: ownerSupported ? query.owner === 'none' ? 'none' : profileId(query.owner) ?? undefined : undefined,
    archived: query.archived === '1' ? '1' : undefined,
  }
}

export const profileRecordTo = (id: number, returnTo: string) => ({ path: `${CUSTOMERS_PATH}/${id}`, query: { returnTo } })

/** A scoped API answer must contain only the requested customer's rows. Reject rather than leak a row or claim a complete total. */
export function profileOwnedRows<T>(rows: T[], id: number, owner: (row: T) => number | null | undefined): T[] {
  if (rows.some(row => owner(row) !== id)) throw new Error('Customer source identity mismatch')
  return rows
}

/** A disabled read has no loading state; only a settled failure or incomplete answer is partial. */
export function profileSourceStatus(enabled: boolean, status: 'pending' | 'error' | 'success', complete?: boolean) {
  return { loading: enabled && status === 'pending', partial: enabled && (status === 'error' || status === 'success' && complete !== true) }
}

type MetricSubscription = { id: number; status: string; charges: { due_on: string; invoice_id: number | null; settlement: string | null }[] }
type MetricState = {
  subscription_id: number
  applied: { features: Record<string, boolean | number | null> } | null
  usage: { metrics: Record<string, number> } | null
  mapping_available: boolean
  product_lines: { application: string | null }[]
}

/** Unknown is distinct from a verified zero. Applied policy and observed usage remain separate facts. */
export function profileMetrics(subscriptions: MetricSubscription[], states: MetricState[], complete: boolean, invoices: { state: string; amount_residual: number }[], invoicesComplete: boolean) {
  const live = subscriptions.filter(row => row.status === 'active' || row.status === 'founding')
  const matching = live.map(row => states.find(state => state.subscription_id === row.id))
  const statesComplete = complete && live.length > 0 && matching.every(state => state?.applied && state.usage && typeof state.usage.metrics['users.limit'] === 'number' && (state.applied.features['users.limit'] === null || typeof state.applied.features['users.limit'] === 'number'))
  const applied = statesComplete ? matching as MetricState[] : []
  const users = statesComplete ? applied.reduce((sum, state) => sum + state.usage!.metrics['users.limit']!, 0) : undefined
  const limit = statesComplete ? applied.some(state => state.applied!.features['users.limit'] === null) ? null : applied.reduce((sum, state) => sum + Number(state.applied!.features['users.limit']), 0) : undefined
  const applications = complete && matching.every(state => state?.applied && state.mapping_available)
    ? new Set(matching.flatMap(state => state!.product_lines.filter(line => line.application && state!.applied!.features[`${line.application}.enabled`] === true).map(line => line.application))).size
    : undefined
  const nextInvoice = complete ? live.flatMap(row => row.charges.filter(charge => charge.invoice_id === null && charge.settlement === null).map(charge => charge.due_on)).sort()[0] ?? null : undefined
  const unpaid = invoicesComplete ? invoices.filter(row => row.state === 'posted' && row.amount_residual > 0).length : undefined
  return { users, limit, applications, nextInvoice, unpaid }
}
