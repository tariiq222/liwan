import type { IncomingHttpHeaders } from 'node:http'
import type { Pool, PoolClient } from 'pg'
import type { Config } from '../config.js'
import { transaction } from '../db.js'
import { logCode, logText } from '../log-text.js'
import { EVENT_ID_PATTERN, EVENT_TYPE_PATTERN, envelopeSchema, type Envelope } from './envelope.js'
import { EventRejected, handlerRegistry, type EventHandler } from './handler.js'
import { eventHandlers } from './handlers.js'
import { SIGNATURE_HEADER, verifySignature } from './signature.js'
import { lockEvent, pruneReceivedEvents, recordEvent, storedStatus } from './store.js'

// The receiver of the signed events from the Liwan instance, in the order of the contract (section 4 "Receiving"): verify the
// signature over the raw bytes, then parse, then deduplicate by id and run the type's handler in one transaction.
export const LIWAN_EVENTS_PATH = '/v1/liwan/events'
export const LIWAN_EVENTS_BODY_LIMIT = 64 * 1024
const PRUNE_INTERVAL_MS = 3_600_000
/** Room for any registered type in a stored row; the type of a malformed envelope is cut to it. */
const STORED_TYPE_MAX = 200

export type EventAnswer = { status: number; data: unknown }
export type EventReceiver = (body: Buffer, headers: IncomingHttpHeaders) => Promise<EventAnswer>
/** What createApp takes in tests: handlers that replace the factory's list, and the clock (seconds). */
export type EventReceiverDeps = { eventHandlers?: readonly EventHandler<any>[]; eventsNow?: () => number }

/** One answer for every refused signature, so a refusal never says which check failed. */
const UNAUTHORIZED: EventAnswer = { status: 401, data: { code: 'unauthorized' } }
const RECEIVED: EventAnswer = { status: 200, data: { received: true } }
const DUPLICATE: EventAnswer = { status: 200, data: { received: true, duplicate: true } }
const UNAVAILABLE: EventAnswer = { status: 503, data: { code: 'unavailable', message: 'Event could not be processed' } }

type Outcome = { status: 'handled' | 'ignored' | 'duplicate' } | { status: 'rejected'; reason: string }
type Registry = ReadonlyMap<string, EventHandler<unknown>>

const clockSeconds = () => Math.floor(Date.now() / 1000)

export function createEventReceiver(options: { pool: Pool; secret: string; handlers: readonly EventHandler<any>[]; now?: () => number }): EventReceiver {
  const registry = handlerRegistry(options.handlers)
  const now = options.now ?? clockSeconds
  let pruneDueAt = 0
  // At most once an hour, after a verified request: no timer, and unsigned traffic never reaches the database.
  const pruneWhenDue = () => {
    if (Date.now() < pruneDueAt) return
    pruneDueAt = Date.now() + PRUNE_INTERVAL_MS
    void pruneReceivedEvents(options.pool).catch(error => console.error('[control-plane] liwan event prune failed: %s', logCode(error)))
  }
  return async (body, headers) => {
    if (!verifySignature({ secret: options.secret, header: headers[SIGNATURE_HEADER], body, now: now() })) return UNAUTHORIZED
    try { return await receive(options.pool, registry, body) } finally { pruneWhenDue() }
  }
}

/** The receiver createApp mounts, or undefined when the events are not configured. The handler factory runs here, once. */
export function liwanEventReceiver(pool: Pool, config: Config, deps: EventReceiverDeps = {}): EventReceiver | undefined {
  if (!config.liwanEvents) return undefined
  const handlers = deps.eventHandlers ?? eventHandlers({ pool, config })
  return createEventReceiver({ pool, secret: config.liwanEvents.secret, handlers, now: deps.eventsNow })
}

async function receive(pool: Pool, registry: Registry, body: Buffer): Promise<EventAnswer> {
  const parsed = parseJson(body)
  if (!parsed) {
    logRejected('invalid_json')
    return RECEIVED
  }
  const envelope = envelopeSchema.safeParse(parsed.value)
  if (!envelope.success) return refuseEnvelope(pool, parsed.value)
  const event = envelope.data
  try {
    const outcome = await transaction(pool, client => handleEvent(client, registry, event))
    if (outcome.status === 'rejected') logRejected(outcome.reason, event.id, event.type)
    return outcome.status === 'duplicate' ? DUPLICATE : RECEIVED
  } catch (error) {
    logFailed(error, event.id, event.type)
    return UNAVAILABLE
  }
}

/** Strict UTF-8, then JSON; null when the bytes are neither. */
function parseJson(body: Buffer): { value: unknown } | null {
  try { return { value: JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(body)) } } catch { return null }
}

/** A malformed envelope is answered 2xx; when it still carries a valid id, that id is recorded `rejected`. */
async function refuseEnvelope(pool: Pool, value: unknown): Promise<EventAnswer> {
  const fields = typeof value === 'object' && value !== null ? value as Record<string, unknown> : {}
  const id = typeof fields.id === 'string' && EVENT_ID_PATTERN.test(fields.id) ? fields.id : undefined
  if (id) {
    const type = typeof fields.type === 'string' && EVENT_TYPE_PATTERN.test(fields.type) ? fields.type.slice(0, STORED_TYPE_MAX) : ''
    try {
      await transaction(pool, async (client) => {
        await lockEvent(client, id)
        await recordEvent(client, { id, type, status: 'rejected', reason: 'invalid_envelope', sequence: null })
      })
    } catch (error) {
      logFailed(error, id)
      return UNAVAILABLE
    }
  }
  logRejected('invalid_envelope', id)
  return RECEIVED
}

async function handleEvent(client: PoolClient, registry: Registry, event: Envelope): Promise<Outcome> {
  await lockEvent(client, event.id)
  if (await storedStatus(client, event.id) === 'handled') return { status: 'duplicate' }
  const handler = registry.get(event.type)
  if (!handler) {
    await recordEvent(client, { id: event.id, type: event.type, status: 'ignored', reason: null, sequence: event.sequence })
    return { status: 'ignored' }
  }
  const data = handler.data.safeParse(event.data)
  if (!data.success) return reject(client, event, 'invalid_data')
  await client.query('SAVEPOINT event_handler')
  try {
    await handler.handle(client, { ...event, data: data.data })
  } catch (error) {
    if (!(error instanceof EventRejected)) throw error
    await client.query('ROLLBACK TO SAVEPOINT event_handler')
    return reject(client, event, error.reason)
  }
  await recordEvent(client, { id: event.id, type: event.type, status: 'handled', reason: null, sequence: event.sequence })
  return { status: 'handled' }
}

async function reject(client: PoolClient, event: Envelope, reason: string): Promise<Outcome> {
  await recordEvent(client, { id: event.id, type: event.type, status: 'rejected', reason, sequence: event.sequence })
  return { status: 'rejected', reason }
}

// Log lines carry the id, the type and a fixed code only: never body bytes, the header or the secret.
function logRejected(reason: string, id?: string, type?: string): void {
  console.error('[control-plane] liwan event rejected: %s%s%s', reason, id ? ` id=${id}` : '', type ? ` type=${logText(type, 80)}` : '')
}

function logFailed(error: unknown, id: string, type?: string): void {
  console.error('[control-plane] liwan event failed: id=%s%s error=%s', id, type ? ` type=${logText(type, 80)}` : '', logCode(error))
}
