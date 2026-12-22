import { z } from 'zod'

// The event envelope of the contract (section 3), checked by the control plane's own zod: exactly these keys, nothing else.
export const EVENT_TYPE_PATTERN = /^[a-z][a-z_]*(\.[a-z][a-z_]*){1,3}$/
export const EVENT_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

const UTC_TIMESTAMP = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,9})?Z$/
const CALENDAR_DATE = /^\d{4}-\d{2}-\d{2}$/

/** Round-trips through Date, so a date that does not exist (February 30) is refused, not rolled over. */
const realInstant = (value: string, length: number) => {
  const time = Date.parse(value)
  return !Number.isNaN(time) && new Date(time).toISOString().slice(0, length) === value.slice(0, length)
}

/** ISO-8601 UTC ending in `Z`. */
export const utcTimestampSchema = z.string().regex(UTC_TIMESTAMP).refine(value => realInstant(value, 19))
/** `YYYY-MM-DD`. */
export const calendarDateSchema = z.string().regex(CALENDAR_DATE).refine(value => realInstant(`${value}T00:00:00Z`, 10))

export const envelopeSchema = z.strictObject({
  id: z.string().regex(EVENT_ID_PATTERN),
  type: z.string().regex(EVENT_TYPE_PATTERN),
  version: z.literal(1),
  sequence: z.int().min(1),
  occurred_at: utcTimestampSchema,
  data: z.record(z.string(), z.unknown()),
})

export type Envelope = z.infer<typeof envelopeSchema>
/** The envelope a handler gets, with `data` parsed by that handler's schema. */
export type ReceivedEvent<D> = Omit<Envelope, 'data'> & { data: D }
