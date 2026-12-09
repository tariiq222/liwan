import { RECENT_RECORDS_COOKIE_PREFIX, recentRecordsOwner, rememberRecentRecord, savedRecentRecords, type RecentRecord, type RecentRecordsCookie } from './nav/recentRecords'

/** Thirty days: long enough to survive between work sessions, short enough not to linger for a year. */
export const RECENT_RECORDS_MAX_AGE = 60 * 60 * 24 * 30

/** The cookie holds record names, so it stays HTTPS-only wherever the page is served over HTTPS.
 * Behind the shared guard (`LIWAN_TENANCY_MODE=shared`), `x-forwarded-proto` is stripped on the
 * internal Nuxt hop, so SSR treats shared mode as HTTPS-only alongside HTTPS request URLs. */
function recentRecordsCookieIsSecure(): boolean {
  return import.meta.server
    ? (process.env.LIWAN_TENANCY_MODE ?? 'dedicated') === 'shared' || useRequestURL().protocol === 'https:'
    : typeof location !== 'undefined' && location.protocol === 'https:'
}

/** The records of one kind the person opened last, in a cookie so the first paint already lists them. */
export function useRecentRecords(kind: string) {
  const { me } = useMe()
  const cookie = useCookie<RecentRecordsCookie | null>(`${RECENT_RECORDS_COOKIE_PREFIX}${kind}`, {
    default: () => null,
    path: '/',
    sameSite: 'lax',
    secure: recentRecordsCookieIsSecure(),
    maxAge: RECENT_RECORDS_MAX_AGE,
  })
  const stored = useState<RecentRecordsCookie | null>(`recent-records-${kind}`, () => cookie.value)
  const owner = computed(() => recentRecordsOwner(me.value?.company.id, me.value?.id))
  const items = computed(() => savedRecentRecords(stored.value, owner.value))
  function remember(record: RecentRecord) {
    if (!owner.value) return
    stored.value = { owner: owner.value, items: rememberRecentRecord(items.value, record) }
    cookie.value = stored.value
  }
  return { items, remember }
}
