import type { RouteLocationRaw } from 'vue-router'
import { agreementPath } from './vendorAgreements'
import { AUDIT_OPERATION_STATUSES, AUDIT_OPERATION_TYPES, AUDIT_PAGE_SIZE, auditListQuerySchema, type AuditEvent, type AuditListQuery } from '@liwan/commercial-contracts'

/** The action families offered by the audit filter; `action` also accepts any exact action from a link. */
export const AUDIT_CATEGORIES = ['auth', 'account', 'tenant', 'operation', 'catalog', 'catalog_release', 'agreement', 'order', 'invoice', 'payment'] as const
export { AUDIT_PAGE_SIZE }

export type AuditFilters = Omit<AuditListQuery, 'page'>

const FILTER_KEYS = ['q', 'action', 'actor', 'customer_id', 'from', 'to'] as const

/** The URL filters this page understands; a value the control plane would reject reads as no filter. */
export function auditFilters(query: Record<string, unknown>): AuditFilters {
  const result: AuditFilters = {}
  for (const key of FILTER_KEYS) {
    const raw = Array.isArray(query[key]) ? query[key][0] : query[key]
    const parsed = auditListQuerySchema.shape[key].safeParse(typeof raw === 'string' ? raw : undefined)
    if (parsed.success && parsed.data !== undefined) Object.assign(result, { [key]: parsed.data })
  }
  if (result.from && result.to && result.from > result.to) delete result.to
  return result
}

/** The control plane query for the filters and page (the first page carries no `page`). */
export const auditListQuery = (filters: AuditFilters, page: number): Record<string, string | undefined> => ({ ...filters, page: page > 1 ? String(page) : undefined })

export const auditFilterCount = (filters: AuditFilters): number => FILTER_KEYS.filter(key => filters[key]).length

const OPERATION_ACTION = new RegExp(`^operation\\.(${AUDIT_OPERATION_TYPES.map(type => type.replace('.', '\\.')).join('|')})\\.(${AUDIT_OPERATION_STATUSES.join('|')})$`)

/** The locale key of an action and, for operation events, of its status; any other action reads from `vendor.audit.actions.<action>` and falls back to the raw action. */
export function auditActionParts(action: string): { type: string; status: string } | null {
  const match = OPERATION_ACTION.exec(action)
  return match ? { type: match[1]!, status: match[2]! } : null
}

const KNOWN_ACTORS = new Set(['operator', 'anonymous', 'system', 'shared-worker'])

/** How an actor is shown: an account name when known, a named system actor, or the raw id of a former account. */
export function auditActor(event: Pick<AuditEvent, 'actor' | 'actor_name'>): { kind: 'name'; name: string } | { kind: 'system'; key: string } | { kind: 'legacy'; id: string } | { kind: 'raw'; id: string } {
  if (event.actor_name) return { kind: 'name', name: event.actor_name }
  if (KNOWN_ACTORS.has(event.actor)) return { kind: 'system', key: event.actor }
  if (event.actor.startsWith('legacy-uid:')) return { kind: 'legacy', id: event.actor.slice('legacy-uid:'.length) }
  return { kind: 'raw', id: event.actor }
}

/** The actor as a line of text: the account name, a named system actor, a former account or the raw id. */
export function auditActorLabel(event: Pick<AuditEvent, 'actor' | 'actor_name'>, t: (key: string) => string): string {
  const actor = auditActor(event)
  if (actor.kind === 'name') return actor.name
  if (actor.kind === 'system') return t(`vendor.audit.actors.${actor.key}`)
  return actor.kind === 'legacy' ? `${t('vendor.audit.actors.legacy')} ${actor.id}` : actor.id
}

/** Where a subject opens, when the console has a page for it and the viewer may open it: invoices, leads and agreements need their own grants, so without one the subject is plain text. */
export function auditSubjectTo(event: Pick<AuditEvent, 'subject' | 'subject_ref'>, can: (capability: 'vendor.invoices.read' | 'vendor.leads.manage' | 'vendor.subscriptions.manage') => boolean): RouteLocationRaw | null {
  const { kind, customer_id: customer, tenant_id: tenant, invoice_id: invoice } = event.subject_ref
  const id = encodeURIComponent(event.subject)
  if (kind === 'customer' || kind === 'order') return customer ? { path: `/customers/${encodeURIComponent(customer)}` } : null
  if (kind === 'tenant') return customer ? { path: `/customers/${encodeURIComponent(customer)}`, query: { tab: 'workspace' } } : tenant ? { path: `/tenants/${encodeURIComponent(tenant)}` } : null
  if (kind === 'subscription') return customer ? { path: `/customers/${encodeURIComponent(customer)}`, query: { tab: 'subscription' } } : null
  if (kind === 'invoice' || kind === 'adjustment') return invoice && can('vendor.invoices.read') ? { path: `/invoices/${encodeURIComponent(invoice)}` } : null
  if (kind === 'lead') return can('vendor.leads.manage') ? { path: `/leads/${id}` } : null
  if (kind === 'shared_job') return { path: `/operations/${id}`, query: { source: 'shared' } }
  if (kind === 'agreement') return customer && can('vendor.subscriptions.manage') ? { path: agreementPath(customer, event.subject) } : null
  if (kind === 'catalog') return { path: `/catalog/releases/${id}` }
  return null
}
