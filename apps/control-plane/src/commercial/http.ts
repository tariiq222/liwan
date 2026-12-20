import { z } from 'zod'
import type { Pool } from 'pg'
import { catalogReleaseCreateSchema, type VendorCapability } from '@liwan/commercial-contracts'
import { createRelease, listReleases } from './catalog-releases.js'
import { pushCatalogEntitlement } from './catalog-entitlements.js'
import { CommercialHttpError } from './http-error.js'
import { STEP_UP_CAPABILITIES } from '../admin-auth/roles.js'

export type CommercialInput = { method: string; pathname: string; search?: string; raw: string; issuer: string; actor: number; capabilities: VendorCapability[]; stepUpFresh?: boolean; clientAddress?: string
  /** The bytes and declared type of a receipt upload, the one request whose body is a file; `raw` is empty then. */
  upload?: { content: Buffer; media_type: string | undefined } }
type Extra = (pool: Pool, input: CommercialInput, url: URL) => Promise<{ status: number; data: unknown } | null>
const extras: Extra[] = []
/** The other commercial modules register their route handlers here. */
export function registerCommercialRoutes(handler: Extra) { extras.push(handler) }

export function parseBody<T>(raw: string, schema: z.ZodType<T>): T {
  let value: unknown
  try { value = JSON.parse(raw) } catch { throw new CommercialHttpError('invalid', 422, 'body') }
  const r = schema.safeParse(value)
  if (!r.success) throw new CommercialHttpError('invalid', 422, String(r.error.issues[0]?.path[0] ?? 'body'))
  return r.data
}
/** The grant alone, with no step-up: for a mutation that changes nothing of the customer's (the audit record of a download). */
export function needGrant(input: CommercialInput, ...caps: VendorCapability[]) {
  for (const c of caps) if (!input.capabilities.includes(c)) throw new CommercialHttpError('forbidden', 403)
}
export function need(input: CommercialInput, ...caps: VendorCapability[]) {
  needGrant(input, ...caps)
  // Reads never need a fresh passkey confirmation; sensitive mutations do.
  if (input.method !== 'GET' && !input.stepUpFresh && caps.some((c) => STEP_UP_CAPABILITIES.includes(c))) throw new CommercialHttpError('step_up_required', 403)
}

/** Explicit step-up for actions whose capability is not itself a step-up capability (catalog publication). */
export function needStepUp(input: CommercialInput) {
  if (input.method !== 'GET' && !input.stepUpFresh) throw new CommercialHttpError('step_up_required', 403)
}

/** Returns null only when this route is outside /v1/commercial. */
export async function commercialHttp(pool: Pool, input: CommercialInput) {
  if (!input.pathname.startsWith('/v1/commercial/') && input.pathname !== '/v1/commercial') return null
  const path = input.pathname.slice('/v1/commercial'.length)
  const url = new URL(input.pathname + (input.search ?? ''), 'http://localhost')
  const actor = { issuer: input.issuer, actorUid: input.actor }
  const m = input.method

  if (path === '/catalog/releases') {
    if (m === 'GET') { need(input, 'vendor.read'); return { status: 200, data: await listReleases(pool) } }
    if (m === 'POST') {
      need(input, 'vendor.catalog.manage')
      needStepUp(input)
      const body = parseBody(input.raw, catalogReleaseCreateSchema)
      const r = await createRelease(pool, actor, body)
      // A published release is what a customer's entitlement follows: the subscriptions that own a workspace
      // are pushed to it now. The release row is already committed, so a push failure never fails the publish.
      // A subscription that could not move is named on the release body; the audit row is already written.
      if (r.created) {
        const push = await pushCatalogEntitlement(pool, r.release)
        if (push.failures.length) return { status: 201, data: { ...r.release, failures: push.failures } }
      }
      return { status: r.created ? 201 : 200, data: r.release }
    }
    throw new CommercialHttpError('not_found', 404)
  }
  for (const e of extras) { const r = await e(pool, input, url); if (r) return r }
  throw new CommercialHttpError('not_found', 404)
}
