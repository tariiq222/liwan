import { AUDIT_OPERATION_STATUSES, AUDIT_OPERATION_TYPES, auditListQuerySchema } from '@liwan/commercial-contracts'
import { platformActorIdSchema, type PlatformAuditResult } from '@liwan/commercial-contracts/platform'
import type { PlatformAuditItem } from '@liwan/commercial-contracts/platform/read'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { OPERATIONS_PATH, workspaceTo } from '../operations/operationView'

export const AUDIT_PATH = '/platform-center/audit'
/** The platform log filtered to a customer, for a viewer who may read it; null without a customer. */
export const customerAuditTo = (customerId: string | null, canRead: boolean) => canRead && customerId ? { path: AUDIT_PATH, query: { customer_id: customerId } } : null

/** The action families offered by the filter; `action` also accepts any exact action from a link. */
export const AUDIT_CATEGORIES = ['auth', 'account', 'tenant', 'operation', 'catalog', 'catalog_release', 'plan', 'bundle', 'order', 'invoice', 'payment', 'customer_terms'] as const

const FILTER_KEYS = ['action', 'actor', 'customer_id', 'from', 'to'] as const
export type AuditFilters = { [key in typeof FILTER_KEYS[number]]?: string }

const single = (value: unknown) => (Array.isArray(value) ? value[0] : value)

/** The URL filters of the events tab; a value the control plane would reject reads as no filter. */
export function auditFilters(query: Record<string, unknown>): AuditFilters {
  const filters: AuditFilters = {}
  for (const key of FILTER_KEYS) {
    const raw = single(query[key])
    const parsed = auditListQuerySchema.shape[key].safeParse(typeof raw === 'string' ? raw : undefined)
    if (parsed.success && parsed.data !== undefined) filters[key] = parsed.data
  }
  if (filters.from && filters.to && filters.from > filters.to) delete filters.to
  return filters
}

export const auditFilterCount = (filters: AuditFilters): number => FILTER_KEYS.filter(key => filters[key]).length

/** The URL's user filter of the call log, or undefined when it is not a user number. */
export function callUserId(value: unknown): number | undefined {
  const raw = single(value)
  const parsed = platformActorIdSchema.safeParse(typeof raw === 'string' && /^\d+$/.test(raw.trim()) ? Number(raw) : undefined)
  return parsed.success ? parsed.data : undefined
}

const OPERATION_ACTION = new RegExp(`^operation\\.(${AUDIT_OPERATION_TYPES.map(type => type.replace('.', '\\.')).join('|')})\\.(${AUDIT_OPERATION_STATUSES.join('|')})$`)

/** An action code as words: an operation event, a family, a known action; any other code is shown as it is. */
export function auditActionLabel(action: string, t: (key: string) => string, te: (key: string) => boolean): string {
  const operation = OPERATION_ACTION.exec(action)
  if (operation) return `${t(`platformCenterOperations.types.${operation[1]}`)} · ${t(`platformCenterOperations.status.${operation[2]}`)}`
  if ((AUDIT_CATEGORIES as readonly string[]).includes(action)) return t(`platformCenterAudit.categories.${action}`)
  const key = `platformCenterAudit.actions.${action}`
  return te(key) ? t(key) : action
}

const SYSTEM_ACTORS = new Set(['operator', 'anonymous', 'system', 'shared-worker'])
const LEGACY_PREFIX = 'legacy-uid:'

/** The staff name, a named system actor, a former account or the stored label; null when the record shows no actor. */
export function auditActorLabel(item: Pick<PlatformAuditItem, 'actor' | 'actor_name'>, t: (key: string) => string): string | null {
  if (item.actor_name) return item.actor_name
  if (item.actor === null) return null
  if (SYSTEM_ACTORS.has(item.actor)) return t(`platformCenterAudit.actors.${item.actor}`)
  if (item.actor.startsWith(LEGACY_PREFIX)) return `${t('platformCenterAudit.actors.legacy')} ${item.actor.slice(LEGACY_PREFIX.length)}`
  return item.actor
}

/** What a subject is called (the record's name, else its id) and the centre's page of it, for a viewer who may open it. */
export function auditSubject(item: Pick<PlatformAuditItem, 'subject' | 'subject_ref'>, canOpen: boolean) {
  const { kind, name, tenant_id: workspace } = item.subject_ref
  let to = null
  if (canOpen && kind === 'tenant' && workspace) to = workspaceTo(workspace)
  if (canOpen && kind === 'shared_job' && item.subject) to = { path: `${OPERATIONS_PATH}/${encodeURIComponent(item.subject)}`, query: { source: 'shared' } }
  return { name: name ?? item.subject, to }
}

export const CALL_RESULT_TONE: Record<PlatformAuditResult, StatusTone> = { authorized: 'info', succeeded: 'success', refused: 'warning', failed: 'destructive' }
