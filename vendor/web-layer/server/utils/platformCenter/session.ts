import { getHeader, type H3Event } from 'h3'
import { z } from 'zod'
import { platformActorIdSchema, platformActorSubjectSchema, platformCapabilitySchema, type PlatformCapability } from '@liwan/commercial-contracts/platform'
import { tenantRequest } from '~~/server/utils/tenantRequest'
import { tenantTransport, withUpstreamSlot } from '~~/server/utils/tenantTransport'
import { fail, unavailable } from './failure'

/** `/api/v1/me` carries far more; only the account id and the two read-only flags are read; the capability response supplies its bound permanent subject. */
const meSchema = z.object({ id: platformActorIdSchema, read_only: z.unknown().optional(), platform: z.unknown().optional() })
const writableTenantSchema = z.object({ read_only: z.literal(false) })
const capabilitiesSchema = z.object({ actor_user_id: platformActorIdSchema, actor_subject: platformActorSubjectSchema, capabilities: z.array(z.string()) })

export type PlatformWriteRefusal = 'tenant_read_only' | 'user_read_only'
export type PlatformSession = { userId: number; actorSubject: string | null; capabilities: ReadonlySet<PlatformCapability>; writeRefusal: PlatformWriteRefusal | null }

/** Why this account may not write: only an explicit `false` in each flag allows it, so a missing or non-boolean one refuses. */
function writeRefusal(me: z.infer<typeof meSchema>): PlatformWriteRefusal | null {
  if (!writableTenantSchema.safeParse(me.platform).success) return 'tenant_read_only'
  return me.read_only === false ? null : 'user_read_only'
}

type OdooAnswer = { status: number; body: unknown }

/** One GET to the signed-in company's Odoo with the visitor's own session: through the tenant transport on a shared or release host, directly on a dedicated one. */
async function odooGet(event: H3Event, odooUrl: string, path: string): Promise<OdooAnswer> {
  const bound = tenantRequest(event) || process.env.LIWAN_RELEASE_ROUTES_DIR
  try {
    const response = bound
      ? await tenantTransport(event, odooUrl, path)
      : await withUpstreamSlot(signal => fetch(new URL(path, odooUrl), { headers: { cookie: getHeader(event, 'cookie') ?? '', accept: 'application/json' }, redirect: 'error', signal }), event)
    let body: unknown = null
    try { body = await response.json() } catch { /* an answer without a JSON body carries only its status */ }
    return { status: response.status, body }
  } catch {
    return unavailable()
  }
}

/**
 * Who is acting and what that person may do on the platform: the id from `/api/v1/me`, bound to the subject and capability names from
 * `/api/v1/platform-center/capabilities`, both read for this request and never kept. A refused or missing capabilities
 * answer (feature off, no grant) means no capability at all.
 */
export async function readPlatformSession(event: H3Event, odooUrl: string): Promise<PlatformSession> {
  const me = await odooGet(event, odooUrl, '/api/v1/me')
  if (me.status >= 500 || me.status === 0) return unavailable()
  const identity = me.status === 200 ? meSchema.safeParse(me.body) : null
  if (!identity?.success) return fail(401, 'unauthorized', 'A signed-in session is required')
  const actor = { userId: identity.data.id, writeRefusal: writeRefusal(identity.data) }
  const granted = await odooGet(event, odooUrl, '/api/v1/platform-center/capabilities')
  if (granted.status === 401) return fail(401, 'unauthorized', 'A signed-in session is required')
  if (granted.status === 403 || granted.status === 404) return { ...actor, actorSubject: null, capabilities: new Set() }
  const list = granted.status === 200 ? capabilitiesSchema.safeParse(granted.body) : null
  if (!list?.success) return unavailable()
  if (list.data.actor_user_id !== actor.userId) return fail(401, 'unauthorized', 'A signed-in session is required')
  const known = list.data.capabilities.flatMap(name => { const parsed = platformCapabilitySchema.safeParse(name); return parsed.success ? [parsed.data] : [] })
  return { ...actor, actorSubject: list.data.actor_subject, capabilities: new Set(known) }
}
