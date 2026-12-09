import { afterEach, describe, expect, it } from 'vitest'
import { adminConfig } from '../config.js'

const base = { CONTROL_SERVICE_KEY: 'c'.repeat(40) }
const ring = (fill: string, id = 'k1') => ({ ADMIN_SECRET_KEYS: `${id}:${fill.repeat(40)}`, ADMIN_SECRET_KEY_ID: id })
describe('adminConfig', () => {
  afterEach(() => { delete process.env.ADMIN_SECRET_KEYS })
  it('is off without a secret', () => { expect(adminConfig({ ...base })).toBeUndefined() })
  it('requires 32 bytes and distinct keys', () => {
    expect(() => adminConfig({ ...base, ADMIN_SECRET_KEYS: 'k1:short', ADMIN_SECRET_KEY_ID: 'k1', ADMIN_RP_ID: 'admin.liwanos.com', ADMIN_ORIGIN: 'https://admin.liwanos.com' })).toThrow(/ADMIN_SECRET_KEYS/)
    expect(() => adminConfig({ ...base, ...ring('c'), ADMIN_RP_ID: 'admin.liwanos.com', ADMIN_ORIGIN: 'https://admin.liwanos.com' })).toThrow(/distinct/)
    expect(() => adminConfig({ ...base, INTERNAL_EFFECT_KEY: 'i'.repeat(40), ...ring('i'), ADMIN_RP_ID: 'admin.liwanos.com', ADMIN_ORIGIN: 'https://admin.liwanos.com' })).toThrow(/distinct/)
  })
  it('refuses a malformed ring, a repeated id and a current id outside the ring, and takes a rotated ring', () => {
    const origin = { ADMIN_RP_ID: 'localhost', ADMIN_ORIGIN: 'http://localhost:3100' }
    const a = 'a'.repeat(40), b = 'b'.repeat(40)
    for (const keys of ['', 'k1', 'k1:short', ':' + a, 'K1:' + a, `k1:${a},k1:${b}`, `k1:${a},`, `${'x'.repeat(33)}:${a}`]) {
      expect(() => adminConfig({ ...base, ...origin, ADMIN_SECRET_KEYS: keys, ADMIN_SECRET_KEY_ID: 'k1' }), keys).toThrow(/ADMIN_SECRET_KEYS/)
    }
    expect(() => adminConfig({ ...base, ...origin, ADMIN_SECRET_KEYS: `k1:${a}`, ADMIN_SECRET_KEY_ID: 'k2' })).toThrow(/ADMIN_SECRET_KEY_ID/)
    expect(() => adminConfig({ ...base, ...origin, ADMIN_SECRET_KEYS: `k1:${a}` })).toThrow(/ADMIN_SECRET_KEY_ID/)
    expect(() => adminConfig({ ...base, ...origin, ADMIN_SECRET_KEY_ID: 'k1' })).toThrow(/ADMIN_SECRET_KEYS/)
    expect(() => adminConfig({ ...base, ...origin, ADMIN_SECRET_KEYS: `k1:${a},k2:${'c'.repeat(40)}`, ADMIN_SECRET_KEY_ID: 'k2' })).toThrow(/distinct/)
    expect(() => adminConfig({ ...base, ...origin, ADMIN_SECRET_KEYS: `k1:${a},k2:${a}`, ADMIN_SECRET_KEY_ID: 'k2' })).toThrow(/reuses a secret/)
    const rotated = adminConfig({ ...base, ...origin, ADMIN_SECRET_KEYS: `k1:${a},k2:${b}`, ADMIN_SECRET_KEY_ID: 'k2' })!.keyring
    expect(rotated.currentId).toBe('k2')
    expect([...rotated.secrets.keys()]).toEqual(['k1', 'k2'])
  })
  it('binds origin to the relying party id', () => {
    expect(() => adminConfig({ ...base, ...ring('a'), ADMIN_RP_ID: 'admin.liwanos.com', ADMIN_ORIGIN: 'https://evil.example' })).toThrow(/ADMIN_ORIGIN/)
    expect(() => adminConfig({ ...base, ...ring('a'), ADMIN_RP_ID: 'admin.liwanos.com', ADMIN_ORIGIN: 'http://admin.liwanos.com' })).toThrow(/ADMIN_ORIGIN/)
    expect(adminConfig({ ...base, ...ring('a'), ADMIN_RP_ID: 'localhost', ADMIN_ORIGIN: 'http://localhost:3100' })).toMatchObject({ rpId: 'localhost', origin: 'http://localhost:3100' })
  })
  describe('ADMIN_DEV_LOGIN_EMAIL', () => {
    const dev = { ...base, ...ring('a'), ADMIN_RP_ID: 'localhost', ADMIN_ORIGIN: 'http://localhost:3100', ADMIN_DEV_LOGIN_EMAIL: ' Dev@liwanos.com ' }
    it('is off unless set, and normalizes the email when set', () => {
      expect(adminConfig({ ...dev, ADMIN_DEV_LOGIN_EMAIL: undefined })?.devLoginEmail).toBeUndefined()
      expect(adminConfig(dev)?.devLoginEmail).toBe('dev@liwanos.com')
      expect(adminConfig({ ...dev, CONTROL_HOST: '::1', NODE_ENV: 'development' })?.devLoginEmail).toBe('dev@liwanos.com')
    })
    it('fails closed outside a loopback http development setup', () => {
      expect(() => adminConfig({ ...dev, ADMIN_RP_ID: 'admin.liwanos.com', ADMIN_ORIGIN: 'https://admin.liwanos.com' })).toThrow(/loopback ADMIN_ORIGIN/)
      expect(() => adminConfig({ ...dev, CONTROL_HOST: '0.0.0.0' })).toThrow(/loopback CONTROL_HOST/)
      expect(() => adminConfig({ ...dev, CONTROL_HOST: 'control.liwanos.com' })).toThrow(/loopback CONTROL_HOST/)
      expect(() => adminConfig({ ...dev, NODE_ENV: 'production' })).toThrow(/production/)
      expect(() => adminConfig({ ...dev, ADMIN_DEV_LOGIN_EMAIL: 'not an email' })).toThrow(/must be an email/)
    })
  })
})
