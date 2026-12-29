import { z } from 'zod'
import { classifyTransportError } from '../billing-source/client.js'

// The only reader of the demo's integration keys: the lead intake and the lead reference of the Liwan workspace (design 3.1 of the demo
// spec). Every failure becomes a fixed class; no response body, header or request option is ever logged, stored or put in an error.

const TIMEOUT_MS = 8_000
const MAX_BODY_BYTES = 65_536
const API = '/api/v1/integration/crm/leads'

/** `http_<status>`, `timeout`, `tls`, `connect`, `dns` or `invalid_body`; `field` is what a 422 refused. The message is the code alone. */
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

export type RegistrationContact = { email: string; phone: string }
type RegistrationLead = RegistrationContact & { name: 'طلب تجربة ليوان' }
export type LeadForm = RegistrationLead | { name: string; email: string; phone: string; company: string; message?: string; page_url?: string }
export type LeadReference = {
  kind: 'demo'; id: string; title: string; state: 'pending' | 'active' | 'ended' | 'failed' | 'refused'
  detail?: string; expires_at?: string; reported_at: string
}

export type CrmClient = {
  /** Creates or matches the lead through the intake the key is bound to, and returns its id. */
  submitLead(key: string, form: LeadForm, signal?: AbortSignal): Promise<number>
  /** `false` when the workspace already holds a newer `reported_at`. */
  putReference(key: string, leadId: number, reference: LeadReference, signal?: AbortSignal): Promise<boolean>
}

/** Registration exports contact details only. The intake bound to `key` owns the source. */
export function submitRegistrationLead(crm: CrmClient, key: string, contact: RegistrationContact, signal?: AbortSignal): Promise<number> {
  return crm.submitLead(key, { name: 'طلب تجربة ليوان', email: contact.email, phone: contact.phone }, signal)
}

const leadAnswer = z.object({ lead_id: z.number().int().positive() })
const appliedAnswer = z.object({ applied: z.boolean() })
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
  async function request(method: 'POST' | 'PUT', path: string, key: string, body: unknown, success: number, signal?: AbortSignal): Promise<unknown> {
    const deadline = AbortSignal.timeout(TIMEOUT_MS)
    try {
      const response = await send(`${url}${path}`, {
        method, redirect: 'manual', signal: signal ? AbortSignal.any([deadline, signal]) : deadline,
        headers: { Authorization: `Bearer ${key}`, Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      if (response.status === success) return await readJson(response)
      if (response.status === 422) {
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
    async submitLead(key, form, signal) {
      return parse(leadAnswer, await request('POST', API, key, form, 202, signal)).lead_id
    },
    async putReference(key, leadId, reference, signal) {
      return parse(appliedAnswer, await request('PUT', `${API}/${leadId}/reference`, key, reference, 200, signal)).applied
    },
  }
}
