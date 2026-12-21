import { describe, expect, it } from 'vitest'
import { publicContactSchema, publicHumanCheckSchema } from '../commercial/public-site.js'

const contact = { name: 'Sara', email: 'Sara@Acme.com.sa', message: 'Hello', consent: true, turnstile_token: 'token' }

describe('public human-check contract', () => {
  it('carries the site key and the script address only', () => {
    const settings = { site_key: '0x4AAAAAAAfixture', script_url: 'https://challenges.cloudflare.com/turnstile/v0/api.js' }
    expect(publicHumanCheckSchema.parse(settings)).toEqual(settings)
    expect(publicHumanCheckSchema.safeParse({ ...settings, secret: 'x' }).success).toBe(false)
    expect(publicHumanCheckSchema.safeParse({ ...settings, script_url: 'not a url' }).success).toBe(false)
    expect(publicHumanCheckSchema.safeParse({ site_key: '', script_url: settings.script_url }).success).toBe(false)
  })
})

describe('public contact contract', () => {
  it('normalizes the address and treats empty optional text as absent', () => {
    const parsed = publicContactSchema.parse({ ...contact, company: '  ', mobile: '', users: undefined, lang: undefined })
    expect(parsed).toMatchObject({ email: 'sara@acme.com.sa', lang: 'ar' })
    expect(parsed.company).toBeUndefined()
    expect(parsed.mobile).toBeUndefined()
  })
  it('keeps the optional fields the site sends', () => {
    const parsed = publicContactSchema.parse({ ...contact, company: 'Acme', mobile: '+966555000111', users: 12, lang: 'en', utm_source: 'ad', ignored: 1 })
    expect(parsed).toMatchObject({ company: 'Acme', mobile: '+966555000111', users: 12, lang: 'en', utm_source: 'ad' })
    expect('ignored' in parsed).toBe(false)
  })
  it.each([
    ['name', { name: '' }], ['name', { name: 'x'.repeat(121) }], ['email', { email: 'not-an-email' }], ['mobile', { mobile: '0555000111' }],
    ['message', { message: '' }], ['message', { message: 'x'.repeat(2001) }], ['consent', { consent: false }], ['consent', { consent: undefined }],
    ['turnstile_token', { turnstile_token: undefined }], ['users', { users: 0 }],
  ])('refuses a bad %s', (field, patch) => {
    const result = publicContactSchema.safeParse({ ...contact, ...patch })
    expect(result.success).toBe(false)
    expect(result.error?.issues[0]?.path[0]).toBe(field)
  })
})
