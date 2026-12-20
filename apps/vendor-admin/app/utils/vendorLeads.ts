import { LEAD_PAGE_SIZE, LEAD_STATUSES, type LeadStatus } from '@liwan/commercial-contracts'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { statusBadgeEntry, type StatusBadgeEntry } from '@liwan/ui/app/utils/statusBadge'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { failureKey } from '../composables/useStepUp'
import { commercialFailure } from './vendorCommercial'

// The leads inbox: the website's contact requests worked by sales. Filters live in the URL.
export { LEAD_PAGE_SIZE }
export const LEAD_STATUS_FILTERS = ['all', ...LEAD_STATUSES] as const
export type LeadStatusFilter = (typeof LEAD_STATUS_FILTERS)[number]
export const isLeadStatusFilter = (value: unknown): value is LeadStatusFilter => typeof value === 'string' && (LEAD_STATUS_FILTERS as readonly string[]).includes(value)
/** `unassigned`, or an account id as the control plane accepts it; anything else reads as no filter. */
export const leadAssigneeFilter = (value: unknown): string => (typeof value === 'string' && (value === 'unassigned' || /^[1-9][0-9]{0,15}$/.test(value)) ? value : '')

export function leadListQuery(p: { q?: string; status?: string; assignee?: string; page: number }) {
  return { q: p.q?.trim() || undefined, status: p.status && p.status !== 'all' ? p.status : undefined, assignee: p.assignee || undefined, page: p.page > 1 ? p.page : undefined }
}

const TONES: Record<LeadStatus, StatusTone> = { new: 'info', contacted: 'warning', qualified: 'primary', won: 'success', lost: 'neutral' }
const BADGES = Object.fromEntries(LEAD_STATUSES.map(status => [status, { tone: TONES[status], labelKey: `vendor.leads.status.${status}` }])) as Record<LeadStatus, StatusBadgeEntry>
export const leadStatusBadge = (status: string): StatusBadgeEntry => statusBadgeEntry(BADGES, status)

/** Someone else saved the lead first. */
export const isLeadConflict = (cause: unknown): boolean => commercialFailure(cause).status === 409

/** The message of a failed lead call; a 409 means someone else changed the lead first. */
export function leadErrorKey(cause: unknown): string {
  const { status } = commercialFailure(cause)
  const key = status === 409 ? 'conflict' : status === 403 ? 'forbidden' : status === 404 ? 'notFound' : status === 422 ? 'invalid' : 'generic'
  return failureKey(cause, `vendor.leads.errors.${key}`)
}

/** The list (with its filters) a lead page returns to: a safe path under /leads, else the list. */
export const leadsReturnTo = (value: unknown): string => safeReturnTo(value, '/leads', ['/leads'])
