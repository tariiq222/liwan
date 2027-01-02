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

type MetricSubscription = { id: number; status: string; renewal_date?: string | null; renewal_stopped?: boolean; charges: { due_on: string; invoice_id: number | null; settlement: string | null }[] }
type MetricState = {
  subscription_id: number
  applied: { features: Record<string, boolean | number | null> } | null
  usage: { metrics: Record<string, number> } | null
  mapping_available: boolean
  product_lines: { application: string | null }[]
  module_catalog?: { applications: { id: string; modules: { key: string; parent: string }[] }[] } | null
}

function applicationParents(state: MetricState, id: string): string[] | null {
  const apps = state.module_catalog?.applications.filter(app => app.id === id) ?? []
  if (apps.length !== 1) return null
  return apps[0]!.modules.length ? [...new Set(apps[0]!.modules.map(module => module.parent))] : [`${id}.enabled`]
}

/** Unknown is distinct from a verified zero. Applied policy and observed usage remain separate facts. */
export function profileMetrics(subscriptions: MetricSubscription[], states: MetricState[], complete: boolean, invoices: { state: string; amount_residual: number }[], invoicesComplete: boolean) {
  const live = subscriptions.filter(row => row.status === 'active' || row.status === 'founding')
  const matching = live.map(row => states.find(state => state.subscription_id === row.id))
  const statesComplete = complete && live.length > 0 && matching.every(state => state?.applied && state.usage && typeof state.usage.metrics['users.limit'] === 'number' && (state.applied.features['users.limit'] === null || typeof state.applied.features['users.limit'] === 'number'))
  const applied = statesComplete ? matching as MetricState[] : []
  const users = statesComplete ? applied.reduce((sum, state) => sum + state.usage!.metrics['users.limit']!, 0) : undefined
  const limit = statesComplete ? applied.some(state => state.applied!.features['users.limit'] === null) ? null : applied.reduce((sum, state) => sum + Number(state.applied!.features['users.limit']), 0) : undefined
  const applications = complete && matching.every(state => state?.applied && state.mapping_available && state.product_lines.every(line => !line.application || applicationParents(state, line.application)?.every(key => typeof state.applied!.features[key] === 'boolean')))
    ? new Set(matching.flatMap(state => state!.product_lines.filter(line => line.application && applicationParents(state!, line.application)!.every(key => state!.applied!.features[key] === true)).map(line => line.application))).size
    : undefined
  const nextInvoice = complete ? live.flatMap(row => {
    const dates = row.charges.filter(charge => charge.invoice_id === null && charge.settlement === null).map(charge => charge.due_on)
    return dates.length ? dates : row.status === 'active' && row.renewal_stopped === false && row.renewal_date ? [row.renewal_date] : []
  }).sort()[0] ?? null : undefined
  const unpaid = invoicesComplete ? invoices.filter(row => row.state === 'posted' && row.amount_residual > 0).length : undefined
  return { users, limit, applications, nextInvoice, unpaid }
}

type DeliverySubscription = { id: number; revision: number; status: string; lines: { product_code: string | null; quantity: number; options?: string[]; limits?: Record<string, number> }[] }
type DeliveryState = Omit<MetricState, 'applied' | 'product_lines'> & {
  revision: number; hold: unknown; source: string | null
  applied: { applied_at: string | null; features: Record<string, boolean | number | null> } | null
  product_lines: { product_code: string; quantity: number; kind: string | null; application: string | null }[]
}
/** A pulled revision is not a delivered release: check the applied policy against every sold module choice and limit. */
export function profileDeliveryConfirmed(subscription: DeliverySubscription, state: DeliveryState): boolean {
  if (state.subscription_id !== subscription.id || state.revision !== subscription.revision) return false
  if (subscription.status !== 'active' && subscription.status !== 'founding') return true
  if (state.hold || state.source !== 'billing_source' || !state.mapping_available || !state.applied?.applied_at) return false
  const features = state.applied.features
  return subscription.lines.every(line => {
    const mapped = state.product_lines.filter(row => row.product_code === line.product_code && row.quantity === line.quantity)
    if (mapped.length !== 1) return false
    const product = mapped[0]!
    if (product.kind !== 'app') return true
    if (!product.application) return false
    const apps = state.module_catalog?.applications.filter(app => app.id === product.application) ?? []
    const parents = applicationParents(state, product.application)
    if (!parents || !parents.every(key => features[key] === true)) return false
    const modules = apps[0]!.modules
    if (line.options?.some(key => !modules.some(module => module.key === key))) return false
    if (!Object.entries(line.limits ?? {}).every(([key, value]) => features[key] === value)) return false
    return modules.every(module => features[module.key] === (line.options === undefined || line.options.includes(module.key)))
  })
}
