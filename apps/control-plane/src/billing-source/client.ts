import { createHash } from 'node:crypto'
import { z } from 'zod'
import { isLoopbackHost } from '../config.js'
import { LOGO_MAX_BYTES } from '../shared/founding-payload.js'
import { foundingExecutionRequestSchema, validateFoundingExecutionReply, type FoundingExecutionRequest, type FoundingExecutionReply } from './founding-execution-wire.js'

// The only reader of the integration key (`LIWAN_BILLING_SOURCE_KEY`): the calls of contract sections 10 and 17 against the Liwan
// instance. Every failure becomes a fixed class; no response body, header or request option is ever logged, stored or put in an error.

const TIMEOUT_MS = 10_000
const MAX_BODY_BYTES = 8_000_000
const API = '/api/v1/integration/subscriptions'
const PAID_INVOICES_API = '/api/v1/integration/finance/paid-invoices'
const SUBSCRIPTION_ID = /^[1-9][0-9]{0,17}$/

/** `http_<status>`, `timeout`, `tls`, `connect`, `dns`, `invalid_body` or `foreign_address`; the same text as `message`, so no error of this client can carry a secret. */
export class SourceError extends Error {
  readonly code: string
  constructor(code: string) {
    super(code)
    this.name = 'SourceError'
    this.code = code
  }
}

export type DeliveryBody = { state: 'pending' | 'delivered' | 'failed'; reason?: string; workspace_url?: string }
export type UsageLine = { product_code: string; used: number; limit?: number }
export type UsageBody = { lines: UsageLine[] }
export type PullQuery = { updatedSince: string; afterId: number; limit: number }
export const DELIVERY_DEADLINE_REACHED = 'delivery_deadline_reached' as const
export const FOUNDING_EXECUTION_REQUIRED = 'founding_execution_required' as const
/** A terminal delivery refusal, tied to the configured source endpoint without retaining its address. */
export type DeliveryDeadlineRefusal = { applied: false; reason: typeof DELIVERY_DEADLINE_REACHED; sourceFingerprint: string }
export type DeliverySettlementRefusal = DeliveryDeadlineRefusal | { applied: false; reason: typeof FOUNDING_EXECUTION_REQUIRED; sourceFingerprint: string }
export type DeliveryWriteResult = boolean | DeliverySettlementRefusal

const foundingRetryRefusalSchema = z.enum([
  'subscription_not_founding', 'already_delivered', 'refund_due', 'delivery_failure_expired',
  'delivery_failure_not_recorded', 'delivery_failure_clock_invalid',
])
const foundingRetryDecisionFields = {
  subscription_id: z.number().int().positive(), revision: z.number().int().positive(),
  checked_at: z.iso.datetime(),
}
const foundingRetryEligibilitySchema = z.union([
  z.strictObject({ ...foundingRetryDecisionFields, allowed: z.literal(true), reason: z.null(), retry_before: z.iso.datetime() }),
  z.strictObject({ ...foundingRetryDecisionFields, allowed: z.literal(false), reason: foundingRetryRefusalSchema, retry_before: z.iso.datetime().nullable() }),
])
export type FoundingRetryEligibility = z.infer<typeof foundingRetryEligibilitySchema>
/** A decision is a current read, never reusable authority to start an effect later. */
export const FOUNDING_RETRY_READ_MAX_AGE_MS = 30_000
export const FOUNDING_RETRY_CLOCK_SKEW_MS = 5_000

export type SourceClient = {
  foundingExecution(request: FoundingExecutionRequest): Promise<FoundingExecutionReply>
  /** One keyset page, the items still unparsed: the pass decides what a bad item means. */
  pullPage(query: PullQuery): Promise<SourcePage>
  /** The same, over the announcements of paid invoices. */
  pullPaidInvoices(query: PullQuery): Promise<SourcePage>
  /** `true` is applied; `false` is stale ordering. A typed refusal must be held for audited settlement. */
  putDelivery(subscriptionId: string, body: DeliveryBody, reportedAt: string): Promise<DeliveryWriteResult>
  putUsage(subscriptionId: string, body: UsageBody, reportedAt: string): Promise<boolean>
  /** The customer's logo as the instance sent it. `address` is the snapshot's `logo_url`: data, so it is only compared with the
   *  logo route of this subscription, and the key never goes anywhere it names. */
  getLogo(subscriptionId: string, address: string): Promise<{ contentType: string | null; bytes: Buffer }>
  /** Reads the source's current delivery/refund deadline; no workspace effect or source state is changed. */
  getFoundingRetryEligibility(subscriptionId: string): Promise<FoundingRetryEligibility>
}

