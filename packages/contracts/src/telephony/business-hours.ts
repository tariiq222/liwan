import { z } from 'zod'
import { TelephonyDestinationSchema, TelephonyDestinationWriteSchema } from './destination'

// The server owns timezone membership. Browser ICU versions must not reject a saved server identifier.
const TimezoneSchema = z.string().min(1).max(100)
  .regex(/^[A-Za-z][A-Za-z0-9_+.-]*(?:\/[A-Za-z0-9_+.-]+)*$/, 'a safe timezone identifier')
  .refine(value => value === value.trim() && value.split('/').every(part => part !== '.' && part !== '..'), 'a safe timezone identifier')
export const TelephonyBusinessHoursWindowSchema = z.strictObject({
  startMinute: z.number().int().min(0).max(1439),
  endMinute: z.number().int().min(1).max(1440),
}).refine(value => value.startMinute < value.endMinute, 'start precedes end')
export const TelephonyBusinessHoursWeeklyWindowSchema = TelephonyBusinessHoursWindowSchema.extend({ day: z.number().int().min(0).max(6) })
const noOverlap = (windows: { startMinute: number, endMinute: number }[]) => {
  const sorted = [...windows].sort((a, b) => a.startMinute - b.startMinute)
  return sorted.every((window, index) => index === 0 || sorted[index - 1]!.endMinute <= window.startMinute)
}
export const TelephonyBusinessHoursExceptionSchema = z.strictObject({
  date: z.iso.date(),
  windows: z.array(TelephonyBusinessHoursWindowSchema).max(48).refine(noOverlap, 'windows cannot overlap'),
})
const schedule = {
  timezone: TimezoneSchema,
  weekly: z.array(TelephonyBusinessHoursWeeklyWindowSchema).max(336).refine(windows =>
    Array.from({ length: 7 }, (_, day) => day).every(day => noOverlap(windows.filter(window => window.day === day))), 'windows cannot overlap'),
  exceptions: z.array(TelephonyBusinessHoursExceptionSchema).max(366).refine(items => new Set(items.map(item => item.date)).size === items.length, 'exception dates are unique'),
}
const isClosedDestination = ({ type }: { type: string }) => type !== 'external'
export const TelephonyBusinessHoursSchema = z.strictObject({
  ...schedule,
  closedDestination: TelephonyDestinationSchema.refine(isClosedDestination, 'a closed destination cannot dial externally').nullable(),
})
export const TelephonyBusinessHoursWriteSchema = z.strictObject({
  ...schedule,
  closedDestination: TelephonyDestinationWriteSchema.refine(isClosedDestination, 'a closed destination cannot dial externally').nullable(),
})
export type TelephonyBusinessHours = z.infer<typeof TelephonyBusinessHoursSchema>
export type TelephonyBusinessHoursWrite = z.infer<typeof TelephonyBusinessHoursWriteSchema>
