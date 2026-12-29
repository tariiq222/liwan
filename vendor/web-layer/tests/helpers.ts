import http from 'node:http'
import { createApp, defineEventHandler, setResponseHeader, toNodeListener } from 'h3'
import { verifyPlatformRequest, type VerifiedPlatformRequest } from '@liwan/commercial-contracts/platform/server'
import { handlePlatformCenter } from '../server/utils/platformCenter/gate'
import type { PlatformCenterRuntimeConfig } from '../server/utils/platformCenter/config'

export const KEY = 'platform-service-key-0123456789abcdef-secret'
export const ISSUER = 'liwan-platform-center'
export const SESSION_COOKIE = 'session_id=abc123'
export const SUBJECT = '44444444-4444-4444-8444-444444444444'
export const WORKSPACE = '11111111-2222-4333-8444-555555555555'
export const ALL_CAPABILITIES = ['workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw', 'workspaces.admin_contact.manage', 'workspaces.support.enter', 'operations.manage', 'releases.read', 'backups.read', 'backups.start', 'health.read', 'ai_provider.manage', 'audit.read']

/** `/api/v1/me` of an account that may write. */
export const ME = { id: 42, name: 'Staff', read_only: false, platform: { read_only: false } }
export const capabilityAnswer = (capabilities: string[] = ALL_CAPABILITIES, actorUserId = ME.id, actorSubject = SUBJECT) => ({ capabilities, actor_user_id: actorUserId, actor_subject: actorSubject })

export type Answer = { status: number; body?: unknown }
export type Seen = { url: string; method: string; headers: http.IncomingHttpHeaders; raw: string }

async function listen(handler: http.RequestListener): Promise<http.Server> {
  const server = http.createServer(handler)
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  return server
}
const urlOf = (server: http.Server) => `http://127.0.0.1:${(server.address() as { port: number }).port}`
const close = (server: http.Server) => new Promise<void>(resolve => server.close(() => resolve()))

async function readRaw(req: http.IncomingMessage): Promise<string> {
  const chunks: Buffer[] = []
  for await (const chunk of req) chunks.push(Buffer.from(chunk))
  return Buffer.concat(chunks).toString('utf8')
}

/** The centre with a fake company Odoo (`/api/v1/me`, `/api/v1/platform-center/capabilities`) and a fake control plane behind it. */
export async function startCentre() {
  const odooSeen: Seen[] = []
  const controlSeen: Seen[] = []
  const state = {
    me: { status: 200, body: ME } as Answer,
    capabilities: { status: 200, body: capabilityAnswer() } as Answer,
    control: { status: 200, body: { items: [], total: 0, page: 1, page_size: 25 } } as Answer,
  }
  const send = (res: http.ServerResponse, answer: Answer) => { res.writeHead(answer.status, { 'content-type': 'application/json' }); res.end(JSON.stringify(answer.body ?? {})) }
  const odoo = await listen(async (req, res) => {
    odooSeen.push({ url: req.url!, method: req.method!, headers: req.headers, raw: '' })
    send(res, req.url === '/api/v1/me' ? state.me : state.capabilities)
  })
  const control = await listen(async (req, res) => {
    controlSeen.push({ url: req.url!, method: req.method!, headers: req.headers, raw: await readRaw(req) })
    send(res, state.control)
  })
  const runtime: PlatformCenterRuntimeConfig = {
    platformCenterControlUrl: urlOf(control), platformServiceIssuer: ISSUER, platformServiceKey: KEY, odooUrl: urlOf(odoo),
  }
  // Nitro's error handler rewrites a thrown 404 to `no-cache`; the fake app does the same, so a thrown one fails the header checks.
  const app = createApp({ onError: (error, event) => { if (error.statusCode === 404) setResponseHeader(event, 'cache-control', 'no-cache') } })
  app.use('/api/platform-center', defineEventHandler(event => handlePlatformCenter(event, runtime)))
  const web = await listen(toNodeListener(app))
  const base = urlOf(web)
  return {
    state, odooSeen, controlSeen, runtime,
    /** What the control plane received, verified against the configured issuer and key. */
    verified(index = 0): VerifiedPlatformRequest | null {
      const seen = controlSeen[index]!
      return verifyPlatformRequest({ method: seen.method, path: seen.url, raw: seen.raw, headers: seen.headers, issuer: ISSUER, key: KEY })
    },
    async get(path: string, headers: Record<string, string> = { cookie: SESSION_COOKIE }) {
      const res = await fetch(`${base}/api/platform-center${path}`, { headers })
      return { status: res.status, headers: res.headers, text: await res.text() }
    },
    async post(path: string, body: unknown, headers: Record<string, string> = {}) {
      const res = await fetch(`${base}/api/platform-center${path}`, {
        method: 'POST', body: typeof body === 'string' ? body : JSON.stringify(body),
        headers: { cookie: SESSION_COOKIE, 'content-type': 'application/json', 'sec-fetch-site': 'same-origin', ...headers },
      })
      return { status: res.status, headers: res.headers, text: await res.text() }
    },
    async stop() { await Promise.all([close(web), close(odoo), close(control)]) },
  }
}
