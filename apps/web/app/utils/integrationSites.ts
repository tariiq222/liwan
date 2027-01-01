import {
  INTEGRATION_KEY_RATE_LIMIT_DEFAULT,
  INTEGRATION_SITE_VISITOR_LIMIT_DEFAULT,
  IntegrationSiteCreateSchema,
  IntegrationSiteUpdateSchema,
  type IntegrationConnection,
  type IntegrationProvider,
  type IntegrationSite,
  type IntegrationSiteComponentDefinition,
  type IntegrationSiteComponentUpdate,
  type IntegrationSiteCreate,
  type IntegrationSiteField,
  type IntegrationSiteUpdate,
} from '@liwan/contracts'
import type { ZodError } from 'zod'
import { ApiError } from '../composables/useApi'
import { saveErrorMessage } from './formFeedback'
import { integrationErrorText } from './integrationLabels'

type Translate = (key: string) => string
type Exists = (key: string) => boolean
type SiteComponent = IntegrationSite['components'][number]
type ReadValue = SiteComponent['values'][string]
type Errors = Record<string, string>

/** The path below the company's own host under which every website route sits. */
export const INTEGRATION_SITE_API_PATH = '/api/v1/integration'

/** The site's field that names the account of its human check. */
export const SITE_CONNECTION_FIELD = 'human_check_connection_id'

/** What the site form holds; the body is built from it and checked with the contract's own schema. */
export interface IntegrationSiteDraft {
  name: string
  originsText: string
  connectionId: number | null
  visitorLimit: string
  rateLimit: string
}

export function siteDraftOf(site?: IntegrationSite): IntegrationSiteDraft {
  return {
    name: site?.name ?? '',
    originsText: site?.key.allowed_origins.join('\n') ?? '',
    connectionId: site?.human_check_connection?.id ?? null,
    visitorLimit: String(site?.visitor_limit_per_minute ?? INTEGRATION_SITE_VISITOR_LIMIT_DEFAULT),
    rateLimit: String(site?.key.rate_limit_per_minute ?? INTEGRATION_KEY_RATE_LIMIT_DEFAULT),
  }
}

/** One origin per line or separated by commas or spaces, without blanks and repeats. */
export function parseOrigins(text: string): string[] {
  return [...new Set(text.split(/[\s,]+/).map(origin => origin.trim()).filter(Boolean))]
}

const number = (text: string) => (text.trim() === '' ? Number.NaN : Number(text))

function messageKey(field: string, code: string, nested: boolean): string {
  if (field === 'allowed_origins') {
    if (nested) return 'originInvalid'
    return code === 'too_big' ? 'originsMax' : 'originsRequired'
  }
  if (field === 'visitor_limit_per_minute') return 'visitorLimitRange'
  if (field === 'rate_limit_per_minute') return 'rateLimitRange'
  return 'required'
}

/** The first problem per field of a failed schema check, as locale keys under `integrations.sites.errors`. */
export function siteFieldErrors(error: ZodError): Errors {
  const errors: Errors = {}
  for (const issue of error.issues) {
    const field = String(issue.path[0] ?? 'name')
    errors[field] ??= messageKey(field, issue.code, issue.path.length > 1)
  }
  return errors
}

export function siteCreateBodyFor(draft: IntegrationSiteDraft): { body: IntegrationSiteCreate } | { errors: Errors } {
  const parsed = IntegrationSiteCreateSchema.safeParse({
    name: draft.name,
    allowed_origins: parseOrigins(draft.originsText),
    human_check_connection_id: draft.connectionId,
    visitor_limit_per_minute: number(draft.visitorLimit),
    rate_limit_per_minute: number(draft.rateLimit),
  })
  return parsed.success ? { body: parsed.data } : { errors: siteFieldErrors(parsed.error) }
}

/**
 * Only what changed, with the revision it was made from. `null` when nothing did. `components` are the ones on offer: the
 * account of the human check stays while one that is on needs it.
 */
