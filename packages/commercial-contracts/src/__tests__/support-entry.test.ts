import { createPublicKey, generateKeyPairSync, verify as verifySignature } from 'node:crypto'
import { describe, expect, it, vi } from 'vitest'
import fixture from '../../fixtures/support-entry.json'
import {
  SUPPORT_ENTRY_CLOCK_TOLERANCE_SECONDS, SUPPORT_ENTRY_NAME_MAX_LENGTH, SUPPORT_ENTRY_REFUSALS, SUPPORT_ENTRY_SIGNING_PREFIX,
  SUPPORT_ENTRY_TOKEN_MAX_LENGTH, SUPPORT_ENTRY_TTL_SECONDS, supportEntryClaimsSchema, supportEntryPayloadSchema,
  type SupportEntryClaims, type SupportEntryRefusal,
} from '../support-entry'
import { createSupportEntrySigner } from '../support-entry-server'

type Case = {
  name: string; now: number; verdict: string; reason: string | null; token: string
  claims?: SupportEntryClaims; payload?: SupportEntryClaims & { iat: number; exp: number }
}
const cases = fixture.cases as Case[]
const validCases = cases.filter(entry => entry.verdict === 'valid')
const { kid, private_key: privateKey } = fixture.test_key_never_configure
const signer = createSupportEntrySigner({ key: privateKey, keyId: kid })

// A verifier written from the header of ../support-entry.ts. It repeats the numbers and patterns on purpose and takes nothing
// from the module, so a slip in either one shows up against the fixtures.
const publicKeys = new Map(Object.entries(fixture.verifier.public_keys))
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const SPACES = new Set([
  0x20, 0xa0, 0x1680, 0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200a, 0x200b,
  0x2028, 0x2029, 0x202f, 0x205f, 0x3000, 0xfeff,
])
const codePoints = (text: string) => [...text].map(character => character.codePointAt(0)!)
const isSurrogate = (point: number) => point >= 0xd800 && point <= 0xdfff
const isControl = (point: number) => point < 0x20 || (point >= 0x7f && point <= 0x9f)

function byCodePoint(left: string, right: string): number {
  const [a, b] = [codePoints(left), codePoints(right)]
  const at = a.findIndex((point, index) => point !== b[index])
  return at === -1 ? a.length - b.length : a[at]! - (b[at] ?? -1)
}

function decodeSegment(segment: string): Buffer | null {
  const bytes = Buffer.from(segment, 'base64url')
  return bytes.toString('base64url') === segment ? bytes : null
}

/** The canonical text of a parsed value, or null when it has none. */
function canonicalText(value: unknown): string | null {
  if (typeof value === 'number') return Number.isSafeInteger(value) ? JSON.stringify(value) : null
  if (typeof value === 'string') return codePoints(value).some(isSurrogate) ? null : JSON.stringify(value)
  if (value === null || typeof value === 'boolean') return String(value)
  if (Array.isArray(value)) {
    const items = value.map(canonicalText)
    return items.includes(null) ? null : `[${items.join(',')}]`
  }
  const members = Object.entries(value as object).sort(([a], [b]) => byCodePoint(a, b))
    .map(([key, member]) => [canonicalText(key), canonicalText(member)])
  return members.flat().includes(null) ? null : `{${members.map(member => member.join(':')).join(',')}}`
}

function parseStrictly(bytes: Buffer): { value: unknown } | null {
  try {
    return { value: JSON.parse(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes)) }
  }
  catch { return null }
}

const hasExactly = (value: unknown, keys: string[]): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value) && Object.keys(value).sort().join() === keys.join()
const isInteger = (value: unknown, min: number): value is number => Number.isSafeInteger(value) && (value as number) >= min
const isUuid = (value: unknown) => typeof value === 'string' && UUID.test(value)

function isName(value: unknown): boolean {
  if (typeof value !== 'string') return false
  const points = codePoints(value)
  return points.length >= 1 && points.length <= 120 && !points.some(isControl) && !points.every(point => SPACES.has(point))
}

