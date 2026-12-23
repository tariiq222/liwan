import { describe, expect, it } from 'vitest'
import { CrmLeadReferenceSchema, CrmLeadReferenceWriteResponseSchema, CrmLeadReferenceWriteSchema } from '../index'

const reference = {
  kind: 'trial', id: 'a1b2c3', title: 'Trial workspace', state: 'active', detail: null, url: null, expires_at: null,
  reported_at: '2026-12-23T09:00:00Z',
}

const write = { kind: 'trial', id: 'a1b2c3', title: 'Trial workspace', state: 'pending', reported_at: '2026-12-23T09:00:00.123Z' }

describe('CrmLeadReferenceSchema', () => {
  it('accepts the serializer shape, with and without the optional values', () => {
    expect(CrmLeadReferenceSchema.parse(reference)).toEqual(reference)
    const full = { ...reference, detail: 'Ready', url: 'https://trial.example.com/w/1', expires_at: '2026-12-24T09:00:00Z' }
    expect(CrmLeadReferenceSchema.parse(full)).toEqual(full)
  })

  it('refuses an extra key, a missing value and an unknown state', () => {
    expect(CrmLeadReferenceSchema.safeParse({ ...reference, company_id: 1 }).success).toBe(false)
    const { detail: _detail, ...without } = reference
    expect(CrmLeadReferenceSchema.safeParse(without).success).toBe(false)
    expect(CrmLeadReferenceSchema.safeParse({ ...reference, state: 'done' }).success).toBe(false)
  })
})

describe('CrmLeadReferenceWriteSchema', () => {
  it('accepts a body with only the required values, empty or null optional ones and an http link', () => {
    expect(CrmLeadReferenceWriteSchema.parse(write)).toEqual(write)
    for (const extra of [{ detail: '', url: '', expires_at: null }, { detail: null, url: 'http://trial.example.com' }]) {
      expect(CrmLeadReferenceWriteSchema.safeParse({ ...write, ...extra }).success).toBe(true)
    }
    expect(CrmLeadReferenceWriteResponseSchema.parse({ applied: false })).toEqual({ applied: false })
  })

  it('measures a text as the server does: code points before the trim, no control character', () => {
    for (const [field, max] of [['kind', 64], ['id', 128], ['title', 200], ['detail', 500]] as const) {
      expect(CrmLeadReferenceWriteSchema.safeParse({ ...write, [field]: ` ${'k'.repeat(max - 1)}` }).success, field).toBe(true)
      expect(CrmLeadReferenceWriteSchema.safeParse({ ...write, [field]: `${'k'.repeat(max)} ` }).success, field).toBe(false)
      expect(CrmLeadReferenceWriteSchema.safeParse({ ...write, [field]: '\u{1F600}'.repeat(max) }).success, field).toBe(true)
      for (const text of ['a\u0000b', 'a\nb', 'a\u202eb']) {
        expect(CrmLeadReferenceWriteSchema.safeParse({ ...write, [field]: text }).success, field).toBe(false)
      }
    }
    const link = 'https://a.test/'
    const longest = link + 'p'.repeat(2048 - link.length)
    expect(CrmLeadReferenceWriteSchema.safeParse({ ...write, url: longest }).success).toBe(true)
    expect(CrmLeadReferenceWriteSchema.safeParse({ ...write, url: `${longest} ` }).success).toBe(false)
    expect(CrmLeadReferenceWriteSchema.parse({ ...write, url: ` ${link} `, title: ' Trial ' })).toMatchObject({ url: link, title: 'Trial' })
  })

  it('refuses another scheme, a time without seconds or with an offset, a long text and an unknown key', () => {
    const bad = [
      { url: 'javascript:alert(1)' }, { url: 'ftp://acme.test' }, { url: 'https:acme.test' }, { url: 'https://acme test' },
      { url: 'https://a.test:abc/' }, { url: 'https://a.test:70000/' },
      { reported_at: '2026-12-23T09:00Z' }, { reported_at: '2026-12-23T09:00:00+03:00' }, { expires_at: '' },
      { kind: ' ' }, { kind: 'k'.repeat(65) }, { id: 'i'.repeat(129) }, { title: 't'.repeat(201) },
      { detail: 'd'.repeat(501) }, { state: 'done' }, { extra: 1 },
    ]
    for (const values of bad) expect(CrmLeadReferenceWriteSchema.safeParse({ ...write, ...values }).success, JSON.stringify(values)).toBe(false)
  })
})
