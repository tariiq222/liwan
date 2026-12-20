import type { Pool } from 'pg'
import {
  BUSINESS_TIME_ZONE, CLIENT_LIST_PAGE_SIZE, CLIENT_RENEWAL_DAYS, CLIENT_TRIAL_DAYS, clientEndsFilters, clientListSchema, clientSortSchema, clientStateFilterSchema, clientTurnFilterSchema,
  type AgreementFlow, type ClientFigures, type ClientSort, type ClientTurn, type ClientTurnFilter, type Money,
} from '@liwan/commercial-contracts'
import { agreementFlows } from './agreement-flow.js'
import { agreementRecords, type AgreementRecord } from './agreement-records.js'
import { audienceOf, inAnyAudience, seesTurn, type Audience } from './audiences.js'
import { priceBook } from './guide-prices.js'
import { CommercialHttpError } from './http-error.js'
import { cancelledFirstOrderSql, latestUnresolvedOrderSql } from './subscriptions.js'

/** Who reads the board: the account and what it may do. The server decides from this what each row carries. */
export type BoardReader = { actor: number; capabilities: readonly string[] }

const today = `(now() AT TIME ZONE '${BUSINESS_TIME_ZONE}')::date`
const LIVE = "('active','issued','draft')"

// One row per customer (with its workspace, when provisioned) plus one row per workspace without a customer.
// The display state follows the customers list (`customers.ts`, same latest unresolved order and the same branches), with two differences: `setup_required` is a filter here
// and not a state, and a running subscription reads `trial` or `past_due` where the customers list says `active`.
// The terms of a row come from the deal in force and, only for a reader of deals (`$1`), else from the one being made: a customer has at most one of each
// (`agreements_active`, `agreements_open`). Whose turn it is comes from the agreement flow, never from here.
/** `deals` is the SQL boolean of whether the reader reads the deals being made. */
const clientRowsSql = (deals: string) => `WITH client_rows AS (
  SELECT c.id AS customer_id, c.tenant_id, c.name, c.created_at, c.id AS row_key,
    CASE
      WHEN s.id IS NULL THEN NULL
      WHEN o.fulfillment_state IN ('failed','needs_intervention') THEN 'failed'
      WHEN o.payment_state='awaiting_payment' THEN 'awaiting_payment'
      WHEN o.payment_state IN ('refund_pending','refunded') THEN 'failed'
      WHEN o.id IS NOT NULL THEN 'activating'
      WHEN s.state IN ('suspended','cancelled') OR s.manual_suspension THEN 'inactive'
      WHEN s.state='pending' AND ${cancelledFirstOrderSql('s')} THEN 'inactive'
      WHEN s.state='pending' AND s.applied_revision_id IS NULL THEN 'awaiting_payment'
      WHEN s.state='pending' OR s.applied_revision_id IS NULL THEN 'activating'
      WHEN s.state='trialing' THEN 'trial'
      WHEN s.state='past_due' THEN 'past_due'
      ELSE 'active' END AS subscription_state,
    CASE WHEN s.state IN ('trialing','active','past_due') THEN s.renewal_at END AS next_on,
    c.commercial_setup_required AS setup_required, c.admin_login,
    (c.commercial_setup_required OR s.id IS NULL) AS needs_setup,
    t.status AS tenant_status,
    ARRAY(SELECT p.app_id FROM agreement_applications p WHERE p.agreement_id=d.id ORDER BY p.app_id) AS apps,
    d.users, d.storage_mb, d.recurring_minor, d.currency, d.exponent, d.cadence_unit, d.cadence_count,
    d.recurring_minor::numeric / (d.cadence_count * CASE d.cadence_unit WHEN 'year' THEN 12 ELSE 1 END) AS monthly_minor
  FROM customers c
  LEFT JOIN tenants t ON t.id=c.tenant_id
  LEFT JOIN subscriptions s ON s.customer_id=c.id
  LEFT JOIN LATERAL (${latestUnresolvedOrderSql('s.id')}) o ON true
  LEFT JOIN LATERAL (
    SELECT a.* FROM agreements a WHERE a.customer_id=c.id AND a.status IN ${LIVE} AND (a.status='active' OR ${deals}) ORDER BY (a.status='active') DESC, a.created_at DESC LIMIT 1
  ) d ON true
  UNION ALL
  SELECT NULL::uuid, t.id, t.name, t.created_at, t.id,
    NULL, NULL::date, false, NULL, false, t.status,
    ARRAY[]::text[], NULL::int, NULL::int, NULL::bigint, NULL::text, NULL::int, NULL::text, NULL::int, NULL::numeric
  FROM tenants t
  WHERE NOT EXISTS (SELECT 1 FROM customers c WHERE c.tenant_id=t.id)
)`