function refusalOf(token: string, now: number): string | null {
  if (codePoints(token).length > 2048) return 'too_long'
  const parts = token.split('.')
  if (parts.length !== 3 || parts.includes('') || !/^[A-Za-z0-9_-]{1,32}$/.test(parts[0]!)) return 'malformed'
  const [keyId, segment, signatureSegment] = parts as [string, string, string]
  const publicKey = publicKeys.get(keyId)
  if (!publicKey) return 'unknown_key'
  const bytes = decodeSegment(segment)
  const signature = decodeSegment(signatureSegment)
  if (!bytes || signature?.length !== 64) return 'bad_encoding'
  const key = createPublicKey({ key: { kty: 'OKP', crv: 'Ed25519', x: publicKey }, format: 'jwk' })
  if (!verifySignature(null, Buffer.from(`liwan-support-entry\n${keyId}.${segment}`), key, signature)) return 'bad_signature'
  const parsed = parseStrictly(bytes)
  if (!parsed) return 'bad_payload'
  const canonical = canonicalText(parsed.value)
  if (canonical === null || !Buffer.from(canonical).equals(bytes)) return 'non_canonical'
  const payload = parsed.value
  if (!hasExactly(payload, ['employee', 'entry_id', 'exp', 'iat', 'workspace_id']) || !hasExactly(payload.employee, ['id', 'name'])) return 'bad_claims'
  const { employee, entry_id: entryId, exp, iat, workspace_id: workspaceId } = payload
  if (!isInteger(employee.id, 1) || !isName(employee.name) || !isUuid(entryId) || !isUuid(workspaceId)) return 'bad_claims'
  if (!isInteger(iat, 0) || !isInteger(exp, 0)) return 'bad_claims'
  if (exp - iat < 1 || exp - iat > 60) return 'bad_lifetime'
  if (workspaceId !== fixture.verifier.workspace_id) return 'foreign_workspace'
  if (iat > now + 30) return 'not_yet_valid'
  return now >= exp ? 'expired' : null
}

const payloadBytes = (token: string) => Buffer.from(token.split('.')[1]!, 'base64url')

describe('support entry fixtures', () => {
  it('state the constants of the format', () => {
    expect(fixture.verifier).toMatchObject({
      signing_prefix: SUPPORT_ENTRY_SIGNING_PREFIX, ttl_seconds: SUPPORT_ENTRY_TTL_SECONDS,
      clock_tolerance_seconds: SUPPORT_ENTRY_CLOCK_TOLERANCE_SECONDS, max_length: SUPPORT_ENTRY_TOKEN_MAX_LENGTH,
    })
    expect(kid).toMatch(/^test-/)
  })

  it('cover every reason code and hold at least three valid tokens', () => {
    expect(validCases.length).toBeGreaterThanOrEqual(3)
    const reasons = new Set(cases.flatMap(entry => entry.reason ?? []))
    expect([...reasons].sort()).toEqual([...SUPPORT_ENTRY_REFUSALS].sort())
  })

  it.each(cases)('$name: $verdict $reason', ({ token, now, verdict, reason }) => {
    expect(refusalOf(token, now)).toBe(reason)
    expect(verdict).toBe(reason === null ? 'valid' : 'invalid')
  })

  it.each(validCases)('the signer reproduces the token of "$name"', ({ token, claims, payload }) => {
    expect(signer(claims!, payload!.iat)).toEqual({ token, payload })
    expect(JSON.parse(payloadBytes(token).toString('utf8'))).toEqual(payload)
  })

  it('the payload schema refuses exactly the payloads that fail as bad_claims', () => {
    const claimsStep = SUPPORT_ENTRY_REFUSALS.indexOf('bad_claims')
    const reached = cases.filter(entry => entry.reason === null || SUPPORT_ENTRY_REFUSALS.indexOf(entry.reason as SupportEntryRefusal) >= claimsStep)
    const refused = reached.filter(entry => !supportEntryPayloadSchema.safeParse(JSON.parse(payloadBytes(entry.token).toString('utf8'))).success)
    expect(refused.map(entry => entry.name)).toEqual(reached.filter(entry => entry.reason === 'bad_claims').map(entry => entry.name))
  })
})

const claims: SupportEntryClaims = {
  entry_id: '0d9b7e52-3c1f-4b86-a5e0-7f42c6d81a35', workspace_id: fixture.verifier.workspace_id, employee: { id: 7, name: 'Sara Ahmed' },
}
const now = 1_800_000_000

describe('support entry claims', () => {
  const accepts = (name: string) => supportEntryClaimsSchema.safeParse({ ...claims, employee: { id: 7, name } }).success

  it('counts a name in code points', () => {
    expect(accepts('\u{1F642}'.repeat(SUPPORT_ENTRY_NAME_MAX_LENGTH))).toBe(true)
    expect(accepts('\u{1F642}'.repeat(SUPPORT_ENTRY_NAME_MAX_LENGTH + 1))).toBe(false)
    expect(accepts('a'.repeat(SUPPORT_ENTRY_NAME_MAX_LENGTH + 1))).toBe(false)
  })

  it('refuses an empty name, a control character, a lone surrogate and a name made only of spaces', () => {
    for (const name of ['', 'Sara\u0000', 'Sara\n', 'Sara\u007f', 'Sara\u0085', 'Sara\ud83d', '\ude42Sara', ...[...SPACES].map(point => String.fromCodePoint(point))]) {
      expect(accepts(name), JSON.stringify(name)).toBe(false)
    }
    expect(accepts('\u00a0Sara\u3000')).toBe(true)
  })
})

