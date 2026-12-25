import { z } from 'zod'

// A record's tracked changes, as `liwan.tracking.history` of odoo-addons/liwan_api serves them to every history route
// (GET /customers/{id}/history).

// A side of a change as Odoo formats it: a number for integer, float and monetary fields, a boolean for boolean fields.
const TrackedValueSchema = z.union([z.string(), z.number(), z.boolean()])

/** One changed field. `old_id` and `new_id` are the records a relation left and took; null for an empty side and for any other field. */
export const TrackedChangeSchema = z.object({
  field: z.string().min(1),
  label: z.string(),
  old: TrackedValueSchema,
  new: TrackedValueSchema,
  old_id: z.number().int().positive().nullable(),
  new_id: z.number().int().positive().nullable(),
}).strict()
export type TrackedChange = z.infer<typeof TrackedChangeSchema>

/** One write. `author` is a contact id, not a user id; `at` is UTC. */
export const TrackingHistoryItemSchema = z.object({
  id: z.number().int().positive(),
  author: z.object({ id: z.number().int().positive(), name: z.string() }).strict().nullable(),
  at: z.iso.datetime(),
  changes: z.array(TrackedChangeSchema),
}).strict()
export type TrackingHistoryItem = z.infer<typeof TrackingHistoryItemSchema>

/** One page of a history route, newest first. */
export const TrackingHistoryPageSchema = z.object({
  items: z.array(TrackingHistoryItemSchema),
  total: z.number().int().nonnegative(),
}).strict()
export type TrackingHistoryPage = z.infer<typeof TrackingHistoryPageSchema>
