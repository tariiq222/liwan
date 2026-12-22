import { createHmac, timingSafeEqual } from 'node:crypto'

// The Liwan-Signature scheme of the events contract (docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md,
// section 4). The control plane never imports @liwan/contracts, so the receiver side is written here and proven on the shared fixtures.
export const SIGNATURE_HEADER = 'liwan-signature'
export const SIGNATURE_TOLERANCE_SECONDS = 300

export type SignatureHeader = { t: string; v1: string[] }

const TIMESTAMP = /^(0|[1-9][0-9]*)$/
const HEX_DIGEST = /^[0-9a-f]{64}$/

/** The header's parts, or null when it is malformed: exactly one decimal `t`, one or two `v1`, unknown keys ignored. */
export function parseSignatureHeader(value: string): SignatureHeader | null {
  let t: string | undefined
  const v1: string[] = []
  for (const part of value.split(',')) {
    const separator = part.indexOf('=')
    if (separator === -1) return null
    const key = part.slice(0, separator).trim()
    const entry = part.slice(separator + 1).trim()
    if (!key) return null
    if (key === 't') {
      if (t !== undefined) return null
      t = entry
    } else if (key === 'v1') v1.push(entry)
  }
  if (t === undefined || !TIMESTAMP.test(t) || !Number.isSafeInteger(Number(t)) || v1.length < 1 || v1.length > 2) return null
  return { t, v1 }
}

/** True when the header is well formed, within the tolerance of `now` (seconds) in both directions, and one `v1` signs `body`. */
export function verifySignature(input: { secret: string; header: string | string[] | undefined; body: Buffer; now: number }): boolean {
  if (typeof input.header !== 'string') return false
  const parsed = parseSignatureHeader(input.header)
  if (!parsed || !(Math.abs(input.now - Number(parsed.t)) <= SIGNATURE_TOLERANCE_SECONDS)) return false
  const expected = createHmac('sha256', Buffer.from(input.secret, 'utf8')).update(Buffer.concat([Buffer.from(`${parsed.t}.`), input.body])).digest()
  // Every entry is compared, so the answer does not depend on which one matched.
  return parsed.v1.map(candidate => digestMatches(expected, candidate)).includes(true)
}

/** A candidate that is not 64 lowercase hex characters fails without throwing; otherwise the bytes are compared in constant time. */
function digestMatches(expected: Buffer, candidate: string): boolean {
  return HEX_DIGEST.test(candidate) && timingSafeEqual(expected, Buffer.from(candidate, 'hex'))
}
