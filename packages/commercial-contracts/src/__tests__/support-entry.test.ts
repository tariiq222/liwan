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
type Range = readonly [first: number, last: number]
const REFUSED_IN_NAME: Range[] = [[0, 0x1f], [0x7f, 0x9f], [0x2028, 0x2029], [0x202a, 0x202e], [0x2066, 0x2069], [0xd800, 0xdfff]]
const NOT_VISIBLE: Range[] = [
  [0x20, 0x20], [0xa0, 0xa0], [0xad, 0xad], [0x34f, 0x34f], [0x61c, 0x61c], [0x115f, 0x1160], [0x1680, 0x1680], [0x17b4, 0x17b5],
  [0x180b, 0x180f], [0x2000, 0x200f], [0x202f, 0x202f], [0x205f, 0x2065], [0x206a, 0x206f], [0x2800, 0x2800], [0x3000, 0x3000],
  [0x3164, 0x3164], [0xfe00, 0xfe0f], [0xfeff, 0xfeff], [0xffa0, 0xffa0], [0xfff0, 0xfffb], [0x1bca0, 0x1bca3], [0x1d173, 0x1d17a],
  [0xe0000, 0xe0fff],
]
const within = (ranges: Range[], point: number) => ranges.some(([first, last]) => point >= first && point <= last)
const codePoints = (text: string) => [...text].map(character => character.codePointAt(0)!)
const isSurrogate = (point: number) => point >= 0xd800 && point <= 0xdfff

function byCodePoint(left: string, right: string): number {
  const [a, b] = [codePoints(left), codePoints(right)]
  const at = a.findIndex((point, index) => point !== b[index])
  return at === -1 ? a.length - b.length : a[at]! - (b[at] ?? -1)
}

const publicKeyOf = (x: string) => createPublicKey({ key: { kty: 'OKP', crv: 'Ed25519', x }, format: 'jwk' })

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
  return points.length >= 1 && points.length <= 120 && !points.some(point => within(REFUSED_IN_NAME, point)) && !points.every(point => within(NOT_VISIBLE, point))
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
  if (!verifySignature(null, Buffer.from(`liwan-support-entry\n${keyId}.${segment}`), publicKeyOf(publicKey), signature)) return 'bad_signature'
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

const payloadText = (token: string) => Buffer.from(token.split('.')[1]!, 'base64url').toString('utf8')

