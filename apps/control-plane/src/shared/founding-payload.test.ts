import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { foundingDigest, foundingPayloadSchema, type FoundingPayload } from './founding-payload.js'

/** `founding_payload()` of tools/shared_saas_lifecycle/test_odoo_effect.py. */
const FIXTURE: FoundingPayload = {
  supportAccount: { name: 'فريق ليوان', login: 'team@liwan.test' },
  profile: { legalName: 'شركة "المدار" للتجارة', taxNumber: '300000000000003', commercialRegistration: '1010123456', street: 'طريق الملك فهد', street2: 'مبنى 7 / دور 2', city: 'الرياض', zip: '12211',
    phone: '+966500000000', website: 'https://almadar.test', email: 'info@almadar.test' },
  logo: { contentType: 'image/png', dataBase64: 'iVBORw0KGgo=' },
}
const FIXTURE_SHA256 = 'd8c86718b522853086f9001b468441b05c2fffcac18562bc431d81734644a5c8'

describe('the digest', () => {
  it('is the one the effect computes for the same payload', () => {
    const effectTest = readFileSync(new URL('../../../../tools/shared_saas_lifecycle/test_odoo_effect.py', import.meta.url), 'utf8')
    expect(effectTest).toContain(`FIXTURE_SHA256 = '${FIXTURE_SHA256}'`)
    expect(foundingDigest(FIXTURE)).toBe(FIXTURE_SHA256)
    expect(foundingDigest(foundingPayloadSchema.parse(FIXTURE))).toBe(FIXTURE_SHA256)
  })

  it('does not depend on the order of the keys, and covers every value', () => {
    const reversed = Object.fromEntries(Object.entries({ ...FIXTURE, profile: Object.fromEntries(Object.entries(FIXTURE.profile!).reverse()) }).reverse()) as FoundingPayload
    expect(JSON.stringify(reversed)).not.toBe(JSON.stringify(FIXTURE))
    expect(foundingDigest(reversed)).toBe(FIXTURE_SHA256)
    expect(foundingDigest({ ...FIXTURE, profile: { ...FIXTURE.profile, city: 'جدة' } })).not.toBe(FIXTURE_SHA256)
  })
})

describe('the payload', () => {
  it('needs the team account alone, and accepts values at their limits', () => {
    expect(foundingPayloadSchema.parse({ supportAccount: FIXTURE.supportAccount })).toEqual({ supportAccount: FIXTURE.supportAccount })
    const full = { ...FIXTURE, profile: { street: '𐍈'.repeat(255) }, logo: { contentType: 'image/jpeg', dataBase64: Buffer.alloc(512 * 1024).toString('base64') } }
    expect(foundingPayloadSchema.safeParse(full).success).toBe(true)
  })

  const withProfile = (profile: Record<string, unknown>) => ({ ...FIXTURE, profile })
  const withLogo = (logo: Record<string, unknown>) => ({ ...FIXTURE, logo: { ...FIXTURE.logo, ...logo } })
  it.each<[string, unknown]>([
    ['no team account', { profile: FIXTURE.profile }], ['an unknown key', { ...FIXTURE, group: 'x' }], ['an unknown profile key', withProfile({ vatRegistered: 'x' })],
    ['a blank value', withProfile({ city: ' ' })], ['a value over 255', withProfile({ city: 'x'.repeat(256) })], ['a newline', withProfile({ street: 'a\nb' })], ['a lone surrogate', withProfile({ city: '\ud800' })],
    ['a null value', withProfile({ city: null })], ['an email that is none', withProfile({ email: 'x' })], ['a team login in capitals', { supportAccount: { name: 'T', login: 'Team@liwan.test' } }],
    ['a team name over 120', { supportAccount: { name: 'x'.repeat(121), login: 'team@liwan.test' } }], ['an SVG', withLogo({ contentType: 'image/svg+xml' })], ['an empty logo', withLogo({ dataBase64: '' })],
    ['base64 in another spelling', withLogo({ dataBase64: 'iVBORw0KGgo' })], ['a logo over 512 KiB', withLogo({ dataBase64: Buffer.alloc(512 * 1024 + 1).toString('base64') })],
  ])('refuses %s', (_name, value) => { expect(foundingPayloadSchema.safeParse(value).success).toBe(false) })
})
