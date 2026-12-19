import { isIP } from 'node:net'
import { randomUUID } from 'node:crypto'
import { z } from 'zod'
import type { Pool } from 'pg'
import { verifyServiceRequest } from '@liwan/commercial-contracts/server'
import { consumeNonce, type CustomerInput } from '../commercial/customer-http.js'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { parseBody } from '../commercial/http.js'
import { mailAdapterFromEnv } from '../commercial/mail-adapter.js'
import { sendMail, type MailContent } from '../commercial/mail-layout.js'
import { transaction } from '../db.js'
import { AuthenticaSmsAdapter } from './authentica.js'
import { humanCheckFromEnv } from './human-check.js'
import { emailCheckSchema, signupCompleteSchema, signupResendSchema, signupSetupDraftRequestSchema, signupStatusRequestSchema, signupVerifySchema, slugCheckSchema } from '@liwan/commercial-contracts'
import { returnOriginFromEnv } from '../commercial/return-origin.js'
import { countText } from '../commercial/billing-notices.js'
import { CODE_TTL_MS, SignupService, signupInput, type LegalSettings } from './service.js'

export const isSignupEndpoint = (pathname: string) => pathname.startsWith('/v1/customer/signup/')
const requestPath = /^\/v1\/customer\/signup\/(terms|offer|check-slug|check-email|start|resend|verify|complete|status|setup-draft)$/
// The start body carries a Turnstile token of up to 2048 characters beside the form fields.
export const SIGNUP_BODY_LIMIT = 4096
/** The status wait authenticates with the one-time handoff secret `complete` returned. */
export const HANDOFF_HEADER = 'x-liwan-signup-handoff'
const noBody = z.strictObject({})

// The legal pages live on the marketing site: an https base URL with no query, fragment or trailing slash, and the
// version string the vendor bumps whenever the texts change. Both are required, so a sign-up never starts without terms.
export function legalFromEnv(env: NodeJS.ProcessEnv): LegalSettings {
  const version = env.LIWAN_SIGNUP_TERMS_VERSION?.trim() ?? ''
  let base: URL
  try { base = new URL(env.LIWAN_SIGNUP_LEGAL_BASE_URL?.trim() ?? '') } catch { throw new Error('signup_configuration_invalid') }
  if (base.protocol !== 'https:' || base.search || base.hash || base.username || base.password || !/^[A-Za-z0-9._-]{1,40}$/.test(version)) {
    throw new Error('signup_configuration_invalid')
  }
  return { baseUrl: base.href.replace(/\/+$/, ''), termsVersion: version }
}

/** The sign-up verification code mail; the code leads the subject so a notification shows it. */
export function signupCodeContent(code: string): MailContent {
  const minutes = CODE_TTL_MS / 60_000
  return { title: { ar: 'رمز تأكيد بريدك', en: 'Confirm your email' }, tag: { ar: 'إنشاء حساب', en: 'Sign up' }, subjectPrefix: code,
    blocks: [
      { type: 'p', ar: 'أدخل هذا الرمز لتأكيد بريدك وإكمال التسجيل في ليوان:', en: 'Enter this code to confirm your email and finish signing up for LiwanOS:' },
      { type: 'code', code },
      { type: 'note', ar: `صالح ${countText(minutes, 'minute', 'ar')}. لا تشاركه مع أحد، ولن يطلبه منك فريق ليوان أبدًا.`, en: `Valid for ${countText(minutes, 'minute', 'en')}. Never share it; the LiwanOS team will never ask for it.` },
    ] }
}

