import { fromAbsolute, getLocalTimeZone, parseDateTime } from '@internationalized/date'
import { formatDateTime, formatTime } from '@liwan/ui/app/utils/formatDate'

/**
 * Every staff view prints and collects a booking's day and time through this file, in the booking type's zone, the one
 * the server reads the booking's day in. A null zone is a caller who may not read the type's calendar, whom the server
 * also refuses the scheduling routes; the browser's zone stands in.
 */
type BookingZone = string | null | undefined

/**
 * A day and time as the wire form the booking routes accept: `YYYY-MM-DDTHH:mm:ssZ`, in UTC, with no fractional
 * seconds. `Date.prototype.toISOString` appends `.000`, and the server validates with
 * `\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z` under `fullmatch` — so every request made through `toISOString` was refused
 * with 422 before it reached a booking.
 *
 * The input is a wall day and time in the booking type's zone (`timezone` of the row and of the type), and is written in UTC.
 */
export function bookingTimestamp(day: string, time: string, timezone: BookingZone): string | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || !/^\d{2}:\d{2}$/.test(time)) return null
  try {
    return `${parseDateTime(`${day}T${time}`).toDate(timezone ?? getLocalTimeZone()).toISOString().slice(0, 19)}Z`
  } catch {
    // parseDateTime throws for a day or a time that does not exist.
    return null
  }
}

/** The day and time a stored timestamp shows in the booking's zone, for the two edit inputs. */
export function bookingParts(value: string | null | undefined, timezone: BookingZone): { day: string, time: string } {
  const instant = value ? Date.parse(value) : Number.NaN
  if (Number.isNaN(instant)) return { day: '', time: '' }
  const local = fromAbsolute(instant, timezone ?? getLocalTimeZone())
  const pad = (part: number) => String(part).padStart(2, '0')
  return {
    day: `${local.year}-${pad(local.month)}-${pad(local.day)}`,
    time: `${pad(local.hour)}:${pad(local.minute)}`,
  }
}

/** dd/MM/yyyy HH:mm of a booking's instant. */
export function bookingDateTime(value: string, timezone: BookingZone): string {
  return formatDateTime(value, timezone ?? undefined)
}

/** HH:mm of a booking's instant. */
export function bookingTime(value: string, timezone: BookingZone): string {
  return formatTime(value, timezone ?? undefined)
}
