import { z } from 'zod'

// One external record attached to a lead by an integration key (scope `crm.leads.reference.write`): the route an outside
// caller writes it with, `PUT /api/v1/integration/crm/leads/{id}/reference`, and the shape the lead page reads. A lead
// holds one reference per `kind`; `title` and `detail` are the caller's display text, never interpreted or translated.
// Spec: docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md section 12.

const IsoDateTimeSchema = z.string().regex(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/)
/** A UTC time a caller sends: seconds are required, up to six fraction digits are accepted. */
const CallerTimeSchema = z.iso.datetime().regex(/T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$/)
/** The link is followed from the lead page: http or https with a host, no white space. */
const LinkSchema = z.url({ protocol: /^https?$/ }).refine(url => /^https?:\/\/[^\s/?#]\S*$/i.test(url), 'an http or https address')

/** Control characters, lone surrogates, line and paragraph separators and bidirectional marks. */
const UNSAFE_CHARACTER = /[\p{Cc}\p{Cs}\u2028-\u202e\u2066-\u2069]/u

/** A text of a write as the server reads it: at most `max` code points as sent, then trimmed to at least `min`. */
function bodyText(max: number, min = 0) {
  return z.string()
    .refine(text => [...text].length <= max, `at most ${max} characters`)
    .refine(text => !UNSAFE_CHARACTER.test(text), 'no control character or direction mark')
    .trim()
    .min(min)
    .meta({ maxLength: max })
}

export const CrmLeadReferenceStateSchema = z.enum(['pending', 'active', 'ended', 'failed', 'refused'])

/** A reference as the opportunity carries it. */
export const CrmLeadReferenceSchema = z.strictObject({
  kind: z.string(),
  /** The caller's id of the external record. */
  id: z.string(),
  title: z.string(),
  state: CrmLeadReferenceStateSchema,
  detail: z.string().nullable(),
  url: z.string().nullable(),
  expires_at: IsoDateTimeSchema.nullable(),
  reported_at: IsoDateTimeSchema,
})

/**
 * The body of one write. It replaces the reference of its `kind`: an optional value left out is cleared. A
 * `reported_at` older than or equal to the stored one changes nothing; one more than 300 seconds ahead of the server's
 * clock is refused.
 */
export const CrmLeadReferenceWriteSchema = z.strictObject({
  kind: bodyText(64, 1),
  id: bodyText(128, 1),
  title: bodyText(200, 1),
  state: CrmLeadReferenceStateSchema,
  detail: bodyText(500).nullish(),
  url: bodyText(2048).pipe(z.union([z.literal(''), LinkSchema])).nullish(),
  expires_at: CallerTimeSchema.nullish(),
  reported_at: CallerTimeSchema,
})

export const CrmLeadReferenceWriteResponseSchema = z.strictObject({ applied: z.boolean() })

export type CrmLeadReferenceState = z.infer<typeof CrmLeadReferenceStateSchema>
export type CrmLeadReference = z.infer<typeof CrmLeadReferenceSchema>
export type CrmLeadReferenceWrite = z.infer<typeof CrmLeadReferenceWriteSchema>
export type CrmLeadReferenceWriteResponse = z.infer<typeof CrmLeadReferenceWriteResponseSchema>