export type SourceClientOptions = { sourceUrl: string; key: string; signal?: AbortSignal; fetch?: typeof fetch }

const pageSchema = z.object({ items: z.array(z.unknown()), total: z.number().int().min(0) })
type SourcePage = z.infer<typeof pageSchema>
const appliedSchema = z.union([
  z.strictObject({ applied: z.literal(true), revision: z.number().int().positive() }),
  z.strictObject({ applied: z.literal(false) }),
])
const deliveryResponseSchema = z.union([
  appliedSchema,
  z.strictObject({ applied: z.literal(false), reason: z.literal(DELIVERY_DEADLINE_REACHED) }),
  z.strictObject({ applied: z.literal(false), reason: z.literal(FOUNDING_EXECUTION_REQUIRED) }),
])

const DNS_CODES = new Set(['ENOTFOUND', 'EAI_AGAIN', 'EAI_NODATA', 'EAI_NONAME'])
const TIMEOUT_CODES = new Set(['UND_ERR_CONNECT_TIMEOUT', 'UND_ERR_HEADERS_TIMEOUT', 'UND_ERR_BODY_TIMEOUT', 'ETIMEDOUT'])
const TLS_CODE = /^(?:CERT_|ERR_TLS_|ERR_SSL_|UNABLE_TO_|DEPTH_ZERO_|SELF_SIGNED_|HOSTNAME_MISMATCH|EPROTO)/

/** The class of a transport failure, from the error's names and codes alone (never its message, which may quote the request). */
export function classifyTransportError(error: unknown): string {
  const name = (error as { name?: unknown } | null)?.name
  const cause = (error as { cause?: { code?: unknown } } | null)?.cause
  const code = String(cause?.code ?? (error as { code?: unknown } | null)?.code ?? '')
  if (name === 'TimeoutError' || name === 'AbortError' || TIMEOUT_CODES.has(code)) return 'timeout'
  if (DNS_CODES.has(code)) return 'dns'
  if (TLS_CODE.test(code)) return 'tls'
  return 'connect'
}

/** The body, read as a stream: past the cap the stream is cancelled and the read fails, so an oversized body is never held whole. */
async function readCapped(response: Response, maxBytes: number): Promise<Buffer> {
  const reader = response.body?.getReader()
  if (!reader) return Buffer.alloc(0)
  const chunks: Uint8Array[] = []
  let received = 0
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    received += value.byteLength
    if (received > maxBytes) {
      await reader.cancel().catch(() => {})
      throw new SourceError('invalid_body')
    }
    chunks.push(value)
  }
  return Buffer.concat(chunks)
}

/** The instance base URL without a trailing slash; https, or http on this machine only. */
function baseUrl(sourceUrl: string): string {
  const url = URL.canParse(sourceUrl) ? new URL(sourceUrl) : undefined
  if (!url || (url.protocol !== 'https:' && !(url.protocol === 'http:' && isLoopbackHost(url.hostname))) || url.username || url.password || url.search || url.hash) throw new Error('billing_source_url_invalid')
  return `${url.origin}${url.pathname.replace(/\/+$/, '')}`
}

