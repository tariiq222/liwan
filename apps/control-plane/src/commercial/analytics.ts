import type { Pool } from 'pg'
import {
  analyticsQuerySchema, analyticsSchema, BUSINESS_TIME_ZONE, type Analytics, type AnalyticsFigure, type AnalyticsFigures, type AnalyticsSnapshot, type Cadence,
} from '@liwan/commercial-contracts'
import {
  bookAt, bookInHistory, DAY_MS, inForceAt, monthEnds, movementIn, notOnlyAiTopupSql, periodBounds, previousPeriod, ratio, recurringOf, riyadhDay, settleTrials, toTimelines,
  type AppliedOrder, type BookAt, type Departed, type Period, type Timelines,
} from './analytics-model.js'
import { CommercialHttpError } from './http-error.js'
import { creditedMinorSql } from './refund-credit.js'
import { nextLifeSql, sameLifeSql } from './customer-return.js'
import { inThisLifeSql, neverPaidTrialSql } from './first-period.js'
import { invoiceDueSql } from './invoice-due.js'
import { usageOf, type SnapshotRow } from './usage.js'

const FALLBACK_CURRENCY = { currency: 'SAR', exponent: 2 }
const TREND_MONTHS = 12
const NEAR_LIMIT_RATIO = 0.8
const LOW_USAGE_RATIO = 0.2
const LIST_LIMIT = 10
/** A queued or applying fulfillment older than this is reported as stalled. */
const STALLED_AFTER_MS = 60 * 60 * 1000
const BILLABLE_STATES = ['active', 'past_due']
/** The state the book reads: a vendor suspension stops the account whatever its own state is. */
const BOOK_STATE_SQL = "CASE WHEN s.manual_suspension AND s.state<>'cancelled' THEN 'suspended' ELSE s.state END"
/** States of a subscription that has left service; `left_service_at` is when it did (null for a row that left before the time was recorded). */
const DEPARTED_STATES = ['suspended', 'cancelled']
const RENEWAL_WINDOWS = [30, 60, 90] as const

type Ask = Pick<Pool, 'query'>
interface Live { subscription_id: string, customer_id: string, customer_name: string, tenant_id: string | null, renewal_at: string | null }
/** `ended`: the cancelled subscriptions and when each left service; their lost recurring revenue is churn. */
interface Book { timelines: Timelines, departed: Departed, ended: ReadonlyMap<string, number>, currency: string, exponent: number, excluded: number }

const available = <T>(value: T): AnalyticsFigure<T> => ({ available: true, value })
const unavailable = (reason: 'no_data' | 'history_not_recorded'): AnalyticsFigure<never> => ({ available: false, reason })
const orNoData = (value: number | null): AnalyticsFigure<number> => (value === null ? unavailable('no_data') : available(value))
const num = (value: unknown): number => Number(value ?? 0)

async function liveSubscriptions(db: Ask): Promise<Live[]> {
  const rows = (await db.query(
    `SELECT s.id AS subscription_id, s.customer_id, c.name AS customer_name, s.tenant_id, s.renewal_at::text AS renewal_at
       FROM subscriptions s JOIN customers c ON c.id = s.customer_id WHERE ${BOOK_STATE_SQL} = ANY($1)`, [BILLABLE_STATES])).rows
  return rows
}

/**
 * Every applied order of every subscription, whatever its state today, priced from its revision. A customer who was cancelled and returned has a timeline for each
 * life, so it left once and is new again; an earlier life is read from the step that started the next one. Orders in other currencies than the book's are dropped and counted.
 */
