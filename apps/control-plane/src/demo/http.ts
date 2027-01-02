import { isIP } from 'node:net'
import type { IncomingHttpHeaders } from 'node:http'
import type { Pool } from 'pg'
import type { z } from 'zod'
import {
  DEMO_ACTIONS, demoQuoteSchema, demoRedeemSchema, demoResendSchema, demoSignedBody, demoStartSchema, demoStatusSchema, demoVerifySchema,
  type DemoAction, type DemoRefusal,
} from '@liwan/commercial-contracts'
import { verifyServiceRequest } from '@liwan/commercial-contracts/server'
import { consumeNonce } from '../commercial/customer-http.js'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import type { MailAdapter } from '../commercial/mail-adapter.js'
import { transaction } from '../db.js'
import { logCode } from '../log-text.js'
import { contactRefusalCode } from '../public-site/contact-requests.js'
import type { HumanCheck } from '../public-site/human-check.js'
import type { SignedNonce } from '../service-nonces.js'
import { registryTenantIdSchema } from '../shared/registry-store.js'
import { codeAnswerFloor, confirmEmail, sendCode, sendSmsCode, spendAttempt, type CodeOutcome } from './codes.js'
import type { DemoSmsSender } from './sms.js'
import type { CrmClient } from './crm-client.js'
import { demoCrmReady } from './crm-readiness.js'
import { addressKey, demoKeys, emailKey, mobileKey } from './crypto.js'
import { createRequest, submitIntake } from './intake.js'
import { allocate, demoStatus, redeem, requestQuote } from './service.js'
import { INTAKE_WINDOW_HOURS, type DemoSettings } from './settings.js'

// The six public routes of the disposable demo (design 4). The web server signs each request with the visitor's address (and, from a
// demo host, its tenant); the control plane is never public. Nothing the visitor typed is logged or echoed.

const PREFIX = '/v1/customer/demo/'
export const DEMO_BODY_LIMIT = 8192
/** Per signed visitor address, each route on its own. */
export const DEMO_START_LIMIT = { max: 5, windowMs: 600_000 }
export const DEMO_RESEND_LIMIT = { max: 5, windowMs: 600_000 }
/** Forms, resends and verification in flight at once; email verification also waits on the SMS provider. */
const MAX_IN_FLIGHT = 8
const RESEND_AFTER_SECONDS = 60
/** The routes a demo host asks: their signed request names the tenant. */
const TENANT_ACTIONS: readonly DemoAction[] = ['redeem', 'quote']

/** Public answers: a fixed table, never error text. */
const ANSWERS: Record<DemoRefusal, { status: number; message: string }> = {
  forbidden: { status: 403, message: 'Request not accepted' },
  not_found: { status: 404, message: 'Endpoint not found' },
  rate_limited: { status: 429, message: 'Too many requests' },
  invalid_email: { status: 422, message: 'Request could not be accepted' },
  invalid_mobile: { status: 422, message: 'Request could not be accepted' },
  turnstile_required: { status: 422, message: 'Human check required' },
  validation_failed: { status: 422, message: 'Request could not be accepted' },
  business_email_required: { status: 422, message: 'Request could not be accepted' },
  turnstile_failed: { status: 422, message: 'Human check failed' },
  invalid_code: { status: 422, message: 'Request could not be accepted' },
  invalid_handoff: { status: 400, message: 'Request could not be accepted' },
  unavailable: { status: 503, message: 'Service unavailable' },
}

type Answer = { status: number; data: unknown }
/** The answer to a code that was mailed or withheld: it leaves no sooner than the floor counted from `since`. */
type CodeAnswer = { answer: Answer; since: number }
const refuse = (code: DemoRefusal): Answer => ({ status: ANSWERS[code].status, data: { code, message: ANSWERS[code].message } })
const actionOf = (pathname: string): DemoAction | undefined => DEMO_ACTIONS.find(action => pathname === `${PREFIX}${action}`)
export const isDemoEndpoint = (pathname: string): boolean => actionOf(pathname) !== undefined

type Service = { issuer?: string; key?: string }
export type DemoHandlerOptions = {
  service: Service; settings: DemoSettings; crm: CrmClient; humanCheck?: HumanCheck
  /** The hosts' suffix, read when a demo is allocated so that an unreadable runtime config fails that request alone. */
  domainSuffix: () => string
  /** Undefined when the mail settings are wrong: every accepted form is still a lead, and no code is sent. */
  mail?: MailAdapter
  sms?: DemoSmsSender
  overLimit: (key: string, limit: { max: number; windowMs: number }) => boolean; bucket: (address: string) => string
}

