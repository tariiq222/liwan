import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { TEMPLATES_PATH } from '../templates/templateModel'

export const ENTRIES_PATH = '/finance/accounting/entries'
export const ACCOUNTS_PATH = '/finance/accounting/accounts'

const TEMPLATE_RECORD_PATH = new RegExp(`^${TEMPLATES_PATH}/[1-9]\\d*$`)

export const entryRecordPath = (id: number) => `${ENTRIES_PATH}/${id}`

/** Allowed return origins for an entry record and its child schedule editor, including a validated template record path. */
export function entryOriginPaths(origin: unknown): string[] {
  const safe = safeReturnTo(origin, '', [TEMPLATES_PATH])
  if (safe) {
    const { pathname } = new URL(safe, 'http://liwan.local')
    if (TEMPLATE_RECORD_PATH.test(pathname)) return [ENTRIES_PATH, TEMPLATES_PATH, pathname]
  }
  return [ENTRIES_PATH, TEMPLATES_PATH]
}

/** The label to show for an entry that has no number yet. */
export const entryTitle = (entry: { id: number; name: string | null }, draftLabel: string) => entry.name || `${draftLabel} #${entry.id}`