async function loadBook(db: Ask): Promise<Book> {
  const rows = (await db.query(
    `SELECT CASE WHEN past.id IS NULL THEN o.subscription_id::text ELSE o.subscription_id || ':' || past.id END AS life, o.subscription_id, life.state, life.left_service_at,
            CASE WHEN life.trial_ends_at IS NOT NULL THEN GREATEST(life.trial_ends_at, bought.first_day) END AS trial_ends_at, o.currency, o.exponent, COALESCE(fe.applied_at, o.effective_at, o.created_at) AS applied_at,
            r.snapshot->'recurring_minor' AS recurring_minor, r.snapshot->'extra_branches_minor' AS extra_branches_minor, r.snapshot->'cadence' AS cadence
       FROM orders o
       JOIN subscriptions s ON s.id = o.subscription_id
       JOIN subscription_revisions r ON r.id = o.target_revision_id
       LEFT JOIN fulfillment_effects fe ON fe.order_id = o.id
       LEFT JOIN LATERAL ${nextLifeSql('o.created_at', 's.id')} past ON true
       CROSS JOIN LATERAL (SELECT CASE WHEN past.id IS NULL THEN ${BOOK_STATE_SQL} ELSE 'cancelled' END AS state, CASE WHEN past.id IS NULL THEN s.left_service_at ELSE past.left_service_at END AS left_service_at,
         CASE WHEN past.id IS NULL THEN s.trial_ends_at ELSE past.trial_ends_at END AS trial_ends_at) life
       LEFT JOIN LATERAL (SELECT min(pr.period_start)::timestamp AT TIME ZONE $1 AS first_day FROM renewals pr LEFT JOIN invoices pi ON pi.id = pr.invoice_id WHERE pr.subscription_id = s.id AND CASE WHEN past.id IS NULL
         THEN pr.status = 'paid' AND ${inThisLifeSql('pr.created_at', 's')} ELSE pi.status = 'paid' AND pr.created_at < past.restarted_at AND pr.created_at >= COALESCE(past.started_at, '-infinity') END) bought ON true
      WHERE o.fulfillment_state = 'applied' AND NOT o.cancelled
        -- A trial that ended without a paid period never billed.
        AND NOT CASE WHEN past.id IS NULL THEN s.state IN ('suspended', 'cancelled') AND ${neverPaidTrialSql('s')} ELSE past.trial_ends_at IS NOT NULL AND bought.first_day IS NULL END
        -- A refund that ended its life bought nothing: what that life had applied before the refund ended it is not revenue.
        AND NOT EXISTS (SELECT 1 FROM audit_events e LEFT JOIN invoices ri ON ri.id::text = e.metadata->>'invoice_id' LEFT JOIN orders ro ON ro.id = ri.order_id WHERE e.action = 'subscription.cancellation_effective' AND e.subject = o.subscription_id::text
          AND e.metadata->>'cause' = 'refund' AND COALESCE(fe.applied_at, o.effective_at, o.created_at) <= e.created_at
          AND ${sameLifeSql('COALESCE(ro.created_at, e.created_at)', 'o.created_at', 's.id')})
      ORDER BY o.subscription_id, r.revision`, [BUSINESS_TIME_ZONE])).rows
  const tally = new Map<string, { n: number, exponent: number }>()
  for (const row of rows) tally.set(row.currency, { n: (tally.get(row.currency)?.n ?? 0) + 1, exponent: row.exponent })
  const [currency, { exponent }] = [...tally.entries()].sort((a, b) => b[1].n - a[1].n || a[0].localeCompare(b[0]))[0]
    ?? [FALLBACK_CURRENCY.currency, { exponent: FALLBACK_CURRENCY.exponent }]
  const kept = rows.filter(row => row.currency === currency)
  const orders = kept.map((row): AppliedOrder => ({
    life: row.life, applied_at: new Date(row.applied_at).getTime(),
    ...recurringOf(row, row.cadence as Cadence), paying: row.recurring_minor > 0,
  }))
  const trialEnds = new Map<string, number>(kept.filter(row => row.trial_ends_at).map(row => [row.life, new Date(row.trial_ends_at).getTime()]))
  const departed: Departed = new Map(kept.filter(row => DEPARTED_STATES.includes(row.state)).map(row => [row.life, row.left_service_at ? new Date(row.left_service_at).getTime() : null]))
  const ended = new Map<string, number>(kept.filter(row => row.state === 'cancelled' && row.left_service_at).map(row => [row.life, new Date(row.left_service_at).getTime()]))
  // What reached a subscription after it ended, or would have billed only from a trial end it never saw, never billed.
  const timelines: Timelines = new Map([...settleTrials(toTimelines(orders), trialEnds)]
    .map(([id, timeline]): [string, AppliedOrder[]] => [id, timeline.filter(order => order.applied_at < (ended.get(id) ?? Infinity))]).filter(([, timeline]) => timeline.length))
  const excluded = new Set(rows.filter(row => row.currency !== currency).map(row => row.subscription_id)).size
  return { timelines, departed, ended, currency, exponent, excluded }
}

interface Money { currency: string, exponent: number }
const money = (unit: Money, minor: number) => ({ currency: unit.currency, exponent: unit.exponent, minor })
const moneyFigure = (unit: Money, minor: number) => available(money(unit, Math.max(0, Math.round(minor))))

