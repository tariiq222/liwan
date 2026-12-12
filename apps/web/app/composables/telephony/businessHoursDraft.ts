import type { TelephonyBusinessHours, TelephonyBusinessHoursWrite } from '@liwan/contracts'
import { destinationDraft, destinationWrite, type DestinationDraft } from './destinationDraft'

export interface HoursWindowDraft { start: string; end: string }
export interface BusinessHoursDraft {
  timezone: string
  weekly: (HoursWindowDraft & { day: number })[]
  exceptions: { date: string; windows: HoursWindowDraft[] }[]
  closedDestination: DestinationDraft
}

const time = (minutes: number) => `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`
const minutes = (value: string) => {
  if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value) && value !== '24:00') return Number.NaN
  const [hour, minute] = value.split(':').map(Number)
  return hour! * 60 + minute!
}
const readWindow = (value: { startMinute: number; endMinute: number }): HoursWindowDraft => ({ start: time(value.startMinute), end: time(value.endMinute) })
const writeWindow = (value: HoursWindowDraft) => ({ startMinute: minutes(value.start), endMinute: minutes(value.end) })

/** Retain empty override windows: they mean this date is closed, not an omitted override. */
export function businessHoursDraft(value: TelephonyBusinessHours): BusinessHoursDraft {
  return {
    timezone: value.timezone,
    weekly: value.weekly.map(window => ({ day: window.day, ...readWindow(window) })),
    exceptions: value.exceptions.map(override => ({ date: override.date, windows: override.windows.map(readWindow) })),
    closedDestination: destinationDraft(value.closedDestination),
  }
}

export function businessHoursWrite(value: BusinessHoursDraft): TelephonyBusinessHoursWrite {
  return {
    timezone: value.timezone,
    weekly: value.weekly.map(window => ({ day: window.day, ...writeWindow(window) })),
    exceptions: value.exceptions.map(override => ({ date: override.date, windows: override.windows.map(writeWindow) })),
    closedDestination: value.closedDestination.type === 'none' ? null : destinationWrite({ ...value.closedDestination, type: value.closedDestination.type }),
  }
}
