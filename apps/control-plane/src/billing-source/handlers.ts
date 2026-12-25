import { requireInvoiceCutoff } from '../config.js'
import type { EventHandler, EventHandlerContext } from '../events/handler.js'
import { invoicePaidSchema, subscriptionSnapshotSchema } from '../events/catalogue.js'
import { applyPaidInvoiceEvent, type PaidInvoiceContext } from './paid-invoices.js'
import { applySnapshot } from './snapshot-store.js'

const SUBSCRIPTION_EVENT_TYPES = ['subscription.created', 'subscription.updated', 'subscription.ended']

function contextOf({ config }: EventHandlerContext): PaidInvoiceContext {
  if (!config.billingSource) throw new Error('billing source is not configured')
  return { mapping: config.billingSource.mapping, now: () => new Date(), invoicesFrom: requireInvoiceCutoff(config.billingSource) }
}

/**
 * The four handlers of this source, for an instance that has the billing source configured. The event type is not
 * interpreted: the snapshot's `status` and `revision` decide, and a lower or equal revision is a no-op answered handled.
 * Every handler writes in the receiver's transaction; a refusal is an `EventRejected`, anything else is retried by the sender.
 */
export function billingSourceHandlers(context: EventHandlerContext): readonly EventHandler<any>[] {
  const ctx = contextOf(context)
  return [
    ...SUBSCRIPTION_EVENT_TYPES.map(type => ({
      type, data: subscriptionSnapshotSchema,
      handle: async (client, event) => { await applySnapshot(client, event.data, 'event', ctx) },
    } satisfies EventHandler<typeof subscriptionSnapshotSchema._output>)),
    {
      type: 'finance.invoice.paid', data: invoicePaidSchema,
      handle: async (client, event) => { await applyPaidInvoiceEvent(client, { at: event.occurred_at, invoice: event.data }, ctx) },
    } satisfies EventHandler<typeof invoicePaidSchema._output>,
  ]
}
