import { z } from 'zod'
import { demoEmailSchema, demoMobileSchema, demoQuoteSchema, demoStartSchema, type DemoQuote } from '@liwan/commercial-contracts'
import { classifyTransportError } from '../billing-source/client.js'

// The demo sends submitted registration identity and explicit structured sales details through the server-bound intakes. Every failure becomes a fixed
// class; no response body, header or request option is ever logged, stored or put in an error.

const TIMEOUT_MS = 8_000
const MAX_BODY_BYTES = 65_536
const API = '/api/v1/integration/crm/leads'

/** `http_<status>`, `timeout`, `tls`, `connect`, `dns` `invalid_body` or `invalid_form`; `field` is what a 422 refused. The message is the code alone. */
export class CrmError extends Error {
  readonly code: string
  readonly field?: string
  constructor(code: string, field?: string) {
    super(code)
    this.name = 'CrmError'
    this.code = code
    this.field = field
  }
}

export type RegistrationContact = { name: string; company: string; email: string; phone: string }
export type LeadForm = RegistrationContact & { sales_request?: DemoQuote & { id: string } }

export type CrmReadiness = { company_id: number; intake_id: number; submission_purpose: 'registration' | 'quote' }

export type CrmClient = {
  readiness(key: string, signal?: AbortSignal): Promise<CrmReadiness>
  /** Creates or matches the lead through the key-bound intake, or acknowledges explicit identity review. */
  submitLead(key: string, form: LeadForm, signal?: AbortSignal): Promise<number | 'review'>
}

/** Registration exports exactly the four submitted fields. The intake bound to `key` owns the source. */
export function submitRegistrationLead(crm: CrmClient, key: string, contact: RegistrationContact, signal?: AbortSignal): Promise<number | 'review'> {
  return crm.submitLead(key, { name: contact.name, company: contact.company, email: contact.email, phone: contact.phone }, signal)
}

const readinessAnswer = z.strictObject({ company_id: z.number().int().positive(), intake_id: z.number().int().positive(), submission_purpose: z.enum(['registration', 'quote']) })
const leadAnswer = z.union([z.object({ lead_id: z.number().int().positive() }), z.strictObject({ status: z.literal('review') })])
// Construct the outbound object explicitly: extra fields (including getters on historical forms) are never read.
const salesRequest = z.discriminatedUnion('contact', [
  demoQuoteSchema.options[0].extend({ id: z.uuid() }), demoQuoteSchema.options[1].extend({ id: z.uuid() }),
])
const leadForm = z.object({ name: demoStartSchema.shape.name, company: demoStartSchema.shape.company, email: demoEmailSchema, phone: demoMobileSchema, sales_request: salesRequest.optional() })
const refusalBody = z.object({ field: z.string().regex(/^[a-z_]{1,64}$/) })

/** The body as parsed JSON, read as a stream: past the cap the stream is cancelled and the read fails. */
async function readJson(response: Response): Promise<unknown> {
  const reader = response.body?.getReader()
  const chunks: Uint8Array[] = []
  let received = 0
  while (reader) {
    const { done, value } = await reader.read()
    if (done) break
    received += value.byteLength
    if (received > MAX_BODY_BYTES) {
      await reader.cancel().catch(() => {})
      throw new CrmError('invalid_body')
    }
    chunks.push(value)
  }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')) } catch { throw new CrmError('invalid_body') }
}

/** `url` is the workspace base URL the configuration has already validated. */
export function createCrmClient({ url, fetch: send = fetch }: { url: string; fetch?: typeof fetch }): CrmClient {
  async function request(key: string, body: LeadForm | Record<string, never>, signal?: AbortSignal, readiness = false): Promise<unknown> {
    const deadline = AbortSignal.timeout(TIMEOUT_MS)
    try {
      const response = await send(`${url}${API}${readiness ? '/readiness' : '/demo'}`, {
        method: 'POST', redirect: 'manual', signal: signal ? AbortSignal.any([deadline, signal]) : deadline,
        headers: { Authorization: `Bearer ${key}`, Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      if (response.status === (readiness ? 200 : 202)) return await readJson(response)
      if (!readiness && response.status === 422) {
        const refusal = refusalBody.safeParse(await readJson(response))
        throw new CrmError('http_422', refusal.success ? refusal.data.field : undefined)
      }
      await response.body?.cancel().catch(() => {})
      throw new CrmError(`http_${response.status}`)
    } catch (error) {
      throw error instanceof CrmError ? error : new CrmError(classifyTransportError(error))
    }
  }
  const parse = <T>(schema: z.ZodType<T>, value: unknown): T => {
    const parsed = schema.safeParse(value)
    if (!parsed.success) throw new CrmError('invalid_body')
    return parsed.data
  }
  return {
    async readiness(key, signal) { return parse(readinessAnswer, await request(key, {}, signal, true)) },
    async submitLead(key, form, signal) {
      const outbound = leadForm.safeParse({ name: form.name, company: form.company, email: form.email, phone: form.phone, ...(form.sales_request ? { sales_request: form.sales_request } : {}) })
      if (!outbound.success) throw new CrmError('invalid_form')
      const receipt = parse(leadAnswer, await request(key, outbound.data, signal))
      return 'lead_id' in receipt ? receipt.lead_id : 'review'
    },
  }
}
