import {
  IntegrationEndpointCreateSchema,
  IntegrationEndpointUpdateSchema,
  type IntegrationDelivery,
  type IntegrationEndpoint,
  type IntegrationEndpointCreate,
  type IntegrationEndpointState,
  type IntegrationEndpointUpdate,
  type IntegrationEventType,
} from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import type { ZodError } from 'zod'

type Translate = (key: string, params?: Record<string, unknown>) => string
type Exists = (key: string) => boolean

/** What the endpoint form holds; the body is built from it and checked with the contract's own schema. */
export interface IntegrationEndpointDraft {
  name: string
  url: string
  eventTypes: readonly string[]
}

/** One owner's event types in the form; `owner` is empty for the types an endpoint holds that no application offers now. */
export interface EventTypeGroup {
  owner: string
  items: { type: string; owner: string }[]
}

export const ENDPOINT_STATE_TONE: Readonly<Record<IntegrationEndpointState, StatusTone>> = {
  active: 'success',
  disabled_failing: 'destructive',
  disabled: 'neutral',
}

export const DELIVERY_STATUS_TONE: Readonly<Record<IntegrationDelivery['status'], StatusTone>> = {
  delivered: 'success',
  failed: 'destructive',
}

// The server accepts the event id as a lowercase UUID version 4 only (`controllers/endpoints.py`).
const EVENT_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

/** The customer-facing name of an event type; a type a newer server adds shows its code. */
export function integrationEventTypeLabel(type: string, t: Translate, te: Exists): string {
  const key = `integrations.endpoints.eventType.${type}`
  return te(key) ? t(key) : type
}

/** The customer-facing name of the application that registered a type; an unknown owner shows its code. */
export function integrationEventOwnerLabel(owner: string, t: Translate, te: Exists): string {
  if (!owner) return t('integrations.endpoints.form.unavailable')
  const key = `integrations.endpoints.owner.${owner}`
  return te(key) ? t(key) : owner
}

/** The types grouped by owner, owners and types in a stable order; the selected types no application offers now close the list. */
export function groupEventTypes(items: readonly IntegrationEventType[], selected: readonly string[] = []): EventTypeGroup[] {
  const byOwner = new Map<string, IntegrationEventType[]>()
  for (const item of items) byOwner.set(item.owner, [...(byOwner.get(item.owner) ?? []), item])
  const groups = [...byOwner.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([owner, list]) => ({ owner, items: [...list].sort((a, b) => a.type.localeCompare(b.type)) }))
  const offered = new Set(items.map(item => item.type))
  const leftovers = [...new Set(selected)].filter(type => !offered.has(type)).sort().map(type => ({ type, owner: '' }))
  return leftovers.length ? [...groups, { owner: '', items: leftovers }] : groups
}

const sameSet = (a: readonly string[], b: readonly string[]) => a.length === b.length && new Set([...a, ...b]).size === a.length

function messageKey(field: string): string {
  if (field === 'url') return 'urlInvalid'
  if (field === 'event_types') return 'eventTypesRequired'
  return 'required'
}

/** The first problem per field of a failed schema check, as locale keys under `integrations.endpoints.errors`. */
export function endpointFieldErrors(error: ZodError): Record<string, string> {
  const errors: Record<string, string> = {}
  for (const issue of error.issues) errors[String(issue.path[0] ?? 'name')] ??= messageKey(String(issue.path[0] ?? 'name'))
  return errors
}

/** The create body of a draft, checked with the contract's schema (the same rules as the server, the address rules apart), or the errors per field. */
export function endpointCreateBodyFor(draft: IntegrationEndpointDraft): { body: IntegrationEndpointCreate } | { errors: Record<string, string> } {
  const parsed = IntegrationEndpointCreateSchema.safeParse({ name: draft.name, url: draft.url.trim(), event_types: [...draft.eventTypes] })
  return parsed.success ? { body: parsed.data } : { errors: endpointFieldErrors(parsed.error) }
}

/** The update body of the edit form: only what changed, checked with the contract's schema, or the errors per field. */
export function endpointUpdateBodyFor(endpoint: IntegrationEndpoint, draft: IntegrationEndpointDraft): { body: IntegrationEndpointUpdate } | { errors: Record<string, string> } {
  const url = draft.url.trim()
  const candidate: IntegrationEndpointUpdate = {
    ...(draft.name.trim() !== endpoint.name ? { name: draft.name } : {}),
    ...(url !== endpoint.url ? { url } : {}),
    ...(sameSet(draft.eventTypes, endpoint.event_types) ? {} : { event_types: [...draft.eventTypes] }),
  }
  const parsed = IntegrationEndpointUpdateSchema.safeParse(candidate)
  return parsed.success ? { body: parsed.data } : { errors: endpointFieldErrors(parsed.error) }
}

/** Whether the draft differs from the saved endpoint (a refusable draft counts: it stays savable so the save shows what is wrong). */
export function endpointDraftChanged(endpoint: IntegrationEndpoint, draft: IntegrationEndpointDraft): boolean {
  return draft.name.trim() !== endpoint.name || draft.url.trim() !== endpoint.url || !sameSet(draft.eventTypes, endpoint.event_types)
}

/** The field a server 422 names, as the form's own field. */
export function endpointServerField(field: string | undefined): string | null {
  if (!field) return null
  return field.split(/[.[]/, 1)[0] || null
}

/** The customer-facing text of a delivery's failure class: `http_503` reads «HTTP 503», the other classes have their own wording. */
export function deliveryErrorLabel(error: string, t: Translate, te: Exists): string {
  const http = /^http_([1-5][0-9]{2})$/.exec(error)
  if (http) return t('integrations.endpoints.deliveries.error.http', { status: http[1] })
  const key = `integrations.endpoints.deliveries.error.${error}`
  return te(key) ? t(key) : error
}

/** The first characters of an event id, enough to tell rows apart; the whole id is the cell's title. */
export function shortEventId(id: string): string {
  return id.slice(0, 8)
}

/** The event id a filter text names (lowercased), or undefined while the text is not a whole id. */
export function eventIdFilter(text: string): string | undefined {
  const value = text.trim().toLowerCase()
  return EVENT_ID.test(value) ? value : undefined
}

/** A manual redeliver goes only to an endpoint that is active; an endpoint not in the list yet is left to the server. */
export function canRedeliverTo(endpoint: Pick<IntegrationEndpoint, 'state'> | undefined): boolean {
  return endpoint === undefined || endpoint.state === 'active'
}
