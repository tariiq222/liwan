import type http from 'node:http'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { verifyPlatformRequest } from '@liwan/commercial-contracts/platform/server'
import { startProxiedOrigin } from '~~/server/utils/__tests__/egressFixture'
import { ISSUER, KEY, startCentre } from './helpers'

vi.mock('~~/server/utils/apiSessionAdmission', () => ({ requireRequestSession: async () => {} }))

const HOST = 'platform.example.test'
const EMPTY_PAGE = { items: [], total: 0, page: 1, page_size: 25 }

/** The control plane on another host: its name resolves nowhere, so only a call through the proxy arrives. */
describe('the way out to the control plane', () => {
  let centre: Awaited<ReturnType<typeof startCentre>>
  let egress: Awaited<ReturnType<typeof startProxiedOrigin>>
  let local: string
  let received: { path: string; headers: http.IncomingHttpHeaders; raw: string }[]
  let reply: { status: number; headers?: Record<string, string>; body: string }

  beforeAll(async () => {
    centre = await startCentre()
    local = centre.runtime.platformCenterControlUrl!
    egress = await startProxiedOrigin(HOST, async (req, res) => {
      const chunks: Buffer[] = []
      for await (const chunk of req) chunks.push(Buffer.from(chunk))
      received.push({ path: req.url!, headers: req.headers, raw: Buffer.concat(chunks).toString() })
      res.writeHead(reply.status, reply.headers)
      res.end(reply.body)
    })
  })
  afterAll(async () => { await Promise.all([centre.stop(), egress.stop()]) })
  beforeEach(() => {
    received = []
    reply = { status: 200, body: JSON.stringify(EMPTY_PAGE) }
    egress.tunnels.length = 0
    egress.state.denies = false
    centre.controlSeen.length = 0
    centre.runtime.platformCenterControlUrl = `https://${HOST}`
    centre.runtime.platformCenterProxyUrl = egress.proxyUrl
    vi.spyOn(console, 'error').mockImplementation(() => {})
  })
  afterEach(() => { vi.restoreAllMocks() })

  it('tunnels to the control plane on 443 when the proxy is set, and the signed request travels only inside TLS', async () => {
    const answer = await centre.get('/workspaces')
    expect(answer.status).toBe(200)
    expect(JSON.parse(answer.text)).toEqual(EMPTY_PAGE)
    expect(egress.tunnels.map(tunnel => tunnel.target)).toEqual([`${HOST}:443`])
    const { path, headers, raw } = received[0]!
    expect(verifyPlatformRequest({ method: 'POST', path, raw, headers, issuer: ISSUER, key: KEY })?.envelope.actor_user_id).toBe(42)
    const signed = Object.keys(headers).filter(name => name.startsWith('x-'))
    expect(signed.length).toBeGreaterThan(0)
    for (const name of signed) expect(egress.tunnels[0]!.headers, name).not.toHaveProperty(name)
  })

  it('names no proxy when the key is empty: a control plane on another host is not reached and one on this host answers directly', async () => {
    centre.runtime.platformCenterProxyUrl = ''
    expect((await centre.get('/workspaces')).status).toBe(503)
    centre.runtime.platformCenterControlUrl = local
    expect((await centre.get('/workspaces')).status).toBe(200)
    expect(centre.controlSeen).toHaveLength(1)
    expect(egress.tunnels).toHaveLength(0)
  })

  it('answers 503 when the proxy refuses, the control plane redirects or the proxy address is not one, and never falls back to a direct call', async () => {
    egress.state.denies = true
    expect((await centre.get('/workspaces')).status).toBe(503)
    egress.state.denies = false
    reply = { status: 302, headers: { location: `https://${HOST}/elsewhere` }, body: '' }
    expect((await centre.get('/workspaces')).status).toBe(503)
    expect(received).toHaveLength(1)
    centre.runtime.platformCenterProxyUrl = 'web-egress'
    expect((await centre.get('/workspaces')).status).toBe(503)
    expect(received).toHaveLength(1)
  })

  it('answers 503 for an answer over 8 MiB, valid as it is, and still reads one of exactly that size', async () => {
    const page = JSON.stringify(EMPTY_PAGE)
    reply = { status: 200, body: page.padEnd(8 * 1024 * 1024) }
    expect((await centre.get('/workspaces')).status).toBe(200)
    reply = { status: 200, body: page.padEnd(8 * 1024 * 1024 + 1) }
    expect((await centre.get('/workspaces')).status).toBe(503)
  })

  it('declares every key the deployment sets, or Nitro would drop its value', async () => {
    const config = (await import('../nuxt.config')).default as { runtimeConfig: Record<string, unknown> }
    expect(config.runtimeConfig).toEqual({ platformCenterControlUrl: '', platformServiceIssuer: '', platformServiceKey: '', platformCenterProxyUrl: '' })
  })
})
