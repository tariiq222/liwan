const COMMON_TIMEZONE_KEYS: Record<string, string> = {
  'Asia/Riyadh': 'settings.maintenance.timezones.riyadh',
  'Asia/Dubai': 'settings.maintenance.timezones.dubai',
  'Asia/Kuwait': 'settings.maintenance.timezones.kuwait',
  'Asia/Qatar': 'settings.maintenance.timezones.qatar',
  'Asia/Bahrain': 'settings.maintenance.timezones.bahrain',
  'Asia/Muscat': 'settings.maintenance.timezones.muscat',
  'Asia/Baghdad': 'settings.maintenance.timezones.baghdad',
  'Asia/Amman': 'settings.maintenance.timezones.amman',
  'Asia/Beirut': 'settings.maintenance.timezones.beirut',
  'Africa/Cairo': 'settings.maintenance.timezones.cairo',
  'Africa/Casablanca': 'settings.maintenance.timezones.casablanca',
  'Europe/Istanbul': 'settings.maintenance.timezones.istanbul',
  'Europe/London': 'settings.maintenance.timezones.london',
  'America/New_York': 'settings.maintenance.timezones.newYork',
  UTC: 'settings.maintenance.timezones.utc',
}

export const COMMON_TIMEZONES: readonly string[] = Object.keys(COMMON_TIMEZONE_KEYS)

const referenceDate = new Date()
const utcOffsetCache = new Map<string, string | null>()

export function utcOffset(zone: string, date: Date = referenceDate): string | null {
  if (date === referenceDate && utcOffsetCache.has(zone)) return utcOffsetCache.get(zone) ?? null
  let offset: string | null = null
  if (zone === 'UTC') {
    offset = 'UTC'
  } else {
    try {
      const part = new Intl.DateTimeFormat('en-US', {
        timeZone: zone,
        timeZoneName: 'shortOffset',
      }).formatToParts(date).find(entry => entry.type === 'timeZoneName')?.value
      if (part === 'GMT' || part === 'UTC') offset = 'UTC+0'
      else if (part) offset = part.replace(/^GMT/, 'UTC')
    } catch {
      offset = null
    }
  }
  if (date === referenceDate) utcOffsetCache.set(zone, offset)
  return offset
}

/** Formats an IANA timezone into a localized display label with its Latin UTC offset. */
export function formatTimezoneLabel(
  zone: string,
  t: (key: string) => string,
  te?: (key: string) => boolean,
  locale?: string,
): string {
  void locale
  const trimmed = zone.trim()
  if (!trimmed) return ''
  const offset = utcOffset(trimmed)
  const key = COMMON_TIMEZONE_KEYS[trimmed]
  if (key && (!te || te(key))) {
    const name = t(key)
    return offset ? `${name} (${offset})` : name
  }
  const readable = trimmed.replace(/_/g, ' ').replace(/\//g, ' / ')
  return offset ? `${readable} (${offset})` : readable
}