const filteredSql = `${clientRowsSql('$7::boolean')}, filtered AS (
  SELECT * FROM client_rows r
  WHERE ($1='' OR strpos(lower(r.name),lower($1))>0 OR strpos(lower(r.admin_login),lower($1))>0
      OR r.customer_id::text=lower($1) OR r.tenant_id::text=lower($1)
      OR EXISTS (SELECT 1 FROM shared_registry_bindings b WHERE b.control_tenant_id=r.tenant_id AND strpos(lower(b.host),lower($1))>0)
      OR EXISTS (SELECT 1 FROM shared_registry_hosts h WHERE h.control_tenant_id=r.tenant_id AND strpos(lower(h.host),lower($1))>0))
    AND ($2::text IS NULL OR CASE $2
      WHEN 'setup_required' THEN needs_setup
      WHEN 'no_workspace' THEN customer_id IS NOT NULL AND tenant_id IS NULL
      WHEN 'no_commercial' THEN customer_id IS NULL
      ELSE subscription_state=$2 END)
    AND ($3::int IS NULL OR EXISTS (SELECT 1 FROM agreements sa WHERE sa.customer_id=r.customer_id AND sa.status IN ${LIVE} AND sa.seller_account_id=$3))
    AND ($4::text IS NULL OR $4=ANY(apps))
    AND ($5::int IS NULL OR next_on BETWEEN ${today} AND ${today}+$5)
    AND ($6::uuid[] IS NULL OR customer_id=ANY($6))
)`

const ORDER: Record<ClientSort | 'created', string> = {
  'created': 'created_at DESC, row_key',
  'next': 'next_on ASC NULLS LAST, created_at DESC, row_key',
  '-next': 'next_on DESC NULLS LAST, created_at DESC, row_key',
  'amount': 'currency NULLS LAST, monthly_minor ASC NULLS LAST, created_at DESC, row_key',
  '-amount': 'currency NULLS LAST, monthly_minor DESC NULLS LAST, created_at DESC, row_key',
}

/** A deal of a customer that is not over, with the flow the agreement engine answers for it. A customer has at most two: the one in force and the one being made. */
type Live = { record: AgreementRecord; flow: AgreementFlow }

/** The flows of the live deals of these customers, or of all customers, that the reader may see. One batch for all of them, never one query per customer. */
async function liveFlows(pool: Pool, customerIds: string[] | null, audience: Audience): Promise<Map<string, Live[]>> {
  const byCustomer = new Map<string, Live[]>()
  if (!inAnyAudience(audience)) return byCustomer
  const records = await agreementRecords(pool, `a.status IN ${LIVE} AND ($1::uuid[] IS NULL OR a.customer_id=ANY($1))`, [customerIds])
  const flows = await agreementFlows(pool, records, await priceBook(pool), new Date())
  records.forEach((record, i) => { if (seesTurn(flows[i]!, audience)) byCustomer.set(record.customer_id, [...byCustomer.get(record.customer_id) ?? [], { record, flow: flows[i]! }]) })
  return byCustomer
}

/** Whether the turn is the reader's: the owner's for one who approves, finance's for one who bills, the seller's for the seller. */
const isMine = ({ record, flow }: Live, { audience, actor }: Reading) =>
  flow.turn === 'owner' ? audience.approve : flow.turn === 'finance' ? audience.billing : flow.turn === 'seller' && record.seller?.id === actor
const owes = ({ flow }: Live) => flow.turn === 'customer' && flow.next === 'pay'
const matchesTurn = (filter: ClientTurnFilter, live: Live, reading: Reading) =>
  filter === 'me' ? isMine(live, reading) : filter === 'owing' ? owes(live) : live.flow.turn === filter

/** The deal a row shows: the one that matches the turn filter; else the one a person has to act on the longest, then the one in force. */
function shown(deals: Live[], filter: ClientTurnFilter | null, reading: Reading): Live | null {
  if (filter) return deals.find(deal => matchesTurn(filter, deal, reading)) ?? null
  const waiting = deals.filter(({ flow }) => flow.turn !== 'system' && flow.turn !== 'none').sort((a, b) => a.flow.since.localeCompare(b.flow.since))
  return waiting[0] ?? deals.find(({ record }) => record.status === 'active') ?? deals[0] ?? null
}

