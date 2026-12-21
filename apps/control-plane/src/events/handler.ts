import type { Pool, PoolClient } from 'pg'
import type { z } from 'zod'
import type { Config } from '../config.js'
import { EVENT_TYPE_PATTERN, type ReceivedEvent } from './envelope.js'

// The shape of one event handler and its permanent refusal. Kept apart from the list in handlers.ts, so a handler module
// imports this file and the list imports the handler modules without an import cycle.

/** What the handler factory gets once at start: the pool and the operator configuration (`config.liwanEvents.sourceUrl` included). */
export type EventHandlerContext = { pool: Pool; config: Config }

export type EventHandler<D> = {
  /** The one event type this handler owns. */
  type: string
  /** The handler's schema for `data`; a body that fails it is recorded `rejected` with reason `invalid_data`. */
  data: z.ZodType<D>
  handle(client: PoolClient, event: ReceivedEvent<D>): Promise<void>
}

/** Fixed short code of a refusal; it is stored in received_events.reason, whose CHECK has the same pattern. */
const REASON = /^[a-z_]{1,40}$/

/** A permanent refusal: answered 2xx, recorded `rejected` with `reason`, and processed again if the event is delivered again. */
export class EventRejected extends Error {
  readonly reason: string
  constructor(reason: string) {
    super(reason)
    if (!REASON.test(reason)) throw new Error('EventRejected reason must match ^[a-z_]{1,40}$')
    this.reason = reason
  }
}

/** The handlers by type. A list with a type twice or a malformed type is a programming error, so it fails at start.
 * Handlers of different data types share one list, so its element type is `EventHandler<any>`. */
export function handlerRegistry(handlers: readonly EventHandler<any>[]): ReadonlyMap<string, EventHandler<unknown>> {
  const registry = new Map<string, EventHandler<unknown>>()
  for (const handler of handlers) {
    if (!EVENT_TYPE_PATTERN.test(handler.type)) throw new Error(`event handler type ${handler.type} is not a valid event type`)
    if (registry.has(handler.type)) throw new Error(`event type ${handler.type} has more than one handler`)
    registry.set(handler.type, handler)
  }
  return registry
}