async function collection(db: Ask, unit: Money, period: Period, now: Date) {
  const { start, end } = periodBounds(period)
  const from = new Date(start), to = new Date(end)
  // The book is read as of the end of the period, or as of now while the period is still running: an invoice due later today is not late yet.
  const asOf = new Date(Math.min(end, now.getTime()))
  const flow = (await db.query(
    // An invoice credited in full was given back: it collected nothing.
    `SELECT COALESCE(SUM(subtotal_minor) FILTER (WHERE status = 'paid' AND paid_at >= $1 AND paid_at < $2 AND total_minor > ${creditedMinorSql('invoices.id')}), 0) AS collected,
            AVG(EXTRACT(EPOCH FROM paid_at - issued_at)) FILTER (WHERE status = 'paid' AND paid_at >= $1 AND paid_at < $2 AND issued_at IS NOT NULL AND paid_at >= issued_at) AS pay_seconds
       FROM invoices WHERE currency = $3`, [from, to, unit.currency])).rows[0]
  const open = (await db.query(
    `SELECT COALESCE(SUM(subtotal_minor), 0) AS outstanding,
            COALESCE(SUM(subtotal_minor) FILTER (WHERE due < $1 AND $1 - due <= interval '30 days'), 0) AS late_30,
            COALESCE(SUM(subtotal_minor) FILTER (WHERE $1 - due > interval '30 days' AND $1 - due <= interval '60 days'), 0) AS late_60,
            COALESCE(SUM(subtotal_minor) FILTER (WHERE $1 - due > interval '60 days'), 0) AS late_over
       FROM (SELECT invoices.*, ${invoiceDueSql('invoices')} AS due FROM invoices) invoices
      WHERE currency = $2 AND issued_at < $1 AND status IN ('issued', 'paid') AND (paid_at IS NULL OR paid_at >= $1)`, [asOf, unit.currency])).rows[0]
  const attempts = (await db.query(
    `SELECT count(*) FILTER (WHERE status = 'succeeded') AS ok, count(*) FILTER (WHERE status = 'failed') AS bad
       FROM payment_attempts WHERE currency = $3 AND created_at >= $1 AND created_at < $2`, [from, to, unit.currency])).rows[0]
  return {
    collected: moneyFigure(unit, num(flow.collected)),
    outstanding: moneyFigure(unit, num(open.outstanding)),
    overdue_0_30: moneyFigure(unit, num(open.late_30)),
    overdue_31_60: moneyFigure(unit, num(open.late_60)),
    overdue_61_plus: moneyFigure(unit, num(open.late_over)),
    payment_success_rate: orNoData(ratio(num(attempts.ok), num(attempts.ok) + num(attempts.bad))),
    avg_days_to_pay: orNoData(flow.pay_seconds === null ? null : num(flow.pay_seconds) / 86_400),
  }
}

async function trialConversion(db: Ask, period: Period, now: Date) {
  const { start, end } = periodBounds(period)
  const row = (await db.query(
    `SELECT count(*) AS ended,
       count(*) FILTER (WHERE EXISTS (SELECT 1 FROM invoices i WHERE i.subscription_id=t.id AND i.status='paid'
         AND i.created_at>=COALESCE(t.started_at,'-infinity') AND i.created_at<COALESCE(t.restarted_at,'infinity') AND i.subtotal_minor>0 AND i.kind='renewal' AND i.total_minor>${creditedMinorSql('i.id')} AND ${notOnlyAiTopupSql('i.id')})) AS paid
     FROM (SELECT id,trial_ends_at,restarted_at AS started_at,NULL::timestamptz AS restarted_at FROM subscriptions WHERE state<>'pending'
       UNION ALL SELECT s.id,past.trial_ends_at,past.started_at,past.restarted_at FROM subscriptions s JOIN audit_events e ON e.subject=s.id::text AND e.step='subscription.resumed' AND e.metadata ? 'restarted_at'
         CROSS JOIN LATERAL (SELECT (e.metadata->>'restarted_at')::timestamptz AS restarted_at,(e.metadata#>>'{earlier_life,started_at}')::timestamptz AS started_at,(e.metadata#>>'{earlier_life,trial_ends_at}')::timestamptz AS trial_ends_at) past) t
     WHERE t.trial_ends_at >= $1 AND t.trial_ends_at < LEAST($2::timestamptz,$3::timestamptz)`,
    [new Date(start), new Date(end), now])).rows[0]
  return { trial_conversion_rate: orNoData(ratio(num(row.paid), num(row.ended))) }
}

async function hoursToReady(db: Ask, period: Period): Promise<AnalyticsFigure<number>> {
  const { start, end } = periodBounds(period)
  const row = (await db.query(
    `SELECT AVG(EXTRACT(EPOCH FROM fe.applied_at - i.paid_at)) AS seconds
       FROM orders o JOIN fulfillment_effects fe ON fe.order_id = o.id JOIN invoices i ON i.order_id = o.id
      WHERE o.kind = 'new' AND o.expected_applied_revision_id IS NULL AND o.fulfillment_state = 'applied' AND NOT o.cancelled AND i.status = 'paid'
        AND i.paid_at <= fe.applied_at AND fe.applied_at >= $1 AND fe.applied_at < $2`, [new Date(start), new Date(end)])).rows[0]
  return orNoData(row.seconds === null ? null : num(row.seconds) / 3600)
}

