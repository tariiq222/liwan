import { describe, expect, it } from 'vitest'
import { platformCenterErrorCode, platformCenterErrorKey, platformCenterUrl } from '../app/utils/platformCenter'

describe('platformCenterUrl', () => {
  it('puts the route under /api/platform-center and drops empty filters', () => {
    expect(platformCenterUrl('/workspaces')).toBe('/api/platform-center/workspaces')
    expect(platformCenterUrl('workspaces', { page: 2, q: 'a b', mode: undefined, status: null, from: '' })).toBe('/api/platform-center/workspaces?page=2&q=a+b')
  })
})

describe('platformCenterErrorCode', () => {
  it('reads the code of an ofetch error, a nuxt error and a plain envelope', () => {
    expect(platformCenterErrorCode({ data: { data: { code: 'forbidden', message: 'x' } } })).toBe('forbidden')
    expect(platformCenterErrorCode({ cause: { data: { data: { code: 'rate_limited' } } } })).toBe('rate_limited')
    expect(platformCenterErrorCode({ data: { code: 'not_found' } })).toBe('not_found')
  })

  it('answers generic for anything else, and never a code that is not shaped like one', () => {
    expect(platformCenterErrorCode(null)).toBe('generic')
    expect(platformCenterErrorCode(new Error('x'))).toBe('generic')
    expect(platformCenterErrorCode({ data: { data: { code: '<script>' } } })).toBe('generic')
  })

  it('words a known code from the shell locale and the rest as generic', () => {
    expect(platformCenterErrorKey({ data: { data: { code: 'service_unavailable' } } })).toBe('platformCenter.errors.service_unavailable')
    for (const code of ['tenant_read_only', 'user_read_only']) expect(platformCenterErrorKey({ data: { data: { code } } })).toBe(`platformCenter.errors.${code}`)
    expect(platformCenterErrorKey({ data: { data: { code: 'forbidden_field' } } })).toBe('platformCenter.errors.generic')
  })
})
