import type { PoolClient } from 'pg'
import { AI_UNITS_MAX } from '@liwan/commercial-contracts'
import type { InvoicePaid } from '../events/catalogue.js'
import { grantedUnits, pushAiEntitlement } from '../commercial/ai-ledger.js'
import { customerOfTenant } from '../entitlements/store.js'
import { evaluateSubscription } from './evaluate.js'
import { openIssue, resolveIssue } from './issues.js'
import { packOf, type BillingSourceContext } from './mapping.js'

type Queryable = Pick<PoolClient, 'query'>
type Hold = 'customer_unknown' | 'customer_ambiguous' | 'other_source' | 'customer_missing'
type Refusal = 'over_cap' | 'quantity_invalid'
type Pack = Exclude<ReturnType<typeof packOf>, 'other' | 'unmapped'>
type Candidate = { subscription_id: string; control_tenant_id: string; source: string | null }

/**
 * Locks every subscription of the customer reference in id order (the first lock of this writer's order), then returns
 * the ones a pack can credit: bound to a tenant and not ended.
 */
export async function lockCandidates(client: Queryable, customerRef: string): Promise<Candidate[]> {
  await client.query('SELECT 1 FROM billing_source_subscriptions WHERE customer_ref=$1 ORDER BY subscription_id FOR UPDATE', [customerRef])
  return (await client.query(`SELECT b.subscription_id::text AS subscription_id,b.control_tenant_id,st.source FROM billing_source_subscriptions b
    LEFT JOIN entitlement_state st ON st.control_tenant_id=b.control_tenant_id
    WHERE b.customer_ref=$1 AND b.control_tenant_id IS NOT NULL AND b.status<>'ended' ORDER BY b.subscription_id`, [customerRef])).rows
}

/** The one subscription a pack of this customer credits, or why none does. */
function creditTarget(candidates: Candidate[]): Candidate | Hold {
  if (!candidates.length) return 'customer_unknown'
  const own = candidates.filter(candidate => candidate.source === 'billing_source')
  if (!own.length) return 'other_source'
  return own.length === 1 ? own[0]! : 'customer_ambiguous'
}

type Settled = { state: 'held'; cause: Hold } | { state: 'refused'; cause: Refusal } | { state: 'credited'; tenantId: string; amount: bigint }
const held = (cause: Hold): Settled => ({ state: 'held', cause })
const refused = (cause: Refusal): Settled => ({ state: 'refused', cause })

/** An AI pack lands in the ledger only when the balance can also be delivered: the customer row and billing's subscription row exist. */
async function creditAi(client: Queryable, tenantId: string, amount: bigint): Promise<Settled> {
  const customerId = await customerOfTenant(client, tenantId)
  const subscribed = (await client.query('SELECT 1 FROM subscriptions WHERE tenant_id=$1', [tenantId])).rowCount
  if (!customerId || !subscribed) return held('customer_missing')
  await client.query('SELECT id FROM customers WHERE id=$1 FOR UPDATE', [customerId])
  if (BigInt(await grantedUnits(client, customerId)) + amount > BigInt(AI_UNITS_MAX)) return refused('over_cap')
  return { state: 'credited', tenantId, amount }
}

async function settle(client: Queryable, row: { quantity: string }, pack: Pack, candidates: Candidate[]): Promise<Settled> {
  const quantity = Number(row.quantity)
  if (!Number.isSafeInteger(quantity)) return refused('quantity_invalid')
  const target = creditTarget(candidates)
  if (typeof target === 'string') return held(target)
  const amount = BigInt(quantity) * BigInt(pack.perUnit)
  return pack.kind === 'ai' ? creditAi(client, target.control_tenant_id, amount) : { state: 'credited', tenantId: target.control_tenant_id, amount }
}

/** The subject of the issues of one invoice line: the same one for an unmapped code and for a refused credit, never both at once. */
const lineSubject = (invoiceId: string | number, lineNo: number) => `invoice:${invoiceId}:${lineNo}`

/**
 * Stores the pack lines of a paid invoice, once (the invoice id and the line's position are the idempotency key), and
 * credits them when the customer's subscription is known. A line whose code the mapping does not know is kept as `unmapped`,
 * never dropped and never credited; every other kind of line grants nothing here.
 */