const historyLost = unavailable('history_not_recorded')

async function figuresFor(db: Ask, book: Book, unit: Money, period: Period, now: Date): Promise<AnalyticsFigures> {
  const { start, end } = periodBounds(period)
  const stock = bookInHistory(book.timelines, book.departed, end, now.getTime())
  const movement = movementIn(book.timelines, book.ended, start, end)
  const opening = bookAt(new Map([...book.timelines].filter(([id]) => (book.departed.get(id) ?? Infinity) >= start)), start)
  const stockMoney = (pick: (at: BookAt) => number) => (stock ? moneyFigure(unit, pick(stock)) : historyLost)
  return {
    revenue: {
      mrr: stockMoney(at => at.mrr_minor), arr: stockMoney(at => at.arr_minor),
      new_mrr: moneyFigure(unit, movement.new_minor), expansion_mrr: moneyFigure(unit, movement.expansion_minor),
      contraction_mrr: moneyFigure(unit, movement.contraction_minor), churned_mrr: moneyFigure(unit, movement.churned_minor),
      arpc: !stock ? historyLost : stock.paying_customers > 0 ? moneyFigure(unit, stock.mrr_minor / stock.paying_customers) : unavailable('no_data'),
      extra_branch_mrr: stockMoney(at => at.branch_mrr_minor),
    },
    collection: await collection(db, unit, period, now),
    customers: {
      active: stock ? available(stock.customers) : historyLost, new: available(movement.new_customers), churned: available(movement.churned_customers),
      churn_rate_by_count: orNoData(ratio(movement.opening_churned_customers, opening.customers)),
      churn_rate_by_revenue: orNoData(ratio(movement.opening_churned_minor, opening.mrr_minor)), ...await trialConversion(db, period, now),
    },
    operations: { avg_hours_to_ready: await hoursToReady(db, period) },
  }
}

interface UsageRow { customer_id: string, customer_name: string, metric: string, used: number, limit: number, ratio: number }
interface Usage { rows: UsageRow[], unavailable: number }

/** For each billable customer with a workspace, its most used limit; reads the latest usage snapshots (one query) against the applied limits. Customers whose usage cannot be read are counted. */
async function usageRows(db: Ask, live: readonly Live[], timelines: Timelines, now: Date): Promise<Usage> {
  const withTenant = live.filter(sub => sub.tenant_id && timelines.has(sub.subscription_id))
  if (!withTenant.length) return { rows: [], unavailable: 0 }
  const featureRows = (await db.query(
    `SELECT s.id, r.snapshot->'entitlement'->'features' AS features
       FROM subscriptions s JOIN subscription_revisions r ON r.id = s.applied_revision_id WHERE s.id = ANY($1)`, [withTenant.map(sub => sub.subscription_id)])).rows
  const features = new Map<string, Record<string, unknown>>(featureRows.map(row => [row.id, row.features ?? {}]))
  const snapshots = new Map<string, SnapshotRow>((await db.query(
    `SELECT DISTINCT ON (tenant_id) tenant_id, observed_at, metrics, freshness FROM usage_snapshots
      WHERE tenant_id = ANY($1) ORDER BY tenant_id, observed_at DESC, id DESC`, [withTenant.map(sub => sub.tenant_id)])).rows.map(row => [row.tenant_id, row]))
  const result: Usage = { rows: [], unavailable: 0 }
  for (const sub of withTenant) {
    const limits = Object.fromEntries(Object.entries(features.get(sub.subscription_id) ?? {}).filter((entry): entry is [string, number] => typeof entry[1] === 'number'))
    if (!Object.keys(limits).length) continue
    const usage = usageOf(snapshots.get(sub.tenant_id!), limits, now)
    const measured = usage.metrics.filter(metric => metric.used !== null && metric.limit !== null && metric.limit > 0)
    const top = measured.map(metric => ({ metric: metric.key, used: metric.used!, limit: metric.limit!, ratio: metric.used! / metric.limit! }))
      .sort((a, b) => b.ratio - a.ratio)[0]
    if (usage.freshness === 'unavailable') result.unavailable += 1
    else if (top) result.rows.push({ customer_id: sub.customer_id, customer_name: sub.customer_name, ...top })
  }
  return result
}

