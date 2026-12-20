import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import { billingSettings } from './billing-settings.js'

/** Switches automatic renewal off inside the caller's transaction (the subscription row is locked by the caller). The saved card stays. Returns whether it was on. */
export async function disableAutoRenew(client: Pick<PoolClient, 'query'>, subscriptionId: string, who: { actor: string; reason: string }): Promise<boolean> {
  const off = await client.query('UPDATE subscriptions SET auto_renew_enabled=false,revision=revision+1 WHERE id=$1 AND auto_renew_enabled RETURNING id', [subscriptionId])
  if (!off.rowCount) return false
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), who.actor, 'auto_renew.disabled', subscriptionId, who.reason, '{}'])
  return true
}

/**
 * Switches automatic renewal off when the billing settings do not allow it: the card stays, nothing is charged. Called inside the
 * transaction that applies a revision, which holds the subscription row.
 */
export async function disableAutoRenewIfForbidden(client: Pick<PoolClient, 'query'>, subscriptionId: string): Promise<boolean> {
  if ((await billingSettings(client)).auto_renew_allowed) return false
  return disableAutoRenew(client, subscriptionId, { actor: 'system', reason: 'The billing settings do not allow automatic renewal' })
}
