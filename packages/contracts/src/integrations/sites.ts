import { z } from 'zod'
import { INTEGRATION_KEY_RATE_LIMIT_DEFAULT, IntegrationKeyRateLimitSchema } from './keys'

// Websites of `liwan_integrations_sa`: one site record per customer website, its one publishable key and the
// components switched on for it. Spec: docs/superpowers/specs/2027-01-01-site-connection-foundation-design.md.

/** `https://host[:port]`, lowercase host, no path, no wildcard, no trailing slash. */
export const IntegrationSiteOriginSchema = z.string().regex(/^https:\/\/[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::\d{1,5})?$/)

/** `liwan_pk_` + 32 random bytes in base64url (43 characters). Shown once. */
export const IntegrationSiteKeyValueSchema = z.string().regex(/^liwan_pk_[A-Za-z0-9_-]{43}$/)

/** Writes one visitor may send to a site in a minute. */
export const INTEGRATION_SITE_VISITOR_LIMIT_DEFAULT = 5

const ID = z.number().int().positive()
const REVISION = z.number().int().min(1)
const NAME = z.string().trim().min(1)
const ORIGINS = z.array(IntegrationSiteOriginSchema).min(1).max(20)
const VISITOR_LIMIT = z.number().int().min(1).max(60)

// ----- The components an application registers -----

export const IntegrationSiteFieldTypeSchema = z.enum(['boolean', 'integer', 'selection', 'text', 'relation', 'relations', 'rows'])

const fieldShape = {
  /** The field the owning application adds to the site record. */
  name: z.string().min(1),
  type: IntegrationSiteFieldTypeSchema,
  /** A locale key. */
  label: z.string().min(1),
  required: z.boolean(),
}

const IntegrationSiteColumnSchema = z.strictObject({
  ...fieldShape,
  type: IntegrationSiteFieldTypeSchema.exclude(['relations', 'rows']),
})

export const IntegrationSiteFieldSchema = z.strictObject({
  ...fieldShape,
  columns: z.array(IntegrationSiteColumnSchema).optional(),
}).refine(field => (field.type === 'rows' ? Boolean(field.columns?.length) : field.columns === undefined), { path: ['columns'], message: 'rows, and only rows, have columns' })

export const IntegrationSiteComponentDefinitionSchema = z.strictObject({
  key: z.string().min(1),
  owner: z.string().min(1),
  scopes: z.array(z.string().min(1)),
  /** The capability of the owning application that switching the component on also needs. */
  manage_capability: z.string().min(1),
  label: z.string().min(1),
  fields: z.array(IntegrationSiteFieldSchema),
  can_manage: z.boolean(),
})

export const IntegrationSiteComponentDefinitionListSchema = z.strictObject({
  items: z.array(IntegrationSiteComponentDefinitionSchema),
  total: z.number().int().nonnegative(),
})

/** What one component field, or one column of a rows field, can be set to: a record id or a selection key. */
export const IntegrationSiteOptionListSchema = z.strictObject({
  items: z.array(z.strictObject({ id: z.union([ID, z.string().min(1)]), name: z.string().min(1) })),
  total: z.number().int().nonnegative(),
})

// ----- The site as the settings API reads and writes it -----

const SCALAR = z.union([z.boolean(), z.number(), z.string(), z.null()])
const REF = z.strictObject({ id: ID, name: z.string() })
const ROW = z.object({ id: ID }).catchall(z.union([SCALAR, REF]))
const READ_VALUE = z.union([SCALAR, REF, z.array(REF), z.array(ROW)])
/** A relation is written as its id; rows replace the whole list. */
const WRITTEN_VALUE = z.union([SCALAR, z.array(ID), z.array(z.record(z.string().min(1), SCALAR))])

const IntegrationSiteComponentSchema = z.strictObject({
  key: z.string().min(1),
  enabled: z.boolean(),
  values: z.record(z.string().min(1), READ_VALUE),
})

export const IntegrationSiteSchema = z.strictObject({
  id: ID,
  company_id: ID,
  name: z.string().min(1),
  active: z.boolean(),
  /** Optimistic concurrency: a write carries the revision it was made from; a stale one answers 409. */
  revision: REVISION,
  created_at: z.iso.datetime(),
  /** The Turnstile connection of the write routes; `site_key` is its public key, shown in the snippet. */
  human_check_connection: z.strictObject({ id: ID, label: z.string(), site_key: z.string().min(1) }).nullable(),
  visitor_limit_per_minute: VISITOR_LIMIT,
  key: z.strictObject({
    /** The first 12 characters after `liwan_pk_`. */
    prefix: z.string().regex(/^[A-Za-z0-9_-]{12}$/),
    allowed_origins: ORIGINS,
    rate_limit_per_minute: IntegrationKeyRateLimitSchema,
    last_used_at: z.iso.datetime().nullable(),
    rotated_at: z.iso.datetime().nullable(),
  }),
  components: z.array(IntegrationSiteComponentSchema),
})

export const IntegrationSiteListSchema = z.strictObject({
  items: z.array(IntegrationSiteSchema),
  total: z.number().int().nonnegative(),
})

/** The answer of create and of rotate: the only time the full value is shown. */
export const IntegrationSiteWithValueSchema = z.strictObject({
  site: IntegrationSiteSchema,
  value: IntegrationSiteKeyValueSchema,
})

export const IntegrationSiteCreateSchema = z.strictObject({
  name: NAME,
  allowed_origins: ORIGINS,
  human_check_connection_id: ID.nullable().default(null),
  visitor_limit_per_minute: VISITOR_LIMIT.default(INTEGRATION_SITE_VISITOR_LIMIT_DEFAULT),
  rate_limit_per_minute: IntegrationKeyRateLimitSchema.default(INTEGRATION_KEY_RATE_LIMIT_DEFAULT),
})

export const IntegrationSiteUpdateSchema = z.strictObject({
  revision: REVISION,
  name: NAME.optional(),
  active: z.boolean().optional(),
  allowed_origins: ORIGINS.optional(),
  human_check_connection_id: ID.nullable().optional(),
  visitor_limit_per_minute: VISITOR_LIMIT.optional(),
  rate_limit_per_minute: IntegrationKeyRateLimitSchema.optional(),
}).refine(body => Object.keys(body).length > 1, { message: 'a field to change is required' })

export const IntegrationSiteComponentUpdateSchema = z.strictObject({
  revision: REVISION,
  enabled: z.boolean(),
  values: z.record(z.string().min(1), WRITTEN_VALUE).optional(),
})

export type IntegrationSiteFieldType = z.infer<typeof IntegrationSiteFieldTypeSchema>
export type IntegrationSiteField = z.infer<typeof IntegrationSiteFieldSchema>
export type IntegrationSiteComponentDefinition = z.infer<typeof IntegrationSiteComponentDefinitionSchema>
export type IntegrationSiteComponentDefinitionList = z.infer<typeof IntegrationSiteComponentDefinitionListSchema>
export type IntegrationSiteOptionList = z.infer<typeof IntegrationSiteOptionListSchema>
export type IntegrationSite = z.infer<typeof IntegrationSiteSchema>
export type IntegrationSiteList = z.infer<typeof IntegrationSiteListSchema>
export type IntegrationSiteWithValue = z.infer<typeof IntegrationSiteWithValueSchema>
export type IntegrationSiteCreate = z.input<typeof IntegrationSiteCreateSchema>
export type IntegrationSiteUpdate = z.infer<typeof IntegrationSiteUpdateSchema>
export type IntegrationSiteComponentUpdate = z.infer<typeof IntegrationSiteComponentUpdateSchema>
