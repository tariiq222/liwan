import { expect } from 'vitest'
import type { Pool } from 'pg'
import type { PlatformCapability } from '@liwan/commercial-contracts/platform'
import { askAs, auditRows, grantedActor } from './workspace-fixtures.js'

/** Proves the route refuses an actor who holds another capability with the one 403 answer and a `refused` audit row naming the route and its own capability. */
export async function expectRefusedWithout(pool: Pool, capability: Exclude<PlatformCapability, 'workspaces.read'>, path: string, route: string, target: string | null, input: Record<string, unknown> = {}) {
  const actor = await grantedActor(pool, 'workspaces.read')
  expect(await askAs(pool, actor, path, input)).toEqual({ status: 403, data: { code: 'forbidden', message: 'Forbidden' } })
  expect(await auditRows(pool, actor)).toEqual([{ capability, method: 'POST', route, target, result: 'refused', status: 403, code: 'forbidden' }])
}