const turnOf = (deal: Live, reading: Reading): ClientTurn => {
  const { stage, turn, next, reason, since, on } = deal.flow
  return { stage, turn, next, reason, since, on, mine: isMine(deal, reading) }
}

/** What each figure counts over all customers, from the same predicates the filters use. The two that read deals reach only the audiences that see those deals. */
async function figuresOf(pool: Pool, all: Map<string, Live[]>, reading: Reading, readsMoney: boolean): Promise<ClientFigures> {
  const { audience } = reading
  const { rows: [counts] } = await pool.query(`${clientRowsSql('$1::boolean')} SELECT
      count(*) FILTER (WHERE subscription_state='trial' AND next_on BETWEEN ${today} AND ${today}+${CLIENT_TRIAL_DAYS})::int AS trials_ending,
      count(*) FILTER (WHERE subscription_state='active' AND next_on BETWEEN ${today} AND ${today}+${CLIENT_RENEWAL_DAYS})::int AS renewals
    FROM client_rows`, [audience.deal])
  const deals = [...all.values()]
  const owing = deals.filter(list => list.some(owes))
  const sums = new Map<string, Money>()
  for (const { flow } of deals.flat().filter(owes)) {
    if (!flow.amount) continue
    const key = `${flow.amount.currency}:${flow.amount.exponent}`
    sums.set(key, { ...flow.amount, minor: (sums.get(key)?.minor ?? 0) + flow.amount.minor })
  }
  return {
    ...counts,
    ...(inAnyAudience(audience) ? { waiting_for_me: deals.filter(list => list.some(deal => isMine(deal, reading))).length } : {}),
    ...(audience.billing || audience.deal ? { owing: { count: owing.length, ...(readsMoney ? { amounts: [...sums.values()].sort((a, b) => a.currency.localeCompare(b.currency)) } : {}) } } : {}),
  }
}

/** The reader as the board reads them: who they are and the audiences their grants put them in. */
type Reading = { actor: number; audience: Audience }

function parseId(value: string | null, field: string): number | null {
  if (value === null) return null
  if (!/^\d{1,9}$/.test(value) || Number(value) < 1) throw new CommercialHttpError('invalid', 422, field)
  return Number(value)
}

/**
 * GET /v1/commercial/clients (vendor.read): the tenants board, 25 per page, newest first unless sorted. `q` matches the name, the administrator e-mail and the workspace
 * host as text, and the customer or workspace id exactly; the rows carry none of them but the name (vendor.read already reads the e-mail on the customer record).
 * Filters: `state`, `turn` (whose turn the deal is), `seller`, `app` and `ends` (days until a trial ends or a renewal falls). `sort` is `next` or `amount`, either way round.
 * What reads a deal's workflow goes to those who read agreements, and otherwise only to the audiences that see it on the attention list (`seesTurn`): the turn and its filter, the terms of a deal still being made, the seller and the
 * figures of waiting and owing. Any other reader gets the customer, its status and the capacity in force. Money, as before, only to a role that reads it. `figures=1` adds the figures.
 */
