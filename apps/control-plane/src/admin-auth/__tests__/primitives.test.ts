import { describe, expect, it, vi } from 'vitest'
import { ipScopeKey } from '../attempts.js'
import { boxKeyId, hashToken, newRecoveryCodes, newToken, open, seal, totpBoxAad } from '../crypto.js'
import { testKeyring } from '../../__tests__/helpers/keyring.js'
import { checkTotp, totpAt, totpStep } from '../totp.js'
import { hashPassword, passwordAcceptable, verifyPassword } from '../passwords.js'

describe('tokens and boxes', () => {
  it('makes unique 256-bit tokens and stable hashes', () => {
    const a = newToken(); const b = newToken()
    expect(a).toMatch(/^[A-Za-z0-9_-]{43}$/); expect(a).not.toBe(b)
    expect(hashToken(a)).toBe(hashToken(a)); expect(hashToken(a)).toMatch(/^[a-f0-9]{64}$/)
  })
  it('seals and refuses tampering', () => {
    const key = testKeyring(7)
    const box = seal(key, Buffer.from('secret'), totpBoxAad(1))
    expect(open(key, box, totpBoxAad(1)).toString()).toBe('secret')
    box[box.length - 1] ^= 1
    expect(() => open(key, box, totpBoxAad(1))).toThrow()
    expect(() => open(testKeyring(8), seal(key, Buffer.from('x'), totpBoxAad(1)), totpBoxAad(1))).toThrow()
  })
  it('binds a box to its account: replay across accounts fails', () => {
    const key = testKeyring(7)
    const box = seal(key, Buffer.from('secret'), totpBoxAad(1))
    expect(() => open(key, box, totpBoxAad(2))).toThrow()
    expect(() => open(key, box, Buffer.from('totp|account:1 '))).toThrow()
    expect(totpBoxAad(7).toString()).toBe('totp|account:7')
  })
  it('refuses truncated, tag-flipped and iv-flipped boxes', () => {
    const key = testKeyring(7)
    const box = seal(key, Buffer.from('secret'), totpBoxAad(1))
    expect(() => open(key, box.subarray(0, 29), totpBoxAad(1))).toThrow('malformed')
    expect(() => open(key, Buffer.alloc(0), totpBoxAad(1))).toThrow()
    for (const index of [3, 14, 29]) {
      const flipped = Buffer.from(box); flipped[index] ^= 1
      expect(() => open(key, flipped, totpBoxAad(1))).toThrow()
    }
    expect(open(key, box, totpBoxAad(1)).toString()).toBe('secret')
  })
  it('names its key id in the box and opens under the key the box names', () => {
    const k1 = testKeyring(7, 'k1')
    const both = { currentId: 'k2', secrets: new Map([...k1.secrets, ['k2', Buffer.alloc(32, 8)]]) }
    const old = seal(k1, Buffer.from('secret'), totpBoxAad(1))
    expect(old.subarray(0, 3)).toEqual(Buffer.from([2, 0x6b, 0x31]))
    expect(boxKeyId(old)).toBe('k1')
    expect(boxKeyId(seal(both, Buffer.from('x'), totpBoxAad(1)))).toBe('k2')
    expect(open(both, old, totpBoxAad(1)).toString()).toBe('secret')
  })
  it('lets the label select a key but not vouch for a box: a swapped label fails authentication', () => {
    const both = { currentId: 'k2', secrets: new Map([['k1', Buffer.alloc(32, 7)], ['k2', Buffer.alloc(32, 8)]]) }
    const box = seal(both, Buffer.from('secret'), totpBoxAad(1))
    box[2] = 0x31
    expect(boxKeyId(box)).toBe('k1')
    expect(() => open(both, box, totpBoxAad(1))).toThrow()
  })
  it('logs only the id of an unknown key, and refuses a malformed header', () => {
    const logged = vi.spyOn(console, 'error').mockImplementation(() => {})
    const box = seal(testKeyring(7, 'k1'), Buffer.from('secret'), totpBoxAad(1))
    expect(() => open(testKeyring(7, 'k2'), box, totpBoxAad(1))).toThrow('outside the ring')
    expect(logged.mock.calls).toEqual([[expect.stringContaining('key id %s'), 'k1']])
    logged.mockRestore()
    for (const bad of [Buffer.alloc(0), Buffer.from([0]), Buffer.from([40, ...Buffer.alloc(80, 0x61)]), Buffer.concat([Buffer.from([2]), Buffer.from('K1'), Buffer.alloc(28)])]) expect(() => boxKeyId(bad)).toThrow('malformed')
  })
  it('makes ten distinct recovery codes', () => {
    const codes = newRecoveryCodes()
    expect(codes).toHaveLength(10); expect(new Set(codes).size).toBe(10)
    for (const c of codes) expect(c).toMatch(/^[a-z2-7]{4}-[a-z2-7]{4}-[a-z2-7]{4}$/)
  })
})

