import { describe, expect, it } from 'vitest'
import { platformCenterConfig } from '../server/utils/platformCenter/config'

const KEY = 'k'.repeat(32)
const ok = { platformCenterControlUrl: 'https://control.example.test', platformServiceIssuer: 'liwan-platform', platformServiceKey: KEY, odooUrl: 'http://odoo:8069' }

describe('platformCenterConfig', () => {
  it('accepts an https control plane, an issuer and a key of 32 bytes', () => {
    expect(platformCenterConfig(ok)).toMatchObject({ issuer: 'liwan-platform', key: KEY, odooUrl: 'http://odoo:8069' })
    expect(platformCenterConfig(ok)?.control.origin).toBe('https://control.example.test')
  })

  it('accepts plain http only on loopback', () => {
    expect(platformCenterConfig({ ...ok, platformCenterControlUrl: 'http://127.0.0.1:4000' })).not.toBeNull()
    expect(platformCenterConfig({ ...ok, platformCenterControlUrl: 'http://localhost:4000' })).not.toBeNull()
    expect(platformCenterConfig({ ...ok, platformCenterControlUrl: 'http://control.example.test' })).toBeNull()
  })

  it.each([
    ['no url', { platformCenterControlUrl: '' }], ['no issuer', { platformServiceIssuer: '' }], ['no key', { platformServiceKey: '' }], ['no odoo', { odooUrl: '' }],
    ['a short key', { platformServiceKey: 'k'.repeat(31) }], ['an issuer with spaces', { platformServiceIssuer: 'liwan platform' }],
    ['credentials in the url', { platformCenterControlUrl: 'https://user:pass@control.example.test' }], ['a url that is not one', { platformCenterControlUrl: 'control' }],
    ['another scheme', { platformCenterControlUrl: 'ftp://control.example.test' }],
  ])('is null for %s', (_name, override) => {
    expect(platformCenterConfig({ ...ok, ...override })).toBeNull()
  })
})
