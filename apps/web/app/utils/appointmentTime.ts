import { type CalendarDateTime, fromAbsolute, parseDateTime } from '@internationalized/date'
import { formatDateTime, formatTime } from '@liwan/ui/app/utils/formatDate'

/**
 * Every staff view prints and collects a booking's day and time through this file, in the booking type's zone, the one
 * the server reads the booking's day in. A zone name the browser's Intl data does not know is read as UTC, as in
 * `formatDate`, so what a view prints and what a form collects stay the same time.
 */
const zones = new Map<string, string>()

function knownZone(timezone: string): string {
  let zone = zones.get(timezone)
  if (zone === undefined) {
    try {
      new Intl.DateTimeFormat('en', { timeZone: timezone })
      zone = timezone
    } catch (error) {
      if (!(error instanceof RangeError)) throw error
      zone = 'UTC'
    }
    zones.set(timezone, zone)
  }
  return zone
}

/**
 * A day and time as the wire form the booking routes accept: `YYYY-MM-DDTHH:mm:ssZ`, in UTC, with no fractional
 * seconds. `Date.prototype.toISOString` appends `.000`, and the server validates with
 * `\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z` under `fullmatch` — so every request made through `toISOString` was refused
 * with 422 before it reached a booking.
 *
 * The input is a wall day and time in the booking type's zone (`timezone` of the row and of the type), and is written in UTC.
 */
export function bookingTimestamp(day: string, time: string, timezone: string): string | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || !/^\d{2}:\d{2}$/.test(time)) return null
  let wall: CalendarDateTime
  try {
    wall = parseDateTime(`${day}T${time}`)
  } catch {
    // parseDateTime throws for a day or a time that does not exist.
    return null
  }
  return `${wall.toDate(knownZone(timezone)).toISOString().slice(0, 19)}Z`
}

/** The day and time a stored timestamp shows in the booking's zone, for the two edit inputs. */
export function bookingParts(value: string | null, timezone: string): { day: string, time: string } {
  const instant = value ? Date.parse(value) : Number.NaN
  if (Number.isNaN(instant)) return { day: '', time: '' }
  const local = fromAbsolute(instant, knownZone(timezone))
  const pad = (part: number) => String(part).padStart(2, '0')
  return {
    day: `${local.year}-${pad(local.month)}-${pad(local.day)}`,
    time: `${pad(local.hour)}:${pad(local.minute)}`,
  }
}

/** dd/MM/yyyy HH:mm of a booking's instant. */
export function bookingDateTime(value: string, timezone: string): string {
  return formatDateTime(value, knownZone(timezone))
}

/** HH:mm of a booking's instant. */
export function bookingTime(value: string, timezone: string): string {
  return formatTime(value, knownZone(timezone))
}