type Sender = { assertion: SignedNonce; address: string; tenantId: string }

/** Who the web server says is asking, or null unless it signed this action, this address, this tenant and this body. */
function signedSender(action: DemoAction, headers: IncomingHttpHeaders, raw: string, service: Service): Sender | null {
  const address = headers['x-liwan-client-ip']
  const tenant = headers['x-liwan-tenant']
  if (typeof address !== 'string' || !isIP(address) || !service.issuer || !service.key) return null
  if (TENANT_ACTIONS.includes(action) ? !registryTenantIdSchema.safeParse(tenant).success : tenant !== undefined) return null
  const tenantId = typeof tenant === 'string' ? tenant : ''
  const assertion = verifyServiceRequest({ method: 'POST', path: `${PREFIX}${action}`, body: demoSignedBody(action, address, tenantId, raw), headers, key: service.key, anonymous: true })
  return assertion?.issuer === service.issuer ? { assertion, address, tenantId } : null
}

type Parsed<T> = { input: T } | { refusal: Answer }

/** The body by its schema; only the first problem is named, and never its value. */
function parse<T>(raw: string, schema: z.ZodType<T>): Parsed<T> {
  let json: unknown
  try { json = JSON.parse(raw) } catch { return { refusal: refuse('validation_failed') } }
  const parsed = schema.safeParse(json)
  return parsed.success ? { input: parsed.data } : { refusal: refuse(contactRefusalCode(parsed.error) as DemoRefusal) }
}

