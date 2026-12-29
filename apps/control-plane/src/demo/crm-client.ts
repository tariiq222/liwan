import { z } from 'zod'
import { classifyTransportError } from '../billing-source/client.js'

// The demo exports registration contact details only, through the intake bound to its dedicated key. Every failure becomes a fixed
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

export type RegistrationContact = { email: string; phone: string }
export type LeadForm = RegistrationContact & { name: 'طلب تجربة ليوان' | 'طلب اتصال من تجربة ليوان' }

export type CrmClient = {
  /** Creates or matches the lead through the intake the key is bound to, and returns its id. */
  submitLead(key: string, form: LeadForm, signal?: AbortSignal): Promise<number>
}

/** Registration exports contact details only. The intake bound to `key` owns the source. */
export function submitRegistrationLead(crm: CrmClient, key: string, contact: RegistrationContact, signal?: AbortSignal): Promise<number> {
  return crm.submitLead(key, { name: 'طلب تجربة ليوان', email: contact.email, phone: contact.phone }, signal)
}

const leadAnswer = z.object({ lead_id: z.number().int().positive() })
// Construct the outbound object explicitly: extra fields (including getters on historical forms) are never read.
const leadForm = z.object({ name: z.enum(['طلب تجربة ليوان', 'طلب اتصال من تجربة ليوان']), email: z.string(), phone: z.string() })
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
  async function request(key: string, body: LeadForm, signal?: AbortSignal): Promise<unknown> {
    const deadline = AbortSignal.timeout(TIMEOUT_MS)
    try {
      const response = await send(`${url}${API}`, {
        method: 'POST', redirect: 'manual', signal: signal ? AbortSignal.any([deadline, signal]) : deadline,
        headers: { Authorization: `Bearer ${key}`, Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      if (response.status === 202) return await readJson(response)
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
      const outbound = leadForm.safeParse({ name: form.name, email: form.email, phone: form.phone })
      if (!outbound.success) throw new CrmError('invalid_form')
      return parse(leadAnswer, await request(key, outbound.data, signal)).lead_id
    },
  }
}
