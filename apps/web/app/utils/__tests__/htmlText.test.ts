import { describe, expect, it } from 'vitest'
import { plainTextFromHtml, plainTextToHtml } from '../htmlText'

describe('HTML and plain text', () => {
  it('reads paragraphs, line breaks and entities as text', () => {
    expect(plainTextFromHtml('<p>Opening</p><p>Second&nbsp;&amp; item</p>')).toBe('Opening\nSecond & item')
    expect(plainTextFromHtml('<p>Line one<br>two &amp; three</p>')).toBe('Line one\ntwo & three')
  })

  it('keeps an escaped entity as the text the writer typed', () => {
    expect(plainTextFromHtml('<p>&amp;lt;b&amp;gt;</p>')).toBe('&lt;b&gt;')
  })

  it('encodes markup and line breaks, and reads them back unchanged', () => {
    const typed = '<script>alert("x")</script>\nDone & signed, it\'s &lt;'
    expect(plainTextToHtml('<script>alert("x")</script>\nDone & signed')).toBe('&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;<br>Done &amp; signed')
    expect(plainTextFromHtml(plainTextToHtml(typed))).toBe(typed)
  })
})
