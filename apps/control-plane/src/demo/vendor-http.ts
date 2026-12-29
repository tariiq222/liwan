import type { Pool } from 'pg'
import { vendorDemoDropInputSchema, vendorDemoListSchema, type VendorCapability } from '@liwan/commercial-contracts'
import { platformDemoActionSchema } from '@liwan/commercial-contracts/platform'
import { platformPageInputSchema } from '@liwan/commercial-contracts/platform/read'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { dropDemo } from './operator.js'
import { listDemoSessions } from './read.js'

type Auth = { actor: number; capabilities: VendorCapability[]; stepUpFresh: boolean; method: string }
type Input = { method: string; pathname: string; search: string; raw: string; auth: Auth; requireCapability: (auth: Auth, capability: VendorCapability) => void }

/** Staff session surface only. Platform-signed operators keep their separate existing routes. */
export async function vendorDemosHttp(pool: Pool, input: Input): Promise<{ status: number; data: unknown } | null> {
  const list = input.pathname === '/v1/demos'
  const drop = /^\/v1\/demos\/(demo-[a-f0-9]{12})\/drop$/.exec(input.pathname)
  if (!list && !drop) return null
  if (list ? input.method !== 'GET' : input.method !== 'POST') throw new CommercialHttpError('not_found', 404)
  input.requireCapability(input.auth, 'vendor.operations.run')
  if (list) {
    const query = new URLSearchParams(input.search)
    if ([...query.keys()].some(key => key !== 'page') || query.getAll('page').length > 1 || (query.has('page') && !/^[1-9][0-9]*$/.test(query.get('page')!))) throw new CommercialHttpError('invalid', 422, 'page')
    const parsed = platformPageInputSchema.safeParse(query.has('page') ? { page: Number(query.get('page')) } : {})
    if (!parsed.success) throw new CommercialHttpError('invalid', 422, 'page')
    const demos = await listDemoSessions(pool, parsed.data.page)
    const data = vendorDemoListSchema.safeParse({ ...demos, items: demos.items.map(({ lead_id: _leadId, ...demo }) => demo) })
    if (!data.success) throw new CommercialHttpError('demo_unavailable', 503)
    return { status: 200, data: data.data }
  }
  let json: unknown
  try { json = JSON.parse(input.raw) } catch { throw new CommercialHttpError('invalid', 422) }
  const parsed = vendorDemoDropInputSchema.safeParse(json)
  if (!parsed.success) throw new CommercialHttpError('invalid', 422)
  if (parsed.data.confirm_slug !== drop![1]) throw new CommercialHttpError('confirmation_mismatch', 422, 'confirm_slug')
  const action = await dropDemo(pool, { operator: `account:${input.auth.actor}`, accountId: input.auth.actor, reason: parsed.data.reason }, { slug: drop![1]!, clearCooldown: false })
  return { status: 200, data: platformDemoActionSchema.parse(action) }
}