export function siteUpdateBodyFor(site: IntegrationSite, draft: IntegrationSiteDraft, components: readonly IntegrationSiteComponentDefinition[]): { body: IntegrationSiteUpdate | null } | { errors: Errors } {
  const saved = siteDraftOf(site)
  const origins = parseOrigins(draft.originsText)
  const changes = {
    ...(draft.name.trim() !== site.name ? { name: draft.name } : {}),
    ...(origins.join('\n') !== saved.originsText ? { allowed_origins: origins } : {}),
    ...(draft.connectionId !== saved.connectionId ? { human_check_connection_id: draft.connectionId } : {}),
    ...(draft.visitorLimit.trim() !== saved.visitorLimit ? { visitor_limit_per_minute: number(draft.visitorLimit) } : {}),
    ...(draft.rateLimit.trim() !== saved.rateLimit ? { rate_limit_per_minute: number(draft.rateLimit) } : {}),
  }
  if (!Object.keys(changes).length) return { body: null }
  const parsed = IntegrationSiteUpdateSchema.safeParse({ revision: site.revision, ...changes })
  const on = new Set(site.components.filter(component => component.enabled).map(component => component.key))
  const accountNeeded = changes.human_check_connection_id === null && components.some(component => on.has(component.key) && takesVisitorData(component))
  const errors = { ...(parsed.success ? {} : siteFieldErrors(parsed.error)), ...(accountNeeded ? { [SITE_CONNECTION_FIELD]: 'connectionInUse' } : {}) }
  return parsed.success && !accountNeeded ? { body: parsed.data } : { errors }
}

// ----- A component's switch and fields -----

export type IntegrationSiteValue = boolean | string | number | null
export type IntegrationSiteRow = Record<string, IntegrationSiteValue>
export type IntegrationSiteFieldDraft = IntegrationSiteValue | number[] | IntegrationSiteRow[]
export interface IntegrationSiteComponentDraft {
  enabled: boolean
  values: Record<string, IntegrationSiteFieldDraft>
}

function scalarDraft(field: Pick<IntegrationSiteField, 'type'>, value: ReadValue | undefined): IntegrationSiteValue {
  if (field.type === 'boolean') return value === true
  if (field.type === 'relation') return value && typeof value === 'object' && 'id' in value ? value.id : null
  if (field.type === 'selection') return typeof value === 'string' ? value : null
  return value === null || value === undefined ? '' : String(value)
}

export function emptyRow(field: IntegrationSiteField): IntegrationSiteRow {
  return Object.fromEntries((field.columns ?? []).map(column => [column.name, scalarDraft(column, undefined)]))
}

function fieldDraft(field: IntegrationSiteField, value: ReadValue | undefined): IntegrationSiteFieldDraft {
  const list = Array.isArray(value) ? value : []
  if (field.type === 'relations') return list.map(item => item.id)
  if (field.type !== 'rows') return scalarDraft(field, value)
  return list.map(row => Object.fromEntries((field.columns ?? []).map(column => [column.name, scalarDraft(column, (row as Record<string, ReadValue>)[column.name])])))
}

/** The draft of one component of a site; a component the site never held starts off and empty. */
export function componentDraftOf(definition: IntegrationSiteComponentDefinition, component?: SiteComponent): IntegrationSiteComponentDraft {
  return {
    enabled: component?.enabled ?? false,
    values: Object.fromEntries(definition.fields.map(field => [field.name, fieldDraft(field, component?.values[field.name])])),
  }
}

const isEmpty = (value: IntegrationSiteFieldDraft | undefined) =>
  value === null || value === undefined || (typeof value === 'string' && !value.trim()) || (Array.isArray(value) && !value.length)

const badInteger = (field: Pick<IntegrationSiteField, 'type'>, value: IntegrationSiteFieldDraft | undefined) =>
  field.type === 'integer' && !isEmpty(value) && !Number.isInteger(Number(value))

/** A text column called `name` is what its row goes by, so two rows of a site cannot share it. */
function repeatsName(field: IntegrationSiteField, rows: readonly IntegrationSiteRow[]): boolean {
  if (!field.columns?.some(column => column.name === 'name' && column.type === 'text')) return false
  const names = rows.map(row => String(row.name ?? '').trim()).filter(Boolean)
  return new Set(names).size < names.length
}

function fieldError(field: IntegrationSiteField, value: IntegrationSiteFieldDraft | undefined): string | null {
  if (field.required && isEmpty(value)) return 'required'
  if (badInteger(field, value)) return 'integer'
  if (field.type !== 'rows') return null
  if (repeatsName(field, (value ?? []) as IntegrationSiteRow[])) return 'nameRepeated'
  for (const row of (value ?? []) as IntegrationSiteRow[]) {
    for (const column of field.columns ?? []) {
      if (column.required && isEmpty(row[column.name])) return 'columnRequired'
      if (badInteger(column, row[column.name])) return 'integer'
    }
  }
  return null
}

function written(field: Pick<IntegrationSiteField, 'type'>, value: IntegrationSiteValue | undefined): IntegrationSiteValue {
  if (field.type === 'integer') return isEmpty(value) ? null : Number(value)
  if (field.type === 'text') return String(value ?? '').trim()
  return value ?? null
}