async function stalledFulfillments(db: Ask, now: Date): Promise<AnalyticsSnapshot['stalled_fulfillments']> {
  const rows = (await db.query(
    `SELECT o.id AS order_id, o.customer_id, c.name AS customer_name, o.fulfillment_state, o.created_at
       FROM orders o JOIN customers c ON c.id = o.customer_id
      WHERE NOT o.cancelled AND o.payment_state IN ('paid', 'not_required')
        AND (o.fulfillment_state IN ('failed', 'needs_intervention') OR (o.fulfillment_state IN ('queued', 'applying') AND o.created_at < $1))
      ORDER BY o.created_at`, [new Date(now.getTime() - STALLED_AFTER_MS)])).rows
  return {
    count: rows.length,
    items: rows.slice(0, LIST_LIMIT).map(row => ({
      order_id: row.order_id, customer_id: row.customer_id, customer_name: row.customer_name, fulfillment_state: row.fulfillment_state,
      age_hours: Math.max(0, (now.getTime() - new Date(row.created_at).getTime()) / 3_600_000),
    })),
  }
}

async function snapshotOf(db: Pool, live: readonly Live[], book: Book, unit: Money, current: Period, now: Date): Promise<AnalyticsSnapshot> {
  const nowMs = now.getTime()
  const { timelines } = book
  const present = bookInHistory(timelines, book.departed, nowMs + 1, nowMs)!
  const states = (await db.query(`SELECT ${BOOK_STATE_SQL} AS state, count(*) AS count FROM subscriptions s GROUP BY 1 ORDER BY 1`)).rows
  const { start, end } = periodBounds(current)
  const usage = await usageRows(db, live, timelines, now)
  const byRatio = (a: UsageRow, b: UsageRow) => b.ratio - a.ratio
  const today = riyadhDay(nowMs)
  const renewals = RENEWAL_WINDOWS.map(days => {
    const limit = new Date(Date.parse(today) + days * DAY_MS).toISOString().slice(0, 10)
    const due = live.filter(sub => sub.renewal_at !== null && sub.renewal_at >= today && sub.renewal_at <= limit)
      .map(sub => inForceAt(timelines.get(sub.subscription_id) ?? [], nowMs + 1)).filter(order => order?.paying)
    const value = due.reduce((sum, order) => sum + order!.cycle_minor, 0)
    return { within_days: days, count: due.length, value: money(unit, value) }
  })
  return {
    states: states.map(row => ({ state: row.state, count: num(row.count) })),
    usage_unavailable: usage.unavailable,
    upsell: usage.rows.filter(row => row.ratio >= NEAR_LIMIT_RATIO).sort(byRatio).slice(0, LIST_LIMIT),
    low_usage: usage.rows.filter(row => row.ratio < LOW_USAGE_RATIO).sort((a, b) => a.ratio - b.ratio).slice(0, LIST_LIMIT),
    renewals,
    stalled_fulfillments: await stalledFulfillments(db, now),
  }
}

/** The vendor analytics: figures for `period` and the period before it, a 12-month MRR trend, and the present state of risks and opportunities. */
export async function getAnalytics(pool: Pool, period: Period, now: Date = new Date()): Promise<Analytics> {
  const live = await liveSubscriptions(pool)
  const book = await loadBook(pool)
  const unit = { currency: book.currency, exponent: book.exponent }
  const trend = monthEnds(period.to, TREND_MONTHS).map(({ month, end }) => {
    const at = bookInHistory(book.timelines, book.departed, end, now.getTime())
    return at
      ? { month, mrr: moneyFigure(unit, at.mrr_minor), customers: available(at.customers) }
      : { month, mrr: historyLost, customers: historyLost }
  })
  const previous = previousPeriod(period)
  return analyticsSchema.parse({
    period, previous_period: previous, currency: book.currency, exponent: book.exponent, excluded_subscriptions: book.excluded,
    generated_at: now.toISOString(),
    current: await figuresFor(pool, book, unit, period, now),
    previous: await figuresFor(pool, book, unit, previous, now),
    trend,
    snapshot: await snapshotOf(pool, live, book, unit, period, now),
  })
}

/** GET /v1/commercial/analytics?from=YYYY-MM-DD&to=YYYY-MM-DD */
export async function analyticsFromQuery(pool: Pool, url: URL): Promise<Analytics> {
  const parsed = analyticsQuerySchema.safeParse({ from: url.searchParams.get('from') ?? '', to: url.searchParams.get('to') ?? '' })
  if (!parsed.success) throw new CommercialHttpError('invalid', 422, parsed.error.issues[0]?.path.join('.') || 'to')
  return getAnalytics(pool, parsed.data)
}
