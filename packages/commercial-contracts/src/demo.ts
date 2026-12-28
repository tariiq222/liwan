import { z } from 'zod'
import { oneLine } from './one-line.js'

// The disposable 24-hour demo: `POST /v1/customer/demo/<action>`, relayed by the web server
// (docs/superpowers/specs/2026-12-21-disposable-24h-demo-design.md).

export const DEMO_ACTIONS = ['start', 'resend', 'verify', 'status', 'redeem', 'quote'] as const
export type DemoAction = (typeof DEMO_ACTIONS)[number]

/** The text the web server signs and the control plane verifies. The action stops a signature from being used on another route. */
export const demoSignedBody = (action: DemoAction, ip: string, tenant: string, raw: string): string => `liwan-demo:${action}:${ip}:${tenant}\n${raw}`

const ASCII_ZERO = 0x30, ARABIC_ZERO = 0x660, PERSIAN_ZERO = 0x6f0
/** Arabic and Persian digits as ASCII ones. */
const asciiDigits = (text: string) => text.replace(/[\u0660-\u0669\u06f0-\u06f9]/g, digit => {
  const code = digit.charCodeAt(0)
  return String.fromCharCode(code - (code >= PERSIAN_ZERO ? PERSIAN_ZERO : ARABIC_ZERO) + ASCII_ZERO)
})
// What the CRM lead intake refuses in a text, checked before anything is trimmed (`_has_control_character` in
// odoo-addons/liwan_crm/serializers/intake.py): control characters and lone surrogates; in one line also what breaks or reorders it.
// A text that passes here and not there is lost after the visitor was told it arrived.
const FORBIDDEN_IN_MESSAGE = /(?![\n\r\t])\p{Cc}|\p{Cs}/u
const multiline = z.string().refine(text => !FORBIDDEN_IN_MESSAGE.test(text))
/** What demo_effect accepts as a display name: 1 to 120 characters on one line. */
const displayName = oneLine.trim().min(1).max(120)

export const demoEmailSchema = z.string().trim().toLowerCase().pipe(z.email().max(254))
/** International format only: `+` or `00`, then the number. Spaces, dashes, dots and brackets are dropped. */
export const demoMobileSchema = z.string().max(40)
  .transform(value => asciiDigits(value).replace(/[\s().-]/g, '').replace(/^00/, '+'))
  .pipe(z.string().regex(/^\+[1-9][0-9]{7,14}$/))

export const demoStartSchema = z.strictObject({
  name: displayName, company: displayName, email: demoEmailSchema, mobile: demoMobileSchema,
  lang: z.enum(['ar', 'en']).default('ar'),
  page_url: oneLine.pipe(z.url().max(2048).refine(url => url.startsWith('https://'))).optional(),
  turnstile_token: z.string().min(1).max(2048),
})
export type DemoStart = z.infer<typeof demoStartSchema>
export const demoResendSchema = z.strictObject({ challenge_id: z.uuid(), channel: z.enum(['email', 'sms']) })
export const demoVerifySchema = z.strictObject({
  challenge_id: z.uuid(), channel: z.enum(['email', 'sms']),
  code: z.string().max(20).transform(value => asciiDigits(value.trim())).pipe(z.string().regex(/^[0-9]{6}$/)),
})
const secret = z.string().regex(/^[A-Za-z0-9_-]{43}$/)
export const demoStatusSchema = z.strictObject({ session_id: z.uuid(), status_secret: secret })
export const demoRedeemSchema = z.strictObject({ token: secret })
export const demoQuoteSchema = z.strictObject({ message: multiline.trim().max(2000).optional() })

export const demoChallengeAnswerSchema = z.strictObject({ challenge_id: z.uuid(), resend_after_seconds: z.number().int().positive() })
export const demoVerifyAnswerSchema = z.discriminatedUnion('outcome', [
  z.strictObject({ outcome: z.literal('sms_required'), challenge_id: z.uuid(), resend_after_seconds: z.number().int().positive(), sent: z.boolean() }),
  z.strictObject({ outcome: z.literal('preparing'), session_id: z.uuid(), status_secret: secret }),
  z.strictObject({ outcome: z.literal('cooldown') }),
  z.strictObject({ outcome: z.literal('busy') }),
])
export const demoStatusAnswerSchema = z.discriminatedUnion('status', [
  z.strictObject({ status: z.literal('ready'), enter_url: z.url() }),
  z.strictObject({ status: z.enum(['preparing', 'failed', 'expired']) }),
])
export const demoRedeemAnswerSchema = z.strictObject({ login: z.string(), password: z.string(), device_token: z.string(), expires_at: z.iso.datetime() })
export const demoQuoteAnswerSchema = z.strictObject({ status: z.literal('received') })

/** Every refusal code the six routes answer; the web server forwards these and nothing else. */
export const DEMO_REFUSALS = ['forbidden', 'not_found', 'rate_limited', 'invalid_email', 'invalid_mobile', 'turnstile_required', 'validation_failed',
  'business_email_required', 'turnstile_failed', 'invalid_code', 'invalid_handoff', 'unavailable'] as const
export type DemoRefusal = (typeof DEMO_REFUSALS)[number]
