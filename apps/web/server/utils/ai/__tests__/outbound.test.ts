import { afterEach, describe, expect, it, vi } from 'vitest'
import type { H3Event } from 'h3'
import { isSaudiId } from '../../../../shared/utils/sensitiveValues'
import { aiTokenKey, boundProtected, carriesToken, protectText, protectValue, restoreText, restoreValue, streamRestorer, tokenKeyFrom } from '../outbound'

const SECRET = 'test-secret-of-at-least-32-characters'
const KEY = tokenKeyFrom(SECRET, { tenant: 'acme', user: '42' })
const OTHER_KEY = tokenKeyFrom('another-secret-of-at-least-32-chars', { tenant: 'acme', user: '42' })
const OTHER_USER = tokenKeyFrom(SECRET, { tenant: 'acme', user: '43' })
const OTHER_TENANT = tokenKeyFrom(SECRET, { tenant: 'beta', user: '42' })
// What the provider sees, with each token's payload hidden, so the expectations read as text.
const masked = (text: string) => protectText(text, KEY).replace(/\[(phone|email):[A-Za-z0-9_-]+\]/g, '[$1 token]')
const withholdText = masked

// Valid check digits (the Luhn rule on ten digits): a citizen ID and an iqama number.
const CITIZEN_ID = '1000000008'
const IQAMA = '2000000006'

