import { PRE_WRITE_REFUSALS } from '../shared/commercial-recovery.js'

/**
 * An order that opens a workspace (a first deal or a return) is kept this long, from its confirmed payment or, when it asks nothing, from when it was
 * placed (owner decision 2026-12-20). A paid one that the workspace never got is refunded when it closes. This module imports only a list of codes: recovery,
 * the flow, the alerts and the notices read it, and some of them import each other.
 */
export const OPENING_WINDOW_HOURS = 72
/** Before the window closes, by this much, the vendor is told again and the customer is told the day the money goes back. */
export const OPENING_WARNING_HOURS = 24

/**
 * When the window of an opening order began: the payment once it is confirmed (a transfer finance approved counts from its approval, one it still reviews has
 * not started it), or its placing when it asked nothing. Null while finance reviews it. `order` is an alias of `orders`.
 */
export const openingFromSql = (order: string) => `(CASE WHEN EXISTS (SELECT 1 FROM payment_attempts ua JOIN invoices ui ON ui.id=ua.invoice_id WHERE ui.order_id=${order}.id AND ua.review_state='pending') THEN NULL
  ELSE COALESCE((SELECT GREATEST(max(wi.paid_at),max(wa.reviewed_at)) FROM invoices wi LEFT JOIN payment_attempts wa ON wa.invoice_id=wi.id AND wa.review_state='approved' WHERE wi.order_id=${order}.id),${order}.created_at) END)`
/** When it closes; null while the payment waits for finance. */
export const openingEndsSql = (order: string) => `(${openingFromSql(order)}+make_interval(hours => ${OPENING_WINDOW_HOURS}))`
/** A paid order that opens a workspace, still undelivered and not released: what the window keeps. `order` is an alias of `orders`. */
export const keptOpeningSql = (order: string) => `(${order}.kind='new' AND ${order}.payment_state='paid' AND NOT ${order}.cancelled AND ${order}.fulfillment_state<>'applied')`

/**
 * Whether nothing of the order can have reached the workspace: no delivery job, or one whose journal proves it stopped before writing, for this order. A job
 * named and not readable counts as one that may have written. `order` is an alias of `orders`.
 */
const nothingWrittenSql = (order: string) => `NOT EXISTS (SELECT 1 FROM fulfillment_effects ne LEFT JOIN shared_jobs nj ON nj.id=ne.job_id WHERE ne.order_id=${order}.id AND ne.job_id IS NOT NULL
    AND NOT COALESCE(nj.journal->>'may_have_written'='false' AND nj.journal->>'stage' IN ('failed','needs_intervention') AND nj.journal->>'operation_id'=ne.operation_id
      AND nj.journal->>'error_code' IN (${PRE_WRITE_REFUSALS.map(code => `'${code}'`).join(',')}),false))
  AND NOT EXISTS (SELECT 1 FROM shared_jobs oj WHERE oj.payload->'authority'->>'order_id'=${order}.id::text AND oj.state IN ('running','queued','needs_intervention')
    AND NOT EXISTS (SELECT 1 FROM fulfillment_effects oe WHERE oe.order_id=${order}.id AND oe.job_id=oj.id))`

/**
 * Whether the money of a kept order goes back by itself when its window closes, and may go back sooner by hand: its setup stopped (failed or waiting for a
 * person, never while it runs), finance confirmed the payment, and nothing can have been written. The sweep refunds only then, and a refund day is shown or
 * mailed only then; otherwise the team works on it and contacts the customer. `order` is an alias of `orders`.
 */
export const refundComesSql = (order: string) => `(${keptOpeningSql(order)} AND ${order}.fulfillment_state IN ('failed','needs_intervention')
  AND ${openingFromSql(order)} IS NOT NULL AND ${nothingWrittenSql(order)})`
/** The instant the money goes back by itself, or null when it does not. */
export const refundAtSql = (order: string) => `(CASE WHEN ${refundComesSql(order)} THEN ${openingEndsSql(order)} END)`