describe('support entry fixtures', () => {
  it('state the constants of the format', () => {
    expect(fixture.verifier).toMatchObject({
      signing_prefix: SUPPORT_ENTRY_SIGNING_PREFIX, ttl_seconds: SUPPORT_ENTRY_TTL_SECONDS,
      clock_tolerance_seconds: SUPPORT_ENTRY_CLOCK_TOLERANCE_SECONDS, max_length: SUPPORT_ENTRY_TOKEN_MAX_LENGTH,
    })
    expect(kid).toMatch(/^test-/)
  })

  it('cover every reason code', () => {
    const reasons = new Set(cases.flatMap(entry => entry.reason ?? []))
    expect([...reasons].sort()).toEqual([...SUPPORT_ENTRY_REFUSALS].sort())
  })

  // Each required case is found by what its token holds, so renaming or emptying one does not keep the others passing for it.
  const nameIn = (entry: Case) => JSON.parse(payloadText(entry.token)).employee.name as string
  it.each<[string, string | null, (entry: Case) => boolean]>([
    ['an ASCII name', null, entry => /^[A-Za-z ]+$/.test(nameIn(entry))],
    ['an Arabic name', null, entry => /^[\u0621-\u064a ]+$/.test(nameIn(entry))],
    ['the longest name', null, entry => codePoints(nameIn(entry)).length === 120 && Buffer.byteLength(nameIn(entry)) === 480],
    ['a name with a joiner and a direction mark', null, entry => /\u200c.*\u200f/.test(nameIn(entry))],
    ['a signature without the domain prefix', 'bad_signature', ({ token }) => {
      const [keyId, segment, signature] = token.split('.') as [string, string, string]
      return verifySignature(null, Buffer.from(`${keyId}.${segment}`), publicKeyOf(publicKeys.get(keyId)!), Buffer.from(signature, 'base64url'))
    }],
    ['a duplicate key', 'non_canonical', ({ token }) => payloadText(token).split('"exp":').length === 3],
    ['another key order', 'non_canonical', ({ token }) => /"iat":.*"exp":/.test(payloadText(token))],
    ['whitespace', 'non_canonical', ({ token }) => payloadText(token).includes('": ')],
    ['an escaped printable character', 'non_canonical', ({ token }) => payloadText(token).includes('\\u0633')],
    ['a lone surrogate', 'non_canonical', ({ token }) => payloadText(token).includes('\\ud800"')],
    ['a time that is not an integer', 'non_canonical', ({ token }) => /"iat":\d+\.5/.test(payloadText(token))],
    ['the unknown key reason', 'bad_claims', ({ token }) => payloadText(token).includes('"reason":"Customer')],
    ['the unknown key __proto__', 'bad_claims', ({ token }) => payloadText(token).startsWith('{"__proto__":')],
    ['a name of invisible characters', 'bad_claims', ({ token }) => payloadText(token).includes('"name":"\u200c\u200d')],
  ])('hold %s', (_, reason, matches) => {
    expect(cases.filter(entry => entry.reason === reason && matches(entry))).not.toHaveLength(0)
  })

  // One refused character per name, so a verifier whose range is one short at either end accepts a case it must refuse.
  it.each(REFUSED_IN_NAME.flat().map(point => [point.toString(16).padStart(4, '0'), point] as const))('hold a name whose one refused character is U+%s', (_, point) => {
    const reason = isSurrogate(point) ? 'non_canonical' : 'bad_claims'
    const refusedIn = (entry: Case) => codePoints(String(JSON.parse(payloadText(entry.token))?.employee?.name)).filter(character => within(REFUSED_IN_NAME, character))
    expect(cases.filter(entry => entry.reason === reason && refusedIn(entry).join() === String(point))).not.toHaveLength(0)
  })

  it.each(cases)('$name: $verdict $reason', ({ token, now, verdict, reason }) => {
    expect(refusalOf(token, now)).toBe(reason)
    expect(verdict).toBe(reason === null ? 'valid' : 'invalid')
  })

  it.each(validCases)('the signer reproduces the token of "$name"', ({ token, claims, payload }) => {
    expect(signer(claims!, payload!.iat)).toEqual({ token, payload })
    expect(JSON.parse(payloadText(token))).toEqual(payload)
  })

  it('the payload schema refuses exactly the payloads that fail as bad_claims', () => {
    const claimsStep = SUPPORT_ENTRY_REFUSALS.indexOf('bad_claims')
    const reached = cases.filter(entry => entry.reason === null || SUPPORT_ENTRY_REFUSALS.indexOf(entry.reason as SupportEntryRefusal) >= claimsStep)
    const refused = reached.filter(entry => !supportEntryPayloadSchema.safeParse(JSON.parse(payloadText(entry.token))).success)
    expect(refused.map(entry => entry.name)).toEqual(reached.filter(entry => entry.reason === 'bad_claims').map(entry => entry.name))
  })
})

describe('public keys no deployment may configure', () => {
  const P = 2n ** 255n - 19n
  const modulo = (value: bigint) => ((value % P) + P) % P
  function power(base: bigint, exponent: bigint): bigint {
    let result = 1n
    for (let square = base, rest = exponent; rest > 0n; rest >>= 1n, square = modulo(square * square)) if (rest & 1n) result = modulo(result * square)
    return result
  }
  const divide = (a: bigint, b: bigint) => modulo(a * power(modulo(b), P - 2n))
  const D = divide(-121665n, 121666n)
  /** The y coordinate of 2P from that of P: x^2 follows from the curve equation -x^2 + y^2 = 1 + d x^2 y^2. */
  function double(y: bigint): bigint {
    const y2 = modulo(y * y)
    const x2 = divide(y2 - 1n, D * y2 + 1n)
    return divide(y2 + x2, 1n - D * x2 * y2)
  }
  /** Only the neutral point has y = 1, so the order divides 8 exactly when 8P has it. */
  function hasSmallOrder(publicKey: string): boolean {
    const y = BigInt(`0x${Buffer.from(publicKey, 'base64url').reverse().toString('hex')}`) & (2n ** 255n - 1n)
    return double(double(double(modulo(y)))) === 1n
  }
  const listed = fixture.public_keys_no_deployment_may_configure
  const keysOf = (reason: string) => listed.filter(entry => entry.reason === reason).map(entry => entry.public_key)

  it('are the test key and the 14 encodings of small order', () => {
    expect(keysOf('test_key')).toEqual([fixture.test_key_never_configure.public_key])
    expect(new Set(keysOf('small_order')).size).toBe(14)
    expect(listed).toHaveLength(15)
    for (const { public_key: publicKey, reason } of listed) {
      expect(decodeSegment(publicKey), publicKey).toHaveLength(32)
      expect(hasSmallOrder(publicKey), publicKey).toBe(reason === 'small_order')
    }
    expect(keysOf('small_order')).toContain(Buffer.alloc(32).toString('base64url'))
  })

  it('cover every key the cases use, under key ids that start with test-', () => {
    for (const [keyId, publicKey] of publicKeys) {
      expect(keyId).toMatch(/^test-/)
      expect(keysOf('test_key')).toContain(publicKey)
    }
  })
})

