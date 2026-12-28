import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import * as contracts from '@liwan/contracts'
import { SubscriptionLogListSchema, CrmOpportunityListSchema, type Customer, type Subscription } from '@liwan/contracts'
import { customerJourneyOwner } from './customerJourney'
import type { ZodType } from 'zod'
import { journeyContractSupport, journeySubscriptionIds } from './journeyAccess'
import { readJourneyPages, type JourneyEvent, type JourneyPerson, type JourneySource } from './customerTimeline'

const PAGE_SIZE = 100
const historySchemas = contracts as unknown as { TrackingHistoryPageSchema?: ZodType; CrmOpportunityHistorySchema?: ZodType }
const record = (value: unknown): Record<string, unknown> => value && typeof value === 'object' ? value as Record<string, unknown> : {}
const text = (value: unknown): string | null => typeof value === 'string' ? value : null
const person = (value: unknown): JourneyPerson | null => {
  const item = record(value)
  return typeof item.id === 'number' && typeof item.name === 'string' ? { id: item.id, name: item.name } : null
}

export interface JourneySnapshot {
  customerId: number
  sources: JourneySource[]
  unavailable: string[]
  failures: string[]
  ownershipComplete: boolean
  crmComplete: boolean
  accessKey: string
}

/** Projection after the owning tracking contract parsed the wire value. Contact authors are never treated as user owners. */
function trackingEvents(items: readonly unknown[], source: 'customer' | 'crm', scope: number): JourneyEvent[] {
  return items.flatMap(value => {
    const item = record(value)
    return (Array.isArray(item.changes) ? item.changes : []).map((value, index) => {
      const change = record(value)
      const ownerChange = change.field === 'user_id' ? {
        oldOwner: typeof change.old_id === 'number' ? { id: change.old_id, name: String(change.old) } : null,
        newOwner: typeof change.new_id === 'number' ? { id: change.new_id, name: String(change.new) } : null,
      } : undefined
      return {
        id: `${source}:${scope}:${item.id}:${index}`, at: String(item.at), kind: ownerChange ? 'owner' : 'stage',
        source, actor: person(item.author), detail: `${String(change.label)}: ${String(change.old)} → ${String(change.new)}`,
        reference: String(scope), ownerChange,
      }
    })
  })
}

/** One query for both blocks, scoped to this customer, subscriptions and current capabilities; no previous-customer placeholder. */
export type JourneyApi = <T>(path: string, options: { query?: Record<string, unknown>; schema: ZodType<T>; signal?: AbortSignal }) => Promise<T>