/** A component that accepts anything from visitors needs the human check. */
function takesVisitorData(definition: Pick<IntegrationSiteComponentDefinition, 'scopes'>): boolean {
  return definition.scopes.some(scope => !scope.endsWith('.read'))
}

/**
 * The body of a component's save, or the errors per field; the account of the human check is one of the site's own.
 * Switching off sends no values, so the site keeps them for the next time.
 */
export function componentUpdateBodyFor(site: IntegrationSite, component: IntegrationSiteComponentDefinition, draft: IntegrationSiteComponentDraft): { body: IntegrationSiteComponentUpdate } | { errors: Errors } {
  if (!draft.enabled) return { body: { revision: site.revision, enabled: false } }
  const errors: Errors = {}
  for (const field of component.fields) {
    const error = fieldError(field, draft.values[field.name])
    if (error) errors[field.name] = error
  }
  if (takesVisitorData(component) && !site.human_check_connection) errors[SITE_CONNECTION_FIELD] = 'connectionRequired'
  if (Object.keys(errors).length) return { errors }
  const values = Object.fromEntries(component.fields.map((field) => {
    const value = draft.values[field.name]
    if (field.type === 'relations') return [field.name, value as number[]]
    if (field.type === 'rows') return [field.name, (value as IntegrationSiteRow[]).map(row => Object.fromEntries((field.columns ?? []).map(column => [column.name, written(column, row[column.name])])))]
    return [field.name, written(field, value as IntegrationSiteValue)]
  }))
  return { body: { revision: site.revision, enabled: true, ...(component.fields.length ? { values } : {}) } }
}

// ----- Refusals -----

/** The site was saved from another revision than the one the request was made from; no other 409 says that. */
export function isStaleSite(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409 && error.code === 'conflict'
}

const isMissing = (error: unknown) => error instanceof ApiError && error.status === 404

/** Why a write to a site was refused. */
export function siteErrorText(error: unknown, t: Translate): string {
  return isMissing(error) ? t('integrations.sites.errors.notFound') : integrationErrorText(error, t)
}

/**
 * Why a component was not saved. The rules of its fields are its application's, so a 422 shows the API's own words; a 404
 * is the site or the component, whose application may have closed meanwhile.
 */
export function componentErrorText(error: unknown, t: Translate): string {
  if (isMissing(error)) return t('integrations.sites.errors.componentNotFound')
  return error instanceof ApiError && error.status === 422
    ? saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))
    : integrationErrorText(error, t)
}

// ----- Presentation -----

/** The locale text of a label an application registers, or the key itself. */
export function siteLabel(key: string, t: Translate, te: Exists): string {
  return te(key) ? t(key) : key
}

/** Whether a field or column is set to one of the options its application lists. */
export function takesOptions(field: Pick<IntegrationSiteField, 'type'>): boolean {
  return field.type === 'selection' || field.type === 'relation' || field.type === 'relations'
}

/** The rule of one field of a component in words (`path` is `field` or `field.column`), when the locale has one. */
export function siteFieldHint(componentKey: string, path: string, t: Translate, te: Exists): string | undefined {
  const key = `integrations.sites.componentHint.${componentKey}.${path}`
  return te(key) ? t(key) : undefined
}

/** The prefix a list shows: the site key's own prefix and its first four characters, never more. */
export function integrationSiteKeyPrefixLabel(prefix: string): string {
  return `liwan_pk_${prefix.slice(0, 4)}…`
}

/** The connected accounts a site's forms can be checked with. */
export function humanCheckConnections(connections: readonly IntegrationConnection[], providers: readonly IntegrationProvider[]): (IntegrationConnection & { id: number })[] {
  const codes = new Set(providers.filter(provider => provider.capabilities.includes('human_check')).map(provider => provider.code))
  return connections.filter((item): item is IntegrationConnection & { id: number } => item.id !== null && item.state === 'connected' && codes.has(item.provider))
}

/** What a website's code needs to call this company: the address, where its key goes and the human check's public key. */
export function integrationSiteSnippet({ origin, siteKey }: { origin: string; siteKey: string | null }): string {
  return [
    `const LIWAN_API = ${JSON.stringify(`${origin}${INTEGRATION_SITE_API_PATH}`)}`,
    '// Paste the website key here. It is shown once, when the website is added or the key is replaced.',
    `const LIWAN_SITE_KEY = 'YOUR_WEBSITE_KEY'`,
    ...(siteKey ? ['// Public key of the Turnstile widget on your forms.', `const TURNSTILE_SITE_KEY = ${JSON.stringify(siteKey)}`] : []),
    '// Send every request with the header: Authorization: `Bearer ${LIWAN_SITE_KEY}`',
  ].join('\n')
}
