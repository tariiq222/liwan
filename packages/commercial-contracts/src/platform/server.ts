import { signServiceRequest, verifyServiceRequest } from '../server.js'
import { platformRequestEnvelopeSchema, type PlatformRequestEnvelope } from './index.js'

type Headers = Record<string, string | string[] | undefined>

/** The headers and the exact body string of a platform call: the signature covers this string, so it is sent as it is. */
export function signPlatformRequest(input: { method: string; path: string; envelope: PlatformRequestEnvelope; issuer: string; key: string; timestamp?: number; nonce?: string }): { headers: Record<string, string>; body: string } {
  const body = JSON.stringify(input.envelope)
  const { envelope, ...rest } = input
  return { headers: signServiceRequest({ ...rest, body, actor: envelope.actor_user_id }), body }
}

export type VerifiedPlatformRequest = { envelope: PlatformRequestEnvelope; nonce: string; timestamp: number; issuer: string }

/** The envelope of a request signed by the configured issuer, whose signed actor is the actor in its body; null for anything else, never an error. */
export function verifyPlatformRequest(input: { method: string; path: string; raw: string; headers: Headers; issuer: string; key: string; now?: number }): VerifiedPlatformRequest | null {
  const signed = verifyServiceRequest({ method: input.method, path: input.path, body: input.raw, headers: input.headers, key: input.key, now: input.now })
  if (!signed || signed.issuer !== input.issuer) return null
  let body: unknown
  try { body = JSON.parse(input.raw) } catch { return null }
  const envelope = platformRequestEnvelopeSchema.safeParse(body)
  if (!envelope.success || envelope.data.actor_user_id !== signed.actor) return null
  return { envelope: envelope.data, nonce: signed.nonce, timestamp: signed.timestamp, issuer: signed.issuer }
}
