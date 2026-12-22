import {
  BROWSER_SAFE_SCOPES,
  IntegrationKeyCreateSchema,
  IntegrationKeyUpdateSchema,
  type IntegrationKey,
  type IntegrationKeyCreate,
  type IntegrationKeyKind,
  type IntegrationKeyScope,
  type IntegrationKeyScopeOption,
  type IntegrationKeyUpdate,
} from '@liwan/contracts'
import type { ZodError } from 'zod'

type Translate = (key: string, params?: Record<string, unknown>) => string
type Exists = (key: string) => boolean

/** What the create form holds; the body is built from it and checked with the contract's own schema. */
export interface IntegrationKeyDraft {
  name: string
  kind: IntegrationKeyKind
  scopes: IntegrationKeyScope[]
  boundRecordId: number | null
  customerId: number | null
  rateLimit: string
  originsText: string
}

/** The customer-facing name of a scope; a scope a newer server adds shows its key. */
export function integrationKeyScopeLabel(scope: string, t: Translate, te: Exists): string {
  const key = `integrations.keys.scope.${scope}`
  return te(key) ? t(key) : scope
}

/** The prefix a list shows: the kind's own prefix and the first four characters of the key, never more. */
export function integrationKeyPrefixLabel(key: Pick<IntegrationKey, 'kind' | 'prefix'>): string {
  return `liwan_${key.kind === 'secret' ? 'sk' : 'pk'}_${key.prefix.slice(0, 4)}…`
}

const RELATIVE_UNITS: [Intl.RelativeTimeFormatUnit, number][] = [['day', 86_400_000], ['hour', 3_600_000], ['minute', 60_000]]

/** «2 days ago» in the given locale: the nearest whole unit, at least one minute. */
export function integrationKeyRelativeTime(iso: string, now: number, locale: string): string {
  const diff = new Date(iso).getTime() - now
  const [unit, size] = RELATIVE_UNITS.find(([, ms]) => Math.abs(diff) >= ms) ?? RELATIVE_UNITS[2]!
  return new Intl.RelativeTimeFormat(locale, { numeric: 'auto' }).format(Math.round(diff / size), unit)
}

/** The scopes a kind may hold: a publishable key is offered the browser-safe ones only. */
export function scopesForKind(options: readonly IntegrationKeyScopeOption[], kind: IntegrationKeyKind): IntegrationKeyScopeOption[] {
  return kind === 'publishable' ? options.filter(option => BROWSER_SAFE_SCOPES.includes(option.key)) : [...options]
}

/** One origin per line or separated by commas or spaces, without blanks and repeats. */
export function parseOrigins(text: string): string[] {
  return [...new Set(text.split(/[\s,]+/).map(origin => origin.trim()).filter(Boolean))]
}

/** The bound model of the chosen scopes: null when none needs one, `'conflict'` when two need different ones. */
export function chosenBindingModel(options: readonly IntegrationKeyScopeOption[], scopes: readonly IntegrationKeyScope[]): string | null | 'conflict' {
  const models = new Set(options.filter(option => scopes.includes(option.key) && option.binding_model).map(option => option.binding_model as string))
  if (models.size > 1) return 'conflict'
  return [...models][0] ?? null
}

function messageKey(field: string, code: string, message: string, nested: boolean): string {
  if (field === 'customer_id') return message.includes('names its customer') ? 'customerRequired' : 'customerNotAllowed'
  if (field === 'allowed_origins') {
    if (nested) return 'originInvalid'
    if (code === 'too_big') return 'originsMax'
    return 'originsRequired'
  }
  if (field === 'scopes') return message.includes('browser-safe') ? 'scopeNotBrowserSafe' : 'scopesRequired'
  if (field === 'bound_record') return 'bindingRequired'
  if (field === 'rate_limit_per_minute') return 'rateLimitRange'
  return 'required'
}

/** The first problem per field of a failed schema check, as locale keys under `integrations.keys.errors`. */
export function keyFieldErrors(error: ZodError): Record<string, string> {
  const errors: Record<string, string> = {}
  for (const issue of error.issues) {
    const field = String(issue.path[0] ?? 'name')
    errors[field] ??= messageKey(field, issue.code, issue.message, issue.path.length > 1 && field === 'allowed_origins')
  }
  return errors
}

/** The create body of a draft, checked with the contract's schema (the same rules as the server), or the errors per field. */
export function createBodyFor(draft: IntegrationKeyDraft, options: readonly IntegrationKeyScopeOption[]): { body: IntegrationKeyCreate } | { errors: Record<string, string> } {
  const model = chosenBindingModel(options, draft.scopes)
  if (model === 'conflict') return { errors: { scopes: 'bindingConflict' } }
  const needsCustomer = options.some(option => draft.scopes.includes(option.key) && option.needs_customer)
  const rate = draft.rateLimit.trim()
  const origins = parseOrigins(draft.originsText)
  const candidate = {
    name: draft.name,
    kind: draft.kind,
    scopes: draft.scopes,
    bound_record: model && draft.boundRecordId !== null ? { model, id: draft.boundRecordId } : null,
    customer_id: needsCustomer ? draft.customerId : null,
    rate_limit_per_minute: rate === '' ? Number.NaN : Number(rate),
    allowed_origins: draft.kind === 'publishable' ? origins : null,
  }
  const parsed = IntegrationKeyCreateSchema.safeParse(candidate)
  if (parsed.success) return { body: parsed.data }
  return { errors: keyFieldErrors(parsed.error) }
}

/** The update body of the edit form: only what changed, checked with the contract's schema, or the errors per field. */
export function updateBodyFor(key: IntegrationKey, draft: { name: string; rateLimit: string; originsText: string }): { body: IntegrationKeyUpdate } | { errors: Record<string, string> } {
  const rate = draft.rateLimit.trim()
  const origins = parseOrigins(draft.originsText)
  const candidate: IntegrationKeyUpdate = {
    ...(draft.name.trim() !== key.name ? { name: draft.name } : {}),
    ...(rate !== String(key.rate_limit_per_minute) ? { rate_limit_per_minute: rate === '' ? Number.NaN : Number(rate) } : {}),
    ...(key.kind === 'publishable' && origins.join('\n') !== (key.allowed_origins ?? []).join('\n') ? { allowed_origins: origins } : {}),
  }
  const parsed = IntegrationKeyUpdateSchema.safeParse(candidate)
  return parsed.success ? { body: parsed.data } : { errors: keyFieldErrors(parsed.error) }
}

/** The field a server 422 names, mapped onto the form's own field (a binding or a scope error names its parent). */
export function serverFieldFor(field: string | undefined): string | null {
  if (!field) return null
  const head = field.split(/[.[]/, 1)[0] ?? field
  return head || null
}
