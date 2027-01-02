import http from 'node:http'
import { createApp, toNodeListener, defineEventHandler } from 'h3'
import { afterEach, describe, expect, it } from 'vitest'
import { handleSupportIssue } from '../server/utils/supportBroker/issue'
import { SupportBroker } from '../server/utils/supportBroker/broker'
import { startSupportRuntime } from '../server/utils/supportBroker/runtime'
const stop: (() => Promise<void>)[] = []
afterEach(async () => { await Promise.all(stop.splice(0).map(f => f())) })
async function mounted() {
  const actor = { actor_user_id: 42, actor_subject: '44444444-4444-4444-8444-444444444444', employee_name: 'Sara', staff_grant: 'a'.repeat(64) }
  const broker = new SupportBroker({ issuer: 'vendor', principal: async () => actor, control: async () => ({ entry_id: '22222222-2222-4222-8222-222222222222', workspace_id: '11111111-1111-4111-8111-111111111111', host: 'customer.test', database: 'customer_db', grant_id: '33333333-3333-4333-8333-333333333333', token: 'ticket', expires_at: Math.floor(Date.now() / 1000) + 60 }) })
  const app = createApp(); app.use('/api/platform-center/support/issue', defineEventHandler(e => handleSupportIssue(e, { broker, browserOrigin: 'https://vendor.test' })))
  const server = http.createServer(toNodeListener(app)); await new Promise<void>(r => server.listen(0, '127.0.0.1', r))
  stop.push(() => new Promise<void>(r => { server.closeAllConnections(); server.close(() => r()) }))
  const url = `http://127.0.0.1:${(server.address() as { port: number }).port}/api/platform-center/support/issue`
  return (body: unknown, headers: Record<string, string | undefined> = {}, method = 'POST') => fetch(url, { method, headers: { origin: 'https://vendor.test', cookie: 'session_id=opaque.payload', 'content-type': 'application/json', ...Object.fromEntries(Object.entries(headers).filter((entry): entry is [string, string] => typeof entry[1] === 'string')) }, body: method === 'GET' ? undefined : JSON.stringify(body) })
}
const body = { workspace_id: '11111111-1111-4111-8111-111111111111', reason: 'Investigate' }
describe('browser support issuance', () => {
  it('returns only a no-store ticket and host for a same-origin vendor session including sealed cookies', async () => {
    const post = await mounted(); const res = await post(body)
    expect(res.status).toBe(200); expect(res.headers.get('cache-control')).toBe('no-store')
    expect(await res.json()).toEqual({ token: 'ticket', host: 'customer.test' })
  })
  it.each([
    { cookie: '' }, { cookie: 'session_id=a; session_id=b' }, { cookie: 'session_id="a"' },
    { cookie: 'session_id=a; "session_id"=b' }, { origin: 'https://evil.test' },
    { origin: '', 'sec-fetch-site': 'same-origin' }, { 'sec-fetch-site': 'cross-site' }, { 'content-type': 'text/plain' },
  ])('denies malformed sessions and cross-origin issuance: %j', async headers => {
    const post = await mounted(); const res = await post(body, headers)
    expect(res.status).toBe(403); expect(await res.json()).toEqual({ code: 'support_denied' })
  })
  it('denies identity injection, blank reason, oversized body and GET', async () => {
    const post = await mounted()
    for (const input of [{ ...body, actor_user_id: 1 }, { ...body, reason: '  ' }, { ...body, reason: 'x'.repeat(9000) }]) {
      expect((await post(input)).status).toBe(403)
    }
    expect((await post(body, {}, 'GET')).status).toBe(403)
  })
  it('starts no private service with missing, non-SaaS or invalid configuration', async () => {
    expect(await startSupportRuntime({})).toBeNull()
    expect(await startSupportRuntime({ LIWAN_SUPPORT_BROKER_ENABLED: '1' })).toBeNull()
    expect(await startSupportRuntime({ LIWAN_SUPPORT_BROKER_ENABLED: '1', LIWAN_SUPPORT_BROKER_COMMERCIAL_MODE: 'non_saas' })).toBeNull()
  })
})
