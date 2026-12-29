import { createServer, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { createSourceClient } from '../client.js'

describe('the source decision on retrying a failed founding', () => {
  let server: Server, address: string
  let response: unknown
  const received: { path: string; authorization?: string; method?: string }[] = []
  const key = `liwan_sk_${'k'.repeat(43)}`
  const decision = () => ({ subscription_id: 41, revision: 3, allowed: true, reason: null,
    checked_at: new Date().toISOString(), retry_before: new Date(Date.now() + 60_000).toISOString() })

  beforeAll(async () => {
    server = createServer((request, reply) => {
      received.push({ path: request.url!, authorization: request.headers.authorization, method: request.method })
      reply.setHeader('Content-Type', 'application/json')
      reply.end(JSON.stringify(response))
    })
    await new Promise<void>(resolve => { server.listen(0, '127.0.0.1', resolve) })
    address = `http://127.0.0.1:${(server.address() as AddressInfo).port}`
  })
  afterAll(async () => { await new Promise<void>((resolve, reject) => server.close(error => error ? reject(error) : resolve())) })

  const read = () => createSourceClient({ sourceUrl: address, key }).getFoundingRetryEligibility('41')

  it('reads the service decision through the subscription scope without changing its identity', async () => {
    response = decision()
    expect(await read()).toEqual(response)
    expect(received.at(-1)).toEqual({ path: '/api/v1/integration/subscriptions/41/founding-retry-eligibility', authorization: `Bearer ${key}`, method: 'GET' })
  })

  it('returns a refusal without promoting it to permission to retry', async () => {
    response = { ...decision(), allowed: false, reason: 'refund_due', retry_before: null }
    expect(await read()).toEqual(response)
  })

  it('refuses stale, expired, inconsistent, foreign or unknown decisions', async () => {
    for (const change of [
      { subscription_id: 42 }, { allowed: true, reason: 'refund_due' }, { reason: 'unknown_reason', allowed: false },
      { retry_before: null }, { retry_before: new Date(Date.now() - 1).toISOString() },
      { checked_at: new Date(Date.now() - 60_000).toISOString() }, { checked_at: new Date(Date.now() + 60_000).toISOString() },
      { revision: 0 }, { extra: 'unexpected' },
    ]) {
      response = { ...decision(), ...change }
      await expect(read()).rejects.toThrow('invalid_body')
    }
  })
})
