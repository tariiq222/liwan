import type { Pool } from 'pg'
import { CommercialHttpError } from './lifecycle.js'
import { assertReturnOrigin } from './payments.js'
import { originAllowed } from './payment-adapter.js'
import type { MailBlock } from './mail-layout.js'
import { routeStandsSql } from '../shared/workspace-maintenance-read.js'

/** The origin one customer's payment returns come back to; throws 422 `return_url_forbidden` when none is usable. */
export type ReturnOrigin = ((customerId: string) => Promise<string>) & {
  /** True when an origin it returned is a customer's own tenant host (not the shared public origin); absent means it never is. */
  tenantHost?: (origin: string) => boolean
}

const forbidden = () => new CommercialHttpError('return_url_forbidden', 422)
/** Used when nothing is configured: the job or request fails visibly instead of guessing an origin. */
export const unusableReturnOrigin: ReturnOrigin = async () => { throw forbidden() }

/** Dedicated mode: one web per control plane, so every customer returns to the same origin. */
export function fixedReturnOrigin(origin: string): ReturnOrigin {
  return async () => assertReturnOrigin(origin)
}

/**
 * Shared mode: a customer returns to its own tenant host, read from the enabled registry binding (never from
 * a request). The host must also fall under the configured allowlist (exact origins or `scheme://*.suffix`);
 * a customer with no enabled binding or an unlisted host is refused, never given another tenant's origin.
 * A workspace closed for maintenance keeps its host: mails, renewals and card charges go on, and the address works again after it.
 * The one exception is a prospect, a customer with no tenant yet (its first order is not paid, so no workspace
 * exists): it returns to the LiwanOS public origin, which must be configured and fall under the allowlist.
 */
export function tenantReturnOrigin(pool: Pool, allowed: readonly string[], prospectOrigin?: string): ReturnOrigin {
  const schemes = [...new Set(allowed.map(entry => /^https?:\/\//.exec(entry)?.[0]).filter((s): s is string => !!s))]
  const publicOrigin = (() => { try { return prospectOrigin ? assertReturnOrigin(prospectOrigin) : undefined } catch { return undefined } })()
  const resolve: ReturnOrigin = async customerId => {
    const row = (await pool.query(`SELECT c.tenant_id,b.host FROM customers c LEFT JOIN shared_registry_bindings b ON b.control_tenant_id=c.tenant_id AND ${routeStandsSql('b')}
      WHERE c.id=$1`, [customerId])).rows[0] as { tenant_id: string | null; host: string | null } | undefined
    if (row && row.tenant_id === null) {
      if (!prospectOrigin) throw forbidden()
      const origin = assertReturnOrigin(prospectOrigin)
      if (!originAllowed(origin, allowed)) throw forbidden()
      return origin
    }
    const host = row?.host
    if (!host) throw forbidden()
    for (const scheme of schemes) {
      let origin: string
      try { origin = assertReturnOrigin(`${scheme}${host}`) } catch { continue }
      if (originAllowed(origin, allowed)) return origin
    }
    throw forbidden()
  }
  resolve.tenantHost = origin => origin !== publicOrigin
  return resolve
}

/** The resolver for `LIWAN_PAYMENT_RETURN_ORIGINS`, `LIWAN_PAYMENT_PROSPECT_ORIGIN` and the tenancy mode; null when no origin is configured. */
export function returnOriginFromEnv(pool: Pool, env: Record<string, string | undefined>): ReturnOrigin | null {
  const entries = (env.LIWAN_PAYMENT_RETURN_ORIGINS ?? '').split(',').map(s => s.trim()).filter(Boolean)
  if (!entries.length) return null
  return env.LIWAN_TENANCY_MODE === 'shared' ? tenantReturnOrigin(pool, entries, env.LIWAN_PAYMENT_PROSPECT_ORIGIN || undefined) : fixedReturnOrigin(entries[0]!)
}

/**
 * The origin of the customer's own workspace, for the line every mail to a tenant carries; null when there is none to name:
 * no resolver is configured or the customer has no usable origin. Every mail that uses it goes to a customer that already has a workspace.
 */
export async function workspaceOrigin(returnOrigin: ReturnOrigin | undefined, customerId: string): Promise<string | null> {
  if (!returnOrigin) return null
  try { return await returnOrigin(customerId) } catch { return null }
}

/** Whether the address a resolver gave is the customer's own tenant host, which is the only address whose first label names the workspace. */
export const isTenantHost = (returnOrigin: ReturnOrigin | undefined, origin: string | null): boolean => !!origin && !!returnOrigin?.tenantHost?.(origin)

/** The workspace card of a mail (the company name and its address); no block when the origin is unknown. */
export function workspaceCard(name: string | null, origin: string | null): MailBlock[] {
  return origin ? [{ type: 'workspace', name, url: origin }] : []
}
