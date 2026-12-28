import { classifyTransportError } from '../billing-source/client.js'

export type DemoSmsSender = (mobile: string, code: string) => Promise<boolean>

const AUTHENTICA_SEND = 'https://api.authentica.sa/api/v2/send-otp'
const AUTHENTICA_BALANCE = 'https://api.authentica.sa/api/v2/balance'
// A whole-call deadline bounds the gateway's 3-second connect + 5-second read budget, including its body.
const SEND_TIMEOUT_MS = 8_000
const BALANCE_TIMEOUT_MS = 3_000
const CONNECTION_ERRORS = new Set(['ECONNREFUSED', 'ECONNRESET', 'ENETUNREACH', 'ENETDOWN', 'EHOSTUNREACH', 'EHOSTDOWN', 'EPIPE', 'UND_ERR_SOCKET'])
type Failure = 'unavailable' | 'refused' | 'final'
type Reply = { status: number; body: Record<string, unknown> }
type Backup = { service: string; key: string; secret: string }

function backupFromEnv(env: NodeJS.ProcessEnv): Backup | undefined {
  const service = env.LIWAN_TWILIO_VERIFY_SERVICE_SID?.trim() ?? ''
  const key = env.LIWAN_TWILIO_VERIFY_API_KEY_SID?.trim() ?? ''
  const secret = env.LIWAN_TWILIO_VERIFY_API_KEY_SECRET ?? ''
  return /^VA[0-9a-f]{32}$/i.test(service) && /^SK[0-9a-f]{32}$/i.test(key)
    && secret.length > 0 && !/[^!-~]/.test(secret) && !secret.toUpperCase().startsWith('REPLACE_WITH')
    ? { service, key, secret } : undefined
}

/** Never follow a redirect or read a refusal body: either can disclose credentials, the number or the code. */
async function request(url: string, init: RequestInit, timeoutMs: number, balance = false): Promise<Reply> {
  const response = await fetch(url, { ...init, redirect: 'manual', signal: AbortSignal.timeout(timeoutMs) })
  if (balance ? response.status !== 200 : !response.ok) {
    // Releasing an unread refusal body is best effort; its failure must not turn HTTP 422/429 into an outage.
    await response.body?.cancel().catch(() => {})
    return { status: response.status, body: {} }
  }
  let body: unknown
  try { body = await response.json() } catch (error) {
    if (!(error instanceof SyntaxError)) throw error
    body = null
  }
  return { status: response.status, body: body !== null && typeof body === 'object' && !Array.isArray(body) ? body as Record<string, unknown> : {} }
}

function failureForStatus(status: number): Failure {
  if (status === 408 || (status >= 500 && status < 600)) return 'unavailable'
  return status === 422 || status === 429 ? 'final' : 'refused'
}

async function sendPrimary(key: string, templateId: number, mobile: string, code: string): Promise<Failure | undefined> {
  try {
    const reply = await request(AUTHENTICA_SEND, {
      method: 'POST', headers: { 'X-Authorization': key, Accept: 'application/json', 'Content-Type': 'application/json' },
      body: JSON.stringify({ method: 'sms', phone: mobile, otp: code, template_id: templateId }),
    }, SEND_TIMEOUT_MS)
    return reply.status >= 200 && reply.status < 300 && reply.body.success === true ? undefined : failureForStatus(reply.status)
  } catch (error) {
    // TLS failures never select another provider; never inspect an error message, which can echo secrets.
    const kind = classifyTransportError(error)
    if (kind === 'timeout' || kind === 'dns') return 'unavailable'
    const fault = error as { code?: unknown; cause?: { code?: unknown } } | null
    return kind !== 'tls' && CONNECTION_ERRORS.has(String(fault?.cause?.code ?? fault?.code ?? '')) ? 'unavailable' : 'final'
  }
}

async function balanceExhausted(key: string): Promise<boolean> {
  try {
    const { status, body } = await request(AUTHENTICA_BALANCE, { method: 'GET', headers: { 'X-Authorization': key, Accept: 'application/json' } }, BALANCE_TIMEOUT_MS, true)
    const data = body.data
    const balance = data && typeof data === 'object' && !Array.isArray(data) ? (data as Record<string, unknown>).balance : undefined
    return status === 200 && body.success === true && typeof balance === 'number' && Number.isFinite(balance) && balance <= 0
  } catch {
    // No balance evidence means no fallback for a refusal. Nothing from the provider is logged.
    return false
  }
}

async function sendBackup(backup: Backup, mobile: string, code: string): Promise<boolean> {
  try {
    const { status, body } = await request(`https://verify.twilio.com/v2/Services/${backup.service}/Verifications`, {
      method: 'POST', headers: {
        Authorization: `Basic ${Buffer.from(`${backup.key}:${backup.secret}`).toString('base64')}`, Accept: 'application/json',
        'Content-Type': 'application/x-www-form-urlencoded',
      },
      body: new URLSearchParams({ To: mobile, Channel: 'sms', CustomCode: code, Locale: 'ar' }).toString(),
    }, SEND_TIMEOUT_MS)
    return status >= 200 && status < 300 && body.status === 'pending'
      && typeof body.sid === 'string' && /^VE[0-9a-f]{32}$/i.test(body.sid)
      && body.service_sid === backup.service && body.to === mobile && body.channel === 'sms'
  } catch {
    // Delivery was not acknowledged. A retry could send another copy, so this call ends here.
    return false
  }
}

/** Operator-only, pre-demo delivery, with the same account/template and dedicated backup as liwan_core's SMS gateway.
 * Missing Authentica configuration disables delivery even when Twilio is configured; there is no simulator or implicit provider.
 */
export function demoSmsFromEnv(env: NodeJS.ProcessEnv): DemoSmsSender | undefined {
  const key = env.LIWAN_AUTHENTICA_API_KEY?.trim() ?? ''
  const template = env.LIWAN_AUTHENTICA_TEMPLATE_ID?.trim() ?? ''
  const templateId = Number(template)
  if (!key || !/^[0-9]+$/.test(template) || !Number.isSafeInteger(templateId)) return undefined
  const backup = backupFromEnv(env)
  return async (mobile, code) => {
    // Authentica receives the submitted normalized E.164 number; the dedicated Verify backup is Saudi-mobile only.
    const saudiMobile = /^\+9665[0-9]{8}$/.test(mobile)
    if (!/^\+[1-9][0-9]{7,14}$/.test(mobile) || (mobile.startsWith('+966') && !saudiMobile) || !/^[0-9]{6}$/.test(code)) return false
    const failure = await sendPrimary(key, templateId, mobile, code)
    if (!failure) return true
    if (backup && saudiMobile && (failure === 'unavailable' || (failure === 'refused' && await balanceExhausted(key)))) return sendBackup(backup, mobile, code)
    return false
  }
}
