import { LEAD_PAGE_SIZE, LEAD_SOURCES, LEAD_STATUSES, type LeadSource, type LeadStatus } from '@liwan/commercial-contracts'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { statusBadgeEntry, type StatusBadgeEntry } from '@liwan/ui/app/utils/statusBadge'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { failureKey } from '../composables/useStepUp'
import { commercialFailure } from './vendorCommercial'

// The leads inbox: the website's contact requests and the tenants' change requests, worked by sales. Filters live in the URL.
export { LEAD_PAGE_SIZE }
export const LEAD_STATUS_FILTERS = ['all', ...LEAD_STATUSES] as const
export type LeadStatusFilter = (typeof LEAD_STATUS_FILTERS)[number]
export const isLeadStatusFilter = (value: unknown): value is LeadStatusFilter => typeof value === 'string' && (LEAD_STATUS_FILTERS as readonly string[]).includes(value)
/** `unassigned`, or an account id as the control plane accepts it; anything else reads as no filter. */
export const leadAssigneeFilter = (value: unknown): string => (typeof value === 'string' && (value === 'unassigned' || /^[1-9][0-9]{0,15}$/.test(value)) ? value : '')

export const LEAD_SOURCE_FILTERS = ['all', ...LEAD_SOURCES] as const
export type LeadSourceFilter = (typeof LEAD_SOURCE_FILTERS)[number]
export const isLeadSourceFilter = (value: unknown): value is LeadSourceFilter => typeof value === 'string' && (LEAD_SOURCE_FILTERS as readonly string[]).includes(value)
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
/** A customer id as the control plane accepts it; anything else reads as no filter. */
export const leadCustomerFilter = (value: unknown): string => (typeof value === 'string' && UUID.test(value) ? value : '')

export function leadListQuery(p: { q?: string; status?: string; assignee?: string; source?: string; customer?: string; page: number }) {
  return {
    q: p.q?.trim() || undefined, status: p.status && p.status !== 'all' ? p.status : undefined, assignee: p.assignee || undefined,
    source: p.source && p.source !== 'all' ? p.source : undefined, customer_id: p.customer || undefined, page: p.page > 1 ? p.page : undefined,
  }
}

const TONES: Record<LeadStatus, StatusTone> = { new: 'info', contacted: 'warning', qualified: 'primary', won: 'success', lost: 'neutral' }
const BADGES = Object.fromEntries(LEAD_STATUSES.map(status => [status, { tone: TONES[status], labelKey: `vendor.leads.status.${status}` }])) as Record<LeadStatus, StatusBadgeEntry>
export const leadStatusBadge = (status: string): StatusBadgeEntry => statusBadgeEntry(BADGES, status)

const SOURCE_TONES: Record<LeadSource, StatusTone> = { website: 'neutral', tenant_change: 'info' }
const SOURCE_BADGES = Object.fromEntries(LEAD_SOURCES.map(source => [source, { tone: SOURCE_TONES[source], labelKey: `vendor.leads.source.${source}` }])) as Record<LeadSource, StatusBadgeEntry>
export const leadSourceBadge = (source: string): StatusBadgeEntry => statusBadgeEntry(SOURCE_BADGES, source)

/** The topics and numbers a tenant asked for, as lines the page prints: a topic label key and the number when it has one. Never a price. */
/** An application is named by `appLabel` (the console's own app names), never by its raw key. */
export function leadRequestedLines(requested: { app_ids?: string[]; users?: number; storage_gb?: number; extra_branches?: number } | undefined, appLabel: (id: string) => string = id => id): { key: string; value: string | number }[] {
  if (!requested) return []
  return [
    ...(requested.app_ids?.length ? [{ key: 'apps', value: requested.app_ids.map(appLabel).join(' · ') }] : []),
    ...(requested.users !== undefined ? [{ key: 'users', value: requested.users }] : []),
    ...(requested.storage_gb !== undefined ? [{ key: 'storage', value: requested.storage_gb }] : []),
    ...(requested.extra_branches !== undefined ? [{ key: 'branches', value: requested.extra_branches }] : []),
  ]
}

/** Someone else saved the lead first. */
export const isLeadConflict = (cause: unknown): boolean => commercialFailure(cause).status === 409

/** The message of a failed lead call; a 409 means someone else changed the lead first. */
export function leadErrorKey(cause: unknown): string {
  const { status, code } = commercialFailure(cause)
  const key = code === 'lead_already_linked' ? 'alreadyLinked' : code === 'customer_retiring' ? 'customerRetiring' : status === 409 ? 'conflict' : status === 403 ? 'forbidden' : status === 404 ? 'notFound' : status === 422 ? 'invalid' : 'generic'
  return failureKey(cause, `vendor.leads.errors.${key}`)
}

/** The list (with its filters) a lead page returns to: a safe path under /leads, else the list. */
export const leadsReturnTo = (value: unknown): string => safeReturnTo(value, '/leads', ['/leads'])
