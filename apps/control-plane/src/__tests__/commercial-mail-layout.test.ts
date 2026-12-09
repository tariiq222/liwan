import { describe, expect, it } from 'vitest'
import { MAIL_FOOTER, mailAssetsFromEnv, renderMail, workspaceLabel, type MailContent } from '../commercial/mail-layout.js'
import { signupCodeContent } from '../signup/http.js'
import { buildMimeMessage } from '../commercial/mail-adapter.js'

const sample = (patch: Partial<MailContent> = {}): MailContent => ({
  title: { ar: 'عنوان', en: 'Title' }, tag: { ar: 'وسم', en: 'Tag' },
  blocks: [{ type: 'p', ar: 'سطر عربي', en: 'English line' }, { type: 'button', ar: 'زر', en: 'Button', url: 'https://app.liwan.test/x?a=1&b=2' }], ...patch,
})

describe('mail layout', () => {
  it('shows every line in Arabic with its English beneath it, and the exact footer', () => {
    const { html, text } = renderMail(sample())
    expect(html.indexOf('سطر عربي')).toBeLessThan(html.indexOf('English line'))
    expect(html).toContain('dir="rtl"')
    expect(html).toContain('dir="ltr"')
    for (const part of [MAIL_FOOTER.ar, MAIL_FOOTER.en, MAIL_FOOTER.rights]) expect(text).toContain(part)
    expect(html).toContain('هذه رسالة آلية من نظام ليوان، ولا يتم الرد على هذا البريد.')
    expect(html).toContain('This is an automated message from LiwanOS. Replies to this address are not read.')
    expect(html).toContain('© نظام ليوان · <span dir="ltr">LiwanOS</span>')
    expect(html).toContain('نظام ليوان')
  })

  it('is email-safe: tables, no script, no svg', () => {
    const { html } = renderMail(sample(), { origin: 'https://app.liwan.test' })
    expect(html).not.toMatch(/<script|<svg/i)
    expect(html).toContain('<table')
    expect(html).toContain('bgcolor="#f7f6fa"')
    expect(html).toContain('bgcolor="#14102a"')
    expect(html).toContain('<meta name="supported-color-schemes" content="light">')
    expect(html).toContain(':root{color-scheme:light only}')
  })

  it('builds the two hosted image links from the adapter origin and omits them without one', () => {
    const withAssets = renderMail(sample(), { origin: 'https://app.liwan.test' }).html
    expect(withAssets).toContain('https://app.liwan.test/email/mark.png')
    expect(withAssets).toContain('https://app.liwan.test/email/sadu-tile.png')
    const without = renderMail(sample()).html
    expect(without).not.toContain('/email/')
    expect(without).toContain('bgcolor="#f7f6fa"')
    expect(without).toContain('bgcolor="#14102a"')
  })

  it('takes the asset origin only from the deployment configuration', () => {
    expect(mailAssetsFromEnv({ LIWAN_TENANCY_MODE: 'shared', LIWAN_PAYMENT_PROSPECT_ORIGIN: 'https://app.liwanos.com/path', LIWAN_PAYMENT_RETURN_ORIGINS: 'https://*.liwanos.com' })).toEqual({ origin: 'https://app.liwanos.com' })
    expect(mailAssetsFromEnv({ LIWAN_PAYMENT_RETURN_ORIGINS: 'https://*.liwanos.com, https://web.example.com' })).toEqual({ origin: 'https://web.example.com' })
    expect(mailAssetsFromEnv({ LIWAN_PAYMENT_RETURN_ORIGINS: 'javascript:alert(1)' })).toBeUndefined()
    expect(mailAssetsFromEnv({})).toBeUndefined()
  })

  it('escapes every interpolated value in the HTML', () => {
    const evil = `<img src=x onerror=alert(1)>"'&`
    const { html } = renderMail({ title: { ar: evil, en: evil }, tag: { ar: evil, en: evil }, blocks: [
      { type: 'p', ar: evil, en: evil }, { type: 'note', ar: evil, en: evil }, { type: 'button', ar: evil, en: evil, url: 'https://a.test/?q="><script>' },
      { type: 'code', code: evil }, { type: 'workspace', name: evil, url: 'https://a.test/' }, { type: 'facts', rows: [{ ar: evil, en: evil, value: evil }] }] })
    expect(html).not.toContain('<img')
    expect(html).not.toContain('<script')
    expect(html).not.toContain('onerror=alert(1)>')
    expect(html).toContain('&lt;img src=x onerror=alert(1)&gt;')
  })

  it('refuses a link that is not http(s)', () => {
    expect(() => renderMail(sample({ blocks: [{ type: 'button', ar: 'a', en: 'b', url: 'javascript:alert(1)' }] }))).toThrow('mail_link_invalid')
    expect(() => renderMail(sample({ blocks: [{ type: 'workspace', name: null, url: 'not a url' }] }))).toThrow('mail_link_invalid')
  })

  it('puts the code first in the subject, in a select-all box with no copy button or hint', () => {
    const m = renderMail(sample({ subjectPrefix: '843879', blocks: [{ type: 'code', code: '843879' }] }))
    expect(m.subject.startsWith('843879 | ')).toBe(true)
    expect(m.html).toContain('-webkit-user-select:all;user-select:all">843879<')
    expect(m.html).not.toContain('نسخ الرمز')
    expect(m.html).not.toContain('Copy code')
    expect(m.html).not.toContain('المس الرمز')
    expect(m.html).not.toContain('Tap the code')
    expect(m.text).toContain('843879')
    expect(m.text).not.toContain('Tap the code')
  })

  it('keeps the subject on one line', () => {
    const m = renderMail(sample({ title: { ar: 'سطر\r\nBcc: x@evil.test', en: 'T' } }))
    expect(m.subject).not.toMatch(/[\r\n]/)
    expect(() => buildMimeMessage({ to: 'a@b.test', message_id: 'x@liwan', ...m }, 'n@x.test')).not.toThrow()
  })

  it('mirrors the HTML content in the plain-text part, Arabic then English', () => {
    const { text } = renderMail(sample({ blocks: [
      { type: 'p', ar: 'فقرة', en: 'Paragraph' }, { type: 'workspace', name: 'شركة أكمي', url: 'https://acme.liwanos.com' },
      { type: 'facts', rows: [{ ar: 'الإجمالي', en: 'Total', value: '10.00 SAR' }] }, { type: 'button', ar: 'افتح', en: 'Open', url: 'https://acme.liwanos.com/x' }] }))
    expect(text.indexOf('فقرة')).toBeLessThan(text.indexOf('Paragraph'))
    expect(text).toContain('شركة أكمي\nhttps://acme.liwanos.com/')
    expect(text).toContain('الإجمالي / Total: 10.00 SAR')
    expect(text).toContain('افتح / Open\nhttps://acme.liwanos.com/x')
    expect(text.startsWith('عنوان\nTitle')).toBe(true)
  })

  it('names the workspace in English by the first label of its host', () => {
    expect(workspaceLabel('https://acme.liwanos.com/login')).toBe('acme')
    expect(workspaceLabel('nonsense')).toBe('')
  })

  it('renders the sign-up code mail with the code at the start of the subject', () => {
    const m = renderMail(signupCodeContent('123456'))
    expect(m.subject.startsWith('123456 | ')).toBe(true)
    expect(m.html).toContain('>123456<')
    expect(m.text).toContain('Valid for 5 minutes')
  })
})
