import { z } from 'zod'

// Signed outbound events of `liwan_integrations_sa` (part 0.1 of the runs-on-itself plan).
// Spec: docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md.
// The package runs in the browser: nothing here imports `node:crypto`; signing and verifying live in the
// sender (Odoo) and in each receiver.

/** The header that carries the delivery signature. */
export const SIGNATURE_HEADER = 'Liwan-Signature'
/** A receiver accepts a signature whose `t` is at most this many seconds away from its clock, in both directions. */
export const SIGNATURE_TOLERANCE_SECONDS = 300
/** No automatic attempt of an event starts later than this after its first attempt; manual redeliver is exempt. */
export const DELIVERY_RETRY_WINDOW_HOURS = 24

const UUID_V4_LOWERCASE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
/** Two to four dot-separated lowercase words, for example `finance.invoice.paid`. */
const EVENT_TYPE = /^[a-z][a-z_]*(\.[a-z][a-z_]*){1,3}$/
const UTC_TIMESTAMP = z.iso.datetime()
/** The address checks (no private, loopback, link-local, CGNAT, multicast or metadata target) are the server's. */
const HTTPS_URL = z.url({ protocol: /^https$/ })
const ID = z.number().int().positive()

/** Any event type name an application may register; the v1 catalogue is `EventTypeV1Schema`. */
export const IntegrationEventTypeNameSchema = z.string().regex(EVENT_TYPE)

/** The envelope every event shares. `id` is the idempotency key; `sequence` only hints at order and gaps. */
export const IntegrationEventEnvelopeSchema = z.object({
  id: z.string().regex(UUID_V4_LOWERCASE),
  type: IntegrationEventTypeNameSchema,
  version: z.literal(1),
  /** Strictly increasing per company across all event types, so a company-scoped endpoint sees no gaps. Never the ordering rule of a subscription. */
  sequence: z.number().int().min(1),
  occurred_at: UTC_TIMESTAMP,
  data: z.record(z.string(), z.unknown()),
}).strict()

export const EventTypeV1Schema = z.enum([
  'subscription.created',
  'subscription.updated',
  'subscription.ended',
  'finance.invoice.paid',
  // PROVISIONAL until the demo design pass (DG0) is merged.
  'crm.lead.created',
])

/**
 * `data` of the three `subscription.*` events: the full `SubscriptionSnapshot` of the spec.
 * Only `id` and `revision` are checked here; P3a tightens this to `SubscriptionSnapshotSchema`
 * in `packages/contracts/src/subscriptions/**`.
 */
export const SubscriptionEventDataSchema = z.looseObject({
  id: ID,
  /** Strictly increasing per subscription; the ordering rule for a receiver. */
  revision: z.number().int().min(1),
})

export const InvoicePaidEventDataSchema = z.object({
  invoice_id: ID,
  customer_external_ref: z.string().min(1).nullable(),
  lines: z.array(z.object({
    product_code: z.string().min(1).nullable(),
    quantity: z.number().positive(),
  }).strict()),
}).strict()

/** PROVISIONAL until DG0 is merged. */
export const LeadCreatedEventDataSchema = z.object({
  lead_id: ID,
  /** The stable code of the lead's stock `utm.source` (`source_id`). */
  source_code: z.string().min(1).nullable(),
  contact: z.object({
    name: z.string().min(1),
    email: z.string().nullable(),
    phone: z.string().nullable(),
    company: z.string().nullable(),
  }).strict(),
}).strict()

function eventOf<T extends z.infer<typeof EventTypeV1Schema>, D extends z.ZodType>(type: T, data: D) {
  return IntegrationEventEnvelopeSchema.extend({ type: z.literal(type), data })
}

/** One event of catalogue v1, discriminated on `type`. */
export const EventV1Schema = z.discriminatedUnion('type', [
  eventOf('subscription.created', SubscriptionEventDataSchema),
  eventOf('subscription.updated', SubscriptionEventDataSchema),
  eventOf('subscription.ended', SubscriptionEventDataSchema),
  eventOf('finance.invoice.paid', InvoicePaidEventDataSchema),
  eventOf('crm.lead.created', LeadCreatedEventDataSchema),
])

export interface ParsedSignatureHeader {
  t: number
  /** One entry, or two during a secret rotation (new secret first). Not yet checked as hex. */
  v1: string[]
}

/**
 * Parse `Liwan-Signature: t=<unix seconds>,v1=<hex>[,v1=<hex>]`: comma-separated `key=value` parts, whitespace
 * around each part and around key and value trimmed, exactly one `t` matching `^(0|[1-9][0-9]*)$`, one or two
 * `v1`, unknown keys ignored. Returns null for anything else. Pure string work.
 */
export function parseSignatureHeader(header: string): ParsedSignatureHeader | null {
  const t: string[] = []
  const v1: string[] = []
  for (const rawPart of header.split(',')) {
    const part = rawPart.trim()
    const separator = part.indexOf('=')
    if (separator <= 0) return null
    const key = part.slice(0, separator).trim()
    const value = part.slice(separator + 1).trim()
    if (key === 't') t.push(value)
    else if (key === 'v1') v1.push(value)
  }
  if (t.length !== 1 || !/^(0|[1-9][0-9]*)$/.test(t[0]!) || v1.length < 1 || v1.length > 2) return null
  const seconds = Number(t[0])
  return Number.isSafeInteger(seconds) ? { t: seconds, v1 } : null
}

