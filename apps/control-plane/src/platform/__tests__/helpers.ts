import { randomBytes } from 'node:crypto'
import type { Pool } from 'pg'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { signPlatformRequest } from '@liwan/commercial-contracts/platform/server'
import { platformConfig } from '../config.js'
import { platformHttp, type PlatformInput } from '../http.js'

export const key = randomBytes(32).toString('hex')
export const issuer = 'liwan-instance-test'
export const config = platformConfig({ PLATFORM_SERVICE_ISSUER: issuer, PLATFORM_SERVICE_KEY: key })!

export const withdrawPath = (customerId: string) => `/v1/platform/workspaces/${customerId}/deletion/withdraw`

/** A user id no other test uses, so tests can share a scratch database without cleaning up. */
export const freshUser = () => 1_000_000 + Math.floor(Math.random() * 1_000_000_000)

type Call = { path: string; actor: number; input?: Record<string, unknown>; method?: string; remoteAddress?: string; key?: string; issuer?: string; timestamp?: number; nonce?: string }

/** A signed platform request exactly as the Liwan instance would send it. */
export function signed(call: Call): PlatformInput {
  const { headers, body } = signPlatformRequest({ method: call.method ?? 'POST', path: call.path, envelope: { actor_user_id: call.actor, input: call.input ?? {} },
    issuer: call.issuer ?? issuer, key: call.key ?? key, timestamp: call.timestamp, nonce: call.nonce })
  return { method: call.method ?? 'POST', pathname: call.path, path: call.path, raw: body, headers, remoteAddress: call.remoteAddress ?? '10.0.0.5' }
}

/** The same request whose actor header names another user than the body does. */
export function withForeignActorHeader(call: Call, headerActor: number): PlatformInput {
  const request = signed(call)
  return { ...request, headers: signServiceRequest({ method: request.method, path: request.path, body: request.raw, actor: headerActor, issuer, key }) }
}

export const call = (pool: Pool, request: PlatformInput) => platformHttp(pool, config, request)

/** A pool that records the SQL text of every query it runs; transactions pass through to the real pool. */
export function spyOn(pool: Pool): { pool: Pool; sql: string[] } {
  const sql: string[] = []
  const spy = { query: (text: string, values?: unknown[]) => { sql.push(text); return pool.query(text, values) }, connect: () => pool.connect() } as unknown as Pool
  return { pool: spy, sql }
}
