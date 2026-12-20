import type { PoolClient } from 'pg'

/**
 * Deletes the leads of a customer being deleted: every lead tied to it, and every website lead (tied to no customer) the same person sent from the
 * administrator's address (lower-cased, so a different capitalisation matches). A lead tied to another customer is never touched, even when that
 * customer shares the administrator's address. Runs before the administrator's login is removed. Returns the count, for the step's evidence.
 */
export async function deleteLeadsOfCustomer(client: Pick<PoolClient, 'query'>, customerId: string): Promise<number> {
  const result = await client.query(`DELETE FROM public_contact_requests
    WHERE customer_id=$1 OR (customer_id IS NULL AND lower(email) = (SELECT lower(admin_login) FROM customers WHERE id=$1 AND admin_login IS NOT NULL))`, [customerId])
  return result.rowCount ?? 0
}
