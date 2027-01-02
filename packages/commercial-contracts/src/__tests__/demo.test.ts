import { describe, expect, it } from 'vitest'
import { AUDIT_ACTIONS, auditSubjectKindSchema, demoEmailSchema, demoMobileSchema, demoQuoteAnswerSchema, demoQuoteSchema, demoSignedBody, demoStartSchema, demoStatusAnswerSchema, demoVerifySchema, demoResendSchema, demoVerifyAnswerSchema } from '../index'

const id = '00000000-0000-4000-8000-000000000001'
const start = { name: 'Sara', company: 'Example Co', email: 'sara@company.example.com', mobile: '+966500000001', turnstile_token: 'token' }

describe('demo contracts', () => {
  it('reads a mobile in international format, with Arabic or Persian digits and any separators', () => {
    for (const value of ['+966500000001', '00966 50 000 0001', '+966 (50) 000-0001', '+966.50.000.0001', '+٩٦٦٥٠٠٠٠٠٠٠١', '٠٠۹۶۶۵۰۰۰۰۰۰۰۱'])
      expect(demoMobileSchema.parse(value), value).toBe('+966500000001')
    for (const value of ['0500000001', '966500000001', '+0966500000001', '+96650', '+9665000000012345', 'abc', ''])
      expect(demoMobileSchema.safeParse(value).success, value).toBe(false)
  })
  it('trims and lowercases the email before it checks it', () => {
    expect(demoEmailSchema.parse('  Sara@Company.Example.com ')).toBe('sara@company.example.com')
    expect(demoEmailSchema.safeParse('sara@company').success).toBe(false)
  })
  it('takes the start form, Arabic by default, and refuses a control character, a plain-http page and an unknown field', () => {
    expect(demoStartSchema.parse(start)).toEqual({ ...start, lang: 'ar' })
    expect(demoStartSchema.safeParse({ ...start, page_url: 'https://www.example.com/demo?utm_source=x' }).success).toBe(true)
    for (const bad of [{ name: 'Sa\nra' }, { company: ' ' }, { name: 'x'.repeat(121) }, { page_url: 'http://www.example.com/demo' }, { extra: 1 }, { turnstile_token: '' }])
      expect(demoStartSchema.safeParse({ ...start, ...bad }).success, JSON.stringify(bad)).toBe(false)
  })
  it('reads a six-digit code in either digit set', () => {
    expect(demoVerifySchema.parse({ challenge_id: id, channel: 'email', code: ' ١٢٣٤٥٦ ' }).code).toBe('123456')
    for (const code of ['12345', '1234567', '12345a']) expect(demoVerifySchema.safeParse({ challenge_id: id, channel: 'email', code }).success, code).toBe(false)
  })
  it('requires an explicit verification channel and a bounded SMS continuation', () => {
    expect(demoVerifySchema.safeParse({ challenge_id: id, code: '123456' }).success).toBe(false)
    expect(demoResendSchema.safeParse({ challenge_id: id }).success).toBe(false)
    for (const channel of ['email', 'sms']) {
      expect(demoResendSchema.safeParse({ challenge_id: id, channel }).success).toBe(true)
      expect(demoVerifySchema.safeParse({ challenge_id: id, channel, code: '123456' }).success).toBe(true)
    }
    const sms = { outcome: 'sms_required', challenge_id: id, resend_after_seconds: 60, sent: false }
    expect(demoVerifyAnswerSchema.safeParse(sms).success).toBe(true)
    for (const bad of [{ ...sms, sent: undefined }, { ...sms, phone: '+966500000001' }, { ...sms, resend_after_seconds: 0 }])
      expect(demoVerifyAnswerSchema.safeParse(bad).success).toBe(false)
  })
  it('answers ready only with its entry link', () => {
    expect(demoStatusAnswerSchema.safeParse({ status: 'ready' }).success).toBe(false)
    expect(demoStatusAnswerSchema.safeParse({ status: 'preparing' }).success).toBe(true)
    expect(demoStatusAnswerSchema.safeParse({ status: 'failed', enter_url: 'https://demo-0123456789ab.example.com' }).success).toBe(false)
  })
  it('takes the explicit sales form and only the selected contact fields', () => {
    expect(demoQuoteSchema.parse({ company: '  New Co  ', activity: '  Retail  ', contact: 'registered' })).toEqual({ company: 'New Co', activity: 'Retail', contact: 'registered' })
    expect(demoQuoteSchema.parse({ company: 'Co', activity: 'Retail', contact: 'alternate', contact_name: ' Sara ', contact_mobile: '+٩٦٦٥٠٠٠٠٠٠٩٩' })).toEqual({ company: 'Co', activity: 'Retail', contact: 'alternate', contact_name: 'Sara', contact_mobile: '+966500000099' })
    const form = { company: 'Co', activity: 'Retail', contact: 'registered' }
    for (const value of [
      {}, { ...form, company: '' }, { ...form, activity: ' ' }, { ...form, activity: 'x'.repeat(121) }, { ...form, company: 'a\nb' },
      { ...form, contact: 'alternate' }, { ...form, contact: 'alternate', contact_name: 'Sara', contact_mobile: '0500000099' },
      { ...form, contact_name: 'Sara', contact_mobile: '+966500000099' }, { ...form, contact: 'other' },
      ...['message', 'phone', 'mobile', 'email', 'name', 'metadata', 'status', 'tenant_id', 'extra'].map(key => ({ ...form, [key]: 'forged' })),
      [], null, '',
    ]) expect(demoQuoteSchema.safeParse(value).success, JSON.stringify(value)).toBe(false)
  })
  it('distinguishes first acceptance from a receipt for details already submitted', () => {
    expect(demoQuoteAnswerSchema.parse({ status: 'already_received' })).toEqual({ status: 'already_received' })
    expect(demoQuoteAnswerSchema.safeParse({ status: 'delivered' }).success).toBe(false)
  })
  it('takes and refuses in a text exactly what the lead intake does, before it trims', () => {
    const takes = {
      name: (text: string) => demoStartSchema.safeParse({ ...start, name: text }).success,
      company: (text: string) => demoStartSchema.safeParse({ ...start, company: text }).success,
      page_url: (text: string) => demoStartSchema.safeParse({ ...start, page_url: `https://www.example.com/${text}` }).success,
    }
    const fields = Object.keys(takes) as (keyof typeof takes)[]
    // Every control character, a lone surrogate of each half, and what breaks or reorders a line.
    const control = [...Array(0x20).keys(), ...Array.from({ length: 0x21 }, (_, n) => 0x7f + n), 0xd800, 0xdfff]
    const lineOnly = [0x2028, 0x2029, 0x202a, 0x202b, 0x202c, 0x202d, 0x202e, 0x2066, 0x2067, 0x2068, 0x2069]
    for (const code of [...control, ...lineOnly]) {
      for (const field of fields) for (const text of [`a${String.fromCharCode(code)}b`, `ab${String.fromCharCode(code)}`])
        expect(takes[field](text), `${field} U+${code.toString(16)}`).toBe(false)
    }
    for (const field of fields) for (const text of ['نص عربي', 'a\u00a0b', '\u200fab', '\u{1f600}']) expect(takes[field](text), `${field} ${JSON.stringify(text)}`).toBe(true)
  })
  it('signs the action, the visitor address and the tenant with the body', () => {
    expect(demoSignedBody('redeem', '203.0.113.7', 'demo_0123456789ab', '{}')).toBe('liwan-demo:redeem:203.0.113.7:demo_0123456789ab\n{}')
    expect(demoSignedBody('start', '2001:db8::1', '', '{}')).toBe('liwan-demo:start:2001:db8::1:\n{}')
  })
  it('names the two operator actions and the subject kind for the audit page', () => {
    expect(AUDIT_ACTIONS).toEqual(expect.arrayContaining(['demo.dropped', 'demo.extended']))
    expect(auditSubjectKindSchema.options).toContain('demo')
  })
})
