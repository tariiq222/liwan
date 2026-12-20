import { describe, expect, it } from 'vitest'
import { publicContactSchema } from '@liwan/commercial-contracts'
import { contactNotifyEmailConfig } from '../config.js'
import { contactNoticeMail as contactContent, contactRefusalCode } from './contact-requests.js'
import { renderMail } from '../commercial/mail-layout.js'
const contactNoticeMail = (...args: Parameters<typeof contactContent>) => renderMail(contactContent(...args))

const valid = { name: 'Sara', email: 'sara@acme.com.sa', message: 'Hi', consent: true, turnstile_token: 't' }
const code = (patch: Record<string, unknown>) => {
  const result = publicContactSchema.safeParse({ ...valid, ...patch })
  return result.success ? 'ok' : contactRefusalCode(result.error)
}

describe('contact refusal codes (the ones the marketing site has messages for)', () => {
  it.each([
    [{ email: 'nope' }, 'invalid_email'], [{ mobile: '0555' }, 'invalid_mobile'], [{ consent: false }, 'consent_required'],
    [{ turnstile_token: undefined }, 'turnstile_required'], [{ name: '' }, 'validation_failed'], [{ message: 'x'.repeat(2001) }, 'validation_failed'], [{}, 'ok'],
  ])('%j -> %s', (patch, expected) => { expect(code(patch)).toBe(expected) })
})

describe('contact notice mail', () => {
  it('lists every given field, keeps header text on one line and leaves out the empty ones', () => {
    const mail = contactNoticeMail({ name: 'Sara\r\nBcc: x@evil.test', email: 'sara@acme.com.sa', company: null, mobile: '+966555000111', users: null, message: 'Line one\nLine two', lang: 'ar', utm: { utm_source: 'ad' } })
    expect(mail.subject).not.toMatch(/[\r\n]/)
    expect(mail.text).toContain('البريد / Email: sara@acme.com.sa')
    expect(mail.text).toContain('الجوال / Mobile: +966555000111')
    expect(mail.text).toContain('utm_source: ad')
    expect(mail.text).toContain('Line one\nLine two')
    expect(mail.text).not.toMatch(/\nBcc:/)
    expect(mail.html).toContain('Line one<br>Line two')
    expect(mail.text).not.toContain('الشركة')
    expect(mail.text).not.toContain('عدد المستخدمين')
  })
})

describe('contact notice mail of a tenant change request', () => {
  it('lists the topics and every number and application the tenant named, and nothing it did not', () => {
    const base = { name: 'Huda', email: 'huda@tenant.example', company: 'Tenant', mobile: null, users: 40, message: 'Hello', lang: 'ar', utm: {}, source: 'tenant_change' }
    const full = contactNoticeMail({ ...base, request: { topics: ['apps', 'users', 'storage', 'branches'], requested: { app_ids: ['finance', 'hr'], users: 40, storage_gb: 200, extra_branches: 3 } } })
    expect(full.text).toContain('Topics: apps, users, storage, branches')
    expect(full.text).toContain('Applications: finance, hr')
    expect(full.text).toContain('Storage (GB): 200')
    expect(full.text).toContain('Extra branches: 3')
    const bare = contactNoticeMail({ ...base, request: { topics: ['other'] } })
    expect(bare.text).not.toContain('Applications'); expect(bare.text).not.toContain('Storage (GB)'); expect(bare.text).not.toContain('Extra branches')
    // A requested zero is a number the tenant named.
    expect(contactNoticeMail({ ...base, request: { topics: ['branches'], requested: { extra_branches: 0 } } }).text).toContain('Extra branches: 0')
  })
})

describe('CONTACT_NOTIFY_EMAIL', () => {
  it('is off when unset or blank and a single trimmed address when set', () => {
    expect(contactNotifyEmailConfig({})).toBeUndefined()
    expect(contactNotifyEmailConfig({ CONTACT_NOTIFY_EMAIL: '  ' })).toBeUndefined()
    expect(contactNotifyEmailConfig({ CONTACT_NOTIFY_EMAIL: ' owner@liwanos.com ' })).toBe('owner@liwanos.com')
  })
  it.each(['a@b.com, c@d.com', 'Owner <a@b.com>', 'not-an-email', 'a@b.com;c@d.com'])('refuses %s', value => {
    expect(() => contactNotifyEmailConfig({ CONTACT_NOTIFY_EMAIL: value })).toThrow('CONTACT_NOTIFY_EMAIL')
  })
})
