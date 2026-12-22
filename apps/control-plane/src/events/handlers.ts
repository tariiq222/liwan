import { billingSourceHandlers } from '../billing-source/handlers.js'
import type { EventHandler, EventHandlerContext } from './handler.js'

// The handlers of the signed events from the Liwan instance (POST /v1/liwan/events, receiver.ts). A later part adds its handler
// to the list `eventHandlers` returns; one handler per type, and the receiver refuses a list with a duplicate or malformed type at start.
//
// The contract every handler keeps:
// - The factory runs once, when createApp starts with the events configured. A handler takes what it needs (the pool, the Liwan
//   instance's `config.liwanEvents.sourceUrl`, its own operator settings) from the context; it never reads process.env itself.
// - It runs inside the receiver's transaction, on the client it is given, so its writes and the `handled` mark commit together.
// - It is idempotent on its business key. For `subscription.*` that is `data.id` with `data.revision`: the handler locks its own
//   row with `SELECT ... FOR UPDATE` and returns normally for an older or equal revision, which marks the event handled.
// - A permanent refusal throws `EventRejected(reason)`: its writes are rolled back, the event is recorded `rejected` (the owner
//   alert reports it), answered 2xx, and processed again if it is delivered again.
// - Any other throw is a transient failure: nothing is recorded, the answer is 503 and the sender retries.
// - Delivery order between events is not guaranteed; `sequence` is only a hint.
// The data schemas of the catalogue the control plane owns are in catalogue.ts.
// Handlers of different data types share one list, so its element type is `EventHandler<any>`.
export function eventHandlers(context: EventHandlerContext): readonly EventHandler<any>[] {
  return context.config.billingSource ? billingSourceHandlers(context) : []
}