export function signupFromEnv(pool: Pool, secret: string | undefined, env: NodeJS.ProcessEnv = process.env) {
  if (env.LIWAN_PUBLIC_SIGNUP !== 'true' || env.LIWAN_TENANCY_MODE !== 'shared') return
  const plan = z.uuid().safeParse(env.LIWAN_SIGNUP_PLAN_ID)
  const key = env.LIWAN_SIGNUP_AUTHENTICA_KEY
  const template = Number(env.LIWAN_SIGNUP_AUTHENTICA_TEMPLATE_ID)
  const dailyLimit = Number(env.LIWAN_SIGNUP_DAILY_LIMIT ?? 100)
  if (!secret || secret.length < 32 || !plan.success || !key?.trim() || !Number.isSafeInteger(template) || template < 1 ||
      !Number.isSafeInteger(dailyLimit) || dailyLimit < 1 || dailyLimit > 10_000) throw new Error('signup_configuration_invalid')
  const legal = legalFromEnv(env)
  const humanCheck = humanCheckFromEnv(env)
  const sms = new AuthenticaSmsAdapter(key, template)
  if (env.LIWAN_MAIL_MODE === 'disabled') throw new Error('signup_email_unavailable')
  const mail = mailAdapterFromEnv(env, 8_000)
  return new SignupService(pool, { secret, planId: plan.data, dailyLimit, legal, humanCheck,
    paused: env.LIWAN_SIGNUP_ENROLLMENT_PAUSED === 'true',
    returnOrigin: returnOriginFromEnv(pool, env) ?? undefined,
    sms: (mobile, code) => sms.send(mobile, code),
    email: async (email, code) => {
      const result = await sendMail(mail, { to: email, message_id: randomUUID(), content: signupCodeContent(code) })
      if (!result.accepted) throw new Error('signup_email_unavailable')
    },
  })
}

export async function signupHttp(pool: Pool, config: { issuer?: string; key?: string }, input: CustomerInput, service?: SignupService) {
  const match = requestPath.exec(input.path)
  if (!match || input.method !== 'POST' || !service || !config.issuer || !config.key) throw new CommercialHttpError('not_found', 404)
  const ip = input.headers['x-liwan-signup-client']
  if (typeof ip !== 'string' || !isIP(ip)) throw new CommercialHttpError('unauthorized', 401)
  if (Buffer.byteLength(input.raw) > SIGNUP_BODY_LIMIT) throw new CommercialHttpError('invalid', 413)
  const signed = verifyServiceRequest({
    method: input.method, path: input.path, body: `liwan-signup:${ip}\n${input.raw}`, headers: input.headers, key: config.key, anonymous: true,
  })
  if (!signed || signed.issuer !== config.issuer) throw new CommercialHttpError('unauthorized', 401)
  await transaction(pool, client => consumeNonce(client, signed))
  if (match[1] === 'offer') {
    parseBody(input.raw, noBody)
    return { status: 200, data: await service.offer() }
  }
  if (match[1] === 'terms') {
    parseBody(input.raw, noBody)
    return { status: 200, data: service.terms() }
  }
  if (match[1] === 'start') return { status: 201, data: await service.start(parseBody(input.raw, signupInput), ip) }
  if (match[1] === 'check-slug') return { status: 200, data: { result: await service.checkSlug(parseBody(input.raw, slugCheckSchema).slug, ip) } }
  if (match[1] === 'check-email') return { status: 200, data: { result: await service.checkEmail(parseBody(input.raw, emailCheckSchema).email, ip) } }
  if (match[1] === 'resend') {
    const { signup_id, channel } = parseBody(input.raw, signupResendSchema)
    return { status: 200, data: await service.resend(signup_id, channel, ip) }
  }
  if (match[1] === 'verify') {
    const { signup_id, channel, code } = parseBody(input.raw, signupVerifySchema)
    return { status: 200, data: await service.verify(signup_id, channel, code) }
  }
  if (match[1] === 'complete') {
    const { signup_id, slug } = parseBody(input.raw, signupCompleteSchema)
    return { status: 200, data: await service.complete(signup_id, slug) }
  }
  if (match[1] === 'setup-draft') {
    const { signup_id, draft } = parseBody(input.raw, signupSetupDraftRequestSchema)
    const secret = input.headers[HANDOFF_HEADER]
    return { status: 200, data: await service.saveSetupDraft(signup_id, typeof secret === 'string' ? secret : undefined, draft) }
  }
  const { signup_id } = parseBody(input.raw, signupStatusRequestSchema)
  const secret = input.headers[HANDOFF_HEADER]
  return { status: 200, data: await service.status(signup_id, typeof secret === 'string' ? secret : undefined) }
}