describe('source modules', () => {
  const sourceOf = async (name: string) => ((await import(`../${name}.ts?raw`)) as { default: string }).default
  const importsOf = (source: string) => [...source.matchAll(/(?:(?<!\.)\bfrom|\bimport\s*\(?|\brequire\s*\()\s*(['"`])(.+?)\1/g)].map(match => match[2])

  it('import only what the package split allows', async () => {
    expect(importsOf(await sourceOf('canonical-json'))).toEqual([])
    expect(importsOf(await sourceOf('support-entry'))).toEqual(['zod'])
    expect(importsOf(await sourceOf('support-entry-server'))).toEqual(['node:crypto', './canonical-json.js', './support-entry.js'])
  })

  it('keep the shared module free of Node globals and its specification naming the test key', async () => {
    const [specification, code] = (await sourceOf('support-entry')).split(' */\nimport') as [string, string]
    expect(code).not.toMatch(/\b(?:Buffer|process|globalThis)\b/)
    expect(specification).toContain(fixture.test_key_never_configure.public_key)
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

  it('refuses an empty name, a control character and a lone surrogate', () => {
    for (const name of ['', 'Sara\u0000', 'Sara\n', 'Sara\u007f', 'Sara\u0085', 'Sara\ud83d', '\ude42Sara']) {
      expect(accepts(name), JSON.stringify(name)).toBe(false)
    }
  })

  it('refuses exactly the listed characters anywhere, and a name made only of the invisible ones', () => {
    const edges = [...REFUSED_IN_NAME, ...NOT_VISIBLE].flatMap(([first, last]) => [first - 1, last + 1]).filter(point => point >= 0)
    const listed = [...REFUSED_IN_NAME, ...NOT_VISIBLE].flatMap(([first, last]) => Array.from({ length: last - first + 1 }, (_, index) => first + index))
    const wrong = [...edges, ...listed].filter((point) => {
      const character = String.fromCodePoint(point)
      const refused = within(REFUSED_IN_NAME, point)
      return accepts(`Sara${character}Ahmed`) === refused || accepts(character) === (refused || within(NOT_VISIBLE, point))
    })
    expect(wrong.map(point => point.toString(16))).toEqual([])
    expect(accepts('\u200f\u200e \u00a0')).toBe(false)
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
    expect(payloadText(token)).toContain(`"name":"${name}"`)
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

  it('writes nothing, whether it signs or refuses', () => {
    const consoleMethods = ['log', 'info', 'warn', 'error', 'debug', 'trace', 'dir', 'table'] as const
    const spies = [
      ...consoleMethods.map(method => vi.spyOn(console, method).mockImplementation(() => {})),
      ...[process.stdout, process.stderr].map(stream => vi.spyOn(stream, 'write').mockImplementation(() => true)),
    ]
    let written: number
    try {
      createSupportEntrySigner({ key: privateKey, keyId: kid })(claims, now)
      expect(() => signer({ ...claims, entry_id: 'x' }, now)).toThrow()
      expect(() => signer(claims, -1)).toThrow()
      errorOf({ key: undefined, keyId: kid })
      errorOf({ key: `${privateKey}=`, keyId: kid })
      errorOf({ key: privateKey, keyId: undefined })
      errorOf({ key: privateKey, keyId: 'liwan.2026' })
    }
    finally {
      written = spies.reduce((total, spy) => total + spy.mock.calls.length, 0)
      vi.restoreAllMocks()
    }
    expect(written).toBe(0)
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

  it.each<[string, unknown]>([['a number', 918273645], ['an array', [918273645]], ['an object', { seed: 918273645 }], ['bytes', Buffer.from(privateKey, 'base64url')]])(
    'names the setting and not its value when it is %s', (_, value) => {
      const badKey = errorOf({ key: value as string, keyId: kid })
      const badKeyId = errorOf({ key: privateKey, keyId: value as string })
      expect(badKey.message).toMatch(/^SUPPORT_ENTRY_SIGNING_KEY must be/)
      expect(badKeyId.message).toMatch(/^SUPPORT_ENTRY_SIGNING_KEY_ID must be/)
      for (const error of [badKey, badKeyId]) {
        expect(`${error.stack}`).not.toContain('918273645')
        expect(error.cause).toBeUndefined()
      }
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
