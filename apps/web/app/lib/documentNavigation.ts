import type { LocationQuery, RouteLocationRaw } from 'vue-router'
import { recordEntryOrigin, recordListOrigin } from '../utils/recordListOrigin'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'

// Records that file or open documents and may be returned to: a department or a helpdesk ticket, by exact numeric id.
// Each keeps its own return to the list of its application (the departments tree, the filtered ticket queue).
const RECORD_ENTRY_PARENTS = ['/hr/departments', '/helpdesk'] as const
const RECORD_ENTRY_PATH = /^\/(?:hr\/departments|helpdesk)\/[1-9]\d*$/

function origin(value: unknown): string | undefined {
  const list = recordListOrigin(value, ['/documents', '/hr/departments'])
  if (list) return list
  const safe = safeReturnTo(value, '', [...RECORD_ENTRY_PARENTS])
  if (!safe) return undefined
  const path = new URL(safe, 'http://liwan.local').pathname
  if (!RECORD_ENTRY_PATH.test(path)) return undefined
  return recordEntryOrigin(safe, path, [...RECORD_ENTRY_PARENTS])
}
function direct(query: LocationQuery) {
  const { returnTo: _return, listOrigin: _origin, ...rest } = query
  return rest
}
/** The library owns new entries; department and helpdesk ticket entries may return to their exact safe origin. */
export function documentRecordBack(query: LocationQuery, hash = ''): RouteLocationRaw {
  return origin(query.returnTo) ?? { path: '/documents', query: direct(query), hash }
}
export function documentChildTo(path: string, query: LocationQuery, hash = ''): RouteLocationRaw {
  const source = origin(query.returnTo)
  return { path, query: { ...direct(query), ...(source ? { listOrigin: source } : {}) }, hash }
}
export function documentParentTo(path: string, query: LocationQuery, hash = ''): RouteLocationRaw {
  const source = origin(query.listOrigin)
  return { path, query: { ...direct(query), ...(source ? { returnTo: source } : {}) }, hash }
}

/** Personal records can only return to the own list, never an administrative destination. */
export function employeeDocumentBack(query: LocationQuery): RouteLocationRaw {
  return recordListOrigin(query.returnTo, ['/account/documents']) ?? '/account/documents'
}
