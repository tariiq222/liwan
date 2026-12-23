import { describe, expect, it } from 'vitest'
import { AUDIT_ACTIONS, auditSubjectKindSchema, demoEmailSchema, demoMobileSchema, demoQuoteSchema, demoSignedBody, demoStartSchema, demoStatusAnswerSchema, demoVerifySchema } from '../index'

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
    expect(demoVerifySchema.parse({ challenge_id: id, code: ' ١٢٣٤٥٦ ' }).code).toBe('123456')
    for (const code of ['12345', '1234567', '12345a']) expect(demoVerifySchema.safeParse({ challenge_id: id, code }).success, code).toBe(false)
  })
  it('answers ready only with its entry link', () => {
    expect(demoStatusAnswerSchema.safeParse({ status: 'ready' }).success).toBe(false)
    expect(demoStatusAnswerSchema.safeParse({ status: 'preparing' }).success).toBe(true)
    expect(demoStatusAnswerSchema.safeParse({ status: 'failed', enter_url: 'https://demo-0123456789ab.example.com' }).success).toBe(false)
  })
  it('bounds a quote message', () => {
    expect(demoQuoteSchema.safeParse({}).success).toBe(true)
    expect(demoQuoteSchema.safeParse({ message: 'x'.repeat(2001) }).success).toBe(false)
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
