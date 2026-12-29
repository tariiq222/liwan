import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import proxy from '../../api/vendor/v1/[...path]'
import { cookieHeader, json, send, stubConfig, stubUpstream } from './harness'

const slug = 'demo-012345abcdef'
beforeEach(() => stubConfig())
afterEach(() => vi.unstubAllGlobals())
it('signs the staff demo listing and stop using the session account and carries the typed confirmation', async () => {
  const calls = stubUpstream(() => json(200, { outcome: 'dropped' }))
  expect((await send(proxy, '/api/vendor/v1/demos?page=2', { method: 'GET', headers: cookieHeader() })).status).toBe(200)
  const body = { confirm_slug: slug, reason: 'Abusive upload' }
  expect((await send(proxy, `/api/vendor/v1/demos/${slug}/drop`, { body, headers: cookieHeader() })).status).toBe(200)
  expect(calls.map(call => [call.method, call.url.pathname, call.url.search, call.headers['x-liwan-actor']])).toEqual([
    ['GET', '/v1/demos', '?page=2', '7'], ['POST', `/v1/demos/${slug}/drop`, '', '7'],
  ])
  expect(JSON.parse(calls[1]!.body!)).toEqual(body)
})
it('keeps platform-signature demo routes, extensions, wrong methods and cooldown actions inaccessible', async () => {
  const calls = stubUpstream(() => json(200))
  for (const path of ['/platform/demos', `/platform/demos/${slug}/drop`, `/demos/${slug}/extend`, `/demos/${slug}/clear-cooldown`]) {
    expect((await send(proxy, `/api/vendor/v1${path}`, { headers: cookieHeader() })).status).toBe(404)
  }
  expect((await send(proxy, '/api/vendor/v1/demos', { headers: cookieHeader() })).status).toBe(405)
  expect((await send(proxy, `/api/vendor/v1/demos/${slug}/drop`, { method: 'GET', headers: cookieHeader() })).status).toBe(405)
  expect(calls).toHaveLength(0)
})
it('requires a session and same-origin JSON, and preserves upstream step-up and forbidden refusals', async () => {
  const calls = stubUpstream(() => json(200))
  const path = `/api/vendor/v1/demos/${slug}/drop`
  expect((await send(proxy, path, { body: {} })).status).toBe(401)
  expect((await send(proxy, path, { body: {}, headers: { ...cookieHeader(), origin: 'https://foreign.invalid' } })).status).toBe(403)
  expect(calls).toHaveLength(0)
  for (const code of ['step_up_required', 'forbidden']) {
    stubUpstream(() => json(403, { code }))
    expect(await send(proxy, path, { body: {}, headers: cookieHeader() })).toMatchObject({ status: 403, body: { code } })
  }
})
