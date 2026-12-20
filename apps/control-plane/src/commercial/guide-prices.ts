import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { sarMinorToAiUnits, type GuidePrice, type GuidePriceList, type GuidePricePut } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { aiBillingSettings } from './ai-ledger.js'

/**
 * What sales is guided by, and the floor below which the owner approves. Only the vendor reads it: no renewal, no customer route and no process step does.
 * An item without a price makes every deal that holds it need approval.
 */
async function guideRows(db: Pick<Pool | PoolClient, 'query'>): Promise<GuidePrice[]> {
  const { rows } = await db.query('SELECT item,unit,guide_minor,floor_minor,currency,exponent,included FROM guide_prices ORDER BY item,unit')
  return rows.map(row => ({ ...row, guide_minor: Number(row.guide_minor), floor_minor: Number(row.floor_minor) }))
}

/** What decides whether a deal needs the owner: the guide prices, and the AI allowance a deal gets without naming one. */
export type PriceBook = Pick<GuidePriceList, 'items' | 'ai_default_units'>
export async function priceBook(db: Pick<Pool | PoolClient, 'query'>): Promise<PriceBook> {
  const items = await guideRows(db), { monthly_allowance_minor, usd_rate } = await aiBillingSettings(db as Pick<Pool, 'query'>)
  return { items, ai_default_units: sarMinorToAiUnits(monthly_allowance_minor, usd_rate) }
}

export async function listGuidePrices(db: Pick<Pool | PoolClient, 'query'>): Promise<GuidePriceList> {
  const book = await priceBook(db)
  return { ...book, total: book.items.length }
}

/** Replaces the whole table, a vendor setting like the others. What it held before is kept in the audit row. */
export async function putGuidePrices(pool: Pool, { items, reason }: GuidePricePut, actor: string) {
  return transaction(pool, async client => {
    // Two replacements at once would each see the rows of neither.
    await client.query('LOCK TABLE guide_prices IN SHARE ROW EXCLUSIVE MODE')
    const before = await guideRows(client)
    await client.query('DELETE FROM guide_prices')
    for (const price of items) await client.query('INSERT INTO guide_prices(item,unit,guide_minor,floor_minor,currency,exponent,included) VALUES($1,$2,$3,$4,$5,$6,$7)',
      [price.item, price.unit, price.guide_minor, price.floor_minor, price.currency, price.exponent, price.included])
    const after = await listGuidePrices(client)
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [randomUUID(), actor, 'guide_prices.updated', 'guide_prices', reason, JSON.stringify({ before, after: after.items })])
    return after
  })
}
