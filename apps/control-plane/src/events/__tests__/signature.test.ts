import { describe, expect, it } from 'vitest'
import { parseSignatureHeader, verifySignature } from '../signature.js'
import { digest, FIXTURE_SECRET, FIXTURES, signatureHeader } from './fixtures.js'

const HEX = 'a'.repeat(64)

describe('parseSignatureHeader', () => {
  it('reads t and one or two v1, trimming around parts, keys and values and ignoring unknown keys', () => {
    expect(parseSignatureHeader(`t=12,v1=${HEX}`)).toEqual({ t: '12', v1: [HEX] })
    expect(parseSignatureHeader(` t = 12 , v1 = ${HEX} ,  v0=x , extra=1`)).toEqual({ t: '12', v1: [HEX] })
    expect(parseSignatureHeader(`v1=${HEX},t=0,v1=b`)).toEqual({ t: '0', v1: [HEX, 'b'] })
  })
  it.each([
    ['no v1', 't=12'],
    ['three v1', `t=12,v1=${HEX},v1=${HEX},v1=${HEX}`],
    ['two t', `t=12,t=13,v1=${HEX}`],
    ['no t', `v1=${HEX}`],
    ['a leading zero', `t=012,v1=${HEX}`],
    ['a sign', `t=+12,v1=${HEX}`],
    ['a negative t', `t=-12,v1=${HEX}`],
    ['a fractional t', `t=1.5,v1=${HEX}`],
    ['an empty t', `t=,v1=${HEX}`],
    ['an empty key', `t=12,=x,v1=${HEX}`],
    ['a part without =', `t=12,v1=${HEX},junk`],
    ['an empty part', `t=12,,v1=${HEX}`],
    ['an empty header', ''],
  ])('refuses a header with %s', (_case, header) => {
    expect(parseSignatureHeader(header)).toBeNull()
  })
})

describe('verifySignature', () => {
  it.each(FIXTURES.map(item => [item.name, item] as const))('accepts %s with its documented secret at its t', (_name, item) => {
    expect(verifySignature({ secret: item.signed.secret, header: item.signed.header, body: Buffer.from(item.signed.body), now: item.signed.t })).toBe(true)
    expect(signatureHeader(item.signed.secret, item.signed.t, item.signed.body)).toBe(item.signed.header)
  })

  const [first] = FIXTURES
  const { t, body } = first!.signed
  const verify = (header: string | string[] | undefined, options: { secret?: string; now?: number; raw?: Buffer } = {}) =>
    verifySignature({ secret: options.secret ?? FIXTURE_SECRET, header, body: options.raw ?? Buffer.from(body), now: options.now ?? t })
  const good = digest(FIXTURE_SECRET, t, body)

  it('accepts when the second v1 matches and the first is garbage', () => {
    expect(verify(`t=${t},v1=zz-not-hex,v1=${good}`)).toBe(true)
    expect(verify(`t=${t},v1=${'0'.repeat(64)},v1=${good}`)).toBe(true)
  })
  it('refuses a non-hex, short or uppercase v1 without throwing', () => {
    expect(verify(`t=${t},v1=${good.slice(0, 63)}g`)).toBe(false)
    expect(verify(`t=${t},v1=${good.slice(0, 62)}`)).toBe(false)
    expect(verify(`t=${t},v1=${good.toUpperCase()}`)).toBe(false)
    expect(verify(`t=${t},v1=${good}00`)).toBe(false)
  })
  it('refuses a body with one byte changed', () => {
    const tampered = Buffer.from(body)
    tampered[10] = tampered[10]! ^ 1
    expect(verify(`t=${t},v1=${good}`, { raw: tampered })).toBe(false)
  })
  it('refuses another secret', () => {
    expect(verify(`t=${t},v1=${good}`, { secret: `${FIXTURE_SECRET}x` })).toBe(false)
  })
  it('accepts exactly 300 seconds either way and refuses 301', () => {
    expect(verify(`t=${t},v1=${good}`, { now: t + 300 })).toBe(true)
    expect(verify(`t=${t},v1=${good}`, { now: t - 300 })).toBe(true)
    expect(verify(`t=${t},v1=${good}`, { now: t + 301 })).toBe(false)
    expect(verify(`t=${t},v1=${good}`, { now: t - 301 })).toBe(false)
  })
  it('refuses when now is not a number', () => {
    expect(verify(`t=${t},v1=${good}`, { now: Number.NaN })).toBe(false)
  })
  it('refuses a missing, repeated or malformed header', () => {
    expect(verify(undefined)).toBe(false)
    expect(verify([`t=${t},v1=${good}`, `t=${t},v1=${good}`])).toBe(false)
    expect(verify(`t=${t}`)).toBe(false)
  })
})