export async function recordPaidInvoice(client: PoolClient, invoice: InvoicePaid, ctx: BillingSourceContext): Promise<void> {
  const customerRef = invoice.customer_external_ref
  if (customerRef !== null) await lockCandidates(client, customerRef)
  for (const [lineNo, line] of invoice.lines.entries()) {
    if (line.product_code === null) continue
    const pack = packOf(ctx.mapping, line.product_code)
    if (pack === 'other') continue
    const [state, cause, kind] = pack === 'unmapped' ? ['unmapped', null, null] : ['held', 'customer_unknown', pack.kind]
    if (pack === 'unmapped') await openIssue(client, { kind: 'unmapped_code', subject: lineSubject(invoice.invoice_id, lineNo), detail: { product_code: line.product_code } })
    await client.query(`INSERT INTO billing_source_pack_credits(invoice_id,line_no,customer_ref,product_code,quantity,state,cause,kind)
      VALUES($1,$2,$3,$4,$5,$6,$7,$8) ON CONFLICT (invoice_id,line_no) DO NOTHING`, [invoice.invoice_id, lineNo, customerRef, line.product_code, line.quantity, state, cause, kind])
  }
  if (customerRef !== null) await resolveHeldCredits(client, customerRef, ctx)
}

/**
 * Credits the open ledger rows of a customer reference (`unmapped`, `held` and `refused`), against the mapping and the
 * subscriptions as they are now. A row the mapping now calls another kind of line is deleted; one it still does not know stays
 * and keeps its `unmapped_code` issue; a refusal opens `credit_refused`. Either issue closes when its row leaves that state. A
 * credited storage pack changes the subscription's entitlement, so the subscription is evaluated again; a credited AI pack
 * pushes the customer's balance.
 */
export async function resolveHeldCredits(client: PoolClient, customerRef: string, ctx: BillingSourceContext): Promise<void> {
  const candidates = await lockCandidates(client, customerRef)
  const open = (await client.query(`SELECT invoice_id,line_no,product_code,quantity::text AS quantity,state,cause,kind FROM billing_source_pack_credits
    WHERE customer_ref=$1 AND state IN ('unmapped','held','refused') ORDER BY invoice_id,line_no FOR UPDATE`, [customerRef])).rows
  const storageSubscriptions = new Set<string>()
  const aiCustomers = new Set<string>()
  for (const row of open) {
    const pack = packOf(ctx.mapping, row.product_code)
    if (pack === 'unmapped') continue
    const subject = lineSubject(row.invoice_id, row.line_no)
    await resolveIssue(client, 'unmapped_code', subject)
    if (pack === 'other') {
      await client.query('DELETE FROM billing_source_pack_credits WHERE invoice_id=$1 AND line_no=$2', [row.invoice_id, row.line_no])
      await resolveIssue(client, 'credit_refused', subject)
      continue
    }
    const settled = await settle(client, row, pack, candidates)
    if (settled.state === 'refused') await openIssue(client, { kind: 'credit_refused', subject, detail: { cause: settled.cause, product_code: row.product_code } })
    else await resolveIssue(client, 'credit_refused', subject)
    const credited = settled.state === 'credited'
    // A row that stays in the state, cause and kind it has is not written again: every pass would otherwise rewrite each held row.
    if (!credited && row.state === settled.state && row.cause === settled.cause && row.kind === pack.kind) continue
    await client.query(`UPDATE billing_source_pack_credits SET state=$3,cause=$4,kind=$5,amount=$6,control_tenant_id=$7,credited_at=CASE WHEN $3='credited' THEN now() END
      WHERE invoice_id=$1 AND line_no=$2`, [row.invoice_id, row.line_no, settled.state, credited ? null : settled.cause, pack.kind,
      credited ? settled.amount.toString() : null, credited ? settled.tenantId : null])
    if (!credited) continue
    if (pack.kind === 'storage') storageSubscriptions.add(candidates.find(c => c.control_tenant_id === settled.tenantId)!.subscription_id)
    else aiCustomers.add((await customerOfTenant(client, settled.tenantId))!)
  }
  for (const subscriptionId of storageSubscriptions) await evaluateSubscription(client, subscriptionId, ctx)
  for (const customerId of aiCustomers) await pushAiEntitlement(client, customerId)
}

/** The storage this source's packs added to a tenant, in MB, for the life of its workspace. */
export async function storageCreditMb(client: Queryable, tenantId: string): Promise<bigint> {
  const row = (await client.query(`SELECT COALESCE(sum(amount),0)::text AS total FROM billing_source_pack_credits
    WHERE control_tenant_id=$1 AND state='credited' AND kind='storage'`, [tenantId])).rows[0]
  return BigInt(row.total)
}

/** The units of the customer's workspace credited by this source's AI packs (AI cost units), added to the ledger's total. */
export async function packCreditTotal(db: Queryable, customerId: string, kind: 'ai'): Promise<bigint> {
  const row = (await db.query(`SELECT COALESCE(sum(pc.amount),0)::text AS total FROM billing_source_pack_credits pc
    JOIN customers c ON c.tenant_id=pc.control_tenant_id WHERE c.id=$1 AND pc.state='credited' AND pc.kind=$2`, [customerId, kind])).rows[0]
  return BigInt(row.total)
}