export function useJourneyData(customer: MaybeRefOrGetter<Customer>, subscriptions: MaybeRefOrGetter<Subscription[]>, $api: JourneyApi, can: (capability: string) => boolean) {
  const support = journeyContractSupport(contracts)
  const access = computed(() => ({ customer: can('customers.read'), crm: can('crm.leads.read'), subscriptions: can('subscriptions.read') }))
  const ids = computed(() => journeySubscriptionIds(toValue(customer).id, toValue(subscriptions)))
  const key = computed(() => ['platform-customer-journey', toValue(customer).id, customerJourneyOwner(toValue(customer))?.id, ids.value, access.value, toValue(subscriptions).filter(row => row.customer.id === toValue(customer).id).map(row => [row.id, row.revision])])
  const query = useQuery({
    queryKey: key,
    enabled: computed(() => access.value.customer),
    queryFn: async ({ signal }): Promise<JourneySnapshot> => {
      const customerId = toValue(customer).id
      const allowed = { ...access.value }
      const subscriptionIds = [...ids.value]
      const snapshot: JourneySnapshot = { customerId, sources: [], unavailable: [], failures: [], ownershipComplete: false, crmComplete: false, accessKey: JSON.stringify(allowed) }
      const read = async (path: string, schema: ZodType, query: Record<string, unknown> = {}) => {
        const page = await $api(path, { query, schema, signal })
        const parsed = record(page)
        return { items: parsed.items as unknown[], total: parsed.total as number }
      }
      const collect = async (name: string, action: () => Promise<void>) => {
        try { await action() } catch (error) {
          if (signal.aborted) throw error
          snapshot.failures.push(name)
        }
      }
      if (!support.customer && allowed.customer) snapshot.unavailable.push('customer')
      if (!support.crm && allowed.crm) snapshot.unavailable.push('crm')
      await Promise.all([
        support.customer && allowed.customer ? collect('customer', async () => {
          const result = await readJourneyPages(offset => read(`/api/v1/customers/${customerId}/history`, historySchemas.TrackingHistoryPageSchema!, { limit: PAGE_SIZE, offset }))
          snapshot.ownershipComplete = result.complete
          snapshot.sources.push({ events: trackingEvents(result.items, 'customer', customerId), complete: result.complete })
        }) : undefined,
        support.crm && allowed.crm ? collect('crm', async () => {
          const result = await readJourneyPages(offset => read('/api/v1/crm/opportunities', CrmOpportunityListSchema, { customer_id: customerId, status: 'all', limit: PAGE_SIZE, offset }))
          // Defensive scoping also covers an old server silently ignoring an unknown query filter.
          const opportunities = result.items.filter(value => record(record(value).customer).id === customerId)
          const events: JourneyEvent[] = []
          for (const value of opportunities) {
            const lead = record(value)
            events.push({ id: `crm:${lead.id}:created`, at: String(lead.created_at), kind: 'crm_entry', source: 'crm', actor: null, reference: String(lead.id) })
            if (text(lead.won_at)) events.push({ id: `crm:${lead.id}:won`, at: String(lead.won_at), kind: 'won', source: 'crm', actor: null, reference: String(lead.id) })
            for (const value of Array.isArray(lead.references) ? lead.references : []) {
              const reference = record(value)
              if (reference.kind === 'demo') events.push({ id: `crm:${lead.id}:demo:${reference.id}`, at: String(reference.reported_at), kind: 'demo_report', source: 'crm', actor: null, detail: text(reference.detail), reference: String(lead.id) })
            }
            await collect('crmHistory', async () => {
              const history = await readJourneyPages(offset => read(`/api/v1/crm/opportunities/${lead.id}/history`, historySchemas.CrmOpportunityHistorySchema!, { limit: PAGE_SIZE, offset }))
              snapshot.sources.push({ events: trackingEvents(history.items, 'crm', Number(lead.id)), complete: history.complete })
            })
          }
          snapshot.crmComplete = result.complete
          snapshot.sources.push({ events, complete: result.complete })
        }) : undefined,
        allowed.subscriptions ? collect('subscriptions', async () => {
          // Sequential bounded reads avoid opening one request per subscription simultaneously.
          for (const id of subscriptionIds) {
            await collect('subscriptionLog', async () => {
              const result = await readJourneyPages(offset => $api(`/api/v1/subscriptions/${id}/log`, { query: { limit: PAGE_SIZE, offset }, schema: SubscriptionLogListSchema, signal }))
              snapshot.sources.push({ complete: result.complete, events: result.items.map(row => ({ id: `subscription:${id}:${row.id}`, at: row.at, kind: row.kind, source: 'subscription', actor: row.user, detail: row.reason || row.detail, reference: String(id), subscriptionId: id, chargeId: row.charge_id, fromStatus: row.from_status, toStatus: row.to_status, oldDate: row.old_date, newDate: row.new_date })) })
            })
          }
        }) : undefined,
      ])
      return snapshot
    },
  })
  // Access revocation and navigation immediately remove cached data from the view, including an in-flight old answer.
  const snapshot = computed(() => access.value.customer && query.data.value?.customerId === toValue(customer).id && query.data.value.accessKey === JSON.stringify(access.value) ? query.data.value : undefined)
  return { ...query, snapshot, access }
}
