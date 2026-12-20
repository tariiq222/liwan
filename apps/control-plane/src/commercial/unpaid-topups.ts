import type { Pool } from 'pg'
import { lockCustomerOf } from './form-payments.js'
import { invoiceDueSql } from './invoice-due.js'
import { clearUnpaidOrder } from './orders.js'
import { topupOrderSql } from './topup-order.js'
import { eachSubscription } from './trial-expiry.js'

/** Voids every unpaid top-up that fell due. One that money may still come for waits. Returns the subscriptions it voided one of. */
export async function voidUnpaidTopups(pool: Pool, { now }: { now: Date }) {
  const due = `SELECT o.id,o.subscription_id FROM orders o JOIN invoices i ON i.order_id=o.id
    WHERE i.status='issued' AND NOT o.cancelled AND ${topupOrderSql('o')} AND ${invoiceDueSql('i')} < $1`
  const ids = (await pool.query(`SELECT DISTINCT d.subscription_id FROM (${due}) d ORDER BY d.subscription_id`, [now])).rows.map(row => row.subscription_id)
  return eachSubscription(pool, ids, async (client, id) => {
    if (!await lockCustomerOf(client, id, { skip: true })) return false
    if (!(await client.query('SELECT 1 FROM subscriptions WHERE id=$1 FOR UPDATE SKIP LOCKED', [id])).rowCount) return false
    let voided = false
    // Read after the locks: a rejection may have given one a later date.
    for (const order of (await client.query(`SELECT d.id FROM (${due}) d WHERE d.subscription_id=$2 ORDER BY d.id`, [now, id])).rows)
      voided = await clearUnpaidOrder(client, order.id, now, 'Left unpaid when it fell due') || voided
    return voided
  })
}
