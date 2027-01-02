import { InboxShiftRequestDecidedBellRowSchema } from '@liwan/contracts'

type Translate = (key: string, named?: Record<string, unknown>) => string

/** The outcome of a shift request, for a requester without HR rights. A row that does not match its contract shows its plain title. */
export function inboxShiftBellTitle(row: Record<string, unknown>, t: Translate): string {
  const parsed = InboxShiftRequestDecidedBellRowSchema.safeParse(row)
  if (!parsed.success) return typeof row.title === 'string' ? row.title : ''
  const { title, outcome, reason } = parsed.data
  return outcome === 'applied'
    ? t('inbox.bell.shiftRequestApplied', { employee: title })
    : t('inbox.bell.shiftRequestRejected', { employee: title, reason: reason ?? '' })
}

/** The hours of the agent on the auto-reply board; a row that names no agent opens nothing. */
export function inboxShiftBellHref(row: Record<string, unknown>): string | null {
  return typeof row.user_id === 'number' ? `/inbox/rules?member=${row.user_id}` : null
}

/** The bell's title callback: it runs while the bell renders, so the app's own translator is at hand. */
export function inboxShiftBellTitleInApp(row: Record<string, unknown>): string {
  const { $i18n } = useNuxtApp()
  return inboxShiftBellTitle(row, (key, named) => $i18n.t(key, named ?? {}))
}