describe('TOTP (RFC 6238 SHA-1 vectors, 8 digits)', () => {
  const secret = Buffer.from('12345678901234567890')
  it.each([[59, '94287082'], [1111111109, '07081804'], [1111111111, '14050471'], [1234567890, '89005924'], [2000000000, '69279037']])('t=%i', (t, code) => {
    expect(totpAt(secret, totpStep(t * 1000), 8)).toBe(code)
  })
  it('accepts a 6-digit code once and refuses replay', () => {
    const now = 1_760_000_000_000
    const code = totpAt(secret, totpStep(now), 6)
    const step = checkTotp(secret, code, now, 0)
    expect(step).toBe(totpStep(now))
    expect(checkTotp(secret, code, now, step!)).toBeNull()
    expect(checkTotp(secret, '000000', now, 0)).toBeNull()
    expect(checkTotp(secret, totpAt(secret, totpStep(now) - 2, 6), now, 0)).toBeNull()
  })
})

describe('passwords', () => {
  it('hashes with argon2id and verifies', async () => {
    const h = await hashPassword('correct horse battery')
    expect(h.startsWith('$argon2id$')).toBe(true)
    expect(await verifyPassword(h, 'correct horse battery')).toBe(true)
    expect(await verifyPassword(h, 'wrong horse battery')).toBe(false)
  })
  it('enforces length', () => {
    expect(passwordAcceptable('short')).toBe(false)
    expect(passwordAcceptable('a'.repeat(9))).toBe(false)
    expect(passwordAcceptable('a'.repeat(10))).toBe(true)
    expect(passwordAcceptable('a'.repeat(256))).toBe(true)
    expect(passwordAcceptable('a'.repeat(257))).toBe(false)
  })
})

describe('attempt scope of a client address', () => {
  it('leaves IPv4 alone and counts IPv4-mapped IPv6 as IPv4', () => {
    expect(ipScopeKey('203.0.113.9')).toBe('203.0.113.9')
    expect(ipScopeKey('::ffff:203.0.113.9')).toBe('203.0.113.9')
    expect(ipScopeKey('unknown')).toBe('unknown')
  })
  it('maps every spelling of an IPv4-mapped address to the IPv4 scope', () => {
    for (const ip of ['::ffff:1.2.3.4', '::ffff:102:304', '::FFFF:102:0304', '0:0:0:0:0:ffff:102:304', '0000:0000:0000:0000:0000:ffff:0102:0304', '0:0:0:0:0:ffff:1.2.3.4', '::0:ffff:1.2.3.4']) expect(ipScopeKey(ip)).toBe('1.2.3.4')
    expect(ipScopeKey('::fffe:102:304')).toBe('0:0:0:0::/64')
  })
  it('groups IPv6 by /64', () => {
    const scope = '2001:db8:0:1::/64'
    for (const ip of ['2001:db8:0:1::1', '2001:0db8:0000:0001:ffff:ffff:ffff:ffff', '2001:DB8:0:1:abcd::7', '2001:db8:0:1:0:0:0:0']) expect(ipScopeKey(ip)).toBe(scope)
    expect(ipScopeKey('2001:db8:0:2::1')).toBe('2001:db8:0:2::/64')
    expect(ipScopeKey('::1')).toBe('0:0:0:0::/64')
    expect(ipScopeKey('2001:db8::1.2.3.4')).toBe('2001:db8:0:0::/64')
  })
})