/** `active` is true exactly when `state` is `active`; it is computed, never stored apart. */
export const IntegrationEndpointStateSchema = z.enum(['active', 'disabled_failing', 'disabled'])

/** An outbound endpoint as the settings API reads it. The secret is never part of a read. */
export const IntegrationEndpointSchema = z.object({
  id: ID,
  /** Fixed at create to the creator's current company; the endpoint receives only that company's events. */
  company_id: ID,
  name: z.string().min(1),
  url: HTTPS_URL,
  event_types: z.array(IntegrationEventTypeNameSchema).min(1),
  active: z.boolean(),
  state: IntegrationEndpointStateSchema,
  consecutive_failures: z.number().int().nonnegative(),
  last_success_at: UTC_TIMESTAMP.nullable(),
  disabled_at: UTC_TIMESTAMP.nullable(),
}).strict().refine(endpoint => endpoint.active === (endpoint.state === 'active'), {
  path: ['active'], message: 'active must equal state === "active"',
})

export const IntegrationEndpointListSchema = z.object({
  items: z.array(IntegrationEndpointSchema),
  total: z.number().int().nonnegative(),
}).strict()

export const IntegrationEndpointCreateSchema = z.object({
  name: z.string().trim().min(1),
  url: HTTPS_URL,
  event_types: z.array(IntegrationEventTypeNameSchema).min(1),
}).strict()

/** `active: true` re-enables (state `active`, failures reset, nothing replayed); `false` sets state `disabled`. */
export const IntegrationEndpointUpdateSchema = z.object({
  name: z.string().trim().min(1).optional(),
  url: HTTPS_URL.optional(),
  event_types: z.array(IntegrationEventTypeNameSchema).min(1).optional(),
  active: z.boolean().optional(),
}).strict()

/** `whsec_` + 32 random bytes in base64url (43 characters). */
export const IntegrationEndpointSecretSchema = z.string().regex(/^whsec_[A-Za-z0-9_-]{43}$/)

/** The answer of create and of secret rotation: the only time the secret is shown. */
export const IntegrationEndpointWithSecretSchema = z.object({
  endpoint: IntegrationEndpointSchema,
  secret: IntegrationEndpointSecretSchema,
}).strict()

export const IntegrationDeliveryStatusSchema = z.enum(['delivered', 'failed'])

/** The fixed failure class of an attempt; never response-body bytes, the secret or the request body. */
export const IntegrationDeliveryErrorSchema = z.string().regex(/^(http_[1-5][0-9]{2}|timeout|tls|connect|dns|blocked_address)$/)

/** One row per delivery attempt, automatic or manual. */
export const IntegrationDeliverySchema = z.object({
  id: ID,
  event_id: z.string().regex(UUID_V4_LOWERCASE),
  endpoint_id: ID,
  event_type: IntegrationEventTypeNameSchema,
  /** 1-based count of attempts of this event to this endpoint, manual ones included. */
  attempt: z.number().int().min(1),
  manual: z.boolean(),
  attempted_at: UTC_TIMESTAMP,
  status: IntegrationDeliveryStatusSchema,
  http_status: z.number().int().min(100).max(599).nullable(),
  duration_ms: z.number().int().nonnegative(),
  error: IntegrationDeliveryErrorSchema.nullable(),
  next_attempt_at: UTC_TIMESTAMP.nullable(),
}).strict()

export const IntegrationDeliveryListSchema = z.object({
  items: z.array(IntegrationDeliverySchema),
  total: z.number().int().nonnegative(),
}).strict()

export type IntegrationEventEnvelope = z.infer<typeof IntegrationEventEnvelopeSchema>
export type EventTypeV1 = z.infer<typeof EventTypeV1Schema>
export type SubscriptionEventData = z.infer<typeof SubscriptionEventDataSchema>
export type InvoicePaidEventData = z.infer<typeof InvoicePaidEventDataSchema>
export type LeadCreatedEventData = z.infer<typeof LeadCreatedEventDataSchema>
export type EventV1 = z.infer<typeof EventV1Schema>
export type IntegrationEndpointState = z.infer<typeof IntegrationEndpointStateSchema>
export type IntegrationEndpoint = z.infer<typeof IntegrationEndpointSchema>
export type IntegrationEndpointList = z.infer<typeof IntegrationEndpointListSchema>
export type IntegrationEndpointCreate = z.infer<typeof IntegrationEndpointCreateSchema>
export type IntegrationEndpointUpdate = z.infer<typeof IntegrationEndpointUpdateSchema>
export type IntegrationEndpointWithSecret = z.infer<typeof IntegrationEndpointWithSecretSchema>
export type IntegrationDeliveryStatus = z.infer<typeof IntegrationDeliveryStatusSchema>
export type IntegrationDelivery = z.infer<typeof IntegrationDeliverySchema>
export type IntegrationDeliveryList = z.infer<typeof IntegrationDeliveryListSchema>