export function createSourceClient(options: SourceClientOptions): SourceClient {
  const base = baseUrl(options.sourceUrl)
  const sourceFingerprint = createHash('sha256').update(base).digest('hex')
  const send = options.fetch ?? fetch
  const { key } = options

  async function transfer(method: 'GET' | 'PUT' | 'POST', path: string, { accept, maxBytes, body }: { accept: string; maxBytes: number; body?: unknown }): Promise<{ response: Response; bytes: Buffer }> {
    const signal = options.signal ? AbortSignal.any([AbortSignal.timeout(TIMEOUT_MS), options.signal]) : AbortSignal.timeout(TIMEOUT_MS)
    try {
      const response = await send(`${base}${path}`, {
        method, signal, redirect: 'manual',
        headers: { Authorization: `Bearer ${key}`, Accept: accept, ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      })
      if (response.status < 200 || response.status > 299) {
        await response.body?.cancel().catch(() => {})
        throw new SourceError(`http_${response.status}`)
      }
      if (Number(response.headers.get('content-length')) > maxBytes) {
        await response.body?.cancel().catch(() => {})
        throw new SourceError('invalid_body')
      }
      return { response, bytes: await readCapped(response, maxBytes) }
    } catch (error) {
      throw error instanceof SourceError ? error : new SourceError(classifyTransportError(error))
    }
  }

  async function request(method: 'GET' | 'PUT' | 'POST', path: string, body?: unknown): Promise<unknown> {
    const { bytes } = await transfer(method, path, { accept: 'application/json', maxBytes: MAX_BODY_BYTES, body })
    try { return JSON.parse(bytes.toString('utf8')) } catch { throw new SourceError('invalid_body') }
  }

  const parse = <T>(schema: z.ZodType<T>, value: unknown): T => {
    const parsed = schema.safeParse(value)
    if (!parsed.success) throw new SourceError('invalid_body')
    return parsed.data
  }
  const subscriptionPath = (subscriptionId: string, resource: 'delivery' | 'usage' | 'logo' | 'founding-retry-eligibility' | 'founding-execution'): string => {
    if (!SUBSCRIPTION_ID.test(subscriptionId)) throw new Error('billing_source_subscription_id_invalid')
    return `${API}/${subscriptionId}/${resource}`
  }
  const pull = async (path: string, { updatedSince, afterId, limit }: PullQuery): Promise<SourcePage> => {
    const query = new URLSearchParams({ updated_since: updatedSince, after_id: String(afterId), limit: String(limit) })
    return parse(pageSchema, await request('GET', `${path}?${query}`))
  }

  const getLogo: SourceClient['getLogo'] = async (subscriptionId, address) => {
    const path = subscriptionPath(subscriptionId, 'logo')
    if (!URL.canParse(address) || new URL(address).href !== `${base}${path}`) throw new SourceError('foreign_address')
    const { response, bytes } = await transfer('GET', path, { accept: 'image/png, image/jpeg', maxBytes: LOGO_MAX_BYTES })
    if (response.status !== 200) throw new SourceError(`http_${response.status}`)
    return { contentType: response.headers.get('content-type'), bytes }
  }

  return {
    async foundingExecution(input) {
      const requestBody = parse(foundingExecutionRequestSchema, input)
      const raw = await request('POST', subscriptionPath(String(requestBody.binding.subscription_id), 'founding-execution'), requestBody)
      try { return validateFoundingExecutionReply(requestBody, raw) } catch { throw new SourceError('invalid_body') }
    },
    pullPage: query => pull(API, query),
    pullPaidInvoices: query => pull(PAID_INVOICES_API, query),
    async putDelivery(subscriptionId, body, reportedAt) {
      const result = parse(deliveryResponseSchema, await request('PUT', subscriptionPath(subscriptionId, 'delivery'), { ...body, reported_at: reportedAt }))
      if ('reason' in result) {
        if (result.reason === DELIVERY_DEADLINE_REACHED && body.state !== 'delivered') throw new SourceError('invalid_body')
        return { ...result, sourceFingerprint }
      }
      return result.applied
    },
    async putUsage(subscriptionId, body, reportedAt) {
      return parse(appliedSchema, await request('PUT', subscriptionPath(subscriptionId, 'usage'), { ...body, reported_at: reportedAt })).applied
    },
    getLogo,
    async getFoundingRetryEligibility(subscriptionId) {
      const decision = parse(foundingRetryEligibilitySchema, await request('GET', subscriptionPath(subscriptionId, 'founding-retry-eligibility')))
      const checked = Date.parse(decision.checked_at), now = Date.now()
      if (String(decision.subscription_id) !== subscriptionId || now - checked > FOUNDING_RETRY_READ_MAX_AGE_MS || checked - now > FOUNDING_RETRY_CLOCK_SKEW_MS
        || (decision.allowed && Date.parse(decision.retry_before) <= Math.max(now, checked))) throw new SourceError('invalid_body')
      return decision
    },
  }
}
