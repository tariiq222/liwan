import http from 'node:http'
import https from 'node:https'
import { egressPost } from '~~/server/utils/egressPost'
import { signPlatformRequest } from '@liwan/commercial-contracts/platform/server'
import { denied, issuerSchema, principalSchema, type Principal } from './schema'

export function trustedOrigin(value: string): URL {
  let url: URL
  try { url = new URL(value) } catch { return denied() }
  if (url.username || url.password || url.pathname !== '/' || url.search || url.hash
    || (url.protocol !== 'https:' && !(url.protocol === 'http:' && ['127.0.0.1', '[::1]', 'localhost'].includes(url.hostname)))) denied()
  return url
}
export function validSession(session: string): boolean {
  return session.length <= 1024 && (/^[A-Za-z0-9_-]{1,256}$/.test(session) || /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(session))
}

/** A fixed destination and fresh connection: no redirects, ambient credentials, forwarded headers or response cache. */
function jsonRequest(url: URL, method: string, headers: Record<string, string>, timeoutMs: number, body?: string): Promise<unknown> {
  return new Promise((resolve, reject) => {
    let settled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const finish = (value?: unknown, failed = true) => {
      if (settled) return
      settled = true; clearTimeout(timer)
      if (failed) reject(new Error('support_denied')); else resolve(value)
    }
    const req = (url.protocol === 'https:' ? https : http).request(url, {
      method, agent: false, headers: { ...headers, accept: 'application/json', 'accept-encoding': 'identity', connection: 'close' },
    }, res => {
      if (res.statusCode !== 200) { res.destroy(); finish(); return }
      let size = 0
      const chunks: Buffer[] = []
      res.on('data', chunk => {
        size += chunk.length
        if (size > 8192) { res.destroy(); finish() } else chunks.push(Buffer.from(chunk))
      })
      res.on('error', () => finish())
      res.on('end', () => { try { finish(JSON.parse(Buffer.concat(chunks).toString('utf8')), false) } catch { finish() } })
    })
    timer = setTimeout(() => { req.destroy(); finish() }, timeoutMs)
    req.on('error', () => finish())
    req.end(body)
  })
}
export function makeSupportTransport(config: { vendorSourceUrl: string; controlUrl: string; issuer: string; key: string; timeoutMs?: number; sourceMode?: 'guarded' | 'dedicated'; proxyUrl?: string }) {
  const sourceMode = config.sourceMode ?? 'guarded'
  if (!['guarded', 'dedicated'].includes(sourceMode)) denied()
  const source = trustedOrigin(config.vendorSourceUrl)
  const control = trustedOrigin(config.controlUrl)
  issuerSchema.parse(config.issuer)
  if (Buffer.byteLength(config.key) < 32) denied()
  const timeout = config.timeoutMs ?? 1500
  if (!Number.isInteger(timeout) || timeout < 1 || timeout > 1500) denied()
  return {
    principal: (session: string) => {
      if (!validSession(session) || (sourceMode === 'guarded' ? !session.includes('.') : session.includes('.'))) return Promise.reject(new Error('support_denied'))
      return jsonRequest(new URL('/api/v1/platform-center/support-principal', source), 'GET', { cookie: `${sourceMode === 'guarded' ? '__Host-session_id' : 'session_id'}=${session}` }, timeout)
    },
    control: async (path: string, actor: Principal, input: Record<string, unknown>) => {
      if (!/^\/v1\/platform\/workspaces\/[0-9a-f-]{36}\/support\/(issue|check)$/.test(path)) denied()
      const principal = principalSchema.parse(actor)
      const signed = signPlatformRequest({ method: 'POST', path, issuer: config.issuer, key: config.key,
        envelope: { actor_user_id: principal.actor_user_id, actor_subject: principal.actor_subject, input },
      })
      try {
        const reply = await egressPost(new URL(path, control), {
          payload: signed.body, headers: { ...signed.headers, 'content-type': 'application/json', accept: 'application/json' },
          timeoutMs: timeout, maxAnswerBytes: 8192, proxyUrl: config.proxyUrl,
        })
        if (reply.status !== 200) denied()
        return JSON.parse(reply.body) as unknown
      } catch { return denied() }
    },
  }
}
