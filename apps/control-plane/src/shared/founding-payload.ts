import { createHash } from 'node:crypto'
import { z } from 'zod'
import { canonicalJson } from '@liwan/commercial-contracts/canonical-json'

// What a founded workspace is built with besides its administrator: `_FOUNDING` of the effect gate (tools/shared_saas_lifecycle/effect_schema.py).
// It holds the customer's data: never logged, and never part of an error.

const NAME_MAX = 120
const LOGIN_MAX = 100
const VALUE_MAX = 255
/** The largest logo the effect gate accepts (`MAX_FOUNDING_LOGO_BYTES`). */
export const LOGO_MAX_BYTES = 512 * 1024
const LOGO_MAX_ENCODED = 4 * Math.ceil(LOGO_MAX_BYTES / 3)

/** A control character or a lone surrogate: the gate refuses the first, and the second has no UTF-8 form to digest. */
export const UNSENDABLE = /[\p{Cc}\p{Cs}]/u
/** Counted in characters, as the gate counts. */
const text = (max: number) => z.string().refine(value => value.trim() !== '' && [...value].length <= max && !UNSENDABLE.test(value))
/** One logo has one spelling, so one digest. */
const canonicalBase64 = z.string().min(1).max(LOGO_MAX_ENCODED).refine(value => {
  const bytes = Buffer.from(value, 'base64')
  return bytes.length <= LOGO_MAX_BYTES && bytes.toString('base64') === value
})

export const foundingPayloadSchema = z.strictObject({
  /** The team account every founded workspace gets. */
  supportAccount: z.strictObject({ name: text(NAME_MAX), login: z.email().max(LOGIN_MAX).refine(value => value === value.toLowerCase()) }),
  profile: z.strictObject({
    legalName: text(VALUE_MAX), taxNumber: text(VALUE_MAX), commercialRegistration: text(VALUE_MAX), street: text(VALUE_MAX), street2: text(VALUE_MAX),
    city: text(VALUE_MAX), zip: text(VALUE_MAX), phone: text(VALUE_MAX), website: text(VALUE_MAX), email: z.email().max(VALUE_MAX),
  }).partial().optional(),
  logo: z.strictObject({ contentType: z.enum(['image/png', 'image/jpeg']), dataBase64: canonicalBase64 }).optional(),
})
export type FoundingPayload = z.infer<typeof foundingPayloadSchema>
export type SupportAccount = FoundingPayload['supportAccount']
export type FoundingProfile = NonNullable<FoundingPayload['profile']>
export type FoundingLogo = NonNullable<FoundingPayload['logo']>

/** The digest the provision job carries: SHA-256 of the UTF-8 JSON with sorted keys, as the effect computes it (`require_founding_digest`). */
export const foundingDigest = (payload: FoundingPayload): string => createHash('sha256').update(canonicalJson(payload)).digest('hex')
