import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { withholdSentences } from '../sensitiveTerms'

// The cases the Python scan (odoo-addons/liwan_platform/outbound_terms.py) is tested against, from the same file.
const CASES = JSON.parse(readFileSync(new URL('../../../../../../odoo-addons/liwan_platform/tests/outbound_term_cases.json', import.meta.url), 'utf8')) as { name: string; text: string; withheld: string }[]

describe('sentence scan, cases shared with Odoo', () => {
  it.each(CASES)('$name', ({ text, withheld }) => {
    expect(withholdSentences(text)).toBe(withheld)
    expect(withholdSentences(withheld)).toBe(withheld)
  })
})

describe('sentence scan', () => {
  it('reads no term inside an issued token, and withholds the sentence around it whole', () => {
    const token = '[phone:AAAAAAAAAAAA-HIV-AAAA]'
    const at = (text: string) => [{ start: text.indexOf(token), end: text.indexOf(token) + token.length }]
    const plain = `اتصل على ${token} غدا`
    expect(withholdSentences(plain)).toBe('[sensitive text withheld]')
    expect(withholdSentences(plain, at(plain))).toBe(plain)
    const sick = `المريض على ${token}. العقد جاهز`
    expect(withholdSentences(sick, at(sick))).toBe('[sensitive text withheld] العقد جاهز')
    const apart = `credit ${token} score`
    expect(withholdSentences(apart, at(apart))).toBe(apart)
  })

  it.each([
    ['ordinary sentences', 'مراجعة عقد الصيانة قبل نهاية الأسبوع. '],
    ['sensitive sentences', 'الموظف مريض اليوم. '],
    ['the first word of many terms', 'مجهول '],
    ['words that are marks alone', 'credit \u0640 \u0640 \u0640 '],
    ['terms across ordinary phrases and invisible characters', 'علاج المشكلة\u200bالصحية '],
    ['one-letter words apart by invisible characters', 'a\u200b'],
    ['invisible characters', '\u200b'],
    ['the first word of many two-word terms', 'حالة '],
    ['the first word of many terms and a name', 'حالة أحمد '],
    ['one long word', 'م'],
    ['marks inside a word', 'م\u064e'],
    ['spaces', ' '],
    ['full stops', '.'],
    ['line breaks', '\n'],
  ])('scans 200 KB of %s in linear time', (_name, piece) => {
    const text = `${piece.repeat(Math.ceil(200_000 / piece.length))}x`
    const started = performance.now()
    withholdSentences(text)
    expect(performance.now() - started).toBeLessThan(1000)
  })
})
