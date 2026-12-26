import { h } from 'vue'
import { describe, expect, it } from 'vitest'
import en from '../../../../../i18n/locales/en/ui.json'
import ar from '../../../../../i18n/locales/ar/ui.json'
import { renderShared } from '../../../../../test/helpers/renderShared'

const body = { default: () => h('form', { 'data-body': '' }), footer: () => h('button', 'Print') }

describe('SharedStandalonePage', () => {
  it('card is the page main with a centred card, display h1 and the footer in the card', async () => {
    const html = await renderShared('StandalonePage', { title: 'Sign in' }, body)
    expect(html.startsWith('<main')).toBe(true)
    expect(html).toContain('data-variant="card"')
    expect(html).toContain('min-h-svh')
    expect(html).toContain('max-w-md')
    expect(html).toMatch(/<h1[^>]*class="[^"]*font-display[^"]*font-bold[^"]*"[^>]*>Sign in<\/h1>/)
    expect(html.indexOf('data-body')).toBeLessThan(html.indexOf('>Print<'))
    expect(html).not.toContain('liwan-print')
  })

  it('card uses the canvas token so dark cards lift above the canvas', async () => {
    const html = await renderShared('StandalonePage', {}, body)
    expect(html).toContain('bg-(--liwan-canvas)')
    expect(html).not.toContain('bg-default')
  })

  it('split is the page main with the ink brand half, the headline and the form column', async () => {
    const html = await renderShared('StandalonePage', { variant: 'split', title: 'Start', subtitle: 'Fill in', headline: 'One system', lead: 'Try it' }, {
      ...body, 'topbar-start': () => h('a', 'edit'), 'topbar-end': () => h('button', 'EN'),
    })
    expect(html.startsWith('<main')).toBe(true)
    expect(html).toContain('data-variant="split"')
    expect(html).toContain('lg:grid-cols-2')
    expect(html).toContain('bg-(--liwan-brand-surface)')
    expect(html).toContain('liwan-auth-pattern')
    expect(html).toContain('max-w-[420px]')
    expect(html).toMatch(/<p[^>]*>One system<\/p>/)
    expect(html).toMatch(/<h1[^>]*tabindex="-1"[^>]*>Start<\/h1>/)
    expect(html).toContain('>Fill in<')
    expect(html.indexOf('>edit<')).toBeLessThan(html.indexOf('data-body'))
  })

  it('split draws no headline when it is not given', async () => {
    const html = await renderShared('StandalonePage', { variant: 'split', title: 'Sign in' }, body)
    expect(html).not.toContain('font-display text-2xl font-bold leading-snug')
  })

  it('print is an article inside the shell main, black-on-white class, display h1, footer not printed', async () => {
    const html = await renderShared('StandalonePage', { variant: 'print', title: 'Minutes' }, body)
    expect(html.startsWith('<article')).toBe(true)
    expect(html).not.toContain('<main')
    expect(html).toMatch(/class="liwan-print[ "]/)
    expect(html).toContain('data-variant="print"')
    expect(html).toMatch(/<h1[^>]*class="[^"]*font-display[^"]*font-bold[^"]*"[^>]*>Minutes<\/h1>/)
    expect(html).toMatch(/<footer class="liwan-print-hide[^"]*">(?:<!--\[-->)?<button>Print<\/button>/)
  })

  it('renders no heading and no footer when they are not given', async () => {
    for (const variant of ['card', 'print']) {
      const html = await renderShared('StandalonePage', { variant }, { default: () => h('p', 'x') })
      expect(html, variant).not.toContain('<h1')
      expect(html, variant).not.toContain('<footer')
    }
  })

  it('card draws the header slot in place of the title heading', async () => {
    const header = () => h('div', { 'data-brand': '' }, [h('h1', 'LiwanOS'), h('p', 'Sign in to continue')])
    const html = await renderShared('StandalonePage', { title: 'Ignored' }, { ...body, header })
    expect(html).toContain('data-brand')
    expect(html).not.toContain('Ignored')
    expect(html.match(/<h1/g)).toHaveLength(1)
    expect(html.indexOf('data-brand')).toBeLessThan(html.indexOf('data-body'))
  })

  it('card draws the header slot even without a title', async () => {
    const html = await renderShared('StandalonePage', {}, { ...body, header: () => h('h1', 'Brand') })
    expect(html).toMatch(/<h1[^>]*>Brand<\/h1>/)
  })

  it('print ignores the header slot', async () => {
    const html = await renderShared('StandalonePage', { variant: 'print', title: 'Minutes' }, { ...body, header: () => h('div', { 'data-brand': '' }) })
    expect(html).not.toContain('data-brand')
    expect(html).toMatch(/<h1[^>]*>Minutes<\/h1>/)
  })
})

it('renders the split privacy footer from the shared layer in both languages', async () => {
  for (const messages of [en, ar]) {
    const html = await renderShared('StandalonePage', { variant: 'split' }, {}, { messages: { 'auth.dataInKingdom': messages.auth.dataInKingdom } })
    expect(html).toContain(messages.auth.dataInKingdom)
    expect(html).not.toContain('auth.dataInKingdom')
  }
})