export async function listClients(pool: Pool, url: URL, reader: BoardReader) {
  const param = (name: string) => url.searchParams.get(name)
  const q = (param('q') ?? '').trim()
  if (q.length > 200) throw new CommercialHttpError('invalid', 422, 'q')
  const state = param('state') === null ? null : clientStateFilterSchema.safeParse(param('state'))
  if (state && !state.success) throw new CommercialHttpError('invalid', 422, 'state')
  const turn = param('turn') === null ? null : clientTurnFilterSchema.safeParse(param('turn'))
  if (turn && !turn.success) throw new CommercialHttpError('invalid', 422, 'turn')
  const sort = param('sort') === null ? null : clientSortSchema.safeParse(param('sort'))
  if (sort && !sort.success) throw new CommercialHttpError('invalid', 422, 'sort')
  const seller = parseId(param('seller'), 'seller')
  const ends = param('ends') === null ? null : Number(param('ends'))
  if (ends !== null && !(clientEndsFilters as readonly number[]).includes(ends)) throw new CommercialHttpError('invalid', 422, 'ends')
  const app = param('app')
  if (app !== null && !/^[a-z][a-z0-9_]{0,63}$/.test(app)) throw new CommercialHttpError('invalid', 422, 'app')
  const pageParam = param('page') ?? '1'
  if (!/^\d+$/.test(pageParam) || Number(pageParam) < 1 || Number(pageParam) > 1_000_000) throw new CommercialHttpError('invalid', 422, 'page')
  if (![null, '1'].includes(param('figures'))) throw new CommercialHttpError('invalid', 422, 'figures')

  const audience = audienceOf(reader.capabilities), reading: Reading = { actor: reader.actor, audience }
  const readsMoney = reader.capabilities.includes('vendor.invoices.read') || reader.capabilities.includes('vendor.subscriptions.manage')
  if ((seller !== null && !audience.deal) || (turn && !inAnyAudience(audience)) || (sort?.data.endsWith('amount') && !readsMoney)) throw new CommercialHttpError('forbidden', 403)

  // The turn filter and the figures need the flow of every customer; a plain page needs those of its own rows only.
  const everyone = turn || param('figures') ? await liveFlows(pool, null, audience) : null
  const ids = turn ? [...everyone!].filter(([, deals]) => deals.some(deal => matchesTurn(turn.data!, deal, reading))).map(([id]) => id) : null
  const filters = [q, state?.data ?? null, seller, app, ends, ids, audience.deal]
  // One statement answers the count and the page, so they are one snapshot.
  const [page, apps, sellers] = await Promise.all([
    pool.query(`${filteredSql}, ordered AS (SELECT *, to_char(next_on,'YYYY-MM-DD') AS renewal_at, row_number() OVER (ORDER BY ${ORDER[sort?.data ?? 'created']}) AS ord FROM filtered)
      SELECT (SELECT count(*)::int FROM filtered) AS total, (SELECT count(*) FILTER (WHERE subscription_state='active')::int FROM filtered) AS active,
        COALESCE((SELECT jsonb_agg(to_jsonb(p) ORDER BY p.ord) FROM (SELECT * FROM ordered ORDER BY ord LIMIT $8 OFFSET $9) p), '[]'::jsonb) AS items`,
    [...filters, CLIENT_LIST_PAGE_SIZE, (Number(pageParam) - 1) * CLIENT_LIST_PAGE_SIZE]),
    pool.query(`SELECT DISTINCT p.app_id FROM agreement_applications p JOIN agreements a ON a.id=p.agreement_id WHERE a.status IN ${LIVE} AND (a.status='active' OR $1::boolean) ORDER BY 1`, [audience.deal]),
    audience.deal ? pool.query(`SELECT DISTINCT v.id,v.display_name FROM agreements a JOIN vendor_accounts v ON v.id=a.seller_account_id WHERE a.status IN ${LIVE} ORDER BY v.display_name,v.id`) : null,
  ])
  const { total, active, items: rows } = page.rows[0] as { total: number; active: number; items: Record<string, any>[] }
  const flows = everyone ?? await liveFlows(pool, rows.map(row => row.customer_id).filter(Boolean), audience)
  const items = rows.map(row => {
    const deals = flows.get(row.customer_id) ?? [], deal = shown(deals, turn?.data ?? null, reading)
    const money = readsMoney ? {
      agreed: row.recurring_minor === null ? null : { amount: { currency: row.currency, exponent: row.exponent, minor: Number(row.recurring_minor) }, cadence: { unit: row.cadence_unit, count: row.cadence_count } },
      due: deals.find(owes)?.flow.amount ?? null,
    } : {}
    return {
      customer_id: row.customer_id, tenant_id: row.tenant_id, name: row.name, subscription_state: row.subscription_state, renewal_at: row.renewal_at, setup_required: row.setup_required,
      tenant_status: row.tenant_status, apps: row.apps, users: row.users, storage_mb: row.storage_mb,
      turn: deal && turnOf(deal, reading), ...money, ...(audience.deal ? { seller: deal?.record.seller ?? null } : {}),
    }
  })
  return clientListSchema.parse({
    items, total, active,
    facets: { apps: apps.rows.map(row => row.app_id), ...(sellers ? { sellers: sellers.rows.map(row => ({ id: Number(row.id), display_name: row.display_name })) } : {}) },
    ...(param('figures') ? { figures: await figuresOf(pool, everyone!, reading, readsMoney) } : {}),
  })
}