describe('createSupportEntrySigner', () => {
  it('signs for 60 seconds from the given time, or from the clock', () => {
    expect(signer(claims, now).payload).toEqual({ ...claims, iat: now, exp: now + 60 })
    vi.useFakeTimers({ now: now * 1000 + 999 })
    try { expect(signer(claims)).toEqual(signer(claims, now)) }
    finally { vi.useRealTimers() }
  })

  it('carries an Arabic name through unchanged', () => {
    const name = 'سارة أحمد العتيبي'
    const { token } = signer({ ...claims, employee: { id: 7, name } }, now)
    expect(refusalOf(token, now)).toBeNull()
    expect(payloadBytes(token).toString('utf8')).toContain(`"name":"${name}"`)
  })

  it('refuses claims it does not own, a bad claim and a bad time', () => {
    for (const extra of [{ reason: 'Customer asked' }, { iat: now }, { exp: now + 3600 }, { entry_id: 'x' }, { employee: { id: 0, name: 'Sara' } }]) {
      expect(() => signer({ ...claims, ...extra } as SupportEntryClaims, now)).toThrow()
    }
    expect(() => signer(JSON.parse(JSON.stringify(claims).replace('{', '{"__proto__":{},')) as SupportEntryClaims, now)).toThrow()
    for (const time of [-1, now + 0.5, Number.NaN, Number.MAX_SAFE_INTEGER]) expect(() => signer(claims, time)).toThrow()
  })

  it('keeps the largest legal token within the bound and the request body within 4 KiB', () => {
    const pair = generateKeyPairSync('ed25519').privateKey.export({ format: 'jwk' })
    const largest = createSupportEntrySigner({ key: pair.d, keyId: 'k'.repeat(32) })({
      ...claims, employee: { id: Number.MAX_SAFE_INTEGER, name: '\u{1F642}'.repeat(SUPPORT_ENTRY_NAME_MAX_LENGTH) },
    }, Number.MAX_SAFE_INTEGER - SUPPORT_ENTRY_TTL_SECONDS)
    expect(largest.token).toHaveLength(1022)
    expect(largest.token.length).toBeLessThanOrEqual(SUPPORT_ENTRY_TOKEN_MAX_LENGTH)
    expect(JSON.stringify({ token: 'a'.repeat(SUPPORT_ENTRY_TOKEN_MAX_LENGTH) }).length).toBeLessThan(4096 - 1024)
  })

  const errorOf = (settings: Parameters<typeof createSupportEntrySigner>[0]): Error => {
    try { createSupportEntrySigner(settings) }
    catch (error) { return error as Error }
    throw new Error('the settings were accepted')
  }

  it.each([
    ['missing', undefined], ['empty', ''], ['short', privateKey.slice(0, -4)], ['long', `${privateKey}AAAA`], ['padded', `${privateKey}=`],
    ['followed by a newline', `${privateKey}\n`], ['hex', Buffer.from(privateKey, 'base64url').toString('hex')],
  ])('names SUPPORT_ENTRY_SIGNING_KEY and not its value when the key is %s', (_, key) => {
    const error = errorOf({ key, keyId: kid })
    expect(error.message).toMatch(/^SUPPORT_ENTRY_SIGNING_KEY (is missing|must be)/)
    if (key) expect(`${error.stack}`).not.toContain(key.trim())
    expect(error.cause).toBeUndefined()
  })

  it.each([
    ['missing', undefined], ['empty', ''], ['too long', 'k'.repeat(33)], ['dotted', 'liwan.2026'], ['followed by a newline', 'liwan-2026\n'],
  ])('names SUPPORT_ENTRY_SIGNING_KEY_ID and not its value when the key id is %s', (_, keyId) => {
    const error = errorOf({ key: privateKey, keyId })
    expect(error.message).toMatch(/^SUPPORT_ENTRY_SIGNING_KEY_ID (is missing|must be)/)
    if (keyId) expect(`${error.stack}`).not.toContain(keyId.trim())
    expect(`${error.stack}`).not.toContain(privateKey)
    expect(error.cause).toBeUndefined()
  })
})