describe('outbound data policy content scan', () => {
  it('recognises a Saudi ID or iqama only when its check digit holds', () => {
    expect(isSaudiId(CITIZEN_ID)).toBe(true)
    expect(isSaudiId(IQAMA)).toBe(true)
    expect(isSaudiId('1000000001')).toBe(false)
  })

  it('withholds identity numbers, keeping ordinary numbers', () => {
    expect(withholdText(`هوية ${CITIZEN_ID} وإقامة ${IQAMA}`)).toBe('هوية [national_id withheld] وإقامة [national_id withheld]')
    expect(withholdText('المبلغ 1000000001 ريال، والطلب 12345')).toBe('المبلغ 1000000001 ريال، والطلب 12345')
    expect(withholdText('الهوية 1 000 000 008 والإقامة 2000-000-006')).toBe('الهوية [national_id withheld] والإقامة [national_id withheld]')
  })

  it('reads Arabic-Indic digits like Latin ones', () => {
    expect(withholdText('رقم الهوية ١٠٠٠٠٠٠٠٠٨')).toBe('رقم الهوية [national_id withheld]')
    expect(withholdText('جوال ٠٥٥١٢٣٤٥٦٧')).toBe('جوال [phone token]')
  })

  it('withholds Saudi IBANs, with or without spaces', () => {
    expect(withholdText('SA0380000000608010167519')).toBe('[iban withheld]')
    expect(withholdText('حوّل إلى SA03 8000 0000 6080 1016 7519 اليوم')).toBe('حوّل إلى [iban withheld] اليوم')
    // A value glued to other characters is still withheld; the rest of the run stays.
    expect(withholdText('رقمSA0380000000608010167519123')).toBe('رقم[iban withheld]123')
  })

  it('withholds Saudi mobile numbers in their usual forms', () => {
    for (const phone of ['0551234567', '055 123 4567', '+966551234567', '00966551234567', '966 55 123 4567']) {
      expect(withholdText(`اتصل على ${phone}`)).toBe('اتصل على [phone token]')
    }
    for (const phone of ['+9660551234567', '(+966) 55 123 4567', '+966 (0) 55 123 4567', '055.123.4567', '055-123-4567']) {
      expect(withholdText(`اتصل على ${phone}`)).toBe('اتصل على [phone token]')
    }
    expect(withholdText('الكمية 551234567')).toBe('الكمية 551234567')
  })

  it('withholds email addresses', () => {
    expect(withholdText('راسل ahmed.ali+hr@example.com.sa')).toBe('راسل [email token]')
    expect(withholdText('راسل ahmed@أحمد.السعودية')).toBe('راسل [email token]')
  })

  it('scans a long run without a match in linear time', () => {
    const started = performance.now()
    withholdText('a'.repeat(200_000))
    withholdText(`${'a.'.repeat(50_000)}@`)
    // Thousands of matches are replaced in one pass, not one copy of the text per match.
    withholdText(Array.from({ length: 14_000 }, (_, index) => `a${index}@b.sa`).join(' '))
    expect(performance.now() - started).toBeLessThan(1000)
  })

  it('keeps names and ordinary text', () => {
    expect(withholdText('مهام أحمد متأخرة منذ 3 أيام')).toBe('مهام أحمد متأخرة منذ 3 أيام')
  })

  it('walks a tool result, leaving keys and non-string values alone', () => {
    const result = { ok: true, data: { items: [{ id: 7, name: 'أحمد', description: `جواله 0551234567 وهويته ${CITIZEN_ID}` }], total: 1 } }
    const sent = protectValue(result, KEY)
    expect(JSON.parse(JSON.stringify(sent).replace(/\[(phone|email):[A-Za-z0-9_-]+\]/g, '[$1 token]'))).toEqual({
      ok: true,
      data: { items: [{ id: 7, name: 'أحمد', description: 'جواله [phone token] وهويته [national_id withheld]' }], total: 1 },
    })
  })

  it('gives one value one token, and restores it to the exact text the user wrote', () => {
    const text = 'اتصل على 055 123 4567 أو راسل ahmed@example.sa'
    const sent = protectText(text, KEY)
    expect(sent).not.toContain('4567')
    expect(sent).not.toContain('ahmed')
    expect(protectText(text, KEY)).toBe(sent)
    expect(restoreText(sent, KEY)).toBe(text)
  })

  it('never restores identity numbers or IBANs: they leave for good', () => {
    const sent = protectText(`هوية ${CITIZEN_ID} وآيبان SA0380000000608010167519`, KEY)
    expect(restoreText(sent, KEY)).toBe('هوية [national_id withheld] وآيبان [iban withheld]')
  })

  it('leaves a token it did not issue, or one the model altered, as it is', () => {
    const token = protectText('0551234567', KEY)
    expect(restoreText(token, OTHER_KEY)).toBe(token)
    // A middle character: the last one of a base64url payload can carry only padding bits.
    const middle = Math.floor(token.length / 2)
    const altered = token.slice(0, middle) + (token[middle] === 'A' ? 'B' : 'A') + token.slice(middle + 1)
    expect(restoreText(altered, KEY)).toBe(altered)
    expect(restoreText('[email:not-a-real-token-at-all]', KEY)).toBe('[email:not-a-real-token-at-all]')
  })

  it('restores the tokens of a value, keys untouched', () => {
    const input = { to: protectText('0551234567', KEY), body: `مرحبًا ${protectText('a@b.sa', KEY)}` }
    expect(restoreValue(input, KEY)).toEqual({ to: '0551234567', body: 'مرحبًا a@b.sa' })
  })

  it('restores a token split across streamed pieces', () => {
    const text = `اتصل على ${protectText('0551234567', KEY)} الآن [ملاحظة]`
    for (const size of [1, 3, 7, 50]) {
      const restorer = streamRestorer(KEY)
      let shown = ''
      for (let index = 0; index < text.length; index += size) shown += restorer.push(text.slice(index, index + size))
      shown += restorer.flush()
      expect(shown).toBe('اتصل على 0551234567 الآن [ملاحظة]')
    }
  })

  it('restores a token only for the tenant and user it was issued to', () => {
    const token = protectText('0551234567', KEY)
    expect(restoreText(token, OTHER_USER)).toBe(token)
    expect(restoreText(token, OTHER_TENANT)).toBe(token)
    expect(protectText('0551234567', OTHER_TENANT)).not.toBe(token)
  })

  it('leaves tokens already in a text untouched when it is protected again', () => {
    const once = protectText(`اتصل على 0551234567 وهويته ${CITIZEN_ID}`, KEY)
    expect(protectText(once, KEY)).toBe(once)
  })

  it('withholds a sentence with a sensitive term whole, before the values of the others, and never restores it', () => {
    const text = `الموظف مريض وجواله 0551234567. هويته ${CITIZEN_ID}. اتصل على 0559876543`
    expect(masked(text)).toBe('[sensitive text withheld] هويته [national_id withheld]. اتصل على [phone token]')
    const sent = protectText(text, KEY)
    expect(restoreText(sent, KEY)).toBe('[sensitive text withheld] هويته [national_id withheld]. اتصل على 0559876543')
    expect(protectText(sent, KEY)).toBe(sent)
    expect(protectValue({ items: [{ id: 7, note: 'لديه إعاقة', name: 'أحمد' }] }, KEY)).toEqual({ items: [{ id: 7, note: '[sensitive text withheld]', name: 'أحمد' }] })
  })

  it('reads no sensitive term in a token it issued, only in one it did not', () => {
    // A payload is random letters: this number's token holds a short term that stands as a word.
    const token = protectText('+966500000592', KEY)
    expect(token).toContain('8Hiv-')
    expect(protectText(`اتصل على ${token}`, KEY)).toBe(`اتصل على ${token}`)
    expect(protectText(`اتصل على ${token}`, OTHER_KEY)).toBe('[sensitive text withheld]')
  })

  it('withholds a sentence whose term is glued to an email by a soft hyphen', () => {
    const sent = protectText('cancer\u00adahmed@example.sa. العقد جاهز', KEY)
    expect(sent).toBe('[sensitive text withheld] العقد جاهز')
    expect(protectText(sent, KEY)).toBe(sent)
  })

  it('withholds a sentence that names a person by email or phone between the words of a term', () => {
    for (const person of ['ahmed.ali@example.sa', '0551234567', 'أحمد 0551234567']) {
      const sent = protectText(`ملف ${person} الطبي. العقد جاهز`, KEY)
      expect(sent, person).toBe('[sensitive text withheld] العقد جاهز')
      expect(protectText(sent, KEY)).toBe(sent)
    }
    expect(protectText(`ملف ${protectText('ahmed.ali@example.sa', KEY)} الطبي`, KEY)).toBe('[sensitive text withheld]')
  })

  it('protects 200 KB of sentences in linear time', () => {
    const started = performance.now()
    protectText('الموظف مريض اليوم. اتصل على 0551234567 غدا. '.repeat(4_500), KEY)
    expect(performance.now() - started).toBeLessThan(1000)
  })

  it('restores the longest email the scan takes', () => {
    const email = `${'ب'.repeat(64)}@${Array.from({ length: 9 }, () => 'ج'.repeat(25)).join('.')}.السعودية`
    expect(restoreText(protectText(email, KEY), KEY)).toBe(email)
  })

  it('scans a forged token-shaped value like any other text', () => {
    expect(masked(`[email:AAAA${CITIZEN_ID}AAAA]`)).toBe('[email:AAAA[national_id withheld]AAAA]')
    expect(masked('[phone:AAAA0551234567AAAA]')).toBe('[phone:AAAA[phone token]AAAA]')
    expect(protectText('[phone:xxSA0380000000608010167519]', KEY)).toBe('[phone:xx[iban withheld]]')
  })

  it('tokenizes a landline and an international number, and withholds a card and a foreign IBAN for good', () => {
    const sent = protectText('هاتف 011 234 5678 و +971501234567، بطاقة 4111 1111 1111 1111 وآيبان DE89370400440532013000', KEY)
    expect(sent.replace(/\[(phone|email):[A-Za-z0-9_-]+\]/g, '[$1 token]')).toBe('هاتف [phone token] و [phone token]، بطاقة [card withheld] وآيبان [iban withheld]')
    expect(restoreText(sent, KEY)).toBe('هاتف 011 234 5678 و +971501234567، بطاقة [card withheld] وآيبان [iban withheld]')
  })

  it('recognises a token, whole or cut, and never a withheld marker', () => {
    const token = protectText('a@b.sa', KEY)
    expect(carriesToken(`راسل ${token}`)).toBe(true)
    expect(carriesToken(token.slice(0, 12))).toBe(true)
    expect(carriesToken('راسل [email withheld] أو [ملاحظة]')).toBe(false)
  })

  it('bounds a protected text without cutting through a token', () => {
    const text = `${'x'.repeat(1990)} ${protectText('0551234567', KEY)}`
    const bounded = boundProtected(text, 2000)
    expect(bounded.length).toBeLessThanOrEqual(2000)
    expect(bounded).not.toContain('[phone')
    expect(boundProtected('short', 2000)).toBe('short')
  })
})

describe('the token key of a production server', () => {
  const owner = { tenant: 'acme', user: '42' }
  afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

  it('refuses with 503 when NUXT_AI_TOKEN_KEY is not set', () => {
    vi.stubGlobal('useRuntimeConfig', () => ({ aiTokenKey: '' }))
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    expect(() => aiTokenKey({} as H3Event, owner)).toThrowError(expect.objectContaining({ statusCode: 503, data: expect.objectContaining({ code: 'ai_unavailable' }) }))
  })

  it('derives the keys from the configured secret', () => {
    vi.stubGlobal('useRuntimeConfig', () => ({ aiTokenKey: SECRET }))
    expect(aiTokenKey({} as H3Event, owner)).toEqual(KEY)
  })
})