export function demoHandler(pool: Pool, o: DemoHandlerOptions) {
  const keys = demoKeys(o.settings.secret)
  let inFlight = 0

  const overAddressLimit = (action: DemoAction, address: string, limit: { max: number; windowMs: number }): boolean =>
    o.overLimit(`${PREFIX}${action}|${o.bucket(address)}`, limit)

  /** The floor of a code answer is waited out after its place was given back, so a visitor who only waits keeps nobody else out. */
  async function limited(work: () => Promise<Answer | CodeAnswer>): Promise<Answer> {
    if (inFlight >= MAX_IN_FLIGHT) return refuse('unavailable')
    inFlight++
    let done: Answer | CodeAnswer
    try { done = await work() } finally { inFlight-- }
    if (!('since' in done)) return done
    await codeAnswerFloor(done.since)
    return done.answer
  }

  /** The request a code may still be asked for or typed against. */
  async function openRequest(id: string): Promise<{ email: string; email_key: Buffer; mobile: string; email_verified_at: Date | null } | undefined> {
    return (await pool.query<{ email: string; email_key: Buffer; mobile: string; email_verified_at: Date | null }>(
      `SELECT email, email_key, mobile, email_verified_at FROM demo_requests WHERE id=$1 AND intake_state='received' AND purged_at IS NULL AND verified_at IS NULL
       AND created_at > now() - make_interval(hours => $2)`, [id, INTAKE_WINDOW_HOURS])).rows[0]
  }

  async function mailCode(challengeId: string, email: string, key: Buffer, address: string): Promise<Answer | CodeAnswer> {
    const since = performance.now()
    const outcome: CodeOutcome = o.mail
      ? await sendCode(pool, { keys, requestId: challengeId, mail: o.mail, dailyLimit: o.settings.mailDailyLimit, emailKey: key, addressKey: addressKey(keys, o.bucket(address)), email })
      : 'unavailable'
    if (outcome === 'rate_limited' || outcome === 'unavailable') return refuse(outcome)
    return { answer: { status: 200, data: { challenge_id: challengeId, resend_after_seconds: RESEND_AFTER_SECONDS } }, since }
  }

  async function smsCode(challengeId: string, mobile: string, address: string): Promise<CodeOutcome> {
    if (!o.sms) return 'unavailable'
    return sendSmsCode(pool, { keys, requestId: challengeId, sms: o.sms, recipient: mobile,
      recipientKey: mobileKey(keys, mobile), addressKey: addressKey(keys, o.bucket(address)), dailyLimit: o.settings.mailDailyLimit })
  }

  const routes: Record<DemoAction, (raw: string, sender: Sender) => Promise<Answer>> = {
    async start(raw, { address }) {
      if (overAddressLimit('start', address, DEMO_START_LIMIT)) return refuse('rate_limited')
      return limited(async () => {
        const body = parse(raw, demoStartSchema)
        if ('refusal' in body) return body.refusal
        if (!o.humanCheck) return refuse('unavailable')
        if (!await o.humanCheck(body.input.turnstile_token, address)) return refuse('turnstile_failed')
        if (!await demoCrmReady(pool, o.settings)) return refuse('unavailable')
        const key = emailKey(keys, body.input.email)
        const job = await createRequest(pool, key, body.input)
        const refusal = await submitIntake(pool, o.crm, o.settings.crmKey, job)
        if (refusal) return refuse(refusal)
        return mailCode(job.requestId, body.input.email, key, address)
      })
    },
    async resend(raw, { address }) {
      if (overAddressLimit('resend', address, DEMO_RESEND_LIMIT)) return refuse('rate_limited')
      return limited(async () => {
        const body = parse(raw, demoResendSchema)
        if ('refusal' in body) return body.refusal
        const request = await openRequest(body.input.challenge_id)
        if (!request) return refuse('not_found')
        if (body.input.channel === 'sms') {
          if (!request.email_verified_at) return refuse('invalid_code')
          const outcome = await smsCode(body.input.challenge_id, request.mobile, address)
          if (outcome === 'quiet') return refuse('rate_limited')
          return outcome === 'unavailable' || outcome === 'rate_limited' ? refuse(outcome) : { status: 200, data: { challenge_id: body.input.challenge_id, resend_after_seconds: RESEND_AFTER_SECONDS } }
        }
        if (request.email_verified_at) return refuse('invalid_code')
        return mailCode(body.input.challenge_id, request.email, request.email_key, address)
      })
    },
    async verify(raw, { address }) {
      return limited(async () => {
        const body = parse(raw, demoVerifySchema)
        if ('refusal' in body) return body.refusal
        const request = await openRequest(body.input.challenge_id)
        if (!request || (body.input.channel === 'sms' ? !request.email_verified_at : request.email_verified_at)) return refuse('invalid_code')
        const digest = await spendAttempt(pool, keys, body.input.challenge_id, body.input.channel,
          body.input.channel === 'email' ? request.email : request.mobile, body.input.code)
        if (!digest) return refuse('invalid_code')
        if (body.input.channel === 'email') {
          if (!await confirmEmail(pool, keys, body.input.challenge_id, request.email, digest)) return refuse('invalid_code')
          const outcome = await smsCode(body.input.challenge_id, request.mobile, address)
          return { status: 200, data: { outcome: 'sms_required', challenge_id: body.input.challenge_id, resend_after_seconds: RESEND_AFTER_SECONDS, sent: outcome === 'sent' } }
        }
        const granted = await allocate(pool, { keys, settings: o.settings, domainSuffix: o.domainSuffix() },
          { requestId: body.input.challenge_id, email: request.email, mobile: request.mobile, emailKey: request.email_key, codeDigest: digest })
        if (granted.outcome === 'invalid_code' || granted.outcome === 'unavailable') return refuse(granted.outcome)
        return { status: 200, data: granted.outcome === 'preparing' ? { outcome: granted.outcome, session_id: granted.sessionId, status_secret: granted.statusSecret } : granted }
      })
    },
    async status(raw) {
      const body = parse(raw, demoStatusSchema)
      if ('refusal' in body) return body.refusal
      const demo = await demoStatus(pool, keys, { sessionId: body.input.session_id, statusSecret: body.input.status_secret })
      return { status: 200, data: demo.status === 'ready' ? { status: demo.status, enter_url: demo.enterUrl } : demo }
    },
    async redeem(raw, { tenantId }) {
      const body = parse(raw, demoRedeemSchema)
      if ('refusal' in body) return body.refusal
      const credentials = await redeem(pool, keys, { token: body.input.token, tenantId })
      if (!credentials) return refuse('invalid_handoff')
      return { status: 200, data: { login: credentials.login, password: credentials.password, device_token: credentials.deviceToken, expires_at: credentials.expiresAt } }
    },
    async quote(raw, { tenantId }) {
      const body = parse(raw, demoQuoteSchema)
      if ('refusal' in body) return body.refusal
      const outcome = await requestQuote(pool, { tenantId, quote: body.input })
      return outcome === 'received' || outcome === 'already_received' ? { status: 202, data: { status: outcome } } : refuse(outcome)
    },
  }

  return async (pathname: string, method: string, raw: string, headers: IncomingHttpHeaders): Promise<Answer> => {
    const action = actionOf(pathname)
    if (method !== 'POST' || !action) return refuse('not_found')
    const sender = signedSender(action, headers, raw, o.service)
    if (!sender) return refuse('forbidden')
    try {
      await transaction(pool, client => consumeNonce(client, sender.assertion))
      return await routes[action](raw, sender)
    } catch (error) {
      if (error instanceof CommercialHttpError && error.code === 'unauthorized') return refuse('forbidden')
      console.error('[control-plane] demo %s failed: %s', action, logCode(error))
      return refuse('unavailable')
    }
  }
}
